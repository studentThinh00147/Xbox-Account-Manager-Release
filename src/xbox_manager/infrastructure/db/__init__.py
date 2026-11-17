"""Database infrastructure package."""

from xbox_manager.infrastructure.db.connection import (
    backup_database,
    configure_connection,
    create_connection,
    get_default_database_dir,
    get_default_database_path,
    transaction,
)
from xbox_manager.infrastructure.db.migrations import (
    TARGET_SCHEMA_VERSION,
    get_schema_version,
    initialize_database,
)
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.db.sqlite_mail_repo import SqliteMailRepository

__all__ = [
    "TARGET_SCHEMA_VERSION",
    "SqliteAccountRepository",
    "SqliteMailRepository",
    "backup_database",
    "configure_connection",
    "create_connection",
    "get_default_database_dir",
    "get_default_database_path",
    "get_schema_version",
    "initialize_database",
    "transaction",
]
