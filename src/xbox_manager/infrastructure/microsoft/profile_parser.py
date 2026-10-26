"""Offline parser for Microsoft JWT authentication profiles."""

import base64
import json
from dataclasses import dataclass
from typing import Any


@dataclass(slots=True)
class MicrosoftProfileData:
    name: str | None = None
    given_name: str | None = None
    family_name: str | None = None
    email: str | None = None
    country: str | None = None
    birthdate: str | None = None
    puid: str | None = None
    age_group: int | None = None


def _clean_str(value: Any) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None
    return None


def _clean_country(value: Any) -> str | None:
    cleaned = _clean_str(value)
    if cleaned is not None:
        normalized = cleaned.upper()
        if len(normalized) == 2 and normalized.isalpha():
            return normalized
    return None


def _clean_age_group(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def extract_profile_from_jwt(jwt_token: Any) -> MicrosoftProfileData | None:
    """Decode and extract Microsoft profile claims from a JWT token."""
    if not isinstance(jwt_token, str):
        return None
    parts = jwt_token.strip().split(".")
    if len(parts) < 2:
        return None
    payload_segment = parts[1]
    if not payload_segment:
        return None
    try:
        padding_needed = (-len(payload_segment)) % 4
        padded_payload = payload_segment + ("=" * padding_needed)
        decoded_bytes = base64.urlsafe_b64decode(padded_payload.encode("ascii"))
        decoded_json: Any = json.loads(decoded_bytes.decode("utf-8"))
        if not isinstance(decoded_json, dict):
            return None
        email = _clean_str(decoded_json.get("preferred_username")) or _clean_str(
            decoded_json.get("email")
        )
        return MicrosoftProfileData(
            name=_clean_str(decoded_json.get("name")),
            given_name=_clean_str(decoded_json.get("given_name")),
            family_name=_clean_str(decoded_json.get("family_name")),
            email=email,
            country=_clean_country(decoded_json.get("ctry")),
            birthdate=_clean_str(decoded_json.get("birthdate")),
            puid=_clean_str(decoded_json.get("puid")),
            age_group=_clean_age_group(decoded_json.get("ageGroup")),
        )
    except Exception:
        return None
