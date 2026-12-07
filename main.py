# -*- coding: utf-8 -*-
"""古生物简报启动入口。"""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from pbnews.ui.main_window import MainWindow


def main() -> None:
    app = QApplication(sys.argv)
    app.setApplicationName("古生物简报")
    app.setOrganizationName("PaleoBrief")

    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
