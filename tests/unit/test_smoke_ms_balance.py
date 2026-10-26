"""Command-line argument tests for the Microsoft smoke runner."""

import asyncio
import sys
from pathlib import Path

import pytest

from tools import smoke_ms_balance as smoke
from xbox_manager.core.entities import Account
from xbox_manager.core.value_objects import BalanceSource


class FakeTransport:
    """Transport double that only tracks cleanup."""

    def __init__(self) -> None:
        self.closed = False

    async def close(self) -> None:
        """Mark the transport as closed."""
        self.closed = True


class FakeAdapter:
    """Adapter double returning a deterministic balance without network access."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.args = args
        self.kwargs = kwargs
        self.closed = False

    async def fetch_balance(
        self, account: Account
    ) -> tuple[float | None, str | None, BalanceSource]:
        """Return a fixed stored value for the supplied account."""
        assert account.identifier == "gamer@outlook.com"
        return (1.25, "USD", BalanceSource.REVERSE_MS_LOGIN_INTERNAL_API)

    async def close(self) -> None:
        self.closed = True


def _run_smoke(monkeypatch: pytest.MonkeyPatch, extra_arguments: list[str]) -> list[bool]:
    created_headless: list[bool] = []

    class RecordingHarvester:
        def __init__(self, headless: bool = True) -> None:
            created_headless.append(headless)
            self.closed = False

        async def harvest_session(self, _identifier: str, _password: str) -> dict[str, str]:
            """Return a minimal harvested cookie jar."""
            return {".ASPXAUTH": "aspx"}

        async def close(self) -> None:
            """Mark the harvester as closed."""
            self.closed = True

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "smoke_ms_balance.py",
            "--dev-store",
            "--email",
            "gamer@outlook.com",
            "--password",
            "Secret!234",
            *extra_arguments,
        ],
    )
    monkeypatch.setattr(smoke, "PatchrightSessionHarvester", RecordingHarvester)
    monkeypatch.setattr(smoke, "CurlCffiTransport", FakeTransport)
    monkeypatch.setattr(smoke, "MicrosoftBalanceAdapter", FakeAdapter)

    assert asyncio.run(smoke.run()) == 0
    return created_headless


@pytest.mark.unit
def test_dev_store_flag_is_available(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["smoke_ms_balance.py", "--dev-store"])

    arguments = smoke.parse_arguments()

    assert arguments.dev_store is True


@pytest.mark.unit
def test_harvest_flag_uses_patchright_harvester(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["smoke_ms_balance.py", "--harvest"])

    arguments = smoke.parse_arguments()

    assert arguments.harvest is True


@pytest.mark.unit
def test_harvest_flag_defaults_to_fast_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "argv", ["smoke_ms_balance.py"])

    arguments = smoke.parse_arguments()

    assert arguments.harvest is False


@pytest.mark.unit
def test_session_and_jitter_flags_are_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "smoke_ms_balance.py",
            "--email",
            "gamer@outlook.com",
            "--no-jitter",
            "--save-session",
            "session.bin",
            "--load-session",
            "cached.bin",
        ],
    )

    arguments = smoke.parse_arguments()

    assert arguments.email == "gamer@outlook.com"
    assert arguments.no_jitter is True
    assert arguments.save_session == Path("session.bin")
    assert arguments.load_session == Path("cached.bin")


@pytest.mark.unit
def test_headed_flag_runs_harvester_visibly(monkeypatch: pytest.MonkeyPatch) -> None:
    created_headless = _run_smoke(monkeypatch, ["--harvest", "--headed"])

    assert created_headless == [False]


@pytest.mark.unit
def test_missing_headed_flag_runs_harvester_headless(monkeypatch: pytest.MonkeyPatch) -> None:
    created_headless = _run_smoke(monkeypatch, ["--harvest"])

    assert created_headless == [True]


@pytest.mark.unit
def test_no_harvest_flag_skips_harvester_construction(monkeypatch: pytest.MonkeyPatch) -> None:
    created_headless = _run_smoke(monkeypatch, [])

    assert created_headless == []


@pytest.mark.unit
def test_smoke_flow_audit_and_adapter_close(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _run_smoke(monkeypatch, [])
    captured = capsys.readouterr().out
    assert "[FLOW AUDIT] Fast Path Auth:" in captured
    assert "[FLOW AUDIT] JWT Profile Extraction:" in captured
    assert "[FLOW AUDIT] Fallback Address API:" in captured
    assert "[FLOW AUDIT] Balance API:" in captured
    assert "[FLOW AUDIT] Transport Closed: YES" in captured
