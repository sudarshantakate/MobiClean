"""Shared utilities, data models, formatting, and logging setup for PhoneCleaner."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional


def get_app_root() -> Path:
    """Return the root directory of the application (works in dev and PyInstaller)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent.parent


def get_logs_dir() -> Path:
    """Return the directory where application and deletion logs are stored."""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
    else:
        base = get_app_root()
    logs_dir = base / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """Configure application-wide logging to file and console."""
    logs_dir = get_logs_dir()
    log_file = logs_dir / "phonecleaner.log"

    root_logger = logging.getLogger("phonecleaner")
    if root_logger.handlers:
        return root_logger

    root_logger.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    root_logger.addHandler(console_handler)

    return root_logger


def format_size(size_bytes: int) -> str:
    """Format a byte count into a human-readable string."""
    if size_bytes < 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{size_bytes} B"


def format_timestamp(ts: float) -> str:
    """Format a Unix timestamp into YYYY-MM-DD HH:MM."""
    if ts <= 0:
        return "Unknown"
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "Unknown"


def load_categories_config(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Load category mapping and safety configuration from JSON."""
    if config_path is None:
        config_path = get_app_root() / "config" / "categories.json"
    if not config_path.exists():
        raise FileNotFoundError(f"Category config not found at {config_path}")
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


@dataclass
class DeviceInfo:
    """Represents a connected mobile device and its hardware/storage state."""

    serial: str
    state: str  # "device", "unauthorized", "offline", "no_adb", "disconnected"
    model: str = "Unknown"
    brand: str = "Unknown"
    android_version: str = "Unknown"
    battery_level: int = -1
    storage_total: int = 0
    storage_used: int = 0
    storage_free: int = 0
    platform: str = "Android"

    @property
    def display_name(self) -> str:
        if self.brand != "Unknown" and self.model != "Unknown":
            return f"{self.brand} {self.model} ({self.serial})"
        return f"{self.model} ({self.serial})" if self.model != "Unknown" else self.serial


@dataclass
class ScannedFile:
    """Represents a single file discovered on the mobile device."""

    name: str
    path: str
    size: int
    extension: str
    modified_ts: float
    category: str
    is_large: bool = False
    is_duplicate: bool = False
    duplicate_group: str = ""
    md5_hash: str = ""
    is_restricted: bool = False

    @property
    def modified_str(self) -> str:
        return format_timestamp(self.modified_ts)

    @property
    def size_str(self) -> str:
        return format_size(self.size)


@dataclass
class DeleteResult:
    """Result of deleting a single file."""

    path: str
    success: bool
    backed_up: bool = False
    backup_path: str = ""
    error: str = ""
    dry_run: bool = False


@dataclass
class DeleteSummary:
    """Aggregated summary of a deletion batch."""

    total_requested: int = 0
    deleted_count: int = 0
    failed_count: int = 0
    freed_bytes: int = 0
    dry_run: bool = False
    results: List[DeleteResult] = field(default_factory=list)
    log_file: str = ""
