"""Unit tests for categorization, duplicate detection, and delete-safety logic."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from core.deleter import SafeDeleter
from core.duplicates import find_duplicates, get_duplicate_paths_keep_one
from core.scanner import FileCategorizer
from core.utils import ScannedFile


def test_categorization_extensions_and_folders() -> None:
    cat = FileCategorizer()

    assert cat.categorize("/sdcard/DCIM/Camera/IMG_001.jpg", 2_000_000) == ("Images", False)
    assert cat.categorize("/sdcard/Movies/clip.mp4", 150_000_000) == ("Videos", True)
    assert cat.categorize("/sdcard/Download/archive.zip", 1024) == ("Archives", False)
    assert cat.categorize("/sdcard/Download/app.apk", 5_000_000) == ("APKs / Installers", False)
    assert cat.categorize("/sdcard/WhatsApp/Media/WhatsApp Images/pic.jpg", 500_000) == (
        "WhatsApp / App Media",
        False,
    )
    assert cat.categorize("/sdcard/DCIM/.thumbnails/thumb.jpg", 10_000) == (
        "Cache / Temp / Junk",
        False,
    )
    assert cat.categorize("/sdcard/random.xyz", 100) == ("Others", False)


def test_restricted_paths() -> None:
    cat = FileCategorizer()
    assert cat.is_restricted_path("/sdcard/Android/data/com.example/file.txt") is True
    assert cat.is_restricted_path("/sdcard/Android/obb/com.game/main.obb") is True
    assert cat.is_restricted_path("/sdcard/DCIM/Camera/photo.jpg") is False


def test_duplicate_detection_and_keep_one() -> None:
    mock_dm = MagicMock()
    mock_dm.shell.return_value = (
        "d41d8cd98f00b204e9800998ecf8427e  /sdcard/Download/a.jpg\n"
        "d41d8cd98f00b204e9800998ecf8427e  /sdcard/DCIM/a_copy.jpg\n"
    )

    files = [
        ScannedFile("a.jpg", "/sdcard/Download/a.jpg", 5000, "jpg", 100.0, "Images"),
        ScannedFile("a_copy.jpg", "/sdcard/DCIM/a_copy.jpg", 5000, "jpg", 200.0, "Images"),
        ScannedFile("unique.jpg", "/sdcard/DCIM/unique.jpg", 9999, "jpg", 150.0, "Images"),
    ]

    dups = find_duplicates(mock_dm, "SERIAL123", files)
    assert len(dups) == 1
    assert files[0].is_duplicate is True
    assert files[1].is_duplicate is True
    assert files[2].is_duplicate is False

    to_delete = get_duplicate_paths_keep_one(files)
    assert to_delete == ["/sdcard/DCIM/a_copy.jpg"]


def test_safe_deleter_blocks_protected_paths_and_supports_dry_run(tmp_path: Path) -> None:
    mock_dm = MagicMock()
    mock_dm.remove_file.return_value = (True, "")
    deleter = SafeDeleter(mock_dm)

    assert deleter.is_protected_path("/system/bin/sh") is True
    assert deleter.is_protected_path("/sdcard") is True
    assert deleter.is_protected_path("/sdcard/Download/old.apk") is False

    files = [
        ScannedFile("sh", "/system/bin/sh", 1000, "", 0.0, "Others"),
        ScannedFile("old.apk", "/sdcard/Download/old.apk", 2048, "apk", 0.0, "APKs / Installers"),
    ]

    summary = deleter.delete_files("SERIAL123", files, dry_run=True)
    assert summary.total_requested == 2
    assert summary.deleted_count == 1
    assert summary.failed_count == 1
    assert summary.freed_bytes == 2048
    mock_dm.remove_file.assert_not_called()
