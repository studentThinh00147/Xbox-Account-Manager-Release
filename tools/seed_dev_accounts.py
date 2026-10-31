"""Script to seed and clean mock accounts for development stress testing."""

import argparse
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from xbox_manager.core.value_objects import AuthState, BalanceSource, SyncStatus
from xbox_manager.infrastructure.db.connection import (
    create_connection,
    get_default_database_path,
    transaction,
)
from xbox_manager.infrastructure.db.migrations import initialize_database

MOCK_COUNTRIES = ("US", "VN", "JP", "DE", "GB", "FR", "KR", "BR", "CA", "AU")


def clean_accounts(db_path: Path | None = None) -> tuple[int, float]:
    target_db = db_path or get_default_database_path()
    conn = create_connection(target_db)
    initialize_database(conn)
    start_time = time.perf_counter()
    with transaction(conn) as cursor:
        cursor.execute("DELETE FROM sync_account_errors;")
        cursor.execute("DELETE FROM accounts;")
        deleted = cursor.rowcount
        cursor.execute("DELETE FROM sync_batches;")
    elapsed = time.perf_counter() - start_time
    conn.close()
    return deleted, elapsed


def seed_accounts(db_path: Path | None = None, count: int = 30000) -> tuple[int, float]:
    target_db = db_path or get_default_database_path()
    conn = create_connection(target_db)
    initialize_database(conn)
    start_time = time.perf_counter()
    now_iso = datetime.now(UTC).isoformat()

    query = """
        INSERT OR IGNORE INTO accounts (
            identifier, display_name, country, note, tags, auth_state,
            encrypted_secret_blob, encrypted_password_blob, balance_amount, balance_currency,
            balance_updated_at, balance_source, last_sync_status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
    """

    countries_count = len(MOCK_COUNTRIES)
    rows = [
        (
            f"dev_mock_{index:06d}@outlook.com",
            f"Dev User {index}",
            MOCK_COUNTRIES[index % countries_count],
            "Dev seed mock account",
            "dev,mock,stress-test",
            AuthState.NOT_AUTHENTICATED.value if index % 5 != 0 else AuthState.AUTHENTICATED.value,
            None,
            f"mock_password_blob_{index:06d}".encode(),
            round(float((index * 7) % 500) + 0.99, 2) if index % 4 != 0 else None,
            "USD" if index % 4 != 0 else None,
            now_iso if index % 4 != 0 else None,
            BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API.value if index % 4 != 0 else None,
            SyncStatus.SUCCESS.value if index % 4 != 0 else SyncStatus.IDLE.value,
            now_iso,
            now_iso,
        )
        for index in range(count)
    ]

    with transaction(conn) as cursor:
        cursor.executemany(query, rows)
        inserted = cursor.rowcount

    elapsed = time.perf_counter() - start_time
    conn.close()
    return inserted, elapsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Seed or clean mock accounts for development stress testing."
    )
    parser.add_argument(
        "--inject",
        nargs="?",
        const=30000,
        type=int,
        default=None,
        help="Number of mock accounts to inject (default: 30000).",
    )
    parser.add_argument(
        "--clean",
        action="store_true",
        help="Flush dev/test accounts or wipe table.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Custom SQLite database destination path.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.clean:
        deleted, clean_time = clean_accounts(args.db_path)
        sys.stdout.write(f"Cleaned {deleted} accounts in {clean_time:.3f}s\n")

    inject_count = args.inject
    if inject_count is None and not args.clean:
        inject_count = 30000

    if inject_count is not None and inject_count > 0:
        inserted, inject_time = seed_accounts(args.db_path, count=inject_count)
        sys.stdout.write(f"Injected {inserted} mock accounts in {inject_time:.3f}s\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
