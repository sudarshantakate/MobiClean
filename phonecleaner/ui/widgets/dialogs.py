"""Confirmation, summary, and troubleshooting dialogs for PhoneCleaner."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.utils import DeleteSummary, ScannedFile, format_size

ONE_GB = 1024 * 1024 * 1024


class DeleteConfirmDialog(QDialog):
    """Explicit confirmation dialog before any file deletion."""

    def __init__(
        self, files: List[ScannedFile], parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.files = files
        self.total_size = sum(f.size for f in files)
        self.requires_typed_confirm = len(files) > 50 or self.total_size > ONE_GB
        self.backup_dir: Optional[Path] = None

        self.setWindowTitle("Confirm File Deletion")
        self.setMinimumWidth(520)
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        header = QLabel(
            f"You are about to delete <b>{len(self.files)}</b> file(s) "
            f"(<b>{format_size(self.total_size)}</b>)."
        )
        header.setWordWrap(True)
        layout.addWidget(header)

        preview = QListWidget()
        preview.setMaximumHeight(180)
        for f in self.files[:200]:
            preview.addItem(f"{f.name}  —  {format_size(f.size)}  ({f.path})")
        if len(self.files) > 200:
            preview.addItem(f"... and {len(self.files) - 200} more files")
        layout.addWidget(preview)

        self.dry_run_cb = QCheckBox("Dry run (simulate only, do not delete anything)")
        layout.addWidget(self.dry_run_cb)

        backup_row = QHBoxLayout()
        self.backup_cb = QCheckBox("Backup to PC before deleting")
        self.backup_path_lbl = QLabel("No folder selected")
        self.backup_btn = QPushButton("Choose Folder...")
        self.backup_btn.setEnabled(False)
        self.backup_cb.toggled.connect(self._on_backup_toggled)
        self.backup_btn.clicked.connect(self._choose_backup_dir)
        backup_row.addWidget(self.backup_cb)
        backup_row.addWidget(self.backup_path_lbl, 1)
        backup_row.addWidget(self.backup_btn)
        layout.addLayout(backup_row)

        self.confirm_input: Optional[QLineEdit] = None
        if self.requires_typed_confirm:
            warn = QLabel(
                "<b>Safety Check:</b> You selected more than 50 files or 1 GB. "
                "Type <code>DELETE</code> below to enable deletion:"
            )
            warn.setWordWrap(True)
            layout.addWidget(warn)
            self.confirm_input = QLineEdit()
            self.confirm_input.setPlaceholderText("Type DELETE to confirm")
            self.confirm_input.textChanged.connect(self._update_confirm_state)
            layout.addWidget(self.confirm_input)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self.delete_btn = QPushButton("Delete Files")
        self.delete_btn.setObjectName("DangerButton")
        self.delete_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.delete_btn)
        layout.addLayout(btn_row)

        self._update_confirm_state()

    def _on_backup_toggled(self, checked: bool) -> None:
        self.backup_btn.setEnabled(checked)
        if checked and self.backup_dir is None:
            self._choose_backup_dir()
        self._update_confirm_state()

    def _choose_backup_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Backup Folder")
        if folder:
            self.backup_dir = Path(folder)
            self.backup_path_lbl.setText(folder)
        elif self.backup_dir is None:
            self.backup_cb.setChecked(False)
        self._update_confirm_state()

    def _update_confirm_state(self) -> None:
        ok = True
        if self.requires_typed_confirm and self.confirm_input is not None:
            ok = self.confirm_input.text().strip() == "DELETE"
        if self.backup_cb.isChecked() and self.backup_dir is None:
            ok = False
        self.delete_btn.setEnabled(ok)

    @property
    def is_dry_run(self) -> bool:
        return self.dry_run_cb.isChecked()

    @property
    def selected_backup_dir(self) -> Optional[Path]:
        return self.backup_dir if self.backup_cb.isChecked() else None


class DeleteSummaryDialog(QDialog):
    """Displays the per-file results and audit log path after deletion."""

    def __init__(
        self, summary: DeleteSummary, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Deletion Summary" if not summary.dry_run else "Dry Run Summary")
        self.setMinimumWidth(520)

        layout = QVBoxLayout(self)
        mode_text = "Dry Run Complete" if summary.dry_run else "Deletion Complete"
        header = QLabel(
            f"<b>{mode_text}</b><br>"
            f"Succeeded: {summary.deleted_count} / {summary.total_requested} &nbsp;|&nbsp; "
            f"Failed: {summary.failed_count} &nbsp;|&nbsp; "
            f"Space Freed: {format_size(summary.freed_bytes)}"
        )
        layout.addWidget(header)

        results_list = QListWidget()
        results_list.setMaximumHeight(220)
        for r in summary.results:
            status = "OK" if r.success else f"FAILED ({r.error})"
            results_list.addItem(f"[{status}] {r.path}")
        layout.addWidget(results_list)

        if summary.log_file:
            log_lbl = QLabel(f"Audit log saved: <code>{summary.log_file}</code>")
            log_lbl.setWordWrap(True)
            layout.addWidget(log_lbl)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn, alignment=Qt.AlignRight)


class AdbGuideDialog(QDialog):
    """Friendly troubleshooting dialog for ADB & USB Debugging."""

    def __init__(self, reason: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Device Connection Guide")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)

        text = QLabel(
            f"<h3>Connection Issue: {reason}</h3>"
            "<p><b>1. Install ADB (if missing):</b><br>"
            "Download Android SDK Platform-Tools from Google and add it to your system PATH.</p>"
            "<p><b>2. Enable USB Debugging on Android:</b><br>"
            "Go to <i>Settings → About Phone</i> and tap <i>Build Number</i> 7 times. "
            "Then open <i>Settings → Developer Options</i> and enable <b>USB Debugging</b>.</p>"
            "<p><b>3. Allow USB Debugging Prompt:</b><br>"
            "Unlock your phone screen and tap <b>Allow</b> on the 'Allow USB debugging?' popup.</p>"
        )
        text.setWordWrap(True)
        layout.addWidget(text)

        ok_btn = QPushButton("Got it")
        ok_btn.clicked.connect(self.accept)
        layout.addWidget(ok_btn, alignment=Qt.AlignRight)


class DeleteProgressDialog(QDialog):
    """Windows-style deletion progress popup with percentage, Pause/Resume, and Cancel."""

    pause_toggled = Signal(bool)
    cancel_requested = Signal()

    def __init__(
        self, total: int, dry_run: bool = False, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.total = max(1, total)
        self.paused = False
        self.setWindowTitle("Dry Run Progress" if dry_run else "Deleting Files...")
        self.setMinimumWidth(460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self.status_lbl = QLabel(
            "Simulating deletion..." if dry_run else "Preparing to delete files..."
        )
        layout.addWidget(self.status_lbl)

        self.file_lbl = QLabel("")
        self.file_lbl.setWordWrap(True)
        layout.addWidget(self.file_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        layout.addWidget(self.progress_bar)

        self.count_lbl = QLabel(f"0 / {total} files (0%)")
        layout.addWidget(self.count_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.pause_btn)
        btn_row.addWidget(self.cancel_btn)
        layout.addLayout(btn_row)

    def update_progress(self, current: int, total: int, path: str) -> None:
        pct = int((current / max(1, total)) * 100)
        self.progress_bar.setValue(pct)
        self.count_lbl.setText(f"{current} / {total} files ({pct}%)")
        self.file_lbl.setText(path)

    def _on_pause_clicked(self) -> None:
        self.paused = not self.paused
        self.pause_btn.setText("Resume" if self.paused else "Pause")
        self.status_lbl.setText("Paused" if self.paused else "Deleting files...")
        self.pause_toggled.emit(self.paused)

    def _on_cancel_clicked(self) -> None:
        self.cancel_btn.setEnabled(False)
        self.pause_btn.setEnabled(False)
        self.status_lbl.setText("Cancelling...")
        self.cancel_requested.emit()


class ScanProgressDialog(QDialog):
    """Popup dialog showing scan progress percentage, file count, and current path."""

    cancel_requested = Signal()

    def __init__(self, expected_bytes: int = 0, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.expected_bytes = max(0, expected_bytes)
        self.setWindowTitle("Scanning Device...")
        self.setMinimumWidth(460)
        self.setModal(True)

        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        self.status_lbl = QLabel("Scanning folders and files on device...")
        layout.addWidget(self.status_lbl)

        self.path_lbl = QLabel("Starting...")
        self.path_lbl.setWordWrap(True)
        layout.addWidget(self.path_lbl)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("%p%")
        layout.addWidget(self.progress_bar)

        self.stats_lbl = QLabel("0 files (0 B) — 0%")
        layout.addWidget(self.stats_lbl)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self._on_cancel_clicked)
        btn_row.addWidget(self.cancel_btn)
        layout.addLayout(btn_row)

    def update_progress(self, count: int, total_bytes: int, path: str) -> None:
        if self.expected_bytes > 0:
            pct = min(99, int((total_bytes / self.expected_bytes) * 100))
        else:
            pct = 0
        self.progress_bar.setValue(pct)
        self.stats_lbl.setText(f"{count:,} files ({format_size(total_bytes)}) — {pct}%")
        self.path_lbl.setText(path)

    def _on_cancel_clicked(self) -> None:
        self.cancel_btn.setEnabled(False)
        self.status_lbl.setText("Cancelling scan...")
        self.cancel_requested.emit()
