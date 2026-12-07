"""Lightweight, theme-aware category storage bar chart widget."""

from __future__ import annotations

from typing import Dict, List, Tuple

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from core.utils import format_size

PALETTE = [
    "#3b82f6",  # Blue
    "#10b981",  # Emerald
    "#f59e0b",  # Amber
    "#8b5cf6",  # Violet
    "#ec4899",  # Pink
    "#06b6d4",  # Cyan
    "#f97316",  # Orange
    "#64748b",  # Slate
]


class CategoryChartWidget(QWidget):
    """Displays a stacked horizontal bar of storage usage by category."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._slices: List[Tuple[str, int, QColor]] = []
        self._total: int = 0
        self.setMinimumHeight(26)
        self.setMaximumHeight(26)

    def set_data(self, category_sizes: Dict[str, int]) -> None:
        sorted_items = sorted(category_sizes.items(), key=lambda x: x[1], reverse=True)
        self._slices = []
        self._total = sum(v for _, v in sorted_items)
        for idx, (cat, size) in enumerate(sorted_items):
            if size <= 0:
                continue
            color = QColor(PALETTE[idx % len(PALETTE)])
            self._slices.append((cat, size, color))
        tooltip_lines = [f"{cat}: {format_size(sz)}" for cat, sz, _ in self._slices]
        self.setToolTip("\n".join(tooltip_lines) if tooltip_lines else "No scan data")
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(0, 4, 0, -4)

        if self._total <= 0 or not self._slices:
            painter.setBrush(QColor("#2a2f3b"))
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(rect, 6, 6)
            return

        x = rect.x()
        w = rect.width()
        h = rect.height()
        y = rect.y()

        painter.setPen(Qt.NoPen)
        for idx, (_, size, color) in enumerate(self._slices):
            slice_w = max(2, int((size / self._total) * w))
            if idx == len(self._slices) - 1:
                slice_w = max(0, rect.right() - x + 1)
            painter.setBrush(color)
            painter.drawRect(x, y, slice_w, h)
            x += slice_w
