"""Validation rules for authenticated Microsoft session cookies."""

from xbox_manager.core.exceptions import AuthenticationError

PRIMARY_AUTH_COOKIES = frozenset({".ASPXAUTH", "WLSSC", "MSPAuth"})
ANCILLARY_COOKIES = frozenset({"MSPOK", "MSPRequ", "uaid", "OParams"})


class CookieAuthenticityGate:
    @staticmethod
    def is_authenticated_session(cookies: dict[str, str]) -> bool:
        return any(cookie_name in cookies for cookie_name in PRIMARY_AUTH_COOKIES)

    @staticmethod
    def validate_session_cookies(cookies: dict[str, str]) -> None:
        if not CookieAuthenticityGate.is_authenticated_session(cookies):
            raise AuthenticationError("Bộ cookie thu hoạch không chứa khóa phiên xác thực hợp lệ.")
