#!/bin/python3

"""
This module defines the FileWatcher class, which is responsible for monitoring
directories for new FITS files. The new files are handed to the
observation_manager module for processing and insertion into the database.

Author: Thaiane Cassetari
"""

import time
import os
import re
import json
from pathlib import Path
from typing import List

try:
    from .sources import iter_instrument_directories, resolve_sources
    from .fits_io import FITS_EXTENSIONS, has_fits_extension
except ImportError:
    # Allow running this file directly without the package having been
    # installed, by putting the repo root on sys.path and importing lnapgdb
    # as a regular top-level package instead.
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    from lnapgdb.sources import iter_instrument_directories, resolve_sources
    from lnapgdb.fits_io import FITS_EXTENSIONS, has_fits_extension


def resolve_instrument_directories(config):
    """
    Resolve each instrument's raw directories from a loaded config dict,
    expanding environment variables: its own raw_data_directory, if any, and
    the root of every "sources" entry that lists it (see lnapgdb.sources).
    Shared by FileWatcher, DatabaseChecker and ingest_report so all of them
    always agree on where each instrument's data actually lives.

    Returns a list of (instrument_name, Path, exists) tuples: one per root, so
    an instrument with several roots appears once per root, and a root shared
    by several instruments appears once per instrument (callers that must visit
    a root once deduplicate on the Path).
    """
    resolved = []

    for instrument_name, roots in iter_instrument_directories(config):
        for root in roots:
            full_path = Path(root)
            resolved.append((instrument_name, full_path, full_path.exists()))

    return resolved


class FileWatcher:
    def __init__(
        self,
        directories: List[str] = None,
        config: dict = None,
        poll_interval=1,
        extensions=None,
        process_existing=False,
        exclude_today_dir=True,
        instrument: str = None,
        state_file: str = None,
        source: str = None
    ):
        if instrument and source:
            raise ValueError("instrument and source are mutually exclusive")
        self.extensions = extensions or set(FITS_EXTENSIONS)
        self.poll_interval = poll_interval
        self.process_existing = process_existing
        self.state_file = Path(state_file).expanduser() if state_file else None

        # State tracking -> highest timestamp seen and files sharing that exact timestamp
        self.last_checkpoint = 0.0
        self.seen_files_at_checkpoint = set()
        self.initialized = False

        # Directories currently being monitored
        self.active_directories = []
        self.exclude_today = exclude_today_dir if exclude_today_dir else True

        if config:
            self.directories = self._load_directories_from_config(
                config, instrument=instrument, source=source)
        else:
            self.directories = [Path(d) for d in (directories or [])]

    def _load_state(self):
        """
        Restore last_checkpoint and seen_files_at_checkpoint from
        self.state_file. Returns True if a usable state was loaded.
        """
        if not self.state_file or not self.state_file.exists():
            return False
        try:
            with open(self.state_file) as fh:
                state = json.load(fh)
            self.last_checkpoint = float(state["last_checkpoint"])
            self.seen_files_at_checkpoint = set(
                state.get("seen_files_at_checkpoint", []))
            return True
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"WARNING: Ignoring unreadable watcher state "
                  f"{self.state_file}: {e}")
            return False

    def save_state(self):
        """
        Persist the checkpoint so a restarted watcher resumes where this one
        stopped. Written atomically; a no-op without a state file.
        """
        if not self.state_file:
            return
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_file.with_name(self.state_file.name + ".tmp")
        with open(tmp, "w") as fh:
            json.dump({"last_checkpoint": self.last_checkpoint,
                       "seen_files_at_checkpoint":
                           sorted(self.seen_files_at_checkpoint)}, fh)
        os.replace(tmp, self.state_file)

    def initialize(self):
        """
        Define the starting point (timestamp)
        and discover latest active directories.
        """
        if self.process_existing:
            self.last_checkpoint = 0.0
            self.initialized = True
            print("Watcher initialized. Processing existing files.")
            return

        if self._load_state():
            self.active_directories = []
            for root_dir in self.directories:
                self.active_directories.extend(
                    self._find_active_directories(root_dir))
            self.initialized = True
            print(f"Watcher resumed from {self.state_file}. "
                  f"Starting point: {self.last_checkpoint}")
            return

        newest_file_mtime = 0
        self.active_directories = []

        for root_dir in self.directories:
            for latest_dir in self._find_active_directories(root_dir):
                self.active_directories.append(latest_dir)
                print(f"DEBUG: Active directory => {latest_dir}")

                # Find the maximum mtime in this directory
                for path, mtime in self._fast_scan_fits(latest_dir):
                    if mtime > newest_file_mtime:
                        newest_file_mtime = mtime

        self.last_checkpoint = newest_file_mtime

        # Pre-populate the seen list with files exactly matching the starting checkpoint
        # to prevent them from being processed again
        for latest_dir in self.active_directories:
            for path, mtime in self._fast_scan_fits(latest_dir):
                if mtime == self.last_checkpoint:
                    self.seen_files_at_checkpoint.add(str(path))

        self.initialized = True
        print(f"Watcher initialized. Starting point: {self.last_checkpoint}")
        self.save_state()

    def _find_latest_directory(self, root_directory: Path):
        """
        Find the most recently modified subdirectory that matches YYYYMMDD format.
        """
        latest_dir = None
        latest_mtime = 0

        # Regex pattern for exactly 8 digits (YYYYMMDD)
        date_pattern = re.compile(r"^\d{8}$")

        try:
            with os.scandir(root_directory) as entries:
                for entry in entries:
                    if entry.is_dir():
                        # Ignore folders that are not exactly 8 digits
                        if not date_pattern.match(entry.name):
                            continue

                        try:
                            mtime = entry.stat().st_mtime
                            if mtime > latest_mtime:
                                latest_mtime = mtime
                                latest_dir = Path(entry.path)
                        except OSError:
                            continue
        except OSError:
            return None

        return latest_dir

    def _find_active_directories(self, root_directory: Path):
        """
        Resolve the currently active (most recently modified) YYYYMMDD
        directories under root_directory. Two raw-data layouts are
        supported without any extra configuration:

          - flat:   root_directory/YYYYMMDD/*.fits            (e.g. bc060,
                    robo43)
          - nested: root_directory/<channel>/YYYYMMDD/*.fits  (e.g.
                    sparc4's four win_sparc4acs[1-4] channel mounts)

        A flat layout yields at most one directory. A nested layout yields
        one directory per channel subdirectory that has its own YYYYMMDD
        directory, since each channel is written independently and can be
        on a different "latest" night.
        """
        direct_latest = self._find_latest_directory(root_directory)
        if direct_latest:
            return [direct_latest]

        # Nothing YYYYMMDD-named directly under root_directory: this may be
        # a per-channel layout, so look one level deeper, once per
        # immediate subdirectory.
        active_directories = []
        try:
            with os.scandir(root_directory) as entries:
                channel_dirs = [
                    Path(entry.path) for entry in entries
                    if entry.is_dir(follow_symlinks=False)
                ]
        except OSError:
            return active_directories

        for channel_dir in channel_dirs:
            latest_dir = self._find_latest_directory(channel_dir)
            if latest_dir:
                active_directories.append(latest_dir)

        return active_directories

    def _fast_scan_fits(self, directory: Path):
        """
        Recursively scan for fits files efficiently using os.scandir.
        Yields (Path object, mtime).
        """
        stack = [str(directory)]
        while stack:
            current_dir = stack.pop()
            try:
                with os.scandir(current_dir) as entries:
                    for entry in entries:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            # Fast string suffix check before creating Path objects
                            if has_fits_extension(entry.name, self.extensions):
                                yield Path(entry.path), entry.stat().st_mtime
            except OSError:
                continue

    def get_new_files(self):
        """
        Return only new files since last iteration.
        Scan only the latest modified directories.
        """
        new_files_data = []

        # Refresh active directories
        updated_active_dirs = []
        for root_dir in self.directories:
            updated_active_dirs.extend(self._find_active_directories(root_dir))
        self.active_directories = updated_active_dirs

        for directory in self.active_directories:
            if not directory.exists():
                continue

            # Fixed bug: Compare directory name to string, not Path to string
            if self.exclude_today and directory.name == "today":
                continue

            for path, mtime in self._fast_scan_fits(directory):
                path_str = str(path)

                # Strict greater than
                if mtime > self.last_checkpoint:
                    new_files_data.append((path_str, mtime))
                # Handle millisecond exact matches to avoid dropping concurrent files
                elif mtime == self.last_checkpoint and path_str not in self.seen_files_at_checkpoint:
                    new_files_data.append((path_str, mtime))

        # Sort files by modification time chronologically
        if new_files_data:
            new_files_data.sort(key=lambda x: x[1])

            # Identify the new absolute maximum checkpoint
            new_max_mtime = new_files_data[-1][1]

            if new_max_mtime > self.last_checkpoint:
                self.last_checkpoint = new_max_mtime
                # Reset seen files for the new max checkpoint
                self.seen_files_at_checkpoint = {
                    f[0] for f in new_files_data if f[1] == new_max_mtime}
            else:
                # If the max time didn't change (we just processed parallel files with the exact same mtime)
                self.seen_files_at_checkpoint.update(
                    f[0] for f in new_files_data if f[1] == new_max_mtime)

            return [f[0] for f in new_files_data]

        return []  # Return an empty list if nothing is found

    def watch(self):
        """
        Generator that yields new files continuously.
        """
        if not self.initialized:
            self.initialize()

        while True:
            new_files = self.get_new_files()

            if new_files:
                print(f"DEBUG: Found {len(new_files)} new files.")

            yield new_files

            time.sleep(self.poll_interval)

    def _load_directories_from_config(self, config, instrument=None,
                                      source=None):
        """
        Load directories from config file. When `instrument` is given, only
        that instrument's directories are kept (all of its roots: with several
        the watcher keeps one mtime checkpoint for all of them). When `source`
        is given, only that source's root is kept. Each directory is kept once,
        however many instruments share it.
        """
        directories = []

        if source:
            entry = resolve_sources(config).get(source.lower())
            if entry is None:
                print(f"WARNING: Unknown source: {source}")
                return directories
            candidates = [(source, Path(entry['directory']))]
        else:
            candidates = [(name, full_path) for name, full_path, _
                          in resolve_instrument_directories(config)
                          if not instrument
                          or name.lower() == instrument.lower()]

        seen = set()
        for _, full_path in candidates:
            if full_path in seen:
                continue
            seen.add(full_path)
            if full_path.exists():
                print(f"DEBUG: Watching {full_path}")
                directories.append(full_path)
            else:
                print(f"WARNING: Directory does not exist: {full_path}")

        return directories
