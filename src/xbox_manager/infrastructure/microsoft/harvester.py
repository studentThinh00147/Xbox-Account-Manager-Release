"""Patchright based Microsoft session harvesting."""

import asyncio
import contextlib
import logging
import os
import sys
import weakref
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from patchright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from xbox_manager.core.dto import MailAccountCredential
from xbox_manager.core.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    InvalidOtpError,
    MailAuthError,
    MailServerError,
    OperationCancelledError,
    OtpTimeoutError,
    RateLimitedError,
    StepUpRequiredError,
    UnsupportedProofTypeError,
)
from xbox_manager.core.protocols import MailOtpProviderProtocol, SessionHarvesterProtocol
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

KMSI_INDICATOR_SELECTORS: tuple[str, ...] = (
    "#kmsiTitle",
    "input[name='DontShowAgain']",
    "input#KmsiCheckboxField",
    "input[name='LoginOptions']",
    "input[name='type'][value='28']",
    "[data-testid='kmsi-title']",
    ":text('Stay signed in?')",
    ":text('Stay signed in')",
    ":text('Keep me signed in')",
    "h1:has-text('Stay signed in')",
    ".fui-Title3:has-text('Stay signed in')",
)

KMSI_CHECKBOX_SELECTORS: tuple[str, ...] = (
    "input[name='DontShowAgain']:not(:checked)",
    "input#KmsiCheckboxField:not(:checked)",
    "input[type='checkbox']:not(:checked)",
    ".fui-Checkbox",
    "input[name='DontShowAgain']",
    "input#KmsiCheckboxField",
)

KMSI_YES_BUTTON_SELECTORS: tuple[str, ...] = (
    "#idSIButton9",
    "button[data-testid='primaryButton']",
    "#acceptButton",
    "button[type='submit']",
    "input[type='submit'][value='Yes']",
    "input[type='submit'][value='Có']",
    "button:has-text('Yes')",
    "button:has-text('Có')",
    "input[type='submit']",
)

KMSI_NO_BUTTON_SELECTORS: tuple[str, ...] = (
    "#idBtn_Back",
    "button[data-testid='secondaryButton']",
    "#declineButton",
    "button:has-text('No')",
    "button:has-text('Không')",
)

INTERMEDIATE_INDICATORS: tuple[str, ...] = (
    ":text('Break free from your passwords')",
    ":text('Use your device to sign in')",
    ":text('Get Microsoft Authenticator')",
    ":text('Use the Microsoft Authenticator app')",
    ":text('Set up passwordless sign-in')",
    "#uhfSkip",
    "#iCancel",
    ":text('Help us protect your account')",
    ":text('Update your security info')",
    ":text('Is your security info up to date')",
    "a#iShowSkip",
    ":text('Let this app access your info?')",
    ":text('Permissions requested')",
    "#idBtn_Accept",
    ":text('Almost there')",
    ":text('Gần xong rồi')",
    "h1:has-text('Almost there')",
    "h1:has-text('Gần xong rồi')",
)

INTERMEDIATE_ACTION_SELECTORS: tuple[str, ...] = (
    "#idBtn_Accept",
    "input#idBtn_Accept",
    "button:has-text('Accept')",
    "button:has-text('No thanks')",
    "a:has-text('No thanks')",
    "button:has-text('Skip for now')",
    "a:has-text('Skip for now')",
    "button:has-text('Not now')",
    "a:has-text('Not now')",
    "#uhfSkip",
    "#iCancel",
    "button:has-text('Looks good')",
    "a#iShowSkip",
    "button:has-text('Remind me later')",
    "a:has-text('Remind me later')",
    "button:has-text('Skip')",
    "a:has-text('Skip')",
    "button:has-text('Bỏ qua')",
    "a:has-text('Bỏ qua')",
    "button:has-text('Nhắc tôi sau')",
    "a:has-text('Nhắc tôi sau')",
    "button:has-text('Next')",
    "button:has-text('Tiếp theo')",
    "a:has-text('Next')",
    "a:has-text('Tiếp theo')",
    "input[type='submit'][value='Next']",
    "#iNext",
)

TWO_FACTOR_SELECTORS: tuple[str, ...] = (
    "#idDiv_SAOTCS_Title",
    "#idTxtBx_SAOTCS_ProofConfirmation",
    "[id*='SAOTCS']",
    "[id*='MFA']",
    "[data-testid='tile']:has-text('Send a code')",
    "[data-testid='tile']:has-text('Gửi mã')",
    ":text('Send a code to')",
    ":text('Gửi mã đến')",
    "[aria-label*='Send a code to']",
    "[aria-label*='Gửi mã đến']",
    "div[role='group'][aria-label*='Send a code']",
    "#proof-confirmation-email-input",
    "[data-testid='proof-confirmation-email-input']",
    "#codeEntry-0",
    "[data-testid='codeEntry']",
    "#iProofOptions",
    "#iProofEmail",
    "#iOttText",
    "#floatingLabelInput9",
    "input#floatingLabelInput9",
    "input[name='otc']",
    ":text('Verify your email')",
    ":text('Enter the code')",
    ":text('Enter your code')",
    ":text('Xác minh email')",
    ":text('Nhập mã')",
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
        max_concurrent_sessions: int = 5,
        locale: str | None = "en-US",
        timezone_id: str | None = None,
        recovery_email: str | None = None,
        otp_credential: MailAccountCredential | None = None,
        otp_provider: MailOtpProviderProtocol | None = None,
    ) -> None:
        self._headless = headless
        self._navigation_timeout_ms = navigation_timeout_ms
        self._jitter = jitter or JitterPolicy()
        self._locale = locale
        self._timezone_id = timezone_id
        self._recovery_email = recovery_email
        self._otp_credential = otp_credential
        self._otp_provider = otp_provider
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._browser_loop: asyncio.AbstractEventLoop | None = None
        self._max_concurrent_sessions = max(1, max_concurrent_sessions)
        self._semaphores: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, asyncio.Semaphore
        ] = weakref.WeakKeyDictionary()
        self._locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
            weakref.WeakKeyDictionary()
        )

    @property
    def _semaphore(self) -> asyncio.Semaphore:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            return asyncio.Semaphore(self._max_concurrent_sessions)
        sem = self._semaphores.get(loop)
        if sem is None:
            sem = asyncio.Semaphore(self._max_concurrent_sessions)
            self._semaphores[loop] = sem
        return sem

    @property
    def _lock(self) -> asyncio.Lock:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is None:
            return asyncio.Lock()
        lk = self._locks.get(loop)
        if lk is None:
            lk = asyncio.Lock()
            self._locks[loop] = lk
        return lk

    async def _ensure_browser(self) -> Browser:
        loop = asyncio.get_running_loop()
        async with self._lock:
            await self._release_foreign_loop_resources(loop)

            configure_browser_environment()
            if self._playwright is None:
                self._playwright = await async_playwright().start()
                self._browser_loop = loop

            if self._browser is not None:
                is_connected = getattr(self._browser, "is_connected", None)
                if callable(is_connected) and not is_connected():
                    logger.warning("Browser instance disconnected, recreating...")
                    await self._cleanup_internal()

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
            self._browser_loop = loop
            return self._browser

    async def _release_foreign_loop_resources(self, loop: asyncio.AbstractEventLoop) -> None:
        """Detach a browser owned by another event loop without closing it cross-loop.

        Playwright transports are bound to the loop that created them.  Closing a
        browser from a different loop corrupts the transport, so cleanup is
        delegated to the owner loop when it is still running; otherwise the
        references are dropped and the new loop creates an isolated browser.
        """
        owner = self._browser_loop
        if owner is None or owner is loop:
            return
        browser, playwright = self._browser, self._playwright
        self._browser = None
        self._playwright = None
        self._browser_loop = None
        if owner.is_running() and not owner.is_closed():
            logger.warning(
                "Harvester was used from a foreign running event loop; "
                "scheduling browser cleanup on the owner loop."
            )
            try:
                asyncio.run_coroutine_threadsafe(self._close_resources(browser, playwright), owner)
            except RuntimeError:
                logger.debug("Owner loop closed before cleanup could be scheduled.")
        else:
            logger.debug("Discarding browser resources bound to a closed event loop.")

    @staticmethod
    async def _close_resources(browser: Browser | None, playwright: Playwright | None) -> None:
        if browser is not None:
            with contextlib.suppress(Exception):
                await browser.close()
        if playwright is not None:
            with contextlib.suppress(Exception):
                await playwright.stop()

    async def _cleanup_internal(self) -> None:
        browser, playwright = self._browser, self._playwright
        self._browser = None
        self._playwright = None
        self._browser_loop = None
        await self._close_resources(browser, playwright)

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

    async def harvest_session(
        self,
        identifier: str,
        password: str,
        recovery_email: str | None = None,
        otp_credential: MailAccountCredential | None = None,
        otp_provider: MailOtpProviderProtocol | None = None,
    ) -> dict[str, str]:
        effective_recovery_email = recovery_email or self._recovery_email
        effective_otp_credential = otp_credential or self._otp_credential
        effective_otp_provider = otp_provider or self._otp_provider
        async with self._semaphore:
            context: BrowserContext | None = None
            page: Page | None = None
            try:
                browser = await self._ensure_browser()
                context = await self._create_context(browser)
                page = await context.new_page()
                page.set_default_navigation_timeout(self._navigation_timeout_ms)
                page.set_default_timeout(self._navigation_timeout_ms)

                await page.goto(LOGIN_START_URL, wait_until="domcontentloaded")
                await self._fill_identifier(page, identifier)
                await self._fill_password(page, password)
                await self._handle_post_login_state(
                    page,
                    recovery_email=effective_recovery_email,
                    otp_credential=effective_otp_credential,
                    otp_provider=effective_otp_provider,
                )
                return await self._extract_cookies(context)
            except (
                AuthenticationError,
                AccountRestrictedError,
                BalanceApiUnavailableError,
                InvalidOtpError,
                MailAuthError,
                MailServerError,
                OperationCancelledError,
                OtpTimeoutError,
                RateLimitedError,
                StepUpRequiredError,
                UnsupportedProofTypeError,
            ):
                raise
            except Exception as error:
                raise BalanceApiUnavailableError(
                    "Không thể hoàn tất phiên đăng nhập Microsoft."
                ) from error
            finally:
                if page is not None:
                    with contextlib.suppress(Exception):
                        await page.close()
                if context is not None:
                    with contextlib.suppress(Exception):
                        await context.clear_cookies()
                    with contextlib.suppress(Exception):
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
        use_pwd_selector = (
            "a#idA_PWD_SwitchToPassword, "
            "[aria-label='Use your password'], :text('Use your password'), "
            ":text('Sử dụng mật khẩu của bạn'), :text('Sử dụng mật khẩu')"
        )
        other_ways_selector = (
            ":text('Other ways to sign in'), :text('Đăng nhập theo cách khác'), "
            ":text('Cách khác để đăng nhập')"
        )
        show_more_selector = (
            "button:has-text('Show more options'), button:has-text('Hiển thị thêm tùy chọn')"
        )
        deadline = asyncio.get_running_loop().time() + self._navigation_timeout_ms / 1000
        while asyncio.get_running_loop().time() < deadline:
            category = MicrosoftUrlClassifier.classify(page.url)
            if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
            if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
                raise StepUpRequiredError("Tài khoản yêu cầu xác thực bổ sung.")
            if await self._check_rate_limit_error(page):
                raise RateLimitedError(
                    "Bị giới hạn tần suất đăng nhập từ IP này (Smart Lockout). "
                    "Vui lòng thử lại sau."
                )
            if await page.locator("#usernameError").is_visible():
                raise AuthenticationError("Tài khoản Microsoft không tồn tại.")
            if await page.locator(
                "iframe[src*='arkoselabs'], iframe[src*='arkose'], #enforcementFrame"
            ).is_visible():
                raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")
            if await page.locator("#serviceAbuse, #idDiv_SAError_Title").is_visible():
                raise AccountRestrictedError("Tài khoản bị tạm khóa do vi phạm hoặc bất thường.")

            pwd_locator = page.locator(password_selector).first
            if await pwd_locator.is_visible():
                await self._jitter.apply_jitter(JitterStage.FORM_FILL)
                await pwd_locator.fill(password)
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
                await page.wait_for_timeout(1000)
                return

            use_pwd_locator = page.locator(use_pwd_selector).first
            if await use_pwd_locator.is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await use_pwd_locator.click()
                await page.wait_for_timeout(500)
                continue

            other_ways_locator = page.locator(other_ways_selector).first
            if await other_ways_locator.is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await other_ways_locator.click()
                await page.wait_for_timeout(500)
                continue

            show_more_locator = page.locator(show_more_selector).first
            if await show_more_locator.is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await show_more_locator.click()
                await page.wait_for_timeout(500)
                continue

            await page.wait_for_timeout(250)
        raise BalanceApiUnavailableError("Quá thời gian phản hồi khi kiểm tra tài khoản.")

    async def _handle_post_login_state(
        self,
        page: Page,
        recovery_email: str | None = None,
        otp_credential: MailAccountCredential | None = None,
        otp_provider: MailOtpProviderProtocol | None = None,
    ) -> None:
        deadline = asyncio.get_running_loop().time() + self._navigation_timeout_ms / 1000
        remaining_2fa_attempts = 2
        while asyncio.get_running_loop().time() < deadline:
            category = MicrosoftUrlClassifier.classify(page.url)
            if category == MicrosoftUrlCategory.OAUTH_DESKTOP_SUCCESS:
                return
            if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
            if await self._check_rate_limit_error(page):
                raise RateLimitedError(
                    "Bị giới hạn tần suất đăng nhập từ IP này (Smart Lockout). "
                    "Vui lòng thử lại sau."
                )
            if await page.locator("#usernameError").is_visible():
                raise AuthenticationError("Tài khoản Microsoft không tồn tại.")
            if await self._check_password_error(page):
                raise AuthenticationError("Sai tên đăng nhập hoặc mật khẩu.")
            if await page.locator("#serviceAbuse, #idDiv_SAError_Title").is_visible():
                raise AccountRestrictedError("Tài khoản bị tạm khóa do vi phạm hoặc bất thường.")
            if await page.locator(
                "iframe[src*='arkoselabs'], iframe[src*='arkose'], #enforcementFrame"
            ).is_visible():
                raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")

            if await self._is_kmsi_prompt(page):
                await self._handle_kmsi_prompt(page)
                if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                    return
                continue

            if await self._bypass_almost_there_prompt(page):
                if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                    return
                continue

            if await self._handle_intermediate_prompts(page):
                if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                    return
                continue

            if await self._is_2fa_challenge_visible(page, category):
                if otp_provider is None or otp_credential is None:
                    raise StepUpRequiredError("Tài khoản yêu cầu xác thực 2 lớp (2FA/OTP).")
                if remaining_2fa_attempts <= 0:
                    raise StepUpRequiredError("Vượt quá số lần thử xác thực 2FA (tối đa 2 lần).")
                remaining_2fa_attempts -= 1
                await self._handle_2fa_challenge(
                    page,
                    recovery_email=recovery_email,
                    otp_credential=otp_credential,
                    otp_provider=otp_provider,
                )
                if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                    return
                deadline = asyncio.get_running_loop().time() + self._navigation_timeout_ms / 1000
                continue

            await page.wait_for_timeout(250)
        raise BalanceApiUnavailableError("Quá thời gian chờ Microsoft hoàn tất đăng nhập.")

    async def _is_kmsi_prompt(self, page: Page) -> bool:
        if hasattr(page, "evaluate") and callable(page.evaluate):
            try:
                server_data = await page.evaluate(
                    """() => {
                        if (window.ServerData && window.ServerData.fKMSI) {
                            return true;
                        }
                        const h1 = document.querySelector('h1, [data-testid="kmsi-title"]');
                        if (h1 && h1.textContent) {
                            const normalized = h1.textContent.normalize('NFC').toLowerCase();
                            if (
                                normalized.includes('duy trì đăng nhập')
                                || normalized.includes('stay signed in')
                            ) {
                                return true;
                            }
                        }
                        const hasLoginOptions = Boolean(
                            document.querySelector('input[name="LoginOptions"]')
                        );
                        const hasPrimaryBtn = Boolean(
                            document.querySelector(
                                'button[data-testid="primaryButton"], #idSIButton9'
                            )
                        );
                        return hasLoginOptions && hasPrimaryBtn;
                    }"""
                )
                if server_data is True:
                    return True
                if isinstance(server_data, dict) and server_data.get("fKMSI") is True:
                    return True
            except Exception:
                pass

        for selector in KMSI_INDICATOR_SELECTORS:
            try:
                locator = page.locator(selector)
                target = locator.first if hasattr(locator, "first") else locator
                if await target.is_visible():
                    return True
            except Exception:
                continue
        return False

    async def _handle_kmsi_prompt(self, page: Page) -> bool:
        for cb_sel in KMSI_CHECKBOX_SELECTORS:
            try:
                cb_loc = page.locator(cb_sel).first
                if await cb_loc.is_visible():
                    is_checked = False
                    if hasattr(cb_loc, "is_checked") and callable(cb_loc.is_checked):
                        with contextlib.suppress(Exception):
                            is_checked = await cb_loc.is_checked()
                    if not is_checked:
                        with contextlib.suppress(Exception):
                            await cb_loc.click()
                    break
            except Exception:
                continue

        await self._jitter.apply_jitter(JitterStage.NAVIGATION)
        clicked = False
        try:
            if await page.locator("#idSIButton9").is_visible():
                await page.click("#idSIButton9")
                clicked = True
        except Exception:
            pass

        if not clicked:
            for selector in KMSI_YES_BUTTON_SELECTORS:
                try:
                    loc = page.locator(selector).first
                    if await loc.is_visible():
                        await loc.click()
                        clicked = True
                        break
                except Exception:
                    continue

        if not clicked:
            try:
                await page.click("#idSIButton9")
                clicked = True
            except Exception:
                for selector in KMSI_NO_BUTTON_SELECTORS:
                    try:
                        loc = page.locator(selector).first
                        if await loc.is_visible():
                            await loc.click()
                            clicked = True
                            break
                    except Exception:
                        continue

        if clicked:
            await page.wait_for_timeout(1000)
            return True
        return False

    async def _handle_intermediate_prompts(self, page: Page) -> bool:
        is_prompt_visible = False
        for indicator in INTERMEDIATE_INDICATORS:
            try:
                locator = page.locator(indicator).first
                if await locator.is_visible():
                    is_prompt_visible = True
                    break
            except Exception:
                continue

        if not is_prompt_visible:
            return False

        for action_selector in INTERMEDIATE_ACTION_SELECTORS:
            try:
                locator = page.locator(action_selector).first
                if await locator.is_visible():
                    await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                    await locator.click()
                    await page.wait_for_timeout(1000)
                    return True
            except Exception:
                continue

        return False

    async def _bypass_almost_there_prompt(self, page: Page) -> bool:
        indicators = (
            ":text('Almost there')",
            ":text('Gần xong rồi')",
            "h1:has-text('Almost there')",
            "h1:has-text('Gần xong rồi')",
            "[data-testid='title']:has-text('Almost there')",
            "[data-testid='title']:has-text('Gần xong rồi')",
        )
        is_almost_there = False
        for indicator in indicators:
            try:
                locator = page.locator(indicator).first
                if await locator.is_visible():
                    is_almost_there = True
                    break
            except Exception:
                continue

        if not is_almost_there:
            return False

        bypass_actions = (
            "button:has-text('Remind me later')",
            "a:has-text('Remind me later')",
            "button:has-text('Nhắc tôi sau')",
            "a:has-text('Nhắc tôi sau')",
            "button:has-text('Skip for now')",
            "a:has-text('Skip for now')",
            "button:has-text('Skip')",
            "a:has-text('Skip')",
            "button:has-text('Bỏ qua')",
            "a:has-text('Bỏ qua')",
            "#uhfSkip",
            "a#iShowSkip",
            "#iCancel",
            "button:has-text('Next')",
            "button:has-text('Tiếp theo')",
            "a:has-text('Next')",
            "a:has-text('Tiếp theo')",
            "input[type='submit'][value='Next']",
            "#iNext",
        )
        for action in bypass_actions:
            try:
                locator = page.locator(action).first
                if await locator.is_visible():
                    await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                    await locator.click()
                    await page.wait_for_timeout(1000)
                    return True
            except Exception:
                continue

        return False

    async def _is_2fa_challenge_visible(self, page: Page, category: MicrosoftUrlCategory) -> bool:
        if await self._is_kmsi_prompt(page):
            return False

        if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
            return True

        for sel in TWO_FACTOR_SELECTORS:
            try:
                locator = page.locator(sel)
                target = locator.first if hasattr(locator, "first") else locator
                if await target.is_visible():
                    return True
            except Exception:
                continue
        return False

    async def _check_password_error(self, page: Page) -> bool:
        selectors = (
            "#passwordError",
            ".fui-Field__validationMessage",
            "[id*='__validationMessage']",
        )
        for selector in selectors:
            locator = page.locator(selector)
            if not await locator.is_visible():
                continue
            if selector == "#passwordError":
                return True
            try:
                message = (await locator.inner_text()).lower()
            except Exception:
                message = ""
            if "password is incorrect" in message or "incorrect password" in message:
                return True
        return False

    async def _check_rate_limit_error(self, page: Page) -> bool:
        terms = ("too many times", "incorrect account or password", "tried too many times")
        for selector in ("#passwordError", "#usernameError"):
            locator = page.locator(selector)
            if not await locator.is_visible():
                continue
            try:
                message = (await locator.inner_text()).lower()
            except Exception:
                message = ""
            if any(term in message for term in terms):
                return True
        return False

    async def _handle_2fa_challenge(
        self,
        page: Page,
        recovery_email: str | None,
        otp_credential: MailAccountCredential,
        otp_provider: MailOtpProviderProtocol,
    ) -> None:
        if await page.locator("#iProofOptions").is_visible():
            await self._handle_legacy_2fa(
                page,
                recovery_email=recovery_email,
                otp_credential=otp_credential,
                otp_provider=otp_provider,
            )
            return
        await self._validate_proof_type(page)
        send_code_tile = (
            "[data-testid='tile']:has-text('Send a code to'), "
            "[data-testid='tile']:has-text('Gửi mã đến'), "
            "[aria-label*='Send a code to'], "
            "[aria-label*='Gửi mã đến'], "
            "div[role='button']:has-text('@')"
        )
        send_code_locator = page.locator(send_code_tile).first
        if await send_code_locator.is_visible():
            await self._jitter.apply_jitter(JitterStage.NAVIGATION)
            await send_code_locator.click()
            await page.wait_for_timeout(1000)
        proof_input_selector = (
            "#proof-confirmation-email-input, [data-testid='proof-confirmation-email-input'] input"
        )
        if hasattr(page, "wait_for_selector") and callable(page.wait_for_selector):
            with contextlib.suppress(Exception):
                await page.wait_for_selector(
                    f"{proof_input_selector}, #codeEntry-0, input#floatingLabelInput9",
                    state="visible",
                    timeout=5000,
                )
        proof_input_locator = page.locator(proof_input_selector).first
        requested_at = datetime.now(UTC)
        if await proof_input_locator.is_visible():
            email_to_fill = recovery_email or otp_credential.mailbox_address
            await self._jitter.apply_jitter(JitterStage.FORM_FILL)
            await proof_input_locator.fill(email_to_fill)
            requested_at = datetime.now(UTC)
            await self._jitter.apply_jitter(JitterStage.NAVIGATION)
            send_code_btn = (
                "button[type='submit'][data-testid='primaryButton'], "
                "button:has-text('Send code'), "
                "button:has-text('Gửi mã'), "
                "button:has-text('Tiếp theo'), "
                "#iSelectProofAction"
            )
            await page.locator(send_code_btn).first.click()
            await page.wait_for_timeout(1000)
            alert_selector = (
                "[role='alert'], .fui-MessageBarBody, [data-testid='messageContainer'], .text-error"
            )
            alert_locator = page.locator(alert_selector).first
            if await alert_locator.is_visible():
                alert_text = (await alert_locator.inner_text()).strip()
                lowered_alert = alert_text.lower()
                if "match the alternate email" in lowered_alert or "doesn't match" in lowered_alert:
                    raise StepUpRequiredError(
                        f"Email khôi phục không khớp với tài khoản Microsoft ({alert_text})."
                    )
                if "couldn't send" in lowered_alert or "too many" in lowered_alert:
                    raise RateLimitedError(f"Microsoft từ chối gửi mã xác nhận ({alert_text}).")
            if hasattr(page, "wait_for_selector") and callable(page.wait_for_selector):
                with contextlib.suppress(Exception):
                    await page.wait_for_selector(
                        "#codeEntry-0, input#floatingLabelInput9",
                        state="visible",
                        timeout=5000,
                    )
            await page.wait_for_timeout(1000)
        otp = await otp_provider.fetch_otp(otp_credential, requested_at, timeout_seconds=60.0)
        if otp is None:
            raise OtpTimeoutError("Quá thời gian nhận mã OTP từ hòm thư phụ.")
        await self._inject_otp(page, otp)
        await self._check_otp_errors(page)

    async def _handle_legacy_2fa(
        self,
        page: Page,
        recovery_email: str | None,
        otp_credential: MailAccountCredential,
        otp_provider: MailOtpProviderProtocol,
    ) -> None:
        try:
            selected = await page.evaluate(
                """() => {
                    const root = document.querySelector('#iProofOptions');
                    if (!root) return false;
                    if (root.tagName === 'SELECT') {
                        const choices = [...root.options];
                        const choice = choices.find(x => x.textContent.includes('@')) || choices[0];
                        if (!choice) return false;
                        root.value = choice.value;
                        root.dispatchEvent(new Event('change', { bubbles: true }));
                        return true;
                    }
                    const candidates = [
                        ...root.querySelectorAll('option, input, button, label, a')
                    ];
                    const email = candidates.find(x =>
                        (x.innerText || x.textContent || x.value || '').includes('@')
                    );
                    const choice = email || candidates[0];
                    if (!choice) return false;
                    choice.click();
                    return true;
                }"""
            )
        except Exception:
            selected = False
        try:
            if selected is not True:
                email_option = page.locator("#iProofOptions :text('@')").first
                if await email_option.is_visible():
                    await email_option.click()
                else:
                    fallback = page.locator("#iProofOptions option, #iProofOptions input").first
                    if await fallback.is_visible():
                        await fallback.click()
            email = recovery_email or otp_credential.mailbox_address
            await page.fill("#iProofEmail", email)
            requested_at = datetime.now(UTC)
            await page.click("#iSelectProofAction")
            otp_selector = "#iOttText, input[name='iOttText']"
            await page.wait_for_selector(otp_selector, state="visible")
            otp = await otp_provider.fetch_otp_or_raise(
                otp_credential,
                requested_at=requested_at,
                timeout_seconds=60.0,
            )
            await page.fill(otp_selector, otp)
            await page.click("#iVerifyCodeAction, input[type='submit']")
            transition_selectors = (
                "#idSIButton9",
                "#iLandingViewAction",
                "#iNext",
            )
            for _ in range(6):
                if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                    return
                clicked = False
                for selector in transition_selectors:
                    action = page.locator(selector).first
                    if await action.is_visible():
                        await action.click()
                        await page.wait_for_timeout(500)
                        clicked = True
                        break
                if not clicked:
                    await page.wait_for_timeout(500)
        except (InvalidOtpError, MailAuthError, MailServerError, OtpTimeoutError, RateLimitedError):
            raise
        except Exception as error:
            raise BalanceApiUnavailableError("Không thể hoàn tất xác thực 2FA Legacy.") from error

    async def _validate_proof_type(self, page: Page) -> None:
        eval_script = (
            "() => window.ServerData || (window.$Config && window.$Config.ServerData) || null"
        )
        if hasattr(page, "evaluate") and callable(page.evaluate):
            try:
                server_data = await page.evaluate(eval_script)
                if isinstance(server_data, dict):
                    proofs = server_data.get("arrUserProofs")
                    if isinstance(proofs, list) and proofs:
                        has_email_proof = any(
                            isinstance(p, dict)
                            and (p.get("type") == 1 or "@" in str(p.get("display", "")))
                            for p in proofs
                        )
                        if not has_email_proof:
                            raise UnsupportedProofTypeError(
                                "Tài khoản yêu cầu xác thực không hỗ trợ qua email (SMS/App)."
                            )
            except UnsupportedProofTypeError:
                raise
            except Exception:
                pass
        unsupported_tile = (
            "[data-testid='tile']:has-text('Text'), "
            "[data-testid='tile']:has-text('App'), "
            "[aria-label*='Text'], "
            "[aria-label*='App']"
        )
        email_tile = (
            "[data-testid='tile']:has-text('Send a code to'), "
            "[aria-label*='Send a code to'], "
            "[data-testid='tile']:has-text('@')"
        )
        if (
            await page.locator(unsupported_tile).is_visible()
            and not await page.locator(email_tile).is_visible()
        ):
            raise UnsupportedProofTypeError(
                "Tài khoản yêu cầu xác thực không hỗ trợ qua email (SMS/App)."
            )

    async def _inject_otp(self, page: Page, otp: str) -> None:
        clean_otp = otp.strip()
        code_box_0 = "#codeEntry-0"
        if await page.locator(code_box_0).is_visible():
            for i, digit in enumerate(clean_otp[:6]):
                box_selector = f"#codeEntry-{i}"
                await page.fill(box_selector, digit)
                await page.wait_for_timeout(50)
            await page.wait_for_timeout(1000)
            return
        single_input = (
            "input#floatingLabelInput9, "
            "input[name='otc']:not([type='hidden']), "
            "input.fui-Input__input"
        )
        single_input_locator = page.locator(single_input).first
        if await single_input_locator.is_visible():
            await self._jitter.apply_jitter(JitterStage.FORM_FILL)
            await single_input_locator.fill(clean_otp)
            await self._jitter.apply_jitter(JitterStage.NAVIGATION)
            next_btn = "button[type='submit'][data-testid='primaryButton'], button:has-text('Next')"
            next_locator = page.locator(next_btn).first
            if await next_locator.is_visible():
                await next_locator.click()
            await page.wait_for_timeout(1000)
            return
        raise BalanceApiUnavailableError("Không tìm thấy ô nhập mã OTP.")

    async def _check_otp_errors(self, page: Page) -> None:
        eval_script = (
            "() => window.ServerData || (window.$Config && window.$Config.ServerData) || null"
        )
        if hasattr(page, "evaluate") and callable(page.evaluate):
            try:
                server_data = await page.evaluate(eval_script)
                if isinstance(server_data, dict):
                    error_code = str(server_data.get("sErrorCode") or "")
                    if error_code == "8004348F":
                        raise InvalidOtpError("Mã OTP không chính xác hoặc đã hết hạn.")
            except InvalidOtpError:
                raise
            except Exception:
                pass
        alert_selector = "[data-testid='messageContainer'], div[role='alert'], .fui-MessageBarBody"
        if await page.locator(alert_selector).is_visible():
            alert_text = ""
            if hasattr(page, "inner_text") and callable(page.inner_text):
                try:
                    alert_text = await page.inner_text(alert_selector)
                except Exception:
                    alert_text = ""
            if not alert_text:
                alert_text = "code error"
            if any(
                term in alert_text.lower()
                for term in ["code", "try again", "didn't work", "did not work"]
            ):
                raise InvalidOtpError(f"Mã OTP không chính xác: {alert_text.strip()}")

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
        """Release browser resources on their owning event loop."""
        loop = asyncio.get_running_loop()
        async with self._lock:
            owner = self._browser_loop
            if owner is not None and owner is not loop:
                browser, playwright = self._browser, self._playwright
                self._browser = None
                self._playwright = None
                self._browser_loop = None
                if owner.is_running() and not owner.is_closed():
                    try:
                        asyncio.run_coroutine_threadsafe(
                            self._close_resources(browser, playwright), owner
                        )
                    except RuntimeError:
                        logger.debug("Owner loop closed before shutdown could be scheduled.")
                else:
                    logger.debug(
                        "Browser belongs to a closed event loop and cannot be closed safely."
                    )
                return
            await self._cleanup_internal()
