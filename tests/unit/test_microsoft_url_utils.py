"""Unit tests for the deterministic Microsoft URL classifier."""

import pytest

from xbox_manager.infrastructure.microsoft.url_utils import (
    MicrosoftUrlCategory,
    MicrosoftUrlClassifier,
)

LOGIN_START_URL = (
    "https://login.live.com/oauth20_authorize.srf"
    "?client_id=000000004C12AE6F"
    "&response_type=token"
    "&scope=service::user.auth.xboxlive.com::MBI_SSL"
    "&redirect_uri=https://login.live.com/oauth20_desktop.srf"
)
OAUTH_DESKTOP_URL = "https://login.live.com/oauth20_desktop.srf#access_token=PIFD.token"


@pytest.mark.unit
class TestUrlClassification:
    """Verify each Microsoft endpoint maps onto exactly one URL category."""

    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            (OAUTH_DESKTOP_URL, MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS),
            (
                "https://login.live.com/oauth20_desktop.srf/",
                MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS,
            ),
            (LOGIN_START_URL, MicrosoftUrlCategory.LOGIN_INTERMEDIATE),
            (
                "https://login.live.com/oauth20_authorize.srf?client_id=abc",
                MicrosoftUrlCategory.LOGIN_INTERMEDIATE,
            ),
            (
                "https://login.live.com/identity/confirm?ru=1",
                MicrosoftUrlCategory.ACCOUNT_RESTRICTED,
            ),
            ("https://login.live.com/abuse", MicrosoftUrlCategory.ACCOUNT_RESTRICTED),
            (
                "https://login.live.com/serviceabuse?ru=1",
                MicrosoftUrlCategory.ACCOUNT_RESTRICTED,
            ),
            ("https://login.live.com/mfa", MicrosoftUrlCategory.STEP_UP_CHALLENGE),
            (
                "https://login.live.com/proofs/verify?ru=1",
                MicrosoftUrlCategory.STEP_UP_CHALLENGE,
            ),
            (
                "https://login.live.com/login.srf?wa=wsignin1.0",
                MicrosoftUrlCategory.SESSION_EXPIRED,
            ),
            ("", MicrosoftUrlCategory.UNKNOWN),
        ],
    )
    def test_classifies_known_endpoints(self, url: str, expected: MicrosoftUrlCategory) -> None:
        assert MicrosoftUrlClassifier.classify(url) == expected

    @pytest.mark.parametrize(
        "url",
        [
            (
                "https://login.live.com/oauth20_authorize.srf"
                "?returnUrl=https%3A%2F%2Flogin.live.com%2Fabuse"
            ),
            "https://login.live.com/oauth20_authorize.srf?returnUrl=/identity/confirm",
            "https://login.live.com/oauth20_authorize.srf?returnUrl=/serviceabuse",
            "https://login.live.com/oauth20_authorize.srf?returnUrl=/mfa",
            "https://login.live.com/oauth20_authorize.srf?returnUrl=/proofs/verify",
            "https://login.live.com/oauth20_authorize.srf?cancel_url=https://login.live.com/login.srf",
            LOGIN_START_URL,
        ],
    )
    def test_query_parameters_do_not_leak_into_path_classification(self, url: str) -> None:
        assert MicrosoftUrlClassifier.classify(url) == MicrosoftUrlCategory.LOGIN_INTERMEDIATE


@pytest.mark.unit
class TestOauthDesktopDetection:
    """Verify only real desktop redirects are treated as completed logins."""

    @pytest.mark.parametrize(
        "url",
        [
            "https://login.live.com/oauth20_desktop.srf",
            OAUTH_DESKTOP_URL,
            "https://login.live.com/oauth20_desktop.srf/",
        ],
    )
    def test_desktop_redirect_urls_return_true(self, url: str) -> None:
        assert MicrosoftUrlClassifier.is_oauth_desktop_redirect(url) is True

    @pytest.mark.parametrize(
        "url",
        [
            LOGIN_START_URL,
            "https://login.live.com/oauth20_authorize.srf?redirect_uri=https://login.live.com/oauth20_desktop.srf",
            "https://login.live.com/oauth20_authorize.srf?returnUrl=/oauth20_desktop.srf",
            "https://login.live.com/identity/confirm?ru=https://login.live.com/oauth20_desktop.srf",
            "",
        ],
    )
    def test_authorize_or_restricted_urls_return_false(self, url: str) -> None:
        assert MicrosoftUrlClassifier.is_oauth_desktop_redirect(url) is False


@pytest.mark.unit
class TestFragmentParameterExtraction:
    """Verify OAuth fragment values are decoded without leaking into the query."""

    def test_extracts_access_token_and_expiry(self) -> None:
        url = (
            "https://login.live.com/oauth20_desktop.srf"
            "#access_token=PIFD.token-value&token_type=bearer"
            "&expires_in=86400&scope=PIFD.Read"
        )

        params = MicrosoftUrlClassifier.extract_fragment_params(url)

        assert params["access_token"] == "PIFD.token-value"
        assert params["expires_in"] == "86400"
        assert params["token_type"] == "bearer"
        assert params["scope"] == "PIFD.Read"

    def test_decodes_percent_encoded_fragment_values(self) -> None:
        url = "https://login.live.com/oauth20_desktop.srf#state=a%20b%26c&expires_in=3600"

        params = MicrosoftUrlClassifier.extract_fragment_params(url)

        assert params == {"state": "a b&c", "expires_in": "3600"}

    def test_ignores_query_parameters_when_fragment_is_absent(self) -> None:
        url = "https://login.live.com/oauth20_authorize.srf?access_token=query-only&expires_in=1"

        assert MicrosoftUrlClassifier.extract_fragment_params(url) == {}

    def test_empty_fragment_returns_empty_mapping(self) -> None:
        assert MicrosoftUrlClassifier.extract_fragment_params(OAUTH_DESKTOP_URL + "&") == {
            "access_token": "PIFD.token"
        }
        assert MicrosoftUrlClassifier.extract_fragment_params("") == {}
