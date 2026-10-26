"""Unit tests for the fast account CSV importer tool."""

import sqlite3
from pathlib import Path

import pytest

from tools.import_accounts_csv import (
    build_parser,
    is_header_line,
    load_accounts_from_file,
    main,
    parse_line,
    run_import,
)


@pytest.mark.unit
class TestImportAccountsCsvTool:
    """Verify parsing heuristics, batch execution, and CLI invocation."""

    def test_parse_line_variations(self) -> None:
        assert parse_line("") is None
        assert parse_line("   ") is None
        assert parse_line("no_delimiter_here") is None
        assert parse_line("user@example.com:password123") == (
            "user@example.com",
            "password123",
        )
        assert parse_line("user@example.com,password123") == (
            "user@example.com",
            "password123",
        )
        assert parse_line("user@example.com\tpassword123") == (
            "user@example.com",
            "password123",
        )
        assert parse_line("user@example.com;password123") == (
            "user@example.com",
            "password123",
        )
        assert parse_line(' "quoted@example.com" , "secret_pass" ') == (
            "quoted@example.com",
            "secret_pass",
        )

    def test_is_header_line_detection(self) -> None:
        assert is_header_line("email,password") is True
        assert is_header_line("Email:Password") is True
        assert is_header_line("identifier,password,display_name") is True
        assert is_header_line("username:pass") is True
        assert is_header_line("account:pass") is True
        assert is_header_line("real.user@outlook.com:Pass123") is False

    def test_load_accounts_from_file(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "accounts.csv"
        csv_file.write_text(
            "email,password\n"
            "alpha@outlook.com:Pass!1\n"
            "\n"
            "beta@outlook.com,Pass!2\n"
            "gamma@outlook.com\tPass!3\n",
            encoding="utf-8",
        )

        items = load_accounts_from_file(csv_file)
        assert len(items) == 3
        assert items[0].identifier == "alpha@outlook.com"
        assert items[0].password == "Pass!1"
        assert items[1].identifier == "beta@outlook.com"
        assert items[1].password == "Pass!2"
        assert items[2].identifier == "gamma@outlook.com"
        assert items[2].password == "Pass!3"

    def test_run_import_dry_run(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "accounts.txt"
        csv_file.write_text("one@outlook.com:Pass1\ntwo@outlook.com:Pass2\n", encoding="utf-8")

        parsed, inserted, duplicates, errors, elapsed = run_import(
            file_path=csv_file,
            dry_run=True,
        )
        assert parsed == 2
        assert inserted == 2
        assert duplicates == 0
        assert errors == []
        assert elapsed >= 0.0

    def test_run_import_into_sqlite(self, tmp_path: Path) -> None:
        csv_file = tmp_path / "import.txt"
        csv_file.write_text(
            "first@outlook.com:Secret1!\n"
            "second@outlook.com,Secret2!\n"
            "first@outlook.com:Secret1!\n"
            "invalid-row\n",
            encoding="utf-8",
        )
        db_path = tmp_path / "test.db"

        parsed, inserted, duplicates, errors, elapsed = run_import(
            file_path=csv_file,
            db_path=db_path,
            batch_size=10,
            dev_store=True,
            dry_run=False,
        )

        assert parsed == 3
        assert inserted == 2
        assert duplicates == 1
        assert errors == []
        assert elapsed >= 0.0

        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM accounts;")
        count = cursor.fetchone()[0]
        cursor.close()
        conn.close()

        assert count == 2

    def test_main_cli_success(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        csv_file = tmp_path / "cli.csv"
        csv_file.write_text("cli.user@outlook.com:CliPass!123\n", encoding="utf-8")
        db_path = tmp_path / "cli.db"

        test_args = [
            "tools/import_accounts_csv.py",
            str(csv_file),
            "--db-path",
            str(db_path),
            "--dev-store",
        ]
        monkeypatch.setattr("sys.argv", test_args)

        exit_code = main()
        assert exit_code == 0

    def test_main_cli_missing_file_returns_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        missing_file = tmp_path / "nonexistent.csv"
        test_args = ["tools/import_accounts_csv.py", str(missing_file)]
        monkeypatch.setattr("sys.argv", test_args)

        exit_code = main()
        assert exit_code == 1

    def test_main_cli_without_args_prints_help(self, monkeypatch: pytest.MonkeyPatch) -> None:
        test_args = ["tools/import_accounts_csv.py"]
        monkeypatch.setattr("sys.argv", test_args)

        exit_code = main()
        assert exit_code == 1

    def test_parser_options(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["--csv", "test.csv", "--batch-size", "500", "--dry-run"])
        assert str(args.csv_option) == "test.csv"
        assert args.batch_size == 500
        assert args.dry_run is True
