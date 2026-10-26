"""Unit tests for Microsoft JWT profile parser."""

import base64
import json
from typing import Any

import pytest

from xbox_manager.infrastructure.microsoft.profile_parser import (
    MicrosoftProfileData,
    extract_profile_from_jwt,
)

REAL_SAMPLE_JWT = (
    "eyJ0eXAiOiJKV1QiLCJhbGciOiJSUzI1NiIsImtpZCI6Ik1ZTDRZdUJkdHFUcnowV2R4a2w3X1hEVkpmRSJ9."
    "eyJ2ZXIiOiIyLjAiLCJpc3MiOiJodHRwczovL2xvZ2luLm1pY3Jvc29mdG9ubGluZS5jb20vOTE4ODA0MGQtNmM"
    "2Ny00YzViLWIxMTItMzZhMzA0YjY2ZGFkL3YyLjAiLCJzdWIiOiJBQUFBQUFBQUFBQUFBQUFBQUFBQUFJVlp6bE"
    "83TmFENjk0Z3IxeFZIeGRjIiwiYXVkIjoiODFmZWFjZWQtNWRkZC00MWU3LThiZWYtM2UyMGEyNjg5YmI3IiwiZ"
    "XhwIjoxNzkzMDg2MDg3LCJpYXQiOjE3OTI5OTkzODcsIm5iZiI6MTc5Mjk5OTM4NywibmFtZSI6IkxhcmFpbmUg"
    "TGFkZCIsInByZWZlcnJlZF91c2VybmFtZSI6ImxhcmFpbmVsYWRkNzU2NTBAb3V0bG9vay5jb20iLCJvaWQiOiI"
    "wMDAwMDAwMC0wMDAwLTAwMDAtOWU2NC0wNGE0ZTgwYWJiMDkiLCJlbWFpbCI6IkxhcmFpbmVMYWRkNzU2NTBAb3"
    "V0bG9vay5jb20iLCJ0aWQiOiI5MTg4MDQwZC02YzY3LTRjNWItYjExMi0zNmEzMDRiNjZkYWQiLCJsb2dpbl9oa"
    "W50IjoiTSRFanQ0bk9PWWQzTGlncTY3aC01eUNzbmtKQllsWnVhbDVpU21wSmlibXBrYU9PU1hsdVRrNTJmckpl"
    "Zm5TbHhlOTNiNXJfOUF3QWdBUW9RWU5BIiwiZmFtaWx5X25hbWUiOiJMYWRkIiwiZ2l2ZW5fbmFtZSI6IkxhcmF"
    "pbmUiLCJjdHJ5IjoiVVMiLCJ4bXNfcGwiOiJFTi1VUyIsImJpcnRoZGF0ZSI6IjIwMDMtMDUtMDUiLCJ4bXNfaX"
    "NmY3NjaGlsZCI6ImZhbHNlIiwieG1zX2FndnMiOi0xLCJwdWlkIjoiMDAwMzdGRkZCNjlFMzJGRiIsImFnZUdyb"
    "3VwIjozLCJpZHR5cCI6InVzZXIiLCJ4bXNfaWRyZWwiOiIzIDIiLCJhaW8iOiJEcldOVFFoWWZRSzlVR0pyYjBv"
    "R2Q3RU5tVmY4QkZ6RktyIW9RSUF6UHNSKm9uT2Z0SWk4NFNBWVFwYU9takhlIWNVeXF2ZkIyRXZHS1NzZEh4UmJ"
    "KQVVvZDkwbWl1QUU4KmNEbThyYkZaWDVVV3h3ZmJDeFlkZlQ0NWYzQkpUQWR0cWlXT3FLNjZGMmQxVXcyOXlPR0"
    "ZtZThmNTZFM2V5anA1Vmtvc1dLZ0JPIn0."
    "s9zHw3kfTYVzo0dRF9CYAIEmVaT9pSAPRdoEPYux6AmmImT7x5tWEl1tTvgA2UKbIcRDlp310J-OjLKN_-KDzJ6"
    "D6KNqFc4oSxDljKT-ZZBDtvLmnhoxRjmig_7MYEb3RfRxhM2BVRs7hvsOkqDmSWPXTQO7P13HbSAy4cFHsE1Nbw"
    "6mFP9vODC5jSh5AfFH5n4tsZGAlZBz7F-htfQXhlql2-NZ62QrrFanjDS3jxuZo-XXPiY-CbIMxzncVXE_PhrZx"
    "T1IspinR7StRfJajU5b9nkJlkjQlRa82F3S8JuxkSx9cDrdFVsidtCpxH_dTTp48u3uayoa9S8idsba6g"
)


def _encode_jwt(payload: dict[str, Any], header: dict[str, Any] | None = None) -> str:
    h = header or {"alg": "RS256", "typ": "JWT"}
    header_b64 = base64.urlsafe_b64encode(json.dumps(h).encode("utf-8")).rstrip(b"=").decode()
    payload_b64 = (
        base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).rstrip(b"=").decode()
    )
    return f"{header_b64}.{payload_b64}.fake_signature"


@pytest.mark.unit
class TestMicrosoftProfileParserRealSample:
    """Verify profile extraction against the actual wire sample from personal-info.txt."""

    def test_parses_real_wire_jwt(self) -> None:
        profile = extract_profile_from_jwt(REAL_SAMPLE_JWT)

        assert profile is not None
        assert profile.name == "Laraine Ladd"
        assert profile.given_name == "Laraine"
        assert profile.family_name == "Ladd"
        assert profile.email == "laraineladd75650@outlook.com"
        assert profile.country == "US"
        assert profile.birthdate == "2003-05-05"
        assert profile.puid == "00037FFFB69E32FF"
        assert profile.age_group == 3


@pytest.mark.unit
class TestMicrosoftProfileParserPaddingEdgeCases:
    """Verify base64url padding behavior across 0, 1, 2, and 3 missing padding characters."""

    @pytest.mark.parametrize(
        ("payload_dict", "expected_email"),
        [
            ({"preferred_username": "a@x.com"}, "a@x.com"),
            ({"preferred_username": "ab@x.com"}, "ab@x.com"),
            ({"preferred_username": "abc@x.com"}, "abc@x.com"),
            ({"preferred_username": "abcd@x.com"}, "abcd@x.com"),
        ],
    )
    def test_handles_variable_length_unpadded_payloads(
        self, payload_dict: dict[str, Any], expected_email: str
    ) -> None:
        raw_token = _encode_jwt(payload_dict)
        profile = extract_profile_from_jwt(raw_token)

        assert profile is not None
        assert profile.email == expected_email

    def test_handles_explicitly_padded_payload_segment(self) -> None:
        payload_bytes = json.dumps({"preferred_username": "pad@test.com"}).encode("utf-8")
        padded_b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii")
        token = f"eyJhbGciOiJSUzI1NiJ9.{padded_b64}.signature"

        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile.email == "pad@test.com"


@pytest.mark.unit
class TestMicrosoftProfileParserInvalidInputs:
    """Verify parser robustness against malformed tokens and hostile inputs."""

    @pytest.mark.parametrize(
        "invalid_token",
        [
            "",
            "   ",
            "not-a-token",
            "single.dot",
            ".empty_header.sig",
            "header..sig",
            "...",
            "header.invalid_base64_special_chars.sig",
        ],
    )
    def test_returns_none_for_malformed_tokens(self, invalid_token: str) -> None:
        assert extract_profile_from_jwt(invalid_token) is None

    def test_returns_none_for_non_string_input(self) -> None:
        non_str_none: Any = None
        non_str_int: Any = 12345
        non_str_list: Any = ["token"]
        assert extract_profile_from_jwt(non_str_none) is None
        assert extract_profile_from_jwt(non_str_int) is None
        assert extract_profile_from_jwt(non_str_list) is None

    def test_returns_none_when_payload_is_not_valid_json(self) -> None:
        non_json_b64 = base64.urlsafe_b64encode(b"not valid json").decode("ascii")
        token = f"eyJhbGciOiJSUzI1NiJ9.{non_json_b64}.sig"

        assert extract_profile_from_jwt(token) is None

    def test_returns_none_when_payload_is_json_array_instead_of_dict(self) -> None:
        array_b64 = base64.urlsafe_b64encode(b"[1, 2, 3]").decode("ascii")
        token = f"eyJhbGciOiJSUzI1NiJ9.{array_b64}.sig"

        assert extract_profile_from_jwt(token) is None

    def test_returns_none_when_payload_is_json_scalar(self) -> None:
        scalar_b64 = base64.urlsafe_b64encode(b'"just a string"').decode("ascii")
        token = f"eyJhbGciOiJSUzI1NiJ9.{scalar_b64}.sig"

        assert extract_profile_from_jwt(token) is None


@pytest.mark.unit
class TestMicrosoftProfileParserClaimHandling:
    """Verify specific claim extraction, fallback, and validation rules."""

    def test_falls_back_to_email_when_preferred_username_is_absent(self) -> None:
        token = _encode_jwt({"email": "fallback@domain.com"})
        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile.email == "fallback@domain.com"

    def test_prefers_preferred_username_over_email(self) -> None:
        token = _encode_jwt(
            {
                "preferred_username": "preferred@domain.com",
                "email": "secondary@domain.com",
            }
        )
        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile.email == "preferred@domain.com"

    @pytest.mark.parametrize(
        ("raw_country", "expected_country"),
        [
            ("us", "US"),
            ("US", "US"),
            (" vn ", "VN"),
            ("USA", None),
            ("12", None),
            ("", None),
            (None, None),
            (123, None),
        ],
    )
    def test_normalizes_country_code(self, raw_country: Any, expected_country: str | None) -> None:
        token = _encode_jwt({"ctry": raw_country})
        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile.country == expected_country

    @pytest.mark.parametrize(
        ("raw_age", "expected_age"),
        [
            (3, 3),
            (0, 0),
            ("3", 3),
            (" 2 ", 2),
            ("invalid", None),
            (True, None),
            (False, None),
            (None, None),
        ],
    )
    def test_normalizes_age_group(self, raw_age: Any, expected_age: int | None) -> None:
        token = _encode_jwt({"ageGroup": raw_age})
        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile.age_group == expected_age

    def test_handles_empty_or_whitespace_string_claims(self) -> None:
        token = _encode_jwt(
            {
                "name": "   ",
                "given_name": "",
                "family_name": "  Ladd  ",
                "puid": "   ",
                "birthdate": "2000-01-01",
            }
        )
        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile.name is None
        assert profile.given_name is None
        assert profile.family_name == "Ladd"
        assert profile.puid is None
        assert profile.birthdate == "2000-01-01"

    def test_defaults_to_none_when_all_claims_missing(self) -> None:
        token = _encode_jwt({})
        profile = extract_profile_from_jwt(token)

        assert profile is not None
        assert profile == MicrosoftProfileData()
