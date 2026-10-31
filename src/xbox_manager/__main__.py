"""Entry point for running the application via `python -m xbox_manager`."""

import sys

from PySide6.QtWidgets import QApplication

from xbox_manager.ui.views.account_window import AccountWindow


def main() -> int:
    """Run the desktop application."""
    app = QApplication(sys.argv)
    window = AccountWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
