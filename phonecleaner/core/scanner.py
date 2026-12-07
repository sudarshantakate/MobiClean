"""On-device file scanner and categorizer."""

from __future__ import annotations

import logging
import os
import shlex
import threading
from pathlib import PurePosixPath
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.device_manager import DeviceManager
from core.utils import ScannedFile, load_categories_config

logger = logging.getLogger("phonecleaner.scanner")

ProgressCallback = Callable[[int, int, str], None]


class FileCategorizer:
    """Categorizes files based on extension, path, and size thresholds."""

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.config = config or load_categories_config()
        self.large_threshold_bytes: int = (
            int(self.config.get("large_file_threshold_mb", 100)) * 1024 * 1024
        )
        self.ext_to_category: Dict[str, str] = {}
        for category, extensions in self.config.get("categories", {}).items():
            for ext in extensions:
                self.ext_to_category[ext.lower().lstrip(".")] = category

        self.app_media_folders: List[str] = [
            f.lower() for f in self.config.get("app_media_folders", [])
        ]
        self.junk_folder_names: List[str] = [
            f.lower() for f in self.config.get("junk_folder_names", [])
        ]
        self.restricted_paths: List[str] = [
            p.rstrip("/") for p in self.config.get("restricted_scan_paths", [])
        ]

    def is_restricted_path(self, path: str) -> bool:
        """Return True if path falls under a restricted Android directory."""
        norm = path.rstrip("/")
        return any(
            norm == rp or norm.startswith(rp + "/") for rp in self.restricted_paths
        )

    def categorize(self, path: str, size: int) -> Tuple[str, bool]:
        """
        Determine (category, is_large) for a file.

        Priority:
        1. App media folders (WhatsApp, Telegram, etc.)
        2. Junk folder names (.thumbnails, .cache, etc.)
        3. Extension mapping (Images, Videos, Audio, Documents, Archives, APKs, Cache/Temp/Junk)
        4. Others
        """
        posix = PurePosixPath(path)
        ext = posix.suffix.lower().lstrip(".")
        lower_parts = [part.lower() for part in posix.parts]
        is_large = size >= self.large_threshold_bytes

        # 1. App media folders
        for folder in self.app_media_folders:
            if any(folder in part for part in lower_parts[:-1]):
                return "WhatsApp / App Media", is_large

        # 2. Junk folders
        for junk_dir in self.junk_folder_names:
            if junk_dir in lower_parts[:-1]:
                return "Cache / Temp / Junk", is_large

        # 3. Extension mapping
        if ext in self.ext_to_category:
            return self.ext_to_category[ext], is_large

        return "Others", is_large


class DeviceScanner:
    """Scans accessible storage on an Android device without pulling files."""

    def __init__(
        self,
        device_manager: DeviceManager,
        categorizer: Optional[FileCategorizer] = None,
    ) -> None:
        self.device_manager = device_manager
        self.categorizer = categorizer or FileCategorizer()

    def scan(
        self,
        serial: str,
        cancel_event: Optional[threading.Event] = None,
        progress_cb: Optional[ProgressCallback] = None,
        skip_restricted: bool = True,
    ) -> List[ScannedFile]:
        """
        Recursively scan /sdcard and any external SD cards on the device.

        Returns a list of ScannedFile objects.
        """
        roots = self.device_manager.list_storage_roots(serial)
        logger.info("Scanning storage roots for %s: %s", serial, roots)

        scanned_files: List[ScannedFile] = []
        total_bytes = 0

        for root in roots:
            if cancel_event and cancel_event.is_set():
                break

            # Ensure trailing slash so Android's /sdcard symlink is traversed
            scan_root = root.rstrip("/") + "/"
            cmd = (
                f"find {shlex.quote(scan_root)} "
                f"-type f -printf '%s\\t%T@\\t%p\\n' 2>/dev/null"
            )
            proc = self.device_manager.shell_stream(serial, cmd)
            used_printf = False

            if proc.stdout is not None:
                for raw_line in proc.stdout:
                    if cancel_event and cancel_event.is_set():
                        proc.terminate()
                        break

                    line = raw_line.rstrip("\r\n")
                    if not line:
                        continue

                    parsed = self._parse_printf_line(line)
                    if parsed is None:
                        continue

                    used_printf = True
                    size, mtime, path = parsed

                    if skip_restricted and self.categorizer.is_restricted_path(path):
                        continue

                    name = PurePosixPath(path).name
                    ext = PurePosixPath(path).suffix.lower().lstrip(".")
                    category, is_large = self.categorizer.categorize(path, size)

                    scanned_files.append(
                        ScannedFile(
                            name=name,
                            path=path,
                            size=size,
                            extension=ext,
                            modified_ts=mtime,
                            category=category,
                            is_large=is_large,
                        )
                    )
                    total_bytes += size

                    if progress_cb and len(scanned_files) % 100 == 0:
                        progress_cb(len(scanned_files), total_bytes, path)

            proc.wait()

            # Fallback if toybox/find on older Android doesn't support -printf
            if not used_printf and not (cancel_event and cancel_event.is_set()):
                logger.info("find -printf produced no output on %s; trying stat fallback", root)
                self._scan_fallback_stat(
                    serial, root, scanned_files, cancel_event, progress_cb, skip_restricted
                )
                total_bytes = sum(f.size for f in scanned_files)

        if progress_cb:
            last_path = scanned_files[-1].path if scanned_files else ""
            progress_cb(len(scanned_files), total_bytes, last_path)

        logger.info(
            "Scan complete for %s: %d files (%d bytes)",
            serial,
            len(scanned_files),
            total_bytes,
        )
        return scanned_files

    def _scan_fallback_stat(
        self,
        serial: str,
        root: str,
        scanned_files: List[ScannedFile],
        cancel_event: Optional[threading.Event],
        progress_cb: Optional[ProgressCallback],
        skip_restricted: bool,
    ) -> None:
        """Fallback scanner using `find` + `stat -c`."""
        scan_root = root.rstrip("/") + "/"
        cmd = (
            f"find {shlex.quote(scan_root)} -type f -exec stat -c '%s\t%Y\t%n' {{}} + 2>/dev/null"
        )
        proc = self.device_manager.shell_stream(serial, cmd)
        total_bytes = sum(f.size for f in scanned_files)

        if proc.stdout is not None:
            for raw_line in proc.stdout:
                if cancel_event and cancel_event.is_set():
                    proc.terminate()
                    break
                parsed = self._parse_printf_line(raw_line.rstrip("\r\n"))
                if parsed is None:
                    continue
                size, mtime, path = parsed
                if skip_restricted and self.categorizer.is_restricted_path(path):
                    continue
                name = PurePosixPath(path).name
                ext = PurePosixPath(path).suffix.lower().lstrip(".")
                category, is_large = self.categorizer.categorize(path, size)
                scanned_files.append(
                    ScannedFile(
                        name=name,
                        path=path,
                        size=size,
                        extension=ext,
                        modified_ts=mtime,
                        category=category,
                        is_large=is_large,
                    )
                )
                total_bytes += size
                if progress_cb and len(scanned_files) % 100 == 0:
                    progress_cb(len(scanned_files), total_bytes, path)
        proc.wait()

    @staticmethod
    def _parse_printf_line(line: str) -> Optional[Tuple[int, float, str]]:
        """Parse a '<size>\\t<mtime>\\t<path>' line."""
        parts = line.split("\t", 2)
        if len(parts) != 3:
            return None
        size_str, mtime_str, path = parts
        try:
            size = int(size_str)
            mtime = float(mtime_str)
        except ValueError:
            return None
        if not path.startswith("/"):
            return None
        return size, mtime, path
