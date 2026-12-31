# Report: source index for cone search (zones, `(DEC, RA)`, q3c)

2026-12-31. Decision 7 of PLAN-processed-exposure.md, with the instruction "q3c if it's faster". Result: q3c is not faster on the partitioned `processed_source`. The 1-arcmin zone index is the fastest, or level with `(DEC, RA)`, in every case. `ix_processed_source_zone` replaces `ix_processed_source_dec_ra` in `processed_model.py` and in `dev`.

## Setup

- PostgreSQL 17.12, q3c 2.0.1 (extension created by `postgres` in schema `public`).
- Throwaway schema `bench_q3c_<hex>`, dropped at the end of each run. Tables and temporary files in tablespace `lnapgdb_proc`.
- `src (LIKE dev.processed_source) PARTITION BY RANGE (night)`: 24 monthly partitions, 12,000,000 rows, 315 B per row of heap (3.52 GiB).
  - 150 fields of radius 0.7°, each with 8000 fixed stars.
  - 10 visits per field, on random nights. Positions are jittered by up to 0.07″.
- Two skies:
  - "fields": field centres random on the sphere below dec +30, plus one field across RA 0 and one at dec −88.
  - "stripe": fields tiling RA along dec −30 ± 0.35 over 210° of RA, crossing RA 0, as a survey stripe does.
- One index at a time. Each gets the cone function of the draft: plpgsql, STABLE, fixed `search_path`, haversine distance, `ORDER BY` distance, `LIMIT 1000`. Only the WHERE clause differs:
  - `(DEC, RA)`: `DEC BETWEEN` and the RA ranges (the draft without its zone term).
  - zone: as the draft: `floor("DEC_deg" * 60.0)::integer = ANY (zones)`, plus `DEC BETWEEN` and the RA ranges.
  - q3c: `q3c_radial_query("RA_deg", "DEC_deg", ra, dec, r)`. Also tried with `plan_cache_mode = force_custom_plan`, which made no difference.
- Centres for each radius:
  - 114 on stars;
  - 3 across RA 0;
  - 3 near dec −88 (empty in the stripe sky);
  - 20 on empty sky.

  Radii are 10″, 60″ and 300″. Each set of queries ran twice, and the second (warm) run is reported.
- **Times:** client wall time of `SELECT * FROM cone(...)`. The table fits in the page cache, so there is no cold-cache figure.
- **Blocks:** shared hit + read, from `EXPLAIN (ANALYZE, BUFFERS)` of the bare query on every 4th centre.
- **Correctness:** all variants returned identical ordered rows for every centre (0 mismatches).

## Results

Index build and size (the same in both skies):

| Index | Build, 12e6 rows | Size | Bytes per row |
|---|---|---|---|
| `(DEC, RA)` | 2.7 s | 361 MiB | 31.6 |
| zone | 2.8 s | 362 MiB | 31.6 |
| q3c | 2.6 s | 246 MiB | 21.5 |

Cone latency on stars. Each cell gives the warm median in ms, the p95 in brackets, then the median block count.

"fields" sky:

| Radius | `(DEC, RA)` | zone | q3c |
|---|---|---|---|
| 10″ | 1.31 (1.40) · 158 | 1.43 (1.62) · 158 | 43.7 (49.3) · 7208 |
| 60″ | 1.68 (1.89) · 238 | 1.71 (1.88) · 328 | 45.3 (51.1) · 7257 |
| 300″ | 6.79 (8.84) · 1442 | 6.74 (8.04) · 1877 | 51.4 (58.4) · 8470 |

"stripe" sky:

| Radius | `(DEC, RA)` | zone | q3c |
|---|---|---|---|
| 10″ | 2.90 (3.60) · 378 | 1.52 (1.72) · 160 | 48.3 (57.6) · 7209 |
| 60″ | 9.24 (13.53) · 1544 | 1.95 (2.26) · 512 | 45.9 (54.4) · 7263 |
| 300″ | 44.4 (73.5) · 8018 | 7.31 (12.95) · 2850 | 55.8 (65.0) · 8599 |

Rows returned (median): 10, 50–60, and 1000 (the cap). On empty sky, both B-trees take 0.4–1.9 ms and q3c takes 42–54 ms.

## Why

- **q3c:** `q3c_radial_query` expands to a 100-term OR of pixel ranges. On a partitioned table, every partition gets its own bitmap index scans (EXPLAIN: 2400 index scans for 24 partitions), and its own planning of that OR. The result is a fixed cost of about 45 ms at any radius, which grows with the number of monthly partitions (12 a year).
- **`(DEC, RA)`:** bounds the declination only. It reads every index entry in the cone's declination strip, across all RA. It is cheap when few fields share that declination. On a survey stripe it is 5 to 6 times slower than zones at 60–300″, and it gets slower as the sky coverage grows.
- **zone:** the index bounds both the zone and RA, with 2 index scans per partition (one per RA range). Its cost follows the number of matches.

## Decision

- **Zone index adopted** (the default of decision 7).
- **q3c not used:** it is not faster with monthly partitions. Its only gain is an index about 32 % smaller, about 12 GB a year at the typical 1.2e9 rows.
- **Model change:** in `processed_model.py`, `ix_processed_source_zone ((floor("DEC_deg" * 60.0)::integer), "RA_deg")` replaces `ix_processed_source_dec_ra`. `dev` was migrated on 2026-12-31 (DROP and CREATE on the empty parent: no partitions, 0 rows).
- **Cone queries:** the zone term must be written exactly as the index expression, `floor("DEC_deg" * 60.0)::integer = ANY (...)`, or the index cannot bound RA.
- **q3c stays installed but unused** in `lnapgdb`. `postgres` can remove it with `DROP EXTENSION q3c;`. If it is ever used inside a SECURITY DEFINER function, that function's `search_path` must include `public`. q3c's SQL functions call each other unqualified, and they fail with `search_path = pg_catalog, pg_temp`. Only `mypguser` and `postgres` can CREATE in `public`.
- **`processed_polsrc` keeps its `(dec, ra)` index:** it is low volume, and no cone function is planned for it.

## Limits

- **Scale:** the test used 12e6 rows and 24 partitions; production expects 1.2e9 to 6.5e9 rows a year. At that size, B-tree depth grows by one or two levels. The `(DEC, RA)` strip cost grows with sky coverage, the zone cost with matches, and the q3c cost with the number of partitions.
- **Cache:** everything was in memory. Cold-cache I/O would follow the block counts.
- **Data:** positions were synthetic. Real latency is measured on the first real night (plan section 8, step 7).
- **Query:** the joins and the embargo filter of the real cone function were left out. They are the same for every index.
- **Script:** the benchmark script was scratch and is not kept. The setup above is enough to repeat it.
