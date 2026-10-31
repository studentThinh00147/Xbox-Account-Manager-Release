"""Unit tests for the dev mock account seeder and cleaner tool."""

import sqlite3
from pathlib import Path

import pytest

from tools.seed_dev_accounts import (
    build_parser,
    clean_accounts,
    main,
    seed_accounts,
)


@pytest.mark.unit
class TestSeedDevAccounts:
    """Verify mock accounts generation, batch injection, cleanup, and CLI options."""

    def test_seed_and_clean_lifecycle(self, tmp_path: Path) -> None:
        db_path = tmp_path / "seed_test.db"
        inserted, inject_time = seed_accounts(db_path, count=50)
        assert inserted == 50
        assert inject_time >= 0.0

        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM accounts;")
        count = cursor.fetchone()[0]
        cursor.execute(
            "SELECT identifier, country, balance_amount, balance_currency FROM accounts LIMIT 5;"
        )
        rows = cursor.fetchall()
        cursor.close()
        conn.close()

        assert count == 50
        assert len(rows) == 5
        assert all(row[0].startswith("dev_mock_") for row in rows)

        deleted, clean_time = clean_accounts(db_path)
        assert deleted == 50
        assert clean_time >= 0.0

        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM accounts;")
        count_after = cursor.fetchone()[0]
        cursor.close()
        conn.close()

        assert count_after == 0

    def test_build_parser_defaults(self) -> None:
        parser = build_parser()
        args = parser.parse_args([])
        assert args.inject is None
        assert args.clean is False
        assert args.db_path is None

    def test_build_parser_with_flags(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--inject", "1000", "--clean", "--db-path", "custom.db"])
        assert args.inject == 1000
        assert args.clean is True
        assert args.db_path == Path("custom.db")

    def test_build_parser_inject_without_value(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--inject"])
        assert args.inject == 30000

    def test_main_cli_execution(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        db_path = tmp_path / "cli_seed.db"
        test_args = [
            "tools/seed_dev_accounts.py",
            "--inject",
            "20",
            "--db-path",
            str(db_path),
        ]
        monkeypatch.setattr("sys.argv", test_args)
        assert main() == 0

        conn = sqlite3.connect(str(db_path))
        count = conn.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
        conn.close()
        assert count == 20

        clean_args = [
            "tools/seed_dev_accounts.py",
            "--clean",
            "--db-path",
            str(db_path),
        ]
        monkeypatch.setattr("sys.argv", clean_args)
        assert main() == 0

        conn = sqlite3.connect(str(db_path))
        count_clean = conn.execute("SELECT COUNT(*) FROM accounts;").fetchone()[0]
        conn.close()
        assert count_clean == 0
