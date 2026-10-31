"""Patchright based Microsoft session harvesting."""

import asyncio
import logging
import os
import sys
from pathlib import Path
from typing import Any

from patchright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from xbox_manager.core.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    StepUpRequiredError,
)
from xbox_manager.core.protocols import SessionHarvesterProtocol
from xbox_manager.infrastructure.microsoft.cookie_gate import CookieAuthenticityGate
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage
from xbox_manager.infrastructure.microsoft.transport import DEFAULT_CHROME_USER_AGENT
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

logger = logging.getLogger("xbox_manager.harvester")


def configure_browser_environment() -> None:
    if getattr(sys, "frozen", False):
        executable_dir = Path(sys.executable).parent
        if "PLAYWRIGHT_NODEJS_PATH" not in os.environ:
            node_candidates = [
                executable_dir / "_internal" / "patchright" / "driver" / "node.exe",
                executable_dir / "patchright" / "driver" / "node.exe",
                executable_dir / "_internal" / "patchright" / "driver" / "node",
                executable_dir / "patchright" / "driver" / "node",
            ]
            for candidate in node_candidates:
                if candidate.is_file():
                    os.environ["PLAYWRIGHT_NODEJS_PATH"] = str(candidate)
                    break

        if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
            pkg_internal = (
                executable_dir
                / "_internal"
                / "patchright"
                / "driver"
                / "package"
                / ".local-browsers"
            )
            browser_candidates = [
                executable_dir / "browsers",
                pkg_internal,
                executable_dir / "patchright" / "driver" / "package" / ".local-browsers",
                executable_dir / "_internal" / "browsers",
            ]
            resolved = False
            for candidate in browser_candidates:
                if candidate.is_dir():
                    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(candidate)
                    resolved = True
                    break
            if not resolved:
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = "0"
    else:
        if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ:
            local_browsers = Path.cwd() / "browsers"
            if local_browsers.is_dir():
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(local_browsers)


class PatchrightSessionHarvester(SessionHarvesterProtocol):
    def __init__(
        self,
        headless: bool = True,
        navigation_timeout_ms: int = 25000,
        jitter: JitterPolicy | None = None,
        max_concurrent_sessions: int = 3,
        locale: str | None = "en-US",
        timezone_id: str | None = None,
    ) -> None:
        self._headless = headless
        self._navigation_timeout_ms = navigation_timeout_ms
        self._jitter = jitter or JitterPolicy()
        self._semaphore = asyncio.Semaphore(max_concurrent_sessions)
        self._locale = locale
        self._timezone_id = timezone_id
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._lock = asyncio.Lock()

    async def _ensure_browser(self) -> Browser:
        async with self._lock:
            configure_browser_environment()
            if self._playwright is None:
                self._playwright = await async_playwright().start()
            if self._browser is None:
                try:
                    self._browser = await self._playwright.chromium.launch(
                        headless=self._headless,
                        args=[
                            "--disable-blink-features=AutomationControlled",
                            "--no-sandbox",
                            "--disable-dev-shm-usage",
                            "--disable-infobars",
                        ],
                    )
                except Exception as error:
                    message = str(error).lower()
                    if (
                        "executable doesn't exist" in message
                        or "executable does not exist" in message
                        or "no such file or directory" in message
                        or "enoent" in message
                    ):
                        if getattr(sys, "frozen", False):
                            raise BalanceApiUnavailableError(
                                "Thành phần trình duyệt kiểm tra số dư bị thiếu hoặc hư hỏng. "
                                "Vui lòng tải lại bản cài đặt đầy đủ."
                            ) from error
                        raise BalanceApiUnavailableError(
                            "Thiếu Chromium của Patchright. Hãy chạy 'patchright install chromium'."
                        ) from error
                    raise
            return self._browser

    async def _create_context(self, browser: Browser) -> BrowserContext:
        context_options: dict[str, Any] = {
            "user_agent": DEFAULT_CHROME_USER_AGENT,
            "viewport": {"width": 1280, "height": 720},
            "device_scale_factor": 1,
            "is_mobile": False,
            "has_touch": False,
        }
        if self._locale is not None:
            context_options["locale"] = self._locale
        if self._timezone_id is not None:
            context_options["timezone_id"] = self._timezone_id
        return await browser.new_context(**context_options)

    async def harvest_session(self, identifier: str, password: str) -> dict[str, str]:
        async with self._semaphore:
            browser = await self._ensure_browser()
            context = await self._create_context(browser)
            page = await context.new_page()
            page.set_default_navigation_timeout(self._navigation_timeout_ms)
            page.set_default_timeout(self._navigation_timeout_ms)
            try:
                await page.goto(LOGIN_START_URL, wait_until="domcontentloaded")
                await self._fill_identifier(page, identifier)
                await self._fill_password(page, password)
                await self._handle_post_login_state(page)
                return await self._extract_cookies(context)
            except (
                AuthenticationError,
                AccountRestrictedError,
                BalanceApiUnavailableError,
                StepUpRequiredError,
            ):
                raise
            except Exception as error:
                raise BalanceApiUnavailableError(
                    "Không thể hoàn tất phiên đăng nhập Microsoft."
                ) from error
            finally:
                try:
                    await page.close()
                finally:
                    await context.close()

    async def _fill_identifier(self, page: Page, identifier: str) -> None:
        email_selector = "input[type='email'], input[name='loginfmt']"
        try:
            await page.wait_for_selector(email_selector, state="visible")
            await self._jitter.apply_jitter(JitterStage.FORM_FILL)
            await page.fill(email_selector, identifier)
            await self._jitter.apply_jitter(JitterStage.NAVIGATION)
            await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
        except Exception as error:
            raise BalanceApiUnavailableError("Không thể tải trang đăng nhập Microsoft.") from error

    async def _fill_password(self, page: Page, password: str) -> None:
        password_selector = "input[type='password'], input[name='passwd']"
        deadline = asyncio.get_running_loop().time() + self._navigation_timeout_ms / 1000
        while asyncio.get_running_loop().time() < deadline:
            category = MicrosoftUrlClassifier.classify(page.url)
            if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
            if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
                raise StepUpRequiredError("Tài khoản yêu cầu xác thực bổ sung.")
            if await page.locator("#usernameError").is_visible():
                raise AuthenticationError("Tài khoản Microsoft không tồn tại.")
            if await page.locator(
                "iframe[src*='arkoselabs'], iframe[src*='arkose'], #enforcementFrame"
            ).is_visible():
                raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")
            if await page.locator("#serviceAbuse, #idDiv_SAError_Title").is_visible():
                raise AccountRestrictedError("Tài khoản bị tạm khóa do vi phạm hoặc bất thường.")
            if await page.locator(password_selector).is_visible():
                await self._jitter.apply_jitter(JitterStage.FORM_FILL)
                await page.fill(password_selector, password)
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
                return
            await page.wait_for_timeout(250)
        raise BalanceApiUnavailableError("Quá thời gian phản hồi khi kiểm tra tài khoản.")

    async def _handle_post_login_state(self, page: Page) -> None:
        deadline = asyncio.get_running_loop().time() + self._navigation_timeout_ms / 1000
        while asyncio.get_running_loop().time() < deadline:
            category = MicrosoftUrlClassifier.classify(page.url)
            if category == MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS:
                return
            if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
                raise StepUpRequiredError("Tài khoản yêu cầu xác thực 2 lớp (2FA/OTP).")
            if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
            if await page.locator("#usernameError").is_visible():
                raise AuthenticationError("Tài khoản Microsoft không tồn tại.")
            if await page.locator("#passwordError").is_visible():
                raise AuthenticationError("Sai tên đăng nhập hoặc mật khẩu.")
            if await page.locator("#serviceAbuse, #idDiv_SAError_Title").is_visible():
                raise AccountRestrictedError("Tài khoản bị tạm khóa do vi phạm hoặc bất thường.")
            if await page.locator(
                "#idDiv_SAOTCS_Title, #idTxtBx_SAOTCS_ProofConfirmation, "
                "[id*='SAOTCS'], [id*='MFA']"
            ).is_visible():
                raise StepUpRequiredError("Tài khoản yêu cầu xác thực 2 lớp (2FA/OTP).")
            if await page.locator(
                "iframe[src*='arkoselabs'], iframe[src*='arkose'], #enforcementFrame"
            ).is_visible():
                raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")
            if await page.locator("input[name='DontShowAgain'], #kmsiTitle").is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await page.click("#idSIButton9")
                await page.wait_for_timeout(1000)
                if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                    return
                continue
            await page.wait_for_timeout(250)
        raise BalanceApiUnavailableError("Quá thời gian chờ Microsoft hoàn tất đăng nhập.")

    async def _extract_cookies(self, context: BrowserContext) -> dict[str, str]:
        cookies: dict[str, str] = {}
        try:
            raw_cookies = await context.cookies(
                ["https://login.live.com", "https://account.microsoft.com"]
            )
        except TypeError:
            raw_cookies = await context.cookies()
        for cookie in raw_cookies:
            name = cookie.get("name")
            value = cookie.get("value")
            if name and value:
                cookies[name] = value
        CookieAuthenticityGate.validate_session_cookies(cookies)
        return cookies

    async def close(self) -> None:
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
                self._browser = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
