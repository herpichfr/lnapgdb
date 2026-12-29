#!/bin/bash
# Fabio R Herpich
# get T80S' raw images of a given object, plus the bias frames of the same
# night and the BIASDAYS previous nights, and the skyflats closest in time to
# the night (before and after it) for the filters in which the object was
# observed, at least MINFLATS per filter.
# Only the query string is sent to the server; images are pulled with scp.
# Files missing from the remote storage are skipped (warned about); the script
# fails only when the connection to the server drops.
# Part of lnapgdb: the site settings (remote host and its environment, local
# paths) are read from the gitignored credentials/env.sh of this repository;
# see README.md, "T80S raw downloader".

function PrintHelp {
    echo "usage: get_raw_T80S_imgs.sh -o OBJECT [-l FILE | -n NIGHT [-n NIGHT ...]] [-d DIR]"
    echo
    echo "-o | --object     object name, e.g. MC0087 (required; matched as prefix)"
    echo "-l | --list       file with a list of nights (YYYYMMDD), one per line"
    echo "-n | --night      night to download (YYYYMMDD); may be repeated"
    echo "-d | --dir        base output directory (default: the archive, $ARCHIVE)"
    echo "--dry-run         only list the images that would be copied"
    echo "-h | --help       print this help"
    echo
    echo "If no night is given, the previous night is used."
    echo "Images copied into the archive have their headers converted to the"
    echo "lnapgdb splusinst model and are then ingested into lnapgdb (dev)."
    echo "Files are saved in DIR/NIGHT/, NIGHT being the night each file"
    echo "belongs to (bias and skyflats of other nights go to their own dirs)."
    exit 0
}

function Log {
    echo $(date '+%Y-%m-%dT%H:%M:%S') "$@"
}

# site settings: credentials/env.sh of the lnapgdb repository holding this script
LNAPGDB_DIR=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.." && pwd)
ENV_FILE=$LNAPGDB_DIR/credentials/env.sh
if [ ! -f "$ENV_FILE" ]; then
    Log ERROR - "$ENV_FILE not found"
    exit 1
fi
. "$ENV_FILE"
for VAR in T80S_REMOTE T80S_REMOTE_ENV T80S_REMOTE_IMAGES SPLUSINST_PATH LNAPGDB_PYTHON LNAPGDB_TMPDIR; do
    if [ -z "${!VAR}" ]; then
        Log ERROR - "$VAR is not set in $ENV_FILE"
        exit 1
    fi
done
REMOTE=$T80S_REMOTE
REMOTE_ENV=$T80S_REMOTE_ENV
ARCHIVE=$(realpath -m "$SPLUSINST_PATH")
BASEDIR=$ARCHIVE
LOG_DIR=$HOME/logs
VALIDCOND='(oa.is_valid=0 or oa.is_valid is NULL)'
BIASDAYS=9      # previous nights searched for bias frames
MINFLATS=10     # minimum number of skyflats per filter
FLATMAXDAYS=60  # max distance in days from the night searched for skyflats

# --- Ctrl-C handling ---
INTERRUPTED=0
CONNECTION_LOST=0
SCP_PID=""
CURRENT_PART=""

function HandleInterrupt {
    INTERRUPTED=1
    if [ -n "$SCP_PID" ] && kill -0 "$SCP_PID" 2>/dev/null; then
        kill "$SCP_PID" 2>/dev/null
        wait "$SCP_PID" 2>/dev/null
    fi
    if [ -n "$CURRENT_PART" ] && [ -f "$CURRENT_PART" ]; then
        rm -f "$CURRENT_PART"
        Log WARNING - Removed incomplete file "$CURRENT_PART"
    fi
    Log WARNING - Interrupted by user
}
trap HandleInterrupt INT

NIGHTS=()
while [ "$1" != "" ]; do
    case $1 in
        -o | --object )         shift
                                OBJECT=$1
                                ;;
        -l | --list   )         shift
                                NS=$1
                                ;;
        -n | --night  )         shift
                                NIGHTS+=("$1")
                                ;;
        -d | --dir    )         shift
                                BASEDIR=$1
                                ;;
        --dry-run     )         DRYRUN=1
                                ;;
        *  )                    PrintHelp
                                exit
    esac
    shift
done

# the object name goes into the SQL condition, so only accept plain names
if [ -z "$OBJECT" ]; then
    Log ERROR - Object name is required "(-o)"
    exit 1
fi
if [[ ! "$OBJECT" =~ ^[A-Za-z0-9_.+-]+$ ]]; then
    Log ERROR - Invalid object name "'$OBJECT'"
    exit 1
fi

if [ -n "$NS" ]; then
    if [ ! -f "$NS" ]; then
        Log ERROR - List of nights $NS not found
        exit 1
    fi
    NIGHTS+=($(grep -v '^#' "$NS"))
fi
if [ ${#NIGHTS[@]} -eq 0 ]; then
    NIGHTS=($(date +"%Y%m%d" -d "yesterday"))
fi

# run jgetlist.py on the server and print the non-header lines; the existence
# of the files is not verified by jgetlist (--nopathverify), so that a file
# lost from the remote storage does not make the whole query fail; the paths
# printed then end in .fits and are resolved by Resolve
# return: 0 ok, 1 query failed on the server (reachable), 2 connection lost
function Query {
    local out rc
    out=$(ssh -o BatchMode=yes $REMOTE "$REMOTE_ENV jgetlist.py $1 --nopathverify")
    rc=$?
    if [ "$rc" != "0" ]; then
        if [ "$rc" == "255" ] || ! RemoteReachable; then
            Log ERROR - Connection to remote server was lost >&2
            return 2
        fi
        Log ERROR - "Query failed on the server (rc $rc): $1; skipped" >&2
        return 1
    fi
    echo "$out" | awk '!/^#/ && NF'
}

function RemoteReachable {
    ssh -o BatchMode=yes -o ConnectTimeout=10 "$REMOTE" true >/dev/null 2>&1
    return $?
}

# script run on the server by Resolve: reads "path [extra columns]" lines and
# prints "realpath [extra columns]" for each one, where realpath is path.fz
# if it exists and is not empty, else path, else the first match of
# $IMAGES/*/basename(.fz), IMAGES being T80S_REMOTE_IMAGES (a path already ending in .fz is checked first);
# prints "MISSING path" when no file is found
RESOLVE_CMD='while read -r p rest; do
    [ -n "$p" ] || continue
    case "$p" in
        *.fz) c1=$p; c2=${p%.fz}; b=$(basename "${p%.fz}") ;;
        *)    c1=$p.fz; c2=$p; b=$(basename "$p") ;;
    esac
    r=
    if [ -s "$c1" ]; then
        r=$c1
    elif [ -s "$c2" ]; then
        r=$c2
    else
        for f in "$IMAGES"/*/"$b".fz "$IMAGES"/*/"$b"; do
            if [ -s "$f" ]; then r=$f; break; fi
        done
    fi
    if [ -n "$r" ]; then
        echo "$r${rest:+ $rest}"
    else
        echo "MISSING $p"
    fi
done
exit 0'

# resolve on the server (one ssh call) the paths of the query lines in $1
# ("path [extra columns]"); print "realpath [extra columns]" for the files
# found and "MISSING path" for the ones not found in the remote storage
# return: 0 ok, 2 connection lost
function Resolve {
    local out rc
    out=$(echo "$1" | ssh -o BatchMode=yes "$REMOTE" "IMAGES=$(printf '%q' "$T80S_REMOTE_IMAGES"); $RESOLVE_CMD")
    rc=$?
    if [ "$rc" != "0" ]; then
        Log ERROR - Connection to remote server was lost >&2
        return 2
    fi
    echo "$out"
}

# Query followed by Resolve: print the resolved lines, plus MISSING lines
# return: 0 ok, 1 query failed on the server, 2 connection lost
function ListFrames {
    local lines rc
    lines=$(Query "$1")
    rc=$?
    [ "$rc" -ne 0 ] && return "$rc"
    [ -z "$lines" ] && return 0
    Resolve "$lines"
}

# split the output of ListFrames ($1) into the globals FOUND (resolved lines)
# and MISS (paths not found in the remote storage, one per line)
function SplitResolved {
    FOUND=$(echo "$1" | awk 'NF && $1 != "MISSING"')
    MISS=$(echo "$1" | awk '$1 == "MISSING" {print $2}')
}

NMISSING=0
INCOMPLETE=()
declare -A SEEN

# warn about each missing file ($3: paths, one per line) and count it in
# NMISSING (once per file); then, per night dir, flag the nights with more
# than a fourth of the frames missing: ReportMissing TYPE FOUND MISS, with
# TYPE SCIE or BIAS and FOUND the resolved lines of the frames found
function ReportMissing {
    local type=$1 found=$2 miss=$3 p d m n counts
    [ -z "$miss" ] && return
    while read -r p; do
        [ -n "$p" ] || continue
        [ -n "${SEEN["miss:$p"]}" ] && continue
        SEEN["miss:$p"]=1
        Log WARNING - "$(basename "$p") not found in remote storage; skipped"
        NMISSING=$((NMISSING + 1))
    done <<< "$miss"
    counts=$({ echo "$found" | awk 'NF {print "F " $1}'; echo "$miss" | awk 'NF {print "M " $1}'; } |
        awk -F/ '{k = substr($0, 1, 1); d = $(NF-1); n[d]++; if (k == "M") m[d]++}
                 END {for (d in n) if (m[d] > 0) print d, m[d], n[d]}' | sort)
    while read -r d m n; do
        [ -n "$d" ] || continue
        if [ $((m * 4)) -gt "$n" ] && [ -z "${SEEN["night:$type:$d"]}" ]; then
            SEEN["night:$type:$d"]=1
            Log WARNING - "Night $d: $m of $n $type frames missing from remote storage (more than a fourth)"
            INCOMPLETE+=("$d ($type $m/$n)")
        fi
    done <<< "$counts"
}

# keep only the skyflats (lines of $1) of the nights closest in time to NIGHT,
# going back and forward one day at a time until at least MINFLATS frames are
# kept; nights at the same distance from NIGHT are kept or dropped together
function SelectFlats {
    local t0 keep
    t0=$(date -u -d "$NIGHT" +%s)
    keep=$(echo "$1" | awk -F/ '{print $(NF-1)}' | sort | uniq -c |
        while read cnt night; do
            [[ "$night" =~ ^[0-9]{8}$ ]] || continue
            d=$(( ($(date -u -d "$night" +%s) - t0) / 86400 ))
            echo "${d#-} $cnt $night"
        done | sort -n -k1,1 |
        awk -v min=$MINFLATS 'n >= min && $1 != last {exit} {n += $2; last = $1; print $3}')
    awk -F/ 'NR == FNR {keep[$1]; next} ($(NF-1) in keep)' <(echo "$keep") <(echo "$1")
}

# copy one image into the dir of the night it belongs to (taken from its
# server path <remote image root>/NIGHT/), skipping it if already there either
# packed (.fz) or unpacked (.fits)

# render an inline progress bar: ProgressBar CURRENT TOTAL
function ProgressBar {
    local current=$1 total=$2 bar_width=40
    local pct=0
    [ "$total" -gt 0 ] && pct=$((current * 100 / total))
    [ "$pct" -gt 100 ] && pct=100
    local filled=$((pct * bar_width / 100))
    local empty=$((bar_width - filled))
    local bar=$(printf '%*s' "$filled" '' | tr ' ' '#')
    local space=$(printf '%*s' "$empty" '')
    local cur_h=$(awk "BEGIN {printf \"%.1f\", $current/1048576}")
    local tot_h=$(awk "BEGIN {printf \"%.1f\", $total/1048576}")
    printf "\r  [%s%s] %3d%%  %s / %s MB" "$bar" "$space" "$pct" "$cur_h" "$tot_h"
}

NFAIL=0
# images copied by this run: their headers are converted in place to the
# lnapgdb splusinst model at the end (archive only; see ConvertHeaders)
COPIED=()
CONVERT_FAILED=0
CONVERTER=$LNAPGDB_DIR/resources/adapt_data_t80s.py
CONVERTER_PY=$LNAPGDB_PYTHON
CONVERT_LOG=$LOG_DIR/t80s_header_convert.log
# lnapgdb ingestion (schema dev) of the images copied by this run, once their
# headers are converted (archive only; see IngestImages). One log and one file
# list per run under INGEST_LOG_DIR; the list is kept when ingestion fails.
INGEST_FAILED=0
INGEST_LOG_DIR=$LOG_DIR/lnapgdb_ingest_splusinst
function Download {
    [ "$INTERRUPTED" -ne 0 ] && return 1
    local src=$1
    local arq=$(basename "$src")
    local night=$(basename "$(dirname "$src")")
    [[ "$night" =~ ^[0-9]{8}$ ]] || night=$NIGHT
    local WORKDIR=$BASEDIR/$night
    if [ -s "$WORKDIR/$arq" ] || [ -s "$WORKDIR/${arq%.fz}" ]; then
        Log INFO - File $arq exists!
        return
    fi
    if [ -n "$DRYRUN" ]; then
        Log INFO - Would copy $src to $WORKDIR/
        return
    fi
    if [[ ! -d $WORKDIR ]]; then
        Log INFO - Creating dir $WORKDIR
        mkdir -p "$WORKDIR" || exit 1
    fi
    Log INFO - Copying file $src
    local remote_size
    remote_size=$(ssh -o BatchMode=yes "$REMOTE" stat -c%s "$src" 2>/dev/null) || remote_size=0
    CURRENT_PART="$WORKDIR/$arq.part"
    scp -q -o BatchMode=yes "$REMOTE:$src" "$CURRENT_PART" &
    SCP_PID=$!
    # poll .part size and render progress bar while scp is running
    if [ "$remote_size" -gt 0 ] 2>/dev/null; then
        while kill -0 "$SCP_PID" 2>/dev/null; do
            [ "$INTERRUPTED" -ne 0 ] && break
            local cur_size
            cur_size=$(stat -c%s "$CURRENT_PART" 2>/dev/null || echo 0)
            ProgressBar "$cur_size" "$remote_size"
            sleep 0.5
        done
        # final update
        if [ "$INTERRUPTED" -eq 0 ] && [ -f "$CURRENT_PART" ]; then
            cur_size=$(stat -c%s "$CURRENT_PART" 2>/dev/null || echo 0)
            ProgressBar "$cur_size" "$remote_size"
        fi
        echo  # newline after progress bar
    fi
    wait "$SCP_PID" 2>/dev/null
    local rc=$?
    SCP_PID=""
    if [ "$INTERRUPTED" -ne 0 ]; then
        rm -f "$CURRENT_PART"
        CURRENT_PART=""
        return 1
    fi
    if [ "$rc" -eq 0 ]; then
        if mv "$WORKDIR/$arq.part" "$WORKDIR/$arq"; then
            CURRENT_PART=""
            Log INFO - Image $arq successfully copied
            COPIED+=("$WORKDIR/$arq")
            return 0
        fi
        CURRENT_PART=""
        Log ERROR - Failed copying image $src
        rm -f "$WORKDIR/$arq.part"
        NFAIL=$((NFAIL + 1))
        return 0
    fi

    CURRENT_PART=""
    Log ERROR - Failed copying image $src
    rm -f "$WORKDIR/$arq.part"
    NFAIL=$((NFAIL + 1))
    if ! RemoteReachable; then
        CONNECTION_LOST=1
        Log ERROR - "Connection to remote server was lost; downloads are stopping"
        return 2
    fi
    return 0
}

# rewrite in place the headers of the images copied by this run (TELESCOP=T80S,
# INSTRUME=SPLUSINST, ...), only when they went into the archive. The converter
# is idempotent and leaves pixel data untouched; failures are logged.
# the images the converter could not convert are recorded in the not_archived
# table (schema dev) and left out of COPIED, so IngestImages never gets them;
# the converter's output (one line per file, FAILED<TAB>-<TAB>path<TAB>reason
# for a failed one) is kept in LOG_DIR only when some file failed.
function ConvertHeaders {
    [ "${#COPIED[@]}" -eq 0 ] && return 0
    if [ "$(realpath -m "$BASEDIR")" != "$ARCHIVE" ]; then
        Log INFO - "Headers not converted: $BASEDIR is not the archive $ARCHIVE"
        return 0
    fi
    Log INFO - Converting the headers of ${#COPIED[@]} image\(s\) to the lnapgdb splusinst model
    local stamp out tsv tag path reason img f kept skip rc
    stamp=$(date '+%Y%m%d-%H%M%S')
    out=$LOG_DIR/t80s_convert_$stamp.out
    tsv=$LOG_DIR/t80s_convert_failed_$stamp.tsv
    "$CONVERTER_PY" "$CONVERTER" --apply --log "$CONVERT_LOG" "${COPIED[@]}" | tee "$out"
    rc=${PIPESTATUS[0]}
    CONVERT_FAILED_PATHS=()
    while IFS=$'\t' read -r tag _ path reason; do
        [ "$tag" = FAILED ] || continue
        CONVERT_FAILED_PATHS+=("$path")
        printf '%s\tconversion failed: %s\n' "$path" "$reason" >> "$tsv"
    done < "$out"
    if [ "${#CONVERT_FAILED_PATHS[@]}" -gt 0 ]; then
        kept=()
        for img in "${COPIED[@]}"; do
            skip=0
            for f in "${CONVERT_FAILED_PATHS[@]}"; do
                [ "$img" = "$f" ] && skip=1
            done
            [ "$skip" -eq 0 ] && kept+=("$img")
        done
        COPIED=("${kept[@]}")
        # NOTE: as IngestImages, in a transient unit, never from this shell's scope
        if systemd-run --user --wait --quiet --collect --expand-environment=no \
            -p WorkingDirectory="$LNAPGDB_DIR" --setenv=TMPDIR="$LNAPGDB_TMPDIR" \
            /bin/bash -c '. credentials/env.sh && exec "$2" -m lnapgdb.not_archived record --schema dev --from "$1"' \
            record "$tsv" "$LNAPGDB_PYTHON"; then
            Log INFO - ${#CONVERT_FAILED_PATHS[@]} image\(s\) failed header conversion, recorded in not_archived
        else
            Log WARNING - Could not record the ${#CONVERT_FAILED_PATHS[@]} image\(s\) that failed header conversion in not_archived: see $tsv
        fi
    fi
    if [ "$rc" -eq 0 ]; then
        Log INFO - Headers converted
    else
        Log WARNING - Header conversion failed for some images: see $CONVERT_LOG
        CONVERT_FAILED=1
    fi
    if [ "${#CONVERT_FAILED_PATHS[@]}" -eq 0 ]; then
        rm -f "$out"
    fi
}

# ingest into lnapgdb (dev) the images copied by this run, after ConvertHeaders,
# in a transient systemd unit (never from this shell's scope). observation_manager
# exits 0 even on failure, so success is read from the run log: every file
# processed, "failed on 0 records" and no ERROR/CRITICAL line.
function IngestImages {
    [ "${#COPIED[@]}" -eq 0 ] && return 0
    if [ "$(realpath -m "$BASEDIR")" != "$ARCHIVE" ]; then
        Log INFO - "Images not ingested: $BASEDIR is not the archive $ARCHIVE"
        return 0
    fi
    if ! mkdir -p "$INGEST_LOG_DIR"; then
        Log WARNING - Cannot create $INGEST_LOG_DIR: images not ingested
        INGEST_FAILED=1
        return 0
    fi
    local stamp unit log list n rc processed
    stamp=$(date '+%Y%m%d-%H%M%S')
    unit=lnapgdb-ingest-t80s-$stamp
    log=$INGEST_LOG_DIR/$stamp.log
    list=$INGEST_LOG_DIR/$stamp.files
    printf '%s\n' "${COPIED[@]}" > "$list"
    n=${#COPIED[@]}
    if [ "$INTERRUPTED" -ne 0 ]; then
        Log WARNING - Interrupted: $n image\(s\) not ingested, list in $list
        INGEST_FAILED=1
        return 0
    fi
    Log INFO - Ingesting $n image\(s\) into lnapgdb dev \(unit $unit, log $log\)
    systemd-run --user --wait --quiet --collect --expand-environment=no \
        --unit="$unit" -p MemoryMax=24G -p MemorySwapMax=8G \
        -p WorkingDirectory="$LNAPGDB_DIR" --setenv=TMPDIR="$LNAPGDB_TMPDIR" \
        /bin/bash -c '. credentials/env.sh && mapfile -t files < "$1" && exec "$3" -m lnapgdb.observation_manager --instrument splusinst --db_schema dev --test -n 8 --test_images "${files[@]}" --verbose --log-level INFO --log-file "$2"' \
        ingest "$list" "$log" "$LNAPGDB_PYTHON"
    rc=$?
    processed=$(grep -oP 'Successfully processed \K[0-9]+(?= files)' "$log" 2>/dev/null | tail -1)
    if [ "$rc" -eq 0 ] && [ "$processed" = "$n" ] \
            && grep -q 'failed on 0 records' "$log" \
            && ! grep -qE '\[(ERROR|CRITICAL)\]' "$log"; then
        Log INFO - $n image\(s\) ingested into lnapgdb dev
        rm -f "$list"
    else
        Log WARNING - lnapgdb ingestion incomplete: see $log \(file list $list\)
        INGEST_FAILED=1
    fi
}

for NIGHT in "${NIGHTS[@]}"; do
    if [[ ! "$NIGHT" =~ ^[0-9]{8}$ ]]; then
        Log WARNING - Skipping invalid night "'$NIGHT'" "(expected YYYYMMDD)"
        continue
    fi
    NE=$(date '+%Y%m%d' -d "$NIGHT + 1 day")
    Log INFO - Getting data of $OBJECT from night $NIGHT

    # science frames of the object, with their filters
    SCIQ=$(ListFrames "-t SCIE -s $NIGHT -e $NE --addcond \"$VALIDCOND and oa.object like '$OBJECT%'\" --rawpath --columns fil.Name")
    QRC=$?
    if [ "$INTERRUPTED" -ne 0 ]; then
        break
    fi
    if [ "$QRC" -eq 2 ]; then
        CONNECTION_LOST=1
        break
    elif [ "$QRC" -ne 0 ]; then
        Log WARNING - Skipping night $NIGHT: science frames could not be listed
        continue
    fi
    SplitResolved "$SCIQ"
    SCIE=$FOUND
    ReportMissing SCIE "$SCIE" "$MISS"
    if [ -z "$SCIE" ]; then
        Log WARNING - No frames of $OBJECT found in night $NIGHT
        continue
    fi
    FILTERS=$(echo "$SCIE" | awk '{print $2}' | sort -u)
    Log INFO - Found $(echo "$SCIE" | wc -l) frames of $OBJECT in filter\(s\): $FILTERS

    for IMG in $(echo "$SCIE" | awk '{print $1}'); do
        Download "$IMG"
        download_rc=$?
        if [ "$download_rc" -eq 2 ]; then
            break
        fi
        if [ "$INTERRUPTED" -ne 0 ]; then
            break
        fi
    done
    if [ "$INTERRUPTED" -ne 0 ]; then
        break
    fi
    if [ "$CONNECTION_LOST" -ne 0 ]; then
        break
    fi

    # bias frames of the night and the BIASDAYS previous nights
    BS=$(date '+%Y%m%d' -d "$NIGHT - $BIASDAYS days")
    BIASQ=$(ListFrames "-t BIAS -s $BS -e $NE --addcond \"$VALIDCOND\" --rawpath")
    QRC=$?
    if [ "$INTERRUPTED" -ne 0 ]; then
        break
    fi
    if [ "$QRC" -eq 2 ]; then
        CONNECTION_LOST=1
        break
    fi
    BIAS=""
    if [ "$QRC" -ne 0 ]; then
        Log WARNING - Skipping bias frames from night $BS to $NIGHT: could not be listed
    else
        SplitResolved "$BIASQ"
        BIAS=$FOUND
        ReportMissing BIAS "$BIAS" "$MISS"
        if [ -z "$BIAS" ]; then
            Log WARNING - No bias frames found from night $BS to $NIGHT
        else
            if ! echo "$BIAS" | grep -q "/$NIGHT/"; then
                Log WARNING - No bias frames found in night $NIGHT
            fi
            Log INFO - Bias frames per night: $(echo "$BIAS" | awk -F/ '{print $(NF-1)}' | sort | uniq -c | awk '{printf "%s:%s ", $2, $1}')
        fi
    fi
    for IMG in $(echo "$BIAS" | awk '{print $1}'); do
        Download "$IMG"
        download_rc=$?
        if [ "$download_rc" -eq 2 ]; then
            break
        fi
        if [ "$INTERRUPTED" -ne 0 ]; then
            break
        fi
    done
    if [ "$INTERRUPTED" -ne 0 ]; then
        break
    fi
    if [ "$CONNECTION_LOST" -ne 0 ]; then
        break
    fi

    # skyflats for the filters observed for the object: a single query over
    # +-FLATMAXDAYS around the night, from which the nights closest to it are
    # kept, going back and forward in time until at least MINFLATS frames;
    # the files missing from the remote storage are dropped before selecting
    FS=$(date '+%Y%m%d' -d "$NIGHT - $FLATMAXDAYS days")
    FE=$(date '+%Y%m%d' -d "$NE + $FLATMAXDAYS days")
    for F in $FILTERS; do
        FLAQ=$(ListFrames "-t FLAS -s $FS -e $FE -f $F --addcond \"$VALIDCOND\" --rawpath")
        QRC=$?
        if [ "$INTERRUPTED" -ne 0 ]; then
            break
        fi
        if [ "$QRC" -eq 2 ]; then
            CONNECTION_LOST=1
            break
        elif [ "$QRC" -ne 0 ]; then
            Log WARNING - Skipping skyflats in filter $F: could not be listed
            continue
        fi
        SplitResolved "$FLAQ"
        FLAS=$FOUND
        if [ -n "$MISS" ]; then
            Log WARNING - $(echo "$MISS" | awk 'NF' | wc -l) skyflats in filter $F not found in remote storage\; skipped
        fi
        if [ -z "$FLAS" ]; then
            Log WARNING - No skyflats in filter $F found from night $FS to $FE
            continue
        fi
        if ! echo "$FLAS" | grep -q "/$NIGHT/"; then
            Log WARNING - No skyflats in filter $F found in night $NIGHT
        fi
        FLAS=$(SelectFlats "$FLAS")
        NFLAS=$(echo "$FLAS" | awk 'NF' | wc -l)
        if [ "$NFLAS" -lt "$MINFLATS" ]; then
            Log WARNING - Only $NFLAS skyflats in filter $F found from night $FS to $FE
        fi
        Log INFO - Skyflats in filter $F per night: $(echo "$FLAS" | awk -F/ '{print $(NF-1)}' | sort | uniq -c | awk '{printf "%s:%s ", $2, $1}')
        for IMG in $(echo "$FLAS" | awk '{print $1}'); do
            Download "$IMG"
            download_rc=$?
            if [ "$download_rc" -eq 2 ]; then
                break
            fi
            if [ "$INTERRUPTED" -ne 0 ]; then
                break
            fi
        done
        if [ "$INTERRUPTED" -ne 0 ]; then
            break
        fi
        if [ "$CONNECTION_LOST" -ne 0 ]; then
            break
        fi
    done
    if [ "$INTERRUPTED" -ne 0 ]; then
        break
    fi
    if [ "$CONNECTION_LOST" -ne 0 ]; then
        break
    fi
done

# also after an abort: the images already copied are not fetched again later
ConvertHeaders
IngestImages

if [ "$INTERRUPTED" -ne 0 ]; then
    Log WARNING - Aborted by user
    exit 130
elif [ "$CONNECTION_LOST" -ne 0 ]; then
    Log ERROR - Aborted because connection to remote server was lost
    exit 1
fi

ALLOK=1
if [ "$CONVERT_FAILED" -ne 0 ]; then
    ALLOK=0
fi
if [ "$INGEST_FAILED" -ne 0 ]; then
    ALLOK=0
fi
if [ "$NFAIL" -gt 0 ]; then
    Log WARNING - $NFAIL image\(s\) failed to copy
    ALLOK=0
fi
if [ "$NMISSING" -gt 0 ]; then
    Log WARNING - $NMISSING file\(s\) missing from remote storage were skipped
    ALLOK=0
fi
for ENTRY in "${INCOMPLETE[@]}"; do
    Log WARNING - More than a fourth of the frames missing from remote storage: $ENTRY
    ALLOK=0
done
if [ "$ALLOK" -eq 1 ]; then
    Log INFO - All images of $OBJECT for nights ${NIGHTS[*]} properly copied
fi
exit 0
