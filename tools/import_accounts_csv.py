"""Fast CSV and combo-list account importer for testing and bulk seeding."""

import argparse
import sys
import time
from pathlib import Path

from xbox_manager.core.entities import AccountBatchItemDTO
from xbox_manager.infrastructure.db.connection import (
    create_connection,
    get_default_database_path,
)
from xbox_manager.infrastructure.db.migrations import initialize_database
from xbox_manager.infrastructure.db.sqlite_account_repo import SqliteAccountRepository
from xbox_manager.infrastructure.security.dpapi_store import (
    DevFallbackSecretStore,
    get_default_secret_store,
)
from xbox_manager.services.account_service import AccountService


def parse_line(line: str) -> tuple[str, str] | None:
    stripped = line.strip()
    if not stripped:
        return None
    delimiters = [(stripped.find(delimiter), delimiter) for delimiter in (":", ",", "\t", ";")]
    valid_delimiters = [(idx, delimiter) for idx, delimiter in delimiters if idx >= 0]
    if not valid_delimiters:
        return None
    delimiter_index, delimiter = min(valid_delimiters)
    identifier = stripped[:delimiter_index].strip().strip('"').strip("'")
    password = stripped[delimiter_index + len(delimiter) :].strip().strip('"').strip("'")
    if not identifier:
        return None
    return identifier, password


def is_header_line(line: str) -> bool:
    lowered = line.strip().lower()
    return (
        lowered.startswith("email")
        or lowered.startswith("identifier")
        or lowered.startswith("username")
        or lowered.startswith("account")
    )


def load_accounts_from_file(file_path: Path) -> list[AccountBatchItemDTO]:
    items: list[AccountBatchItemDTO] = []
    content = file_path.read_text(encoding="utf-8-sig")
    lines = content.splitlines()
    first_non_empty = True
    for line in lines:
        if not line.strip():
            continue
        if first_non_empty and is_header_line(line):
            first_non_empty = False
            continue
        first_non_empty = False
        parsed = parse_line(line)
        if parsed is not None:
            email, password = parsed
            items.append(AccountBatchItemDTO(identifier=email, password=password))
    return items


def run_import(
    file_path: Path,
    db_path: Path | None = None,
    batch_size: int = 2000,
    dev_store: bool = False,
    dry_run: bool = False,
) -> tuple[int, int, int, list[str], float]:
    start_time = time.perf_counter()
    items = load_accounts_from_file(file_path)
    total_parsed = len(items)
    if dry_run:
        elapsed = time.perf_counter() - start_time
        return total_parsed, total_parsed, 0, [], elapsed

    target_db = db_path or get_default_database_path()
    conn = create_connection(target_db)
    initialize_database(conn)
    repository = SqliteAccountRepository(conn)
    secret_store = DevFallbackSecretStore() if dev_store else get_default_secret_store()
    service = AccountService(repository, secret_store)

    total_inserted = 0
    total_duplicates = 0
    all_errors: list[str] = []

    for i in range(0, len(items), batch_size):
        chunk = items[i : i + batch_size]
        inserted, duplicates, errors = service.import_accounts_bulk(chunk)
        total_inserted += inserted
        total_duplicates += duplicates
        all_errors.extend(errors)

    conn.close()
    elapsed = time.perf_counter() - start_time
    return total_parsed, total_inserted, total_duplicates, all_errors, elapsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fast bulk importer for accounts via CSV or email:password combos."
    )
    parser.add_argument("csv_file", nargs="?", type=Path, help="Path to CSV or combo text file.")
    parser.add_argument("--csv", type=Path, dest="csv_option", help="Alternative path to CSV file.")
    parser.add_argument("--db-path", type=Path, help="Custom SQLite database destination path.")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=2000,
        help="Batch chunk size for database inserts (default: 2000).",
    )
    parser.add_argument(
        "--dev-store",
        action="store_true",
        help="Use DevFallbackSecretStore for development/testing.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse input file and measure parsing without writing to database.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    target_file = args.csv_file or args.csv_option
    if target_file is None:
        parser.print_help()
        return 1
    if not target_file.exists():
        sys.stderr.write(f"Error: file not found at {target_file}\n")
        return 1

    parsed, inserted, duplicates, errors, elapsed = run_import(
        file_path=target_file,
        db_path=args.db_path,
        batch_size=args.batch_size,
        dev_store=args.dev_store,
        dry_run=args.dry_run,
    )

    throughput = parsed / max(elapsed, 0.0001)
    sys.stdout.write("=" * 60 + "\n")
    sys.stdout.write("XBOX ACCOUNT MANAGER - FAST CSV IMPORT SUMMARY\n")
    sys.stdout.write("=" * 60 + "\n")
    sys.stdout.write(f"Source file:       {target_file}\n")
    sys.stdout.write(f"Total lines read:  {parsed}\n")
    sys.stdout.write(f"Accounts inserted: {inserted}\n")
    sys.stdout.write(f"Duplicates skipped:{duplicates}\n")
    sys.stdout.write(f"Validation errors: {len(errors)}\n")
    sys.stdout.write(f"Execution time:    {elapsed:.3f} seconds\n")
    sys.stdout.write(f"Throughput:        {throughput:.1f} accounts/sec\n")
    sys.stdout.write("=" * 60 + "\n")

    if errors:
        sys.stdout.write("Sample validation errors (up to 5):\n")
        for err in errors[:5]:
            sys.stdout.write(f"  - {err}\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
