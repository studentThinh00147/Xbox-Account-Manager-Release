"""Unit tests for the Patchright Microsoft session harvester using mocked browser objects."""

import asyncio
from pathlib import Path
from typing import cast

import pytest
from patchright.async_api import BrowserContext

from xbox_manager.core.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    StepUpRequiredError,
)
from xbox_manager.infrastructure.microsoft import harvester as harvester_module
from xbox_manager.infrastructure.microsoft.harvester import (
    LOGIN_START_URL,
    PatchrightSessionHarvester,
)
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy
from xbox_manager.infrastructure.microsoft.url_utils import MicrosoftUrlClassifier

LOGIN_PAGE_URL = LOGIN_START_URL
REDIRECT_URL = "https://login.live.com/oauth20_desktop.srf#access_token=token"
PASSWORD_SELECTOR = "input[type='password']"


class FakeLocator:
    """Minimal Locator double that answers visibility queries from the fake page state."""

    def __init__(self, page: "FakePage", selector: str) -> None:
        self.page = page
        self.selector = selector

    @property
    def first(self) -> "FakeLocator":
        return self

    async def is_visible(self) -> bool:
        """Return whether any configured visible fragment matches the selector."""
        return any(
            fragment in self.selector or self.selector in fragment
            for fragment in self.page.visible_fragments
        )

    async def count(self) -> int:
        return 1 if await self.is_visible() else 0

    async def click(self) -> None:
        await self.page.click(self.selector)

    async def fill(self, value: str) -> None:
        await self.page.fill(self.selector, value)

    async def inner_text(self) -> str:
        return self.page.inner_text_map.get(self.selector, "")


class FakePage:
    """Stateful Page double recording interactions and simulating DOM state."""

    def __init__(
        self,
        visible_fragments: set[str] | None = None,
        url: str = LOGIN_PAGE_URL,
        goto_error: BaseException | None = None,
    ) -> None:
        self.visible_fragments = visible_fragments if visible_fragments is not None else set()
        self.url = url
        self.goto_error = goto_error
        self.kmsi_redirect: str | None = None
        self.inner_text_map: dict[str, str] = {}
        self.actions: list[tuple[str, str]] = []
        self.fill_lengths: list[int] = []
        self.closed = False
        self.default_navigation_timeout: float | None = None
        self.default_timeout: float | None = None

    def selector_is_visible(self, selector: str) -> bool:
        """Mirror selector matching by treating configured fragments as substrings."""
        return any(fragment in selector for fragment in self.visible_fragments)

    def locator(self, selector: str) -> FakeLocator:
        """Create a locator bound to this fake page."""
        return FakeLocator(self, selector)

    async def goto(self, url: str, wait_until: str = "load", timeout: float | None = None) -> None:
        """Navigate unless a simulated failure is configured."""
        self.actions.append(("goto", f"{url}:{wait_until}"))
        if timeout is not None and timeout <= 0:
            raise TimeoutError("Simulated navigation timeout")
        if self.goto_error is not None:
            raise self.goto_error

    async def wait_for_selector(self, selector: str, state: str = "visible") -> None:
        """Record selector waits required by the harvester flow."""
        self.actions.append(("wait_for_selector", f"{selector}:{state}"))

    async def fill(self, selector: str, value: str) -> None:
        """Record form filling without storing the real secret."""
        self.actions.append(("fill", selector))
        self.fill_lengths.append(len(value))

    async def click(self, selector: str) -> None:
        """Record clicks and apply the configured KMSI redirect."""
        self.actions.append(("click", selector))
        if (
            selector == "#idSIButton9" or "primaryButton" in selector or "acceptButton" in selector
        ) and self.kmsi_redirect is not None:
            self.url = self.kmsi_redirect

    async def wait_for_load_state(self, state: str = "load") -> None:
        """Record load-state waits."""
        self.actions.append(("wait_for_load_state", state))

    async def wait_for_timeout(self, milliseconds: float) -> None:
        """Record polling delays without actually sleeping."""
        self.actions.append(("wait_for_timeout", str(milliseconds)))

    def set_default_navigation_timeout(self, timeout: float) -> None:
        """Store the navigation timeout configured by the harvester."""
        self.default_navigation_timeout = timeout

    def set_default_timeout(self, timeout: float) -> None:
        """Store the default timeout configured by the harvester."""
        self.default_timeout = timeout

    async def close(self) -> None:
        """Mark the page as closed."""
        self.closed = True


class FakeContext:
    """BrowserContext double exposing a page and a cookie jar."""

    def __init__(self, page: FakePage, cookies: list[dict[str, str]]) -> None:
        self.page = page
        self.jar = cookies
        self.closed = False

    async def new_page(self) -> FakePage:
        """Return the single page bound to this context."""
        return self.page

    async def cookies(self, urls: list[str] | None = None) -> list[dict[str, str]]:
        """Return the configured cookie jar."""
        if urls is not None and not urls:
            return []
        return self.jar

    async def close(self) -> None:
        """Mark the context as closed."""
        self.closed = True


class FakeBrowser:
    """Browser double that creates the configured context once."""

    def __init__(self, context: FakeContext) -> None:
        self.context = context
        self.context_options: dict[str, object] = {}
        self.closed = False

    async def new_context(self, **options: object) -> FakeContext:
        """Record context options and return the fake context."""
        self.context_options = options
        return self.context

    async def close(self) -> None:
        """Mark the browser as closed."""
        self.closed = True


class FakeChromium:
    """Chromium engine double recording launch arguments."""

    def __init__(self, browser: FakeBrowser) -> None:
        self.browser = browser
        self.headless: bool | None = None
        self.launch_args: list[str] = []
        self.launch_error: BaseException | None = None

    async def launch(self, headless: bool = True, args: list[str] | None = None) -> FakeBrowser:
        """Record launch options and return the fake browser or simulate a launch failure."""
        self.headless = headless
        self.launch_args = args if args is not None else []
        if self.launch_error is not None:
            raise self.launch_error
        return self.browser


class FakePlaywright:
    """Playwright double exposing a chromium engine and a stop hook."""

    def __init__(self, browser: FakeBrowser) -> None:
        self.chromium = FakeChromium(browser)
        self.stopped = False

    async def stop(self) -> None:
        """Mark the playwright driver as stopped."""
        self.stopped = True


class FakePlaywrightStarter:
    """Async context manager factory double returned by async_playwright()."""

    def __init__(self, playwright: FakePlaywright) -> None:
        self.playwright = playwright

    async def start(self) -> FakePlaywright:
        """Return the prepared playwright double."""
        return self.playwright


def _build_harvester(
    monkeypatch: pytest.MonkeyPatch,
    visible_fragments: set[str] | None = None,
    url: str = LOGIN_PAGE_URL,
    goto_error: BaseException | None = None,
    cookies: list[dict[str, str]] | None = None,
) -> tuple[PatchrightSessionHarvester, FakePlaywright, FakeBrowser, FakeContext, FakePage]:
    page = FakePage(visible_fragments=visible_fragments, url=url, goto_error=goto_error)
    page.kmsi_redirect = REDIRECT_URL
    context = FakeContext(
        page,
        cookies if cookies is not None else [{"name": ".ASPXAUTH", "value": "aspx"}],
    )
    browser = FakeBrowser(context)
    playwright = FakePlaywright(browser)
    monkeypatch.setattr(
        harvester_module,
        "async_playwright",
        lambda: FakePlaywrightStarter(playwright),
    )
    harvester = PatchrightSessionHarvester(
        navigation_timeout_ms=1000,
        jitter=JitterPolicy(enabled=False),
    )
    return harvester, playwright, browser, context, page


@pytest.mark.unit
class TestHarvestSuccess:
    """Verify a happy-path login harvests the session cookies and closes context."""

    def test_harvest_session_fills_forms_clicks_kmsi_and_returns_cookies(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
            cookies=[
                {"name": ".ASPXAUTH", "value": "aspx"},
                {"name": "WLSSC", "value": "wls"},
                {"name": "MSPAuth", "value": "auth"},
                {"name": "MSPOK", "value": "ok"},
            ],
        )

        cookies = asyncio.run(harvester.harvest_session("gamer@outlook.com", "Secret!234"))

        assert cookies == {
            ".ASPXAUTH": "aspx",
            "WLSSC": "wls",
            "MSPAuth": "auth",
            "MSPOK": "ok",
        }
        assert ("goto", f"{LOGIN_START_URL}:domcontentloaded") in page.actions
        assert ("fill", "input[type='email'], input[name='loginfmt']") in page.actions
        assert ("fill", "input[type='password'], input[name='passwd']") in page.actions
        assert ("click", "#idSIButton9") in page.actions
        assert page.default_navigation_timeout == 1000
        assert page.default_timeout == 1000
        assert page.closed is True
        assert context.closed is True
        assert browser.closed is False

    def test_harvest_reuses_browser_across_sessions(self, monkeypatch: pytest.MonkeyPatch) -> None:
        harvester, playwright, browser, _context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )

        first = asyncio.run(harvester.harvest_session("first@outlook.com", "Secret!234"))
        second = asyncio.run(harvester.harvest_session("second@outlook.com", "Secret!234"))

        assert first == second == {".ASPXAUTH": "aspx"}
        assert browser.context_options["locale"] == "en-US"
        assert browser.context_options["viewport"] == {"width": 1280, "height": 720}
        assert playwright.chromium.headless is True
        assert "--disable-blink-features=AutomationControlled" in playwright.chromium.launch_args

    def test_missing_important_cookies_raises_authentication_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
            cookies=[{"name": "MSPRequ", "value": "requ"}, {"name": "uaid", "value": "uaid"}],
        )

        with pytest.raises(AuthenticationError, match="khóa phiên xác thực hợp lệ"):
            asyncio.run(harvester.harvest_session("gamer@outlook.com", "Secret!234"))

        assert page.closed is True
        assert context.closed is True

    def test_kmsi_click_waits_for_navigation_before_rechecking(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, _context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )

        cookies = asyncio.run(harvester.harvest_session("kmsi@outlook.com", "Secret!234"))

        assert cookies == {".ASPXAUTH": "aspx"}
        assert ("click", "#idSIButton9") in page.actions
        assert ("wait_for_timeout", "1000") in page.actions
        kmsi_clicks = [action for action in page.actions if action == ("click", "#idSIButton9")]
        assert len(kmsi_clicks) == 1
        assert ("wait_for_load_state", "domcontentloaded") not in page.actions


@pytest.mark.unit
class TestHarvestCredentialFailures:
    """Verify credential and account-state failures map onto domain exceptions."""

    def test_username_error_raises_authentication_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#usernameError"},
        )

        with pytest.raises(AuthenticationError, match="không tồn tại"):
            asyncio.run(harvester.harvest_session("missing@outlook.com", "Secret!234"))

        assert page.closed is True
        assert context.closed is True

    def test_password_error_raises_authentication_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#passwordError"},
        )

        with pytest.raises(AuthenticationError, match="Sai tên đăng nhập hoặc mật khẩu"):
            asyncio.run(harvester.harvest_session("gamer@outlook.com", "Wrong!234"))

        assert page.closed is True
        assert context.closed is True

    @pytest.mark.parametrize(
        "restricted_url",
        [
            "https://login.live.com/abuse?ru=1",
            "https://login.live.com/serviceAbuse?ru=1",
        ],
    )
    def test_restricted_redirect_raises_account_restricted_error(
        self, monkeypatch: pytest.MonkeyPatch, restricted_url: str
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR},
            url=restricted_url,
        )
        page.kmsi_redirect = None

        with pytest.raises(AccountRestrictedError, match="bị khóa hoặc cần xác minh"):
            asyncio.run(harvester.harvest_session("locked@outlook.com", "Secret!234"))

        assert page.closed is True
        assert context.closed is True

    def test_locked_banner_raises_account_restricted_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, _context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#serviceAbuse"},
        )
        page.kmsi_redirect = None

        with pytest.raises(AccountRestrictedError, match="bị tạm khóa"):
            asyncio.run(harvester.harvest_session("locked@outlook.com", "Secret!234"))


@pytest.mark.unit
class TestHarvestStepUpChallenges:
    """Verify interactive challenges are surfaced as StepUpRequiredError."""

    def test_mfa_selector_raises_step_up_required_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#idDiv_SAOTCS_Title"},
        )
        page.kmsi_redirect = None

        with pytest.raises(StepUpRequiredError, match="2FA/OTP"):
            asyncio.run(harvester.harvest_session("mfa@outlook.com", "Secret!234"))

        assert page.closed is True
        assert context.closed is True

    def test_arkose_selector_raises_step_up_required_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, _context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#enforcementFrame"},
        )
        page.kmsi_redirect = None

        with pytest.raises(StepUpRequiredError, match="Arkose CAPTCHA"):
            asyncio.run(harvester.harvest_session("captcha@outlook.com", "Secret!234"))

    def test_arkose_during_password_stage_raises_step_up_required_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={"iframe[src*='arkoselabs']"},
        )
        page.kmsi_redirect = None

        with pytest.raises(StepUpRequiredError, match="Arkose CAPTCHA"):
            asyncio.run(harvester.harvest_session("captcha@outlook.com", "Secret!234"))

        assert ("fill", "input[type='password'], input[name='passwd']") not in page.actions
        assert page.closed is True
        assert context.closed is True

    def test_service_abuse_during_password_stage_raises_account_restricted_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={"#serviceAbuse"},
        )
        page.kmsi_redirect = None

        with pytest.raises(AccountRestrictedError, match="bị tạm khóa"):
            asyncio.run(harvester.harvest_session("locked@outlook.com", "Secret!234"))

        assert ("fill", "input[type='password'], input[name='passwd']") not in page.actions
        assert page.closed is True
        assert context.closed is True


@pytest.mark.unit
class TestHarvesterConcurrency:
    """Verify the internal semaphore caps simultaneous browser contexts."""

    def test_default_semaphore_allows_five_concurrent_sessions(self) -> None:
        harvester = PatchrightSessionHarvester(jitter=JitterPolicy(enabled=False))

        assert harvester._semaphore._value == 5

    def test_custom_max_concurrent_sessions_is_applied(self) -> None:
        harvester = PatchrightSessionHarvester(
            max_concurrent_sessions=7,
            jitter=JitterPolicy(enabled=False),
        )

        assert harvester._semaphore._value == 7


@pytest.mark.unit
class TestHarvestBrowserAvailability:
    """Verify missing Chromium binaries produce an actionable installation message."""

    def test_missing_chromium_binary_raises_install_hint(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, playwright, _browser, _context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )
        playwright.chromium.launch_error = Exception(
            "Executable doesn't exist at /ms-playwright/chromium-1200/chrome-linux/chrome"
        )

        with pytest.raises(BalanceApiUnavailableError) as error:
            asyncio.run(harvester.harvest_session("gamer@outlook.com", "Secret!234"))

        message = str(error.value)
        assert "Thiếu Chromium" in message
        assert "patchright install chromium" in message

    def test_missing_chromium_in_frozen_mode_raises_friendly_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, playwright, _browser, _context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )
        playwright.chromium.launch_error = Exception(
            "Executable doesn't exist at C:\\app\\_internal\\browsers\\chrome.exe"
        )
        monkeypatch.setattr(harvester_module.sys, "frozen", True, raising=False)

        with pytest.raises(BalanceApiUnavailableError) as error:
            asyncio.run(harvester.harvest_session("gamer@outlook.com", "Secret!234"))

        message = str(error.value)
        assert "Thành phần trình duyệt kiểm tra số dư bị thiếu hoặc hư hỏng" in message


@pytest.mark.unit
class TestConfigureBrowserEnvironment:
    """Verify runtime browser and node executable path resolution."""

    def test_frozen_mode_discovers_bundled_node_and_browsers(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        app_dir = tmp_path / "frozen_app"
        app_dir.mkdir(parents=True)
        fake_exe = app_dir / "XboxAccountManager.exe"
        fake_exe.touch()

        internal_driver = app_dir / "_internal" / "patchright" / "driver"
        internal_driver.mkdir(parents=True)
        fake_node = internal_driver / "node.exe"
        fake_node.touch()

        local_browsers = internal_driver / "package" / ".local-browsers"
        local_browsers.mkdir(parents=True)

        monkeypatch.setattr(harvester_module.sys, "frozen", True, raising=False)
        monkeypatch.setattr(harvester_module.sys, "executable", str(fake_exe))
        monkeypatch.delenv("PLAYWRIGHT_NODEJS_PATH", raising=False)
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)

        harvester_module.configure_browser_environment()

        import os

        assert os.environ["PLAYWRIGHT_NODEJS_PATH"] == str(fake_node)
        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(local_browsers)

    def test_frozen_mode_prioritizes_sibling_browsers_folder(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        app_dir = tmp_path / "frozen_app_sibling"
        app_dir.mkdir(parents=True)
        fake_exe = app_dir / "XboxAccountManager.exe"
        fake_exe.touch()

        sibling_browsers = app_dir / "browsers"
        sibling_browsers.mkdir(parents=True)

        monkeypatch.setattr(harvester_module.sys, "frozen", True, raising=False)
        monkeypatch.setattr(harvester_module.sys, "executable", str(fake_exe))
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)

        harvester_module.configure_browser_environment()

        import os

        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(sibling_browsers)

    def test_frozen_mode_defaults_to_zero_when_no_directories_exist(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        app_dir = tmp_path / "empty_app"
        app_dir.mkdir(parents=True)
        fake_exe = app_dir / "XboxAccountManager.exe"
        fake_exe.touch()

        monkeypatch.setattr(harvester_module.sys, "frozen", True, raising=False)
        monkeypatch.setattr(harvester_module.sys, "executable", str(fake_exe))
        monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)

        harvester_module.configure_browser_environment()

        import os

        assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == "0"


@pytest.mark.unit
class TestHarvestNavigationFailure:
    """Verify navigation timeouts are mapped onto BalanceApiUnavailableError."""

    def test_goto_timeout_raises_balance_api_unavailable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR},
            goto_error=TimeoutError("navigation timeout"),
        )

        with pytest.raises(BalanceApiUnavailableError, match="Không thể hoàn tất phiên"):
            asyncio.run(harvester.harvest_session("slow@outlook.com", "Secret!234"))

        assert page.closed is True
        assert context.closed is True

    def test_email_form_wait_failure_raises_balance_api_unavailable_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, _context, _page = _build_harvester(
            monkeypatch,
            visible_fragments=set(),
        )

        with pytest.raises(BalanceApiUnavailableError):
            asyncio.run(harvester.harvest_session("slow@outlook.com", "Secret!234"))


@pytest.mark.unit
class TestHarvesterLifecycle:
    """Verify browser and playwright resources are released exactly once."""

    def test_close_releases_browser_and_playwright(self, monkeypatch: pytest.MonkeyPatch) -> None:
        harvester, playwright, browser, _context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )

        async def scenario() -> None:
            await harvester.harvest_session("gamer@outlook.com", "Secret!234")
            await harvester.close()

        asyncio.run(scenario())

        assert browser.closed is True
        assert playwright.stopped is True

    def test_close_skips_browser_owned_by_another_loop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, playwright, browser, _context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )
        asyncio.run(harvester.harvest_session("gamer@outlook.com", "Secret!234"))

        # The owning loop is already closed, so touching the transport here
        # would be unsafe. References are dropped instead of closing cross-loop.
        asyncio.run(harvester.close())

        assert browser.closed is False
        assert playwright.stopped is False
        assert harvester._browser is None
        assert harvester._playwright is None

    def test_close_is_idempotent_when_never_started(self) -> None:
        harvester = PatchrightSessionHarvester(jitter=JitterPolicy(enabled=False))

        asyncio.run(harvester.close())

        assert harvester._browser is None
        assert harvester._playwright is None


@pytest.mark.unit
class TestHarvestWireUrlRegression:
    """Verify the wire-accurate start URL never short-circuits the login flow."""

    def test_harvester_does_not_exit_early_when_start_url_contains_redirect_uri(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert "redirect_uri" in LOGIN_PAGE_URL
        assert "oauth20_desktop.srf" in LOGIN_PAGE_URL
        assert MicrosoftUrlClassifier.is_oauth_desktop_redirect(LOGIN_PAGE_URL) is False

        harvester, _playwright, _browser, _context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )

        cookies = asyncio.run(harvester.harvest_session("wire@outlook.com", "Secret!234"))

        assert cookies == {".ASPXAUTH": "aspx"}
        email_fill = page.actions.index(("fill", "input[type='email'], input[name='loginfmt']"))
        password_fill = page.actions.index(("fill", "input[type='password'], input[name='passwd']"))
        kmsi_click = page.actions.index(("click", "#idSIButton9"))
        assert email_fill < password_fill < kmsi_click

    def test_harvester_completes_only_after_desktop_redirect(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        harvester, _playwright, _browser, _context, page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR, "#kmsiTitle"},
        )

        asyncio.run(harvester.harvest_session("wire@outlook.com", "Secret!234"))

        assert MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url) is True


@pytest.mark.unit
class TestHarvestCookieAuthenticityGate:
    """Verify cookie extraction delegates to the shared authenticity gate."""

    @pytest.mark.parametrize(
        "ancillary_cookies",
        [
            {"MSPOK": "ok"},
            {"MSPRequ": "requ"},
            {"uaid": "uaid"},
            {"OParams": "params"},
            {"MSPOK": "ok", "MSPRequ": "requ", "uaid": "uaid", "OParams": "params"},
            {},
        ],
    )
    def test_extract_cookies_rejects_ancillary_cookies(
        self,
        monkeypatch: pytest.MonkeyPatch,
        ancillary_cookies: dict[str, str],
    ) -> None:
        harvester, _playwright, _browser, context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR},
            cookies=[{"name": name, "value": value} for name, value in ancillary_cookies.items()],
        )

        with pytest.raises(AuthenticationError, match="khóa phiên xác thực hợp lệ"):
            asyncio.run(harvester._extract_cookies(cast(BrowserContext, context)))

    @pytest.mark.parametrize("primary_cookie", [".ASPXAUTH", "WLSSC", "MSPAuth"])
    def test_extract_cookies_accepts_primary_cookies(
        self,
        monkeypatch: pytest.MonkeyPatch,
        primary_cookie: str,
    ) -> None:
        harvester, _playwright, _browser, context, _page = _build_harvester(
            monkeypatch,
            visible_fragments={PASSWORD_SELECTOR},
            cookies=[{"name": primary_cookie, "value": "value"}, {"name": "MSPOK", "value": "ok"}],
        )

        cookies = asyncio.run(harvester._extract_cookies(cast(BrowserContext, context)))

        assert cookies == {primary_cookie: "value", "MSPOK": "ok"}
