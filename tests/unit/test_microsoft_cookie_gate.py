"""Unit tests for the Microsoft cookie authenticity gate."""

import pytest

from xbox_manager.core.exceptions import AuthenticationError
from xbox_manager.infrastructure.microsoft.cookie_gate import (
    ANCILLARY_COOKIES,
    PRIMARY_AUTH_COOKIES,
    CookieAuthenticityGate,
)


@pytest.mark.unit
class TestPrimaryCookieAcceptance:
    """Verify any single primary session cookie proves authentication."""

    @pytest.mark.parametrize("primary_cookie", sorted(PRIMARY_AUTH_COOKIES))
    def test_primary_cookie_alone_is_authenticated(self, primary_cookie: str) -> None:
        assert CookieAuthenticityGate.is_authenticated_session({primary_cookie: "value"}) is True

    @pytest.mark.parametrize("primary_cookie", sorted(PRIMARY_AUTH_COOKIES))
    def test_primary_cookie_with_ancillary_cookies_is_authenticated(
        self, primary_cookie: str
    ) -> None:
        cookies = {"MSPOK": "ok", "MSPRequ": "requ", "uaid": "uaid", primary_cookie: "value"}

        assert CookieAuthenticityGate.is_authenticated_session(cookies) is True

    def test_all_primary_cookies_are_authenticated(self) -> None:
        cookies = dict.fromkeys(PRIMARY_AUTH_COOKIES, "value")

        assert CookieAuthenticityGate.is_authenticated_session(cookies) is True


@pytest.mark.unit
class TestAncillaryCookieRejection:
    """Verify cookies from the unauthenticated landing page never pass the gate."""

    @pytest.mark.parametrize("ancillary_cookie", sorted(ANCILLARY_COOKIES))
    def test_ancillary_cookie_alone_is_rejected(self, ancillary_cookie: str) -> None:
        assert CookieAuthenticityGate.is_authenticated_session({ancillary_cookie: "value"}) is False

    def test_all_ancillary_cookies_together_are_rejected(self) -> None:
        cookies = dict.fromkeys(ANCILLARY_COOKIES, "value")

        assert CookieAuthenticityGate.is_authenticated_session(cookies) is False

    def test_mspok_from_landing_page_is_not_authenticated(self) -> None:
        assert (
            CookieAuthenticityGate.is_authenticated_session({"MSPOK": "ok", "uaid": "123"}) is False
        )

    def test_empty_cookie_mapping_is_rejected(self) -> None:
        assert CookieAuthenticityGate.is_authenticated_session({}) is False


@pytest.mark.unit
class TestSessionCookieValidation:
    """Verify validation raises a domain error when no primary cookie is present."""

    @pytest.mark.parametrize("primary_cookie", sorted(PRIMARY_AUTH_COOKIES))
    def test_validate_accepts_primary_cookies(self, primary_cookie: str) -> None:
        CookieAuthenticityGate.validate_session_cookies({primary_cookie: "value"})

    @pytest.mark.parametrize("ancillary_cookie", sorted(ANCILLARY_COOKIES))
    def test_validate_rejects_ancillary_cookies(self, ancillary_cookie: str) -> None:
        with pytest.raises(AuthenticationError, match="khóa phiên xác thực hợp lệ"):
            CookieAuthenticityGate.validate_session_cookies({ancillary_cookie: "value"})

    def test_validate_rejects_empty_cookie_mapping(self) -> None:
        with pytest.raises(AuthenticationError, match="Bộ cookie thu hoạch"):
            CookieAuthenticityGate.validate_session_cookies({})
