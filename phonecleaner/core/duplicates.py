"""On-device duplicate file detection using size pre-filtering and md5sum."""

from __future__ import annotations

import logging
import shlex
import threading
from collections import defaultdict
from typing import Callable, Dict, List, Optional

from core.device_manager import DeviceManager
from core.utils import ScannedFile

logger = logging.getLogger("phonecleaner.duplicates")


def find_duplicates(
    device_manager: DeviceManager,
    serial: str,
    files: List[ScannedFile],
    cancel_event: Optional[threading.Event] = None,
    progress_cb: Optional[Callable[[int, int], None]] = None,
    batch_size: int = 50,
) -> Dict[str, List[ScannedFile]]:
    """
    Identify duplicate files on-device.

    1. Group files by exact byte size (ignoring 0-byte files).
    2. For size groups with >= 2 files, run `md5sum` on-device in batches.
    3. Mark `is_duplicate = True` and `duplicate_group = md5` on matched files.

    Returns:
        Mapping of md5_hash -> list of duplicate ScannedFile objects.
    """
    size_groups: Dict[int, List[ScannedFile]] = defaultdict(list)
    for f in files:
        if f.size > 0:
            size_groups[f.size].append(f)

    candidates = [f for group in size_groups.values() if len(group) > 1 for f in group]
    if not candidates:
        return {}

    logger.info("Hashing %d size-matched candidate files on %s", len(candidates), serial)
    hash_groups: Dict[str, List[ScannedFile]] = defaultdict(list)
    path_to_file = {f.path: f for f in candidates}

    total = len(candidates)
    processed = 0

    for idx in range(0, total, batch_size):
        if cancel_event and cancel_event.is_set():
            break

        batch = candidates[idx : idx + batch_size]
        quoted_paths = " ".join(shlex.quote(f.path) for f in batch)
        output = device_manager.shell(serial, f"md5sum {quoted_paths} 2>/dev/null", timeout=60)

        for line in output.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            md5_hash, path = parts[0], parts[1].strip()
            matched = path_to_file.get(path)
            if matched is not None:
                matched.md5_hash = md5_hash
                hash_groups[md5_hash].append(matched)

        processed += len(batch)
        if progress_cb:
            progress_cb(processed, total)

    duplicates: Dict[str, List[ScannedFile]] = {}
    for md5_hash, group in hash_groups.items():
        if len(group) > 1:
            duplicates[md5_hash] = group
            for f in group:
                f.is_duplicate = True
                f.duplicate_group = md5_hash

    logger.info("Found %d duplicate groups", len(duplicates))
    return duplicates


def get_duplicate_paths_keep_one(files: List[ScannedFile]) -> List[str]:
    """
    Return paths of duplicate files to select for deletion, keeping one copy
    (the earliest modified file) per duplicate group.
    """
    groups: Dict[str, List[ScannedFile]] = defaultdict(list)
    for f in files:
        if f.is_duplicate and f.duplicate_group:
            groups[f.duplicate_group].append(f)

    to_select: List[str] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        ordered = sorted(group, key=lambda x: (x.modified_ts, x.path))
        for dup in ordered[1:]:
            to_select.append(dup.path)
    return to_select
