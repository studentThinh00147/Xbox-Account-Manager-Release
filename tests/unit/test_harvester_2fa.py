"""Unit tests for PatchrightSessionHarvester 2FA automation and FIDO bypass."""

import asyncio
from datetime import datetime
from typing import Any

import pytest

from xbox_manager.core.dto import MailAccountCredential
from xbox_manager.core.exceptions import (
    InvalidOtpError,
    OtpTimeoutError,
    RateLimitedError,
    StepUpRequiredError,
    UnsupportedProofTypeError,
)
from xbox_manager.core.protocols import MailOtpProviderProtocol
from xbox_manager.infrastructure.microsoft import harvester as harvester_module
from xbox_manager.infrastructure.microsoft.harvester import (
    LOGIN_START_URL,
    PatchrightSessionHarvester,
)
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy

LOGIN_PAGE_URL = LOGIN_START_URL
REDIRECT_URL = "https://login.live.com/oauth20_desktop.srf#access_token=token"


class FakeLocator:
    def __init__(self, page: "FakePage", selector: str) -> None:
        self.page = page
        self.selector = selector

    @property
    def first(self) -> "FakeLocator":
        return self

    async def is_visible(self) -> bool:
        return self.page.selector_is_visible(self.selector)

    async def count(self) -> int:
        return 1 if await self.is_visible() else 0

    async def is_checked(self) -> bool:
        return False

    async def click(self) -> None:
        await self.page.click(self.selector)

    async def fill(self, value: str) -> None:
        await self.page.fill(self.selector, value)

    async def inner_text(self) -> str:
        for k, v in self.page.inner_text_map.items():
            if k in self.selector:
                return v
        return self.page.inner_text_map.get(self.selector, "")


class FakePage:
    def __init__(
        self,
        visible_fragments: set[str] | None = None,
        url: str = LOGIN_PAGE_URL,
        server_data: dict[str, Any] | None = None,
    ) -> None:
        self.visible_fragments = set(visible_fragments) if visible_fragments is not None else set()
        self.url = url
        self.server_data = server_data
        self.inner_text_map: dict[str, str] = {}
        self.actions: list[tuple[str, str]] = []
        self.fill_values: dict[str, str] = {}
        self.default_navigation_timeout: float | None = None
        self.default_timeout: float | None = None
        self.closed = False

    def selector_is_visible(self, selector: str) -> bool:
        return any(fragment in selector for fragment in self.visible_fragments)

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self, selector)

    async def goto(self, url: str, wait_until: str = "load", timeout: float | None = None) -> None:
        self.actions.append(("goto", f"{url}:{wait_until}:{timeout}"))

    async def wait_for_selector(self, selector: str, state: str = "visible") -> None:
        self.actions.append(("wait_for_selector", f"{selector}:{state}"))

    async def fill(self, selector: str, value: str) -> None:
        self.actions.append(("fill", selector))
        self.fill_values[selector] = value
        if "codeEntry-5" in selector:
            if getattr(self, "post_otp_kmsi", False):
                self.visible_fragments.discard("Almost there")
                self.visible_fragments.discard("codeEntry-0")
                self.visible_fragments.add("Stay signed in?")
                self.visible_fragments.add("primaryButton")
            else:
                self.url = REDIRECT_URL

    async def click(self, selector: str) -> None:
        self.actions.append(("click", selector))
        if "Use your password" in selector:
            self.visible_fragments.discard("Use your password")
            self.visible_fragments.add("passwd")
        elif "Send a code to" in selector:
            self.visible_fragments.discard("Send a code to")
            self.visible_fragments.add("proof-confirmation-email-input")
        elif "Send code" in selector:
            if "proof-confirmation-email-input" in self.visible_fragments:
                self.visible_fragments.discard("proof-confirmation-email-input")
                self.visible_fragments.add("codeEntry-0")
        elif "Next" in selector or "iVerifyCodeAction" in selector:
            self.url = REDIRECT_URL
        elif (
            selector == "#idSIButton9"
            or "primaryButton" in selector
            or "acceptButton" in selector
            or "idBtn_Accept" in selector
            or "No thanks" in selector
            or "Looks good" in selector
            or "Remind me later" in selector
            or "Skip" in selector
        ) and hasattr(self, "kmsi_redirect"):
            self.url = self.kmsi_redirect

    async def wait_for_timeout(self, milliseconds: float) -> None:
        self.actions.append(("wait_for_timeout", str(milliseconds)))

    async def evaluate(self, script: str) -> Any:
        self.actions.append(("evaluate", script[:40]))
        return self.server_data

    def set_default_navigation_timeout(self, timeout: float) -> None:
        self.default_navigation_timeout = timeout

    def set_default_timeout(self, timeout: float) -> None:
        self.default_timeout = timeout

    async def close(self) -> None:
        self.closed = True


class FakeContext:
    def __init__(self, page: FakePage, cookies: list[dict[str, str]]) -> None:
        self.page = page
        self.jar = cookies
        self.closed = False

    async def new_page(self) -> FakePage:
        return self.page

    async def cookies(self, urls: list[str] | None = None) -> list[dict[str, str]]:
        _ = urls
        return self.jar

    async def close(self) -> None:
        self.closed = True


class FakeBrowser:
    def __init__(self, context: FakeContext) -> None:
        self.context = context
        self.closed = False

    async def new_context(self, **options: object) -> FakeContext:
        _ = options
        return self.context

    async def close(self) -> None:
        self.closed = True


class FakeChromium:
    def __init__(self, browser: FakeBrowser) -> None:
        self.browser = browser

    async def launch(self, headless: bool = True, args: list[str] | None = None) -> FakeBrowser:
        _ = (headless, args)
        return self.browser


class FakePlaywright:
    def __init__(self, browser: FakeBrowser) -> None:
        self.chromium = FakeChromium(browser)

    async def stop(self) -> None:
        pass


class FakePlaywrightStarter:
    def __init__(self, playwright: FakePlaywright) -> None:
        self.playwright = playwright

    async def start(self) -> FakePlaywright:
        return self.playwright


class MockMailOtpProvider(MailOtpProviderProtocol):
    def __init__(self, otp_to_return: str | None = "861556") -> None:
        self.otp_to_return = otp_to_return
        self.fetch_calls: list[tuple[MailAccountCredential, datetime, float]] = []

    async def fetch_otp(
        self,
        credential: MailAccountCredential,
        requested_at: datetime,
        timeout_seconds: float = 30.0,
    ) -> str | None:
        self.fetch_calls.append((credential, requested_at, timeout_seconds))
        return self.otp_to_return

    async def fetch_otp_or_raise(
        self,
        credential: MailAccountCredential,
        requested_at: datetime,
        timeout_seconds: float = 30.0,
    ) -> str:
        self.fetch_calls.append((credential, requested_at, timeout_seconds))
        if self.otp_to_return is None:
            raise OtpTimeoutError("No OTP received")
        return self.otp_to_return


def _setup_harvester_test(
    monkeypatch: pytest.MonkeyPatch,
    visible_fragments: set[str],
    server_data: dict[str, Any] | None = None,
    cookies: list[dict[str, str]] | None = None,
) -> tuple[FakePage, FakeContext]:
    page = FakePage(visible_fragments=visible_fragments, server_data=server_data)
    context = FakeContext(
        page,
        cookies if cookies is not None else [{"name": "MSPAuth", "value": "auth_token"}],
    )
    browser = FakeBrowser(context)
    playwright = FakePlaywright(browser)
    monkeypatch.setattr(
        harvester_module,
        "async_playwright",
        lambda: FakePlaywrightStarter(playwright),
    )
    return page, context


@pytest.mark.unit
class TestHarvesterFidoBypass:
    def test_fido_passkey_bypass_clicks_use_your_password(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {"loginfmt", "Use your password"}
        page, _ = _setup_harvester_test(monkeypatch, visible)

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        async def run() -> dict[str, str]:
            return await harvester.harvest_session("test@hotmail.com", "Password123")

        page.kmsi_redirect = REDIRECT_URL
        page.visible_fragments.add("DontShowAgain")

        cookies = asyncio.run(run())
        assert "MSPAuth" in cookies
        assert any(
            action == "click" and "Use your password" in target for action, target in page.actions
        )
        assert any(action == "fill" and "passwd" in target for action, target in page.actions)


@pytest.mark.unit
class TestHarvester2faAutomation:
    def test_2fa_otp_injection_6_boxes_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "Almost there", "Send a code to"}
        server_data = {
            "arrUserProofs": [{"type": 1, "display": "re*****@example.com", "clearDigits": "re"}],
            "fProofConfirmationRequired": True,
        }
        page, _ = _setup_harvester_test(monkeypatch, visible, server_data=server_data)

        provider = MockMailOtpProvider(otp_to_return="861556")
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="recovery@example.com",
            password="MailPassword123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            otp_credential=credential,
            otp_provider=provider,
        )

        async def run() -> dict[str, str]:
            cookies = await harvester.harvest_session("test@hotmail.com", "Password123")
            return cookies

        cookies = asyncio.run(run())
        assert "MSPAuth" in cookies
        assert len(provider.fetch_calls) == 1
        assert provider.fetch_calls[0][0] == credential

        filled_digits = [page.fill_values.get(f"#codeEntry-{i}") for i in range(6)]
        assert filled_digits == ["8", "6", "1", "5", "5", "6"]

    def test_2fa_otp_injection_single_input_fallback(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "floatingLabelInput9", "Next"}
        server_data = {
            "arrUserProofs": [{"type": 1, "display": "re*****@example.com"}],
        }
        page, _ = _setup_harvester_test(monkeypatch, visible, server_data=server_data)

        provider = MockMailOtpProvider(otp_to_return="123456")
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="recovery@example.com",
            password="MailPassword123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        async def run() -> dict[str, str]:
            return await harvester.harvest_session(
                "test@hotmail.com",
                "Password123",
                otp_credential=credential,
                otp_provider=provider,
            )

        cookies = asyncio.run(run())
        assert "MSPAuth" in cookies
        has_fill = any(
            "floatingLabelInput9" in target for action, target in page.actions if action == "fill"
        )
        assert has_fill
        assert any("Next" in target for action, target in page.actions if action == "click")

    def test_unsupported_proof_type_sms_or_app_raises_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {"loginfmt", "passwd", "Almost there", "Text"}
        server_data = {
            "arrUserProofs": [{"type": 2, "display": "+1 555-****"}],
        }
        _page, _ = _setup_harvester_test(monkeypatch, visible, server_data=server_data)

        provider = MockMailOtpProvider()
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="test@example.com",
            password="Password123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            otp_credential=credential,
            otp_provider=provider,
        )

        with pytest.raises(UnsupportedProofTypeError):
            asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))

    def test_invalid_otp_error_raises_invalid_otp_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {"loginfmt", "passwd", "codeEntry-0", "messageContainer"}
        server_data = {"sErrorCode": "8004348F"}
        page, _ = _setup_harvester_test(monkeypatch, visible, server_data=server_data)
        alert_sel = "[data-testid='messageContainer'], div[role='alert'], .fui-MessageBarBody"
        page.inner_text_map[alert_sel] = "That code didn't work. Check the code and try again."

        provider = MockMailOtpProvider(otp_to_return="999999")
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="test@example.com",
            password="Password123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            otp_credential=credential,
            otp_provider=provider,
        )

        with pytest.raises(InvalidOtpError):
            asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))

    def test_otp_timeout_raises_otp_timeout_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "codeEntry-0"}
        _page, _ = _setup_harvester_test(monkeypatch, visible)

        provider = MockMailOtpProvider(otp_to_return=None)
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="test@example.com",
            password="Password123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            otp_credential=credential,
            otp_provider=provider,
        )

        with pytest.raises(OtpTimeoutError):
            asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))

    def test_2fa_without_provider_raises_step_up_required(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {"loginfmt", "passwd", "Send a code to"}
        _page, _ = _setup_harvester_test(monkeypatch, visible)

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        with pytest.raises(StepUpRequiredError):
            asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))

    def test_smart_lockout_rate_limit_raises_rate_limited_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {"loginfmt", "passwd", "passwordError"}
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.inner_text_map["#passwordError"] = (
            "You have tried to sign in too many times with an incorrect account or password."
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        with pytest.raises(RateLimitedError, match="Smart Lockout"):
            asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))

    def test_legacy_2fa_options_flow_success(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "iProofOptions", "iProofEmail", "iOttText", "idSIButton9"}
        _page, _ = _setup_harvester_test(monkeypatch, visible)

        provider = MockMailOtpProvider(otp_to_return="718293")
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="recovery@example.com",
            password="MailPassword123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            otp_credential=credential,
            otp_provider=provider,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"


@pytest.mark.unit
class TestHarvesterIntermediateAndKmsiBypass:
    """Verify modern Fluent UI KMSI and intermediate screens are handled smoothly."""

    def test_kmsi_fluent_ui_bypass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "Stay signed in?", "primaryButton"}
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.kmsi_redirect = REDIRECT_URL

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"
        assert any(
            action == "click" and "primaryButton" in target for action, target in page.actions
        )

    def test_kmsi_server_data_bypass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "primaryButton"}
        server_data = {"fKMSI": True}
        page, _ = _setup_harvester_test(monkeypatch, visible, server_data=server_data)
        page.kmsi_redirect = REDIRECT_URL

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"
        assert any(
            action == "click" and "primaryButton" in target for action, target in page.actions
        )

    def test_post_otp_kmsi_transition(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {"loginfmt", "passwd", "Almost there", "Send a code to"}
        server_data = {
            "arrUserProofs": [{"type": 1, "display": "re*****@example.com"}],
        }
        page, _ = _setup_harvester_test(monkeypatch, visible, server_data=server_data)
        page.post_otp_kmsi = True  # type: ignore[attr-defined]
        page.kmsi_redirect = REDIRECT_URL

        provider = MockMailOtpProvider(otp_to_return="861556")
        credential = MailAccountCredential(
            account_id=1,
            mailbox_address="recovery@example.com",
            password="MailPassword123",
        )

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            otp_credential=credential,
            otp_provider=provider,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"
        assert any(
            action == "click" and "primaryButton" in target for action, target in page.actions
        )

    def test_fido_upsell_bypass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {
            "loginfmt",
            "passwd",
            "Break free from your passwords",
            "No thanks",
        }
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.kmsi_redirect = REDIRECT_URL

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"
        assert any(action == "click" and "No thanks" in target for action, target in page.actions)

    def test_app_consent_bypass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {
            "loginfmt",
            "passwd",
            "Let this app access your info?",
            "idBtn_Accept",
        }
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.kmsi_redirect = REDIRECT_URL

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"
        assert any(
            action == "click" and "idBtn_Accept" in target for action, target in page.actions
        )

    def test_kmsi_never_triggers_false_2fa(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A KMSI page that also contains text or elements that might previously
        # have matched broad 2FA.
        visible = {
            "loginfmt",
            "passwd",
            "Stay signed in?",
            "primaryButton",
            "tile",  # Broad tile selector from before
        }
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.kmsi_redirect = REDIRECT_URL

        # Harvester WITHOUT otp_provider or otp_credential
        # If it thought this was 2FA, it would raise StepUpRequiredError with
        # the "Tài khoản yêu cầu xác thực 2 lớp (2FA/OTP)." message.
        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"

    def test_almost_there_upsell_bypass(self, monkeypatch: pytest.MonkeyPatch) -> None:
        visible = {
            "loginfmt",
            "passwd",
            "Almost there",
            "Remind me later",
        }
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.kmsi_redirect = REDIRECT_URL

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        cookies = asyncio.run(harvester.harvest_session("test@hotmail.com", "Password123"))
        assert cookies["MSPAuth"] == "auth_token"
        assert any(
            action == "click" and "Remind me later" in target for action, target in page.actions
        )

    def test_fill_password_prioritizes_password_input_over_other_ways_to_sign_in(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {
            "loginfmt",
            "passwd",
            "Other ways to sign in",
        }
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.kmsi_redirect = REDIRECT_URL

        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
        )

        asyncio.run(harvester._fill_password(page, "Secret123"))
        assert any(action == "fill" and "passwd" in target for action, target in page.actions)
        assert not any(
            action == "click" and "Other ways to sign in" in target
            for action, target in page.actions
        )

    def test_2fa_alternate_email_mismatch_raises_step_up_required(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        visible = {
            "loginfmt",
            "passwd",
            "Send a code to",
            "proof-confirmation-email-input",
            "alert",
        }
        page, _ = _setup_harvester_test(monkeypatch, visible)
        page.inner_text_map["alert"] = (
            "That doesn't match the alternate email associated with your account."
        )
        provider = MockMailOtpProvider()
        harvester = PatchrightSessionHarvester(
            headless=True,
            jitter=JitterPolicy(enabled=False),
            navigation_timeout_ms=5000,
            recovery_email="wrong@example.com",
            otp_credential=MailAccountCredential(1, "wrong@example.com", "secret"),
            otp_provider=provider,
        )

        with pytest.raises(StepUpRequiredError, match="không khớp"):
            asyncio.run(
                harvester.harvest_session(
                    "test@hotmail.com",
                    "Password123",
                    recovery_email="wrong@example.com",
                    otp_credential=MailAccountCredential(1, "wrong@example.com", "secret"),
                    otp_provider=provider,
                )
            )
