"""Safe file deletion engine with system-path protection, backup, dry-run, and audit logging."""

from __future__ import annotations

import csv
import json
import logging
import threading
import time
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Callable, List, Optional

from core.device_manager import DeviceManager
from core.utils import (
    DeleteResult,
    DeleteSummary,
    ScannedFile,
    get_logs_dir,
    load_categories_config,
)

logger = logging.getLogger("phonecleaner.deleter")

DeleteProgressCallback = Callable[[int, int, str, bool], None]


class SafeDeleter:
    """Handles manual file deletion with strict safety checks and audit logging."""

    def __init__(
        self,
        device_manager: DeviceManager,
        protected_paths: Optional[List[str]] = None,
    ) -> None:
        self.device_manager = device_manager
        if protected_paths is None:
            cfg = load_categories_config()
            protected_paths = cfg.get("protected_paths", [])
        self.protected_paths: List[str] = [p.rstrip("/") for p in protected_paths]

    def is_protected_path(self, path: str) -> bool:
        """
        Return True if the path is a critical system path or storage root
        that must never be deleted.
        """
        norm = path.rstrip("/")
        if not norm or norm in ("/", "/sdcard", "/storage", "/storage/emulated", "/storage/emulated/0"):
            return True
        return any(
            norm == pp or norm.startswith(pp + "/") for pp in self.protected_paths
        )

    def delete_files(
        self,
        serial: str,
        files: List[ScannedFile],
        dry_run: bool = False,
        backup_dir: Optional[Path] = None,
        progress_cb: Optional[DeleteProgressCallback] = None,
        pause_event: Optional[threading.Event] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> DeleteSummary:
        """
        Delete the given list of manually selected files.

        Args:
            serial: Target device serial.
            files: Files explicitly selected by the user.
            dry_run: If True, simulate deletion without modifying the device.
            backup_dir: Optional local directory to pull files into before deleting.
            progress_cb: Optional callback(current_idx, total, path, success).
        """
        summary = DeleteSummary(total_requested=len(files), dry_run=dry_run)
        total = len(files)

        if backup_dir is not None and not dry_run:
            backup_dir.mkdir(parents=True, exist_ok=True)

        # Fast batched deletion when no backup or dry-run is needed
        if not dry_run and backup_dir is None:
            batch_size = 50
            processed = 0
            for start in range(0, total, batch_size):
                while pause_event is not None and pause_event.is_set():
                    if cancel_event is not None and cancel_event.is_set():
                        break
                    time.sleep(0.1)
                if cancel_event is not None and cancel_event.is_set():
                    break

                chunk = files[start : start + batch_size]
                allowed: List[ScannedFile] = []
                for f in chunk:
                    if self.is_protected_path(f.path):
                        summary.results.append(
                            DeleteResult(
                                path=f.path,
                                success=False,
                                error="Blocked: critical system or root path.",
                            )
                        )
                        summary.failed_count += 1
                        processed += 1
                        if progress_cb:
                            progress_cb(processed, total, f.path, False)
                    else:
                        allowed.append(f)

                if not allowed:
                    continue

                ok_batch, err_batch = self.device_manager.remove_files_batch(
                    serial, [f.path for f in allowed]
                )
                if ok_batch:
                    for f in allowed:
                        summary.results.append(DeleteResult(path=f.path, success=True))
                        summary.deleted_count += 1
                        summary.freed_bytes += f.size
                        processed += 1
                        if progress_cb:
                            progress_cb(processed, total, f.path, True)
                else:
                    # Fallback to per-file deletion for accurate error reporting
                    for f in allowed:
                        ok_rm, err = self.device_manager.remove_file(serial, f.path)
                        summary.results.append(
                            DeleteResult(path=f.path, success=ok_rm, error=err)
                        )
                        if ok_rm:
                            summary.deleted_count += 1
                            summary.freed_bytes += f.size
                        else:
                            summary.failed_count += 1
                        processed += 1
                        if progress_cb:
                            progress_cb(processed, total, f.path, ok_rm)

            summary.log_file = self._write_audit_log(serial, summary)
            return summary

        for idx, file_obj in enumerate(files, start=1):
            while pause_event is not None and pause_event.is_set():
                if cancel_event is not None and cancel_event.is_set():
                    break
                time.sleep(0.1)

            if cancel_event is not None and cancel_event.is_set():
                break

            path = file_obj.path

            if self.is_protected_path(path):
                res = DeleteResult(
                    path=path,
                    success=False,
                    error="Blocked: critical system or root path.",
                    dry_run=dry_run,
                )
                summary.results.append(res)
                summary.failed_count += 1
                if progress_cb:
                    progress_cb(idx, total, path, False)
                continue

            if dry_run:
                res = DeleteResult(path=path, success=True, dry_run=True)
                summary.results.append(res)
                summary.deleted_count += 1
                summary.freed_bytes += file_obj.size
                if progress_cb:
                    progress_cb(idx, total, path, True)
                continue

            backed_up = False
            backup_dest_str = ""
            if backup_dir is not None:
                rel = path.lstrip("/")
                local_dest = backup_dir / rel
                local_dest.parent.mkdir(parents=True, exist_ok=True)
                ok_pull = self.device_manager.pull_file(serial, path, str(local_dest))
                if not ok_pull:
                    res = DeleteResult(
                        path=path,
                        success=False,
                        backed_up=False,
                        error="Backup failed; deletion aborted for safety.",
                    )
                    summary.results.append(res)
                    summary.failed_count += 1
                    if progress_cb:
                        progress_cb(idx, total, path, False)
                    continue
                backed_up = True
                backup_dest_str = str(local_dest)

            ok_rm, err = self.device_manager.remove_file(serial, path)
            res = DeleteResult(
                path=path,
                success=ok_rm,
                backed_up=backed_up,
                backup_path=backup_dest_str,
                error=err,
            )
            summary.results.append(res)
            if ok_rm:
                summary.deleted_count += 1
                summary.freed_bytes += file_obj.size
            else:
                summary.failed_count += 1

            if progress_cb:
                progress_cb(idx, total, path, ok_rm)

        summary.log_file = self._write_audit_log(serial, summary)
        return summary

    def _write_audit_log(self, serial: str, summary: DeleteSummary) -> str:
        """Write JSON and CSV audit logs of the deletion batch."""
        logs_dir = get_logs_dir()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        mode = "dryrun" if summary.dry_run else "delete"
        json_path = logs_dir / f"{mode}_{stamp}.json"
        csv_path = logs_dir / f"{mode}_{stamp}.csv"

        payload = {
            "timestamp": datetime.now().isoformat(),
            "device_serial": serial,
            "dry_run": summary.dry_run,
            "total_requested": summary.total_requested,
            "deleted_count": summary.deleted_count,
            "failed_count": summary.failed_count,
            "freed_bytes": summary.freed_bytes,
            "results": [
                {
                    "path": r.path,
                    "success": r.success,
                    "backed_up": r.backed_up,
                    "backup_path": r.backup_path,
                    "error": r.error,
                }
                for r in summary.results
            ],
        }
        with json_path.open("w", encoding="utf-8") as jf:
            json.dump(payload, jf, indent=2)

        with csv_path.open("w", encoding="utf-8", newline="") as cf:
            writer = csv.writer(cf)
            writer.writerow(["timestamp", "serial", "dry_run", "path", "success", "backed_up", "backup_path", "error"])
            ts = datetime.now().isoformat()
            for r in summary.results:
                writer.writerow([ts, serial, summary.dry_run, r.path, r.success, r.backed_up, r.backup_path, r.error])

        logger.info("Audit log written to %s", json_path)
        return str(json_path)
