from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from qingdu_reader.app.main_window import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("清读 Reader")
    app.setOrganizationName("Qingdu")
    app.setStyle("Fusion")

    window = MainWindow()
    window.resize(1280, 820)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
