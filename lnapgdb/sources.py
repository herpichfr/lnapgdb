"""
Raw-data roots of the instruments, resolved from a loaded config dict.

An instrument has up to two kinds of raw roots:
  - its own "raw_data_directory" (SPARC4, ECHARPE, ...), and
  - the root of every entry of the top-level "sources" section that lists it
    in "instruments" (the 60 cm roots: any of CAM1, CAM2 and CAM4 can land in
    either BC060 or ZE060, told apart by the INSTRUME header of each file).

Every consumer of a raw root (file watcher, data collector, ingest report,
database checker) goes through this module, so they always agree on where an
instrument's data live. A root is the directory expandvars'd, joined to
"data_root" and normpath'd; an unresolved "$VARIABLE" is left in place for the
caller to detect.
"""

import os


def _join(config, raw_dir):
    return os.path.normpath(os.path.join(config.get('data_root', ''), raw_dir))


def resolve_sources(config):
    """
    {source (lower case): {'directory': resolved root, 'instruments': [lower
    case names, config order, no repeats], 'failed_directory': expandvars'd
    and unjoined, '' when none}} from the "sources" section. An entry with no
    raw_data_directory is skipped. Empty when there is no section.
    """
    sources = {}
    for name, entry in ((config or {}).get('sources') or {}).items():
        if not isinstance(entry, dict):
            continue
        raw_dir = os.path.expandvars(entry.get('raw_data_directory', ''))
        if not raw_dir:
            continue
        sources[str(name).lower()] = {
            'directory': _join(config, raw_dir),
            'instruments': list(dict.fromkeys(
                str(i).lower() for i in entry.get('instruments') or [])),
            'failed_directory': os.path.expandvars(
                entry.get('failed_directory', '')),
        }
    return sources


def instrument_raw_directories(config, instrument):
    """
    Resolved raw roots of `instrument` (str, case-insensitive): its own
    raw_data_directory, if any, then the root of every source listing it, in
    config order, each root once. Empty for an instrument with no root.
    """
    name = str(instrument).lower()
    roots = []
    for key, inst in ((config or {}).get('instruments') or {}).items():
        if str(key).lower() != name:
            continue
        own = os.path.expandvars(inst.get('raw_data_directory', ''))
        if own:
            roots.append(_join(config, own))
    for source in resolve_sources(config).values():
        if name in source['instruments']:
            roots.append(source['directory'])
    return list(dict.fromkeys(roots))


def iter_instrument_directories(config):
    """
    [(instrument name as in the config, [resolved raw roots])] of the
    instruments of the config that have at least one root.
    """
    resolved = []
    for key in ((config or {}).get('instruments') or {}):
        roots = instrument_raw_directories(config, key)
        if roots:
            resolved.append((key, roots))
    return resolved
