"""Serializable Microsoft authentication session data."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Self

from xbox_manager.infrastructure.microsoft.cookie_gate import CookieAuthenticityGate


@dataclass(slots=True)
class MicrosoftSessionData:
    cookies: dict[str, str] = field(default_factory=dict)
    pifd_token: str | None = None
    pifd_expires_at: str | None = None
    country_code: str | None = None

    def has_authenticated_cookies(self) -> bool:
        return CookieAuthenticityGate.is_authenticated_session(self.cookies)

    def serialize(self) -> bytes:
        payload = {
            "cookies": self.cookies,
            "pifd_token": self.pifd_token,
            "pifd_expires_at": self.pifd_expires_at,
            "country_code": self.country_code,
        }
        return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")

    @classmethod
    def deserialize(cls, payload: bytes) -> Self:
        decoded: Any = json.loads(payload.decode("utf-8"))
        if not isinstance(decoded, dict):
            raise ValueError("Microsoft session payload must be an object.")
        cookies = decoded.get("cookies", {})
        if not isinstance(cookies, dict) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in cookies.items()
        ):
            raise ValueError("Microsoft session cookies have an invalid shape.")
        token = decoded.get("pifd_token")
        expiry = decoded.get("pifd_expires_at")
        country = decoded.get("country_code")
        if any(
            value is not None and not isinstance(value, str) for value in (token, expiry, country)
        ):
            raise ValueError("Microsoft session metadata has an invalid shape.")
        return cls(dict(cookies), token, expiry, country)

    def token_is_valid(self, minimum_remaining_seconds: int = 300) -> bool:
        if self.pifd_token is None or self.pifd_expires_at is None:
            return False
        try:
            return (
                datetime.fromisoformat(self.pifd_expires_at).astimezone(UTC).timestamp()
                - datetime.now().astimezone().timestamp()
            ) > minimum_remaining_seconds
        except ValueError:
            return False
