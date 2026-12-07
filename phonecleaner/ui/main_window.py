"""Main application window for PhoneCleaner."""

from __future__ import annotations

import logging
import tempfile
import threading
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.deleter import SafeDeleter
from core.device_manager import DeviceManager
from core.duplicates import find_duplicates, get_duplicate_paths_keep_one
from core.scanner import DeviceScanner
from core.utils import (
    DeleteSummary,
    DeviceInfo,
    ScannedFile,
    format_size,
    get_app_root,
)
from ui.widgets.charts import CategoryChartWidget
from ui.widgets.dialogs import (
    AdbGuideDialog,
    DeleteConfirmDialog,
    DeleteProgressDialog,
    DeleteSummaryDialog,
    ScanProgressDialog,
)
from ui.widgets.file_table import FileFilterProxyModel, FileTableModel, FileTableView

logger = logging.getLogger("phonecleaner.ui")

CATEGORY_ORDER = [
    "All Files",
    "Images",
    "Videos",
    "Audio",
    "Documents",
    "Archives",
    "APKs / Installers",
    "Large Files",
    "Duplicates",
    "Cache / Temp / Junk",
    "WhatsApp / App Media",
    "Others",
]


class ScanWorker(QThread):
    """Background worker for scanning device files and detecting duplicates."""

    progress = Signal(int, object, str)
    finished_scan = Signal(list)
    error = Signal(str)

    def __init__(self, device_manager: DeviceManager, serial: str) -> None:
        super().__init__()
        self.device_manager = device_manager
        self.serial = serial
        self.cancel_event = threading.Event()

    def run(self) -> None:
        try:
            scanner = DeviceScanner(self.device_manager)
            files = scanner.scan(
                self.serial,
                cancel_event=self.cancel_event,
                progress_cb=lambda c, b, p: self.progress.emit(c, b, p),
            )
            if not self.cancel_event.is_set() and files:
                find_duplicates(
                    self.device_manager,
                    self.serial,
                    files,
                    cancel_event=self.cancel_event,
                )
            self.finished_scan.emit(files)
        except Exception as exc:
            logger.exception("Scan failed: %s", exc)
            self.error.emit(str(exc))


class DeleteWorker(QThread):
    """Background worker for safe file deletion."""

    progress = Signal(int, int, str, bool)
    finished_delete = Signal(object)

    def __init__(
        self,
        device_manager: DeviceManager,
        serial: str,
        files: List[ScannedFile],
        dry_run: bool,
        backup_dir: Optional[Path],
    ) -> None:
        super().__init__()
        self.device_manager = device_manager
        self.serial = serial
        self.files = files
        self.dry_run = dry_run
        self.backup_dir = backup_dir
        self.pause_event = threading.Event()
        self.cancel_event = threading.Event()

    def set_paused(self, paused: bool) -> None:
        if paused:
            self.pause_event.set()
        else:
            self.pause_event.clear()

    def run(self) -> None:
        deleter = SafeDeleter(self.device_manager)
        summary = deleter.delete_files(
            self.serial,
            self.files,
            dry_run=self.dry_run,
            backup_dir=self.backup_dir,
            progress_cb=lambda i, t, p, ok: self.progress.emit(i, t, p, ok),
            pause_event=self.pause_event,
            cancel_event=self.cancel_event,
        )
        self.finished_delete.emit(summary)


class MainWindow(QMainWindow):
    """Primary PhoneCleaner GUI window."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("PhoneCleaner — USB Mobile Storage Manager")
        self.resize(1280, 800)

        self.device_manager = DeviceManager()
        self.devices: List[DeviceInfo] = []
        self.current_device: Optional[DeviceInfo] = None
        self.scanned_files: List[ScannedFile] = []
        self.dark_mode = True

        self.scan_worker: Optional[ScanWorker] = None
        self.delete_worker: Optional[DeleteWorker] = None

        self._build_ui()
        self._apply_theme()
        self.refresh_devices()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(12, 12, 12, 12)
        root_layout.setSpacing(10)

        # --- Top Bar ---
        top_bar = QFrame()
        top_bar.setObjectName("TopBar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(12, 8, 12, 8)

        self.scan_btn = QPushButton("Scan Device")
        self.scan_btn.setObjectName("PrimaryButton")
        self.scan_btn.clicked.connect(self._on_scan_clicked)
        top_layout.addWidget(self.scan_btn)

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setVisible(False)
        self.cancel_btn.clicked.connect(self._on_cancel_scan)
        top_layout.addWidget(self.cancel_btn)

        storage_box = QVBoxLayout()
        self.storage_label = QLabel("Storage: No device connected")
        self.storage_bar = QProgressBar()
        self.storage_bar.setRange(0, 100)
        self.storage_bar.setValue(0)
        self.chart_widget = CategoryChartWidget()
        storage_box.addWidget(self.storage_label)
        storage_box.addWidget(self.storage_bar)
        storage_box.addWidget(self.chart_widget)
        top_layout.addLayout(storage_box, 1)

        self.theme_btn = QPushButton("Light Mode")
        self.theme_btn.clicked.connect(self._toggle_theme)
        top_layout.addWidget(self.theme_btn)

        guide_btn = QPushButton("Help")
        guide_btn.clicked.connect(lambda: AdbGuideDialog("USB Debugging Setup", self).exec())
        top_layout.addWidget(guide_btn)

        root_layout.addWidget(top_bar)

        # --- Middle Splitter (Sidebar | Main Table | Preview Panel) ---
        splitter = QSplitter(Qt.Horizontal)

        # Left Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(240)
        sidebar.setMaximumWidth(300)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(12, 12, 12, 12)

        dev_hdr = QHBoxLayout()
        dev_title = QLabel("Device")
        dev_title.setObjectName("SectionTitle")
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh_devices)
        dev_hdr.addWidget(dev_title)
        dev_hdr.addStretch()
        dev_hdr.addWidget(self.refresh_btn)
        side_layout.addLayout(dev_hdr)

        self.device_combo = QComboBox()
        self.device_combo.currentIndexChanged.connect(self._on_device_selected)
        side_layout.addWidget(self.device_combo)

        self.device_info_lbl = QLabel("No device detected.")
        self.device_info_lbl.setWordWrap(True)
        side_layout.addWidget(self.device_info_lbl)

        cat_title = QLabel("Categories")
        cat_title.setObjectName("SectionTitle")
        side_layout.addWidget(cat_title)

        self.category_list = QListWidget()
        self.category_list.currentRowChanged.connect(self._on_category_changed)
        side_layout.addWidget(self.category_list, 1)

        splitter.addWidget(sidebar)

        # Center Panel
        center_widget = QWidget()
        center_layout = QVBoxLayout(center_widget)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(8)

        # Filter & Quick Actions Bar
        filter_row = QHBoxLayout()
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search by file name or path...")
        self.search_input.textChanged.connect(self._apply_filters)
        filter_row.addWidget(self.search_input, 2)

        self.ext_input = QLineEdit()
        self.ext_input.setPlaceholderText("Ext (e.g. jpg)")
        self.ext_input.setMaximumWidth(100)
        self.ext_input.textChanged.connect(self._apply_filters)
        filter_row.addWidget(self.ext_input)

        self.quick_combo = QComboBox()
        self.quick_combo.addItems([
            "Quick Actions...",
            "Select all in this category",
            "Select files larger than X MB...",
            "Select duplicates (keep one)",
        ])
        self.quick_combo.activated.connect(self._on_quick_action)
        filter_row.addWidget(self.quick_combo)
        center_layout.addLayout(filter_row)

        # Scan progress bar
        self.scan_progress_lbl = QLabel("")
        self.scan_progress_lbl.setVisible(False)
        center_layout.addWidget(self.scan_progress_lbl)

        # Table
        self.table_model = FileTableModel(self)
        self.proxy_model = FileFilterProxyModel(self)
        self.proxy_model.setSourceModel(self.table_model)

        self.table_view = FileTableView(self)
        self.table_view.setModel(self.proxy_model)
        self.table_view.configure_columns()
        self.table_view.selectionModel().currentRowChanged.connect(self._on_row_focused)
        self.table_model.selection_changed.connect(self._update_bottom_bar)
        center_layout.addWidget(self.table_view, 1)

        splitter.addWidget(center_widget)

        # Right Preview Panel
        preview = QFrame()
        preview.setObjectName("PreviewPanel")
        preview.setMinimumWidth(240)
        preview.setMaximumWidth(320)
        prev_layout = QVBoxLayout(preview)
        prev_layout.setContentsMargins(12, 12, 12, 12)

        prev_title = QLabel("File Details")
        prev_title.setObjectName("SectionTitle")
        prev_layout.addWidget(prev_title)

        self.preview_image = QLabel("Select an image to preview")
        self.preview_image.setAlignment(Qt.AlignCenter)
        self.preview_image.setMinimumHeight(180)
        self.preview_image.setWordWrap(True)
        prev_layout.addWidget(self.preview_image)

        self.preview_details = QLabel("No file selected.")
        self.preview_details.setWordWrap(True)
        self.preview_details.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        prev_layout.addWidget(self.preview_details, 1)

        splitter.addWidget(preview)
        splitter.setSizes([250, 740, 270])
        root_layout.addWidget(splitter, 1)

        # --- Bottom Bar ---
        bottom_bar = QFrame()
        bottom_bar.setObjectName("BottomBar")
        bottom_layout = QHBoxLayout(bottom_bar)
        bottom_layout.setContentsMargins(12, 8, 12, 8)

        self.selected_lbl = QLabel("Selected: 0 files (0 B)")
        bottom_layout.addWidget(self.selected_lbl)
        bottom_layout.addStretch()

        select_all_btn = QPushButton("Select Visible")
        select_all_btn.clicked.connect(self._select_visible)
        bottom_layout.addWidget(select_all_btn)

        clear_btn = QPushButton("Clear Selection")
        clear_btn.clicked.connect(self.table_model.clear_checks)
        bottom_layout.addWidget(clear_btn)

        self.delete_btn = QPushButton("Delete Selected")
        self.delete_btn.setObjectName("DangerButton")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self._on_delete_clicked)
        bottom_layout.addWidget(self.delete_btn)

        root_layout.addWidget(bottom_bar)

        self._populate_categories([])

    def _apply_theme(self) -> None:
        qss_name = "dark.qss" if self.dark_mode else "light.qss"
        qss_path = get_app_root() / "ui" / "styles" / qss_name
        if qss_path.exists():
            self.setStyleSheet(qss_path.read_text(encoding="utf-8"))
        self.theme_btn.setText("Light Mode" if self.dark_mode else "Dark Mode")

    def _toggle_theme(self) -> None:
        self.dark_mode = not self.dark_mode
        self._apply_theme()

    def refresh_devices(self) -> None:
        self.devices, err = self.device_manager.list_devices()
        self.device_combo.blockSignals(True)
        self.device_combo.clear()

        if err == "no_adb":
            self.device_info_lbl.setText(
                "ADB is not installed or not on PATH.\nClick 'Help' for setup instructions."
            )
            self.scan_btn.setEnabled(False)
            self.device_combo.blockSignals(False)
            return

        if not self.devices:
            self.device_info_lbl.setText(
                "No USB devices found.\nConnect your phone and enable USB Debugging."
            )
            self.scan_btn.setEnabled(False)
            self.device_combo.blockSignals(False)
            return

        for dev in self.devices:
            self.device_combo.addItem(dev.display_name)
        self.device_combo.blockSignals(False)
        self._on_device_selected(0)

    def _on_device_selected(self, index: int) -> None:
        if index < 0 or index >= len(self.devices):
            self.current_device = None
            self.scan_btn.setEnabled(False)
            return

        dev = self.devices[index]
        self.current_device = dev

        if dev.state == "unauthorized":
            self.device_info_lbl.setText(
                "Device is UNAUTHORIZED.\nUnlock your phone and tap 'Allow USB debugging'."
            )
            self.scan_btn.setEnabled(False)
            return
        if dev.state == "offline":
            self.device_info_lbl.setText(
                "Device is OFFLINE.\nReconnect the USB cable or toggle USB Debugging."
            )
            self.scan_btn.setEnabled(False)
            return

        batt = f"{dev.battery_level}%" if dev.battery_level >= 0 else "Unknown"
        self.device_info_lbl.setText(
            f"<b>{dev.brand} {dev.model}</b><br>"
            f"Android: {dev.android_version}<br>"
            f"Battery: {batt}<br>"
            f"Free: {format_size(dev.storage_free)}"
        )
        if dev.storage_total > 0:
            pct = int((dev.storage_used / dev.storage_total) * 100)
            self.storage_bar.setValue(pct)
            self.storage_label.setText(
                f"Storage: {format_size(dev.storage_used)} used / "
                f"{format_size(dev.storage_total)} total ({format_size(dev.storage_free)} free)"
            )
        self.scan_btn.setEnabled(True)

    def _on_scan_clicked(self) -> None:
        if not self.current_device or self.current_device.state != "device":
            return
        self.scan_btn.setEnabled(False)
        self.cancel_btn.setVisible(True)
        self.scan_progress_lbl.setVisible(True)
        self.scan_progress_lbl.setText("Starting scan...")

        self.scan_progress_dlg = ScanProgressDialog(
            expected_bytes=self.current_device.storage_used, parent=self
        )
        self.scan_worker = ScanWorker(self.device_manager, self.current_device.serial)
        self.scan_progress_dlg.cancel_requested.connect(self._on_cancel_scan)
        self.scan_worker.progress.connect(self._on_scan_progress)
        self.scan_worker.finished_scan.connect(self._on_scan_finished)
        self.scan_worker.error.connect(self._on_scan_error)
        self.scan_worker.start()
        self.scan_progress_dlg.show()

    def _on_cancel_scan(self) -> None:
        if self.scan_worker:
            self.scan_worker.cancel_event.set()
            self.scan_progress_lbl.setText("Cancelling scan...")

    def _on_scan_progress(self, count: int, total_bytes: int, path: str) -> None:
        self.scan_progress_lbl.setText(
            f"Scanned {count:,} files ({format_size(total_bytes)}) — {path}"
        )
        if hasattr(self, "scan_progress_dlg") and self.scan_progress_dlg is not None:
            self.scan_progress_dlg.update_progress(count, total_bytes, path)

    def _on_scan_finished(self, files: List[ScannedFile]) -> None:
        if hasattr(self, "scan_progress_dlg") and self.scan_progress_dlg is not None:
            self.scan_progress_dlg.accept()
            self.scan_progress_dlg = None
        self.scanned_files = files
        self.table_model.set_files(files)
        self._populate_categories(files)
        self.scan_btn.setEnabled(True)
        self.cancel_btn.setVisible(False)
        self.scan_progress_lbl.setText(
            f"Scan complete: {len(files):,} files ({format_size(sum(f.size for f in files))})"
        )

    def _on_scan_error(self, msg: str) -> None:
        if hasattr(self, "scan_progress_dlg") and self.scan_progress_dlg is not None:
            self.scan_progress_dlg.reject()
            self.scan_progress_dlg = None
        self.scan_btn.setEnabled(True)
        self.cancel_btn.setVisible(False)
        self.scan_progress_lbl.setVisible(False)
        QMessageBox.critical(self, "Scan Error", f"Failed to scan device:\n{msg}")

    def _populate_categories(self, files: List[ScannedFile]) -> None:
        counts: Dict[str, int] = defaultdict(int)
        sizes: Dict[str, int] = defaultdict(int)
        chart_sizes: Dict[str, int] = defaultdict(int)

        for f in files:
            counts["All Files"] += 1
            sizes["All Files"] += f.size
            counts[f.category] += 1
            sizes[f.category] += f.size
            chart_sizes[f.category] += f.size
            if f.is_large:
                counts["Large Files"] += 1
                sizes["Large Files"] += f.size
            if f.is_duplicate:
                counts["Duplicates"] += 1
                sizes["Duplicates"] += f.size

        self.chart_widget.set_data(chart_sizes)

        self.category_list.blockSignals(True)
        self.category_list.clear()
        for cat in CATEGORY_ORDER:
            c = counts.get(cat, 0)
            s = format_size(sizes.get(cat, 0))
            item = QListWidgetItem(f"{cat}  ({c:,} • {s})")
            item.setData(Qt.UserRole, cat)
            self.category_list.addItem(item)
        self.category_list.setCurrentRow(0)
        self.category_list.blockSignals(False)

    def _on_category_changed(self, row: int) -> None:
        item = self.category_list.item(row)
        if item:
            cat = item.data(Qt.UserRole)
            self.proxy_model.set_filters(category=cat)

    def _apply_filters(self) -> None:
        self.proxy_model.set_filters(
            search=self.search_input.text(),
            extension=self.ext_input.text(),
        )

    def _on_quick_action(self, index: int) -> None:
        self.quick_combo.setCurrentIndex(0)
        if index == 1:
            self._select_visible()
        elif index == 2:
            mb, ok = QInputDialog.getInt(
                self, "Select Large Files", "Minimum file size (MB):", 100, 1, 100000
            )
            if ok:
                threshold = mb * 1024 * 1024
                paths = [f.path for f in self.scanned_files if f.size >= threshold]
                self.table_model.check_paths(paths, True)
        elif index == 3:
            paths = get_duplicate_paths_keep_one(self.scanned_files)
            self.table_model.check_paths(paths, True)

    def _select_visible(self) -> None:
        paths: List[str] = []
        for row in range(self.proxy_model.rowCount()):
            src_idx = self.proxy_model.mapToSource(self.proxy_model.index(row, 0))
            f = self.table_model.get_file(src_idx.row())
            if f:
                paths.append(f.path)
        self.table_model.check_paths(paths, True)

    def _update_bottom_bar(self) -> None:
        count, total = self.table_model.get_checked_stats()
        self.selected_lbl.setText(f"Selected: {count:,} files ({format_size(total)})")
        self.delete_btn.setEnabled(count > 0)

    def _on_row_focused(self, current, _previous) -> None:
        if not current.isValid():
            return
        src_idx = self.proxy_model.mapToSource(current)
        f = self.table_model.get_file(src_idx.row())
        if not f:
            return
        self.preview_details.setText(
            f"<b>Name:</b> {f.name}<br>"
            f"<b>Size:</b> {format_size(f.size)}<br>"
            f"<b>Category:</b> {f.category}<br>"
            f"<b>Modified:</b> {f.modified_str}<br>"
            f"<b>Path:</b> {f.path}"
        )
        if f.category == "Images" and self.current_device and f.size < 15 * 1024 * 1024:
            tmp_path = Path(tempfile.gettempdir()) / f"pc_preview_{f.name}"
            if self.device_manager.pull_file(self.current_device.serial, f.path, str(tmp_path), timeout=10):
                pix = QPixmap(str(tmp_path))
                if not pix.isNull():
                    self.preview_image.setPixmap(
                        pix.scaled(240, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    )
                    return
        self.preview_image.setPixmap(QPixmap())
        self.preview_image.setText("No preview available")

    def _on_delete_clicked(self) -> None:
        if not self.current_device:
            return
        selected = self.table_model.get_checked_files()
        if not selected:
            return

        dlg = DeleteConfirmDialog(selected, self)
        if dlg.exec() != DeleteConfirmDialog.Accepted:
            return

        self.delete_btn.setEnabled(False)
        self.delete_progress_dlg = DeleteProgressDialog(
            len(selected), dry_run=dlg.is_dry_run, parent=self
        )

        self.delete_worker = DeleteWorker(
            self.device_manager,
            self.current_device.serial,
            selected,
            dry_run=dlg.is_dry_run,
            backup_dir=dlg.selected_backup_dir,
        )
        self.delete_progress_dlg.pause_toggled.connect(self.delete_worker.set_paused)
        self.delete_progress_dlg.cancel_requested.connect(
            self.delete_worker.cancel_event.set
        )
        self.delete_worker.progress.connect(
            lambda i, t, p, _ok: self.delete_progress_dlg.update_progress(i, t, p)
        )
        self.delete_worker.finished_delete.connect(self._on_delete_finished)
        self.delete_worker.start()
        self.delete_progress_dlg.show()

    def _on_delete_finished(self, summary: DeleteSummary) -> None:
        if hasattr(self, "delete_progress_dlg") and self.delete_progress_dlg is not None:
            self.delete_progress_dlg.accept()
            self.delete_progress_dlg = None
        DeleteSummaryDialog(summary, self).exec()

        if not summary.dry_run:
            deleted_paths = {r.path for r in summary.results if r.success}
            self.scanned_files = [
                f for f in self.scanned_files if f.path not in deleted_paths
            ]
            self.table_model.set_files(self.scanned_files)
            self._populate_categories(self.scanned_files)
            self.refresh_devices()
        self._update_bottom_bar()
