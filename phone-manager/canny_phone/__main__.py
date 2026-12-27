import logging
import sys


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    from PySide6.QtWidgets import QApplication

    from . import APP_NAME
    from .ui.widgets import STYLE
    from .ui.window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = MainWindow()
    window.show()
    window.poll()
    if "--self-test" in sys.argv:  # used by the build to prove the packaged app starts
        from PySide6.QtCore import QTimer
        QTimer.singleShot(4000, window.close)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
