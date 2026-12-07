"""Virtualized file table model, filter proxy, and table view for 100k+ files."""

from __future__ import annotations

from typing import Any, List, Optional, Set

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyle, QTableView

from core.utils import ScannedFile, format_size


class FileTableModel(QAbstractTableModel):
    """Virtual table model backed by a list of ScannedFile objects."""

    selection_changed = Signal()

    COLUMNS = ["", "Name", "Path", "Size", "Modified", "Category"]
    SORT_ROLE = Qt.UserRole + 1

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self._files: List[ScannedFile] = []
        self._checked_paths: Set[str] = set()

    def set_files(self, files: List[ScannedFile]) -> None:
        self.beginResetModel()
        self._files = files
        self._checked_paths.clear()
        self.endResetModel()
        self.selection_changed.emit()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._files)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self.COLUMNS)

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.DisplayRole
    ) -> Any:
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return self.COLUMNS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        if not index.isValid():
            return Qt.NoItemFlags
        base = Qt.ItemIsEnabled | Qt.ItemIsSelectable
        if index.column() == 0:
            base |= Qt.ItemIsUserCheckable
        return base

    def data(self, index: QModelIndex, role: int = Qt.DisplayRole) -> Any:
        if not index.isValid():
            return None
        f = self._files[index.row()]
        col = index.column()

        if col == 0:
            if role == Qt.CheckStateRole:
                return Qt.Checked if f.path in self._checked_paths else Qt.Unchecked
            return None

        if role == Qt.DisplayRole:
            if col == 1:
                return f.name
            if col == 2:
                return f.path
            if col == 3:
                return format_size(f.size)
            if col == 4:
                return f.modified_str
            if col == 5:
                return f.category

        if role == self.SORT_ROLE:
            if col == 1:
                return f.name.lower()
            if col == 2:
                return f.path.lower()
            if col == 3:
                return f.size
            if col == 4:
                return f.modified_ts
            if col == 5:
                return f.category.lower()

        if role == Qt.ToolTipRole:
            return f"{f.path}\nSize: {format_size(f.size)}\nModified: {f.modified_str}"

        return None

    def setData(
        self, index: QModelIndex, value: Any, role: int = Qt.EditRole
    ) -> bool:
        if not index.isValid() or index.column() != 0 or role != Qt.CheckStateRole:
            return False
        f = self._files[index.row()]
        if Qt.CheckState(value) == Qt.Checked:
            self._checked_paths.add(f.path)
        else:
            self._checked_paths.discard(f.path)
        self.dataChanged.emit(index, index, [Qt.CheckStateRole])
        self.selection_changed.emit()
        return True

    def get_file(self, row: int) -> Optional[ScannedFile]:
        if 0 <= row < len(self._files):
            return self._files[row]
        return None

    def get_checked_files(self) -> List[ScannedFile]:
        return [f for f in self._files if f.path in self._checked_paths]

    def get_checked_stats(self) -> tuple[int, int]:
        count = 0
        total_size = 0
        for f in self._files:
            if f.path in self._checked_paths:
                count += 1
                total_size += f.size
        return count, total_size

    def check_paths(self, paths: List[str], checked: bool = True) -> None:
        if checked:
            self._checked_paths.update(paths)
        else:
            self._checked_paths.difference_update(paths)
        if self._files:
            top = self.index(0, 0)
            bottom = self.index(len(self._files) - 1, 0)
            self.dataChanged.emit(top, bottom, [Qt.CheckStateRole])
        self.selection_changed.emit()

    def clear_checks(self) -> None:
        self._checked_paths.clear()
        if self._files:
            top = self.index(0, 0)
            bottom = self.index(len(self._files) - 1, 0)
            self.dataChanged.emit(top, bottom, [Qt.CheckStateRole])
        self.selection_changed.emit()


class FileFilterProxyModel(QSortFilterProxyModel):
    """Filters by category, search query, extension, and minimum size."""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.category_filter: str = "All Files"
        self.search_text: str = ""
        self.extension_filter: str = ""
        self.min_size_bytes: int = 0
        self.setSortRole(FileTableModel.SORT_ROLE)

    def set_filters(
        self,
        category: Optional[str] = None,
        search: Optional[str] = None,
        extension: Optional[str] = None,
        min_size_bytes: Optional[int] = None,
    ) -> None:
        if category is not None:
            self.category_filter = category
        if search is not None:
            self.search_text = search.strip().lower()
        if extension is not None:
            self.extension_filter = extension.strip().lower().lstrip(".")
        if min_size_bytes is not None:
            self.min_size_bytes = min_size_bytes
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row: int, source_parent: QModelIndex) -> bool:
        model: FileTableModel = self.sourceModel()  # type: ignore[assignment]
        f = model.get_file(source_row)
        if f is None:
            return False

        if self.category_filter == "Large Files":
            if not f.is_large:
                return False
        elif self.category_filter == "Duplicates":
            if not f.is_duplicate:
                return False
        elif self.category_filter != "All Files":
            if f.category != self.category_filter:
                return False

        if self.min_size_bytes > 0 and f.size < self.min_size_bytes:
            return False

        if self.extension_filter and f.extension != self.extension_filter:
            return False

        if self.search_text:
            if (
                self.search_text not in f.name.lower()
                and self.search_text not in f.path.lower()
            ):
                return False

        return True


class FileTableView(QTableView):
    """Configured QTableView with multi-select and smooth scrolling."""

    def __init__(self, parent: Any = None) -> None:
        super().__init__(parent)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(30)
        self.setShowGrid(False)
        self.horizontalHeader().setStretchLastSection(False)

    def configure_columns(self) -> None:
        header = self.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        self.setColumnWidth(0, 36)
        header.setSectionResizeMode(1, QHeaderView.Interactive)
        self.setColumnWidth(1, 220)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Interactive)
        self.setColumnWidth(3, 95)
        header.setSectionResizeMode(4, QHeaderView.Interactive)
        self.setColumnWidth(4, 130)
        header.setSectionResizeMode(5, QHeaderView.Interactive)
        self.setColumnWidth(5, 140)
