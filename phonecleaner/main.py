"""Entry point for PhoneCleaner desktop application."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from core.utils import setup_logging
from ui.main_window import MainWindow


def main() -> int:
    setup_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("PhoneCleaner")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
