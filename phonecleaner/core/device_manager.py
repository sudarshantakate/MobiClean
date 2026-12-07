"""Device detection, ADB communication, and hardware/storage inspection."""

from __future__ import annotations

import logging
import re
import shlex
import shutil
import subprocess
from typing import List, Optional, Tuple

from core.utils import DeviceInfo, get_app_root

logger = logging.getLogger("phonecleaner.device_manager")

try:
    import adbutils  # type: ignore

    HAS_ADBUTILS = True
except ImportError:
    adbutils = None
    HAS_ADBUTILS = False


class AdbNotInstalledError(RuntimeError):
    """Raised when the adb binary is not found on PATH and adbutils cannot connect."""


class DeviceManager:
    """Manages USB-connected Android (and optional iOS) devices via ADB."""

    def __init__(self, adb_path: Optional[str] = None) -> None:
        if adb_path:
            self.adb_path = adb_path
        else:
            bundled = get_app_root() / "platform-tools" / "adb.exe"
            if bundled.exists():
                self.adb_path = str(bundled)
            else:
                self.adb_path = shutil.which("adb") or "adb"

    def is_adb_available(self) -> bool:
        """Return True if the adb binary is reachable or adbutils server responds."""
        if shutil.which(self.adb_path) is not None:
            return True
        try:
            proc = subprocess.run(
                [self.adb_path, "version"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=_win_no_window(),
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def list_devices(self) -> Tuple[List[DeviceInfo], Optional[str]]:
        """
        Detect connected Android devices.

        Returns:
            (devices, error_code) where error_code is None on success, or
            'no_adb' if ADB is not installed.
        """
        if not self.is_adb_available():
            logger.warning("ADB binary not found on system PATH.")
            return [], "no_adb"

        devices: List[DeviceInfo] = []
        try:
            proc = subprocess.run(
                [self.adb_path, "devices", "-l"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=_win_no_window(),
            )
            if proc.returncode != 0:
                logger.error("adb devices failed: %s", proc.stderr.strip())
                return [], "adb_error"

            for line in proc.stdout.splitlines()[1:]:
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) < 2:
                    continue
                serial = parts[0]
                state = parts[1]  # device, unauthorized, offline
                info = DeviceInfo(serial=serial, state=state)
                if state == "device":
                    self._populate_device_details(info)
                devices.append(info)
        except (OSError, subprocess.SubprocessError) as exc:
            logger.exception("Failed to list ADB devices: %s", exc)
            return [], "adb_error"

        return devices, None

    def _populate_device_details(self, info: DeviceInfo) -> None:
        """Fetch model, brand, Android version, battery, and storage for an authorized device."""
        info.model = self.shell(info.serial, "getprop ro.product.model").strip() or "Unknown"
        info.brand = self.shell(info.serial, "getprop ro.product.brand").strip().capitalize() or "Unknown"
        info.android_version = (
            self.shell(info.serial, "getprop ro.build.version.release").strip() or "Unknown"
        )
        info.battery_level = self._get_battery_level(info.serial)
        total, used, free = self._get_storage_stats(info.serial)
        info.storage_total = total
        info.storage_used = used
        info.storage_free = free

    def _get_battery_level(self, serial: str) -> int:
        output = self.shell(serial, "dumpsys battery | grep level")
        match = re.search(r"level:\s*(\d+)", output)
        if match:
            try:
                return int(match.group(1))
            except ValueError:
                return -1
        return -1

    def _get_storage_stats(self, serial: str) -> Tuple[int, int, int]:
        """Return (total_bytes, used_bytes, free_bytes) for /sdcard."""
        output = self.shell(serial, "df -k /sdcard")
        lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
        if len(lines) >= 2:
            # Take the last line in case of wrapped output
            parts = lines[-1].split()
            # Standard df -k: Filesystem 1K-blocks Used Available Use% Mounted
            for idx in range(len(parts) - 3):
                if parts[idx].isdigit() and parts[idx + 1].isdigit() and parts[idx + 2].isdigit():
                    total = int(parts[idx]) * 1024
                    used = int(parts[idx + 1]) * 1024
                    free = int(parts[idx + 2]) * 1024
                    return total, used, free
        return 0, 0, 0

    def shell(self, serial: str, command: str, timeout: int = 30) -> str:
        """Execute an ADB shell command and return stdout."""
        if HAS_ADBUTILS and adbutils is not None:
            try:
                client = adbutils.AdbClient(host="127.0.0.1", port=5037)
                dev = client.device(serial=serial)
                return dev.shell(command, timeout=timeout)
            except Exception as exc:
                logger.debug("adbutils shell fallback to subprocess: %s", exc)

        proc = subprocess.run(
            [self.adb_path, "-s", serial, "shell", command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_win_no_window(),
        )
        return proc.stdout

    def shell_stream(self, serial: str, command: str) -> subprocess.Popen[str]:
        """Start a streaming ADB shell command (used for long-running scans)."""
        return subprocess.Popen(
            [self.adb_path, "-s", serial, "shell", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=_win_no_window(),
        )

    def pull_file(self, serial: str, remote_path: str, local_path: str, timeout: int = 120) -> bool:
        """Pull a file from the device to the local PC."""
        try:
            proc = subprocess.run(
                [self.adb_path, "-s", serial, "pull", remote_path, local_path],
                capture_output=True,
                text=True,
                timeout=timeout,
                creationflags=_win_no_window(),
            )
            return proc.returncode == 0
        except (OSError, subprocess.SubprocessError) as exc:
            logger.error("Failed to pull %s: %s", remote_path, exc)
            return False

    def remove_file(self, serial: str, remote_path: str) -> Tuple[bool, str]:
        """Delete a single file on the device using rm -f."""
        quoted = shlex.quote(remote_path)
        try:
            proc = subprocess.run(
                [self.adb_path, "-s", serial, "shell", f"rm -f {quoted}"],
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=_win_no_window(),
            )
            if proc.returncode == 0 and not proc.stderr.strip():
                return True, ""
            err = proc.stderr.strip() or proc.stdout.strip() or f"Exit code {proc.returncode}"
            return False, err
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def remove_files_batch(self, serial: str, remote_paths: List[str]) -> Tuple[bool, str]:
        """Delete multiple files in a single ADB shell call for fast batch deletion."""
        if not remote_paths:
            return True, ""
        quoted = " ".join(shlex.quote(p) for p in remote_paths)
        try:
            proc = subprocess.run(
                [self.adb_path, "-s", serial, "shell", f"rm -f {quoted}"],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=_win_no_window(),
            )
            if proc.returncode == 0 and not proc.stderr.strip():
                return True, ""
            err = proc.stderr.strip() or proc.stdout.strip() or f"Exit code {proc.returncode}"
            return False, err
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)

    def list_storage_roots(self, serial: str) -> List[str]:
        """Return accessible storage roots (/sdcard and any external SD cards)."""
        roots = ["/sdcard"]
        output = self.shell(serial, "ls -1 /storage 2>/dev/null")
        for entry in output.splitlines():
            entry = entry.strip()
            if not entry or entry in ("emulated", "self"):
                continue
            # External SD cards typically have hex-like IDs (e.g. 1234-5678)
            candidate = f"/storage/{entry}"
            check = self.shell(serial, f"test -d {shlex.quote(candidate)} && echo OK").strip()
            if check == "OK":
                roots.append(candidate)
        return roots


def _win_no_window() -> int:
    """Return CREATE_NO_WINDOW flag on Windows to avoid flashing console windows."""
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        return subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
    return 0
