"""Unit tests for serializable Microsoft session data."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from xbox_manager.infrastructure.microsoft.session import MicrosoftSessionData


def _expiring_in(seconds: int) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat()


@pytest.mark.unit
class TestSessionSerialization:
    """Verify deterministic serialization and strict deserialization."""

    def test_serializes_empty_session(self) -> None:
        assert MicrosoftSessionData().serialize() == (
            b'{"cookies":{},"country_checked":false,"country_code":null,"pifd_expires_at":null,"pifd_token":null}'
        )

    def test_serializes_populated_session_with_sorted_keys(self) -> None:
        session = MicrosoftSessionData(
            cookies={"MSPAuth": "auth", ".ASPXAUTH": "aspx"},
            pifd_token="PIFD.token",
            pifd_expires_at="2026-10-23T00:00:00+00:00",
            country_code="VN",
            country_checked=True,
        )

        payload = session.serialize()

        assert payload == (
            b'{"cookies":{".ASPXAUTH":"aspx","MSPAuth":"auth"},'
            b'"country_checked":true,"country_code":"VN",'
            b'"pifd_expires_at":"2026-10-23T00:00:00+00:00",'
            b'"pifd_token":"PIFD.token"}'
        )
        assert json.loads(payload)["cookies"][".ASPXAUTH"] == "aspx"

    def test_round_trip_preserves_every_field(self) -> None:
        original = MicrosoftSessionData(
            cookies={"MSPOK": "ok", "WLSSC": "w"},
            pifd_token="PIFD.roundtrip",
            pifd_expires_at="2026-10-23T00:00:00+00:00",
            country_code="US",
            country_checked=True,
        )

        restored = MicrosoftSessionData.deserialize(original.serialize())

        assert restored == original
        assert restored.cookies is not original.cookies

    def test_serialization_is_stable_across_calls(self) -> None:
        session = MicrosoftSessionData(cookies={"b": "2", "a": "1"})

        assert session.serialize() == session.serialize()


@pytest.mark.unit
class TestSessionDeserialization:
    """Verify malformed payloads are rejected with ValueError."""

    def test_deserializes_empty_object_to_defaults(self) -> None:
        assert MicrosoftSessionData.deserialize(b"{}") == MicrosoftSessionData()

    def test_raises_on_invalid_json(self) -> None:
        with pytest.raises(json.JSONDecodeError):
            MicrosoftSessionData.deserialize(b"not-json")

    def test_raises_on_invalid_utf8(self) -> None:
        with pytest.raises(UnicodeDecodeError):
            MicrosoftSessionData.deserialize(b"\xff\xfe")

    def test_raises_when_payload_is_not_an_object(self) -> None:
        with pytest.raises(ValueError, match="must be an object"):
            MicrosoftSessionData.deserialize(b"[1, 2, 3]")

    def test_raises_when_cookies_are_not_a_mapping(self) -> None:
        with pytest.raises(ValueError, match="cookies"):
            MicrosoftSessionData.deserialize(b'{"cookies": ["a"]}')

    def test_raises_when_cookie_value_is_not_a_string(self) -> None:
        with pytest.raises(ValueError, match="cookies"):
            MicrosoftSessionData.deserialize(b'{"cookies": {"MSPAuth": 1}}')

    def test_raises_when_cookies_are_a_plain_string(self) -> None:
        with pytest.raises(ValueError, match="cookies"):
            MicrosoftSessionData.deserialize(b'{"cookies": "MSPAuth=value"}')

    @pytest.mark.parametrize("field", ["pifd_token", "pifd_expires_at", "country_code"])
    def test_raises_when_metadata_is_not_a_string(self, field: str) -> None:
        with pytest.raises(ValueError, match="metadata"):
            MicrosoftSessionData.deserialize(json.dumps({field: 123}).encode())

    def test_raises_when_country_checked_is_not_a_bool(self) -> None:
        with pytest.raises(ValueError, match="metadata"):
            MicrosoftSessionData.deserialize(json.dumps({"country_checked": 123}).encode())


@pytest.mark.unit
class TestSessionTokenValidity:
    """Verify the 5 minute safety margin used for fast-path token reuse."""

    def test_token_with_future_expiry_is_valid(self) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.a", pifd_expires_at=_expiring_in(3600))

        assert session.token_is_valid() is True

    def test_naive_future_expiry_is_valid(self) -> None:
        expiry = (datetime.now() + timedelta(hours=1)).isoformat()
        session = MicrosoftSessionData(pifd_token="PIFD.naive", pifd_expires_at=expiry)

        assert session.token_is_valid() is True

    def test_token_with_past_expiry_is_invalid(self) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.a", pifd_expires_at=_expiring_in(-1))

        assert session.token_is_valid() is False

    def test_token_within_safety_margin_is_invalid(self) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.a", pifd_expires_at=_expiring_in(120))

        assert session.token_is_valid() is False

    def test_custom_safety_margin_is_respected(self) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.a", pifd_expires_at=_expiring_in(3600))

        assert session.token_is_valid(minimum_remaining_seconds=7200) is False
        assert session.token_is_valid(minimum_remaining_seconds=60) is True

    def test_token_without_expiry_is_invalid(self) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.a")

        assert session.token_is_valid() is False

    def test_expiry_without_token_is_invalid(self) -> None:
        session = MicrosoftSessionData(pifd_expires_at=_expiring_in(3600))

        assert session.token_is_valid() is False

    def test_empty_session_is_invalid(self) -> None:
        assert MicrosoftSessionData().token_is_valid() is False

    def test_malformed_expiry_is_invalid(self) -> None:
        session = MicrosoftSessionData(pifd_token="PIFD.a", pifd_expires_at="tomorrow")

        assert session.token_is_valid() is False


@pytest.mark.unit
class TestSessionCookieAuthenticity:
    """Verify the session exposes the shared cookie authenticity gate."""

    @pytest.mark.parametrize("primary_cookie", [".ASPXAUTH", "WLSSC", "MSPAuth"])
    def test_primary_cookie_makes_session_authenticated(self, primary_cookie: str) -> None:
        session = MicrosoftSessionData(cookies={primary_cookie: "value", "MSPOK": "ok"})

        assert session.has_authenticated_cookies() is True

    @pytest.mark.parametrize("ancillary_cookie", ["MSPOK", "MSPRequ", "uaid", "OParams"])
    def test_ancillary_cookie_alone_is_not_authenticated(self, ancillary_cookie: str) -> None:
        session = MicrosoftSessionData(cookies={ancillary_cookie: "value"})

        assert session.has_authenticated_cookies() is False

    def test_empty_session_is_not_authenticated(self) -> None:
        assert MicrosoftSessionData().has_authenticated_cookies() is False

    def test_deserialized_session_preserves_cookie_authenticity(self) -> None:
        authenticated = MicrosoftSessionData.deserialize(
            MicrosoftSessionData(cookies={"WLSSC": "wls"}).serialize()
        )
        rejected = MicrosoftSessionData.deserialize(
            MicrosoftSessionData(cookies={"MSPOK": "ok"}).serialize()
        )

        assert authenticated.has_authenticated_cookies() is True
        assert rejected.has_authenticated_cookies() is False
