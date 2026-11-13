"""Performance benchmark for parsing 30.000 raw credential lines."""

import statistics
import time
from pathlib import Path

import pytest

from xbox_manager.services.credential_line_parser import CredentialLineParser

ACCOUNT_COUNT = 30_000
TARGET_MILLISECONDS = 1_500.0
DATA_PATH = Path(__file__).with_name("data") / "credential_lines_30000.txt"


@pytest.mark.perf
def test_parse_30000_raw_lines_reports_elapsed_time() -> None:
    """Measure parser-only time for the fixed 30.000-line synthetic dataset."""
    raw_lines = DATA_PATH.read_text(encoding="utf-8").splitlines()
    assert len(raw_lines) == ACCOUNT_COUNT

    parser = CredentialLineParser()
    samples: list[float] = []
    for _ in range(5):
        started_at = time.perf_counter()
        parsed_rows = [parser.parse_extended(line) for line in raw_lines]
        samples.append((time.perf_counter() - started_at) * 1000.0)
        assert len(parsed_rows) == ACCOUNT_COUNT
        assert all(row is not None for row in parsed_rows)

    median_milliseconds = statistics.median(samples)
    status = "PASS" if median_milliseconds < TARGET_MILLISECONDS else "OVER TARGET"
    print(
        f"Parsed {ACCOUNT_COUNT:,} lines in {median_milliseconds:.2f}ms "
        f"(target: <{TARGET_MILLISECONDS:.0f}ms, {status})"
    )
