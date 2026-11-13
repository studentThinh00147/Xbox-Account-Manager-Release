"""Entry point for running the application via `python -m xbox_manager`."""

import asyncio
import sys

from PySide6.QtWidgets import QApplication

from xbox_manager.infrastructure.db import (
    SqliteAccountRepository,
    SqliteMailRepository,
    create_connection,
    initialize_database,
)
from xbox_manager.infrastructure.microsoft import CurlCffiTransport, MicrosoftBalanceAdapter
from xbox_manager.infrastructure.microsoft.harvester import configure_browser_environment
from xbox_manager.infrastructure.security.dpapi_store import get_default_secret_store
from xbox_manager.services.account_service import AccountService
from xbox_manager.services.balance_check_service import BalanceCheckService
from xbox_manager.services.order_history_service import OrderHistoryService
from xbox_manager.ui.views.account_window import AccountWindow
from xbox_manager.utils.logging_config import setup_logging


def main() -> int:
    """Run the desktop application."""
    configure_browser_environment()
    app = QApplication(sys.argv)
    setup_logging()
    connection = create_connection()
    initialize_database(connection)
    repository = SqliteAccountRepository(connection)
    secret_store = get_default_secret_store()
    mail_repository = SqliteMailRepository(connection, secret_store)
    account_service = AccountService(repository, secret_store, mail_repository)
    transport = CurlCffiTransport()
    balance_source = MicrosoftBalanceAdapter(
        secret_store=secret_store, transport=transport, auto_enrich_profile=True
    )
    balance_service = BalanceCheckService(repository, balance_source)
    order_history_service = OrderHistoryService(repository, repository, balance_source)
    window = AccountWindow(
        account_service,
        balance_check_service=balance_service,
        order_history_service=order_history_service,
    )

    def cleanup() -> None:
        asyncio.run(balance_service.close())
        connection.close()

    app.aboutToQuit.connect(cleanup)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
