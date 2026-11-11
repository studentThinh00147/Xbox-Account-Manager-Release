"""Patchright based Microsoft session harvesting."""

import asyncio
import contextlib
import logging
import os
import sys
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
        recovery_email: str | None = None,
        otp_credential: MailAccountCredential | None = None,
        otp_provider: MailOtpProviderProtocol | None = None,
    ) -> None:
        self._headless = headless
        self._navigation_timeout_ms = navigation_timeout_ms
        self._jitter = jitter or JitterPolicy()
        self._semaphore = asyncio.Semaphore(max_concurrent_sessions)
        self._locale = locale
        self._timezone_id = timezone_id
        self._recovery_email = recovery_email
        self._otp_credential = otp_credential
        self._otp_provider = otp_provider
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
            browser = await self._ensure_browser()
            context = await self._create_context(browser)
            page = await context.new_page()
            page.set_default_navigation_timeout(self._navigation_timeout_ms)
            page.set_default_timeout(self._navigation_timeout_ms)
            try:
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
        use_pwd_selector = "[aria-label='Use your password'], :text('Use your password')"
        show_more_selector = "button:has-text('Show more options')"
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
            use_pwd_locator = page.locator(use_pwd_selector).first
            if await use_pwd_locator.is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await use_pwd_locator.click()
                await page.wait_for_timeout(500)
                continue
            show_more_locator = page.locator(show_more_selector).first
            if await show_more_locator.is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await show_more_locator.click()
                await page.wait_for_timeout(500)
                continue
            if await page.locator(password_selector).is_visible():
                await self._jitter.apply_jitter(JitterStage.FORM_FILL)
                await page.fill(password_selector, password)
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
                await page.wait_for_timeout(1000)
                return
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
            if await page.locator("input[name='DontShowAgain'], #kmsiTitle").is_visible():
                await self._jitter.apply_jitter(JitterStage.NAVIGATION)
                await page.click("#idSIButton9")
                await page.wait_for_timeout(1000)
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
                deadline = asyncio.get_running_loop().time() + self._navigation_timeout_ms / 1000
                continue
            await page.wait_for_timeout(250)
        raise BalanceApiUnavailableError("Quá thời gian chờ Microsoft hoàn tất đăng nhập.")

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

    async def _is_2fa_challenge_visible(self, page: Page, category: MicrosoftUrlCategory) -> bool:
        if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
            return True
        selectors = [
            "#idDiv_SAOTCS_Title",
            "#idTxtBx_SAOTCS_ProofConfirmation",
            "[id*='SAOTCS']",
            "[id*='MFA']",
            "[data-testid='tile']",
            "#proof-confirmation-email-input",
            "[data-testid='proof-confirmation-email-input']",
            "#codeEntry-0",
            "[data-testid='codeEntry']",
            "#iProofOptions",
            "#iProofEmail",
            "#iOttText",
            "floatingLabelInput9",
            "input[name='otc']",
            ":text('Almost there')",
            ":text('Verify your email')",
            ":text('Enter the code')",
            ":text('Enter your code')",
        ]
        for sel in selectors:
            try:
                locator = page.locator(sel)
                target = locator.first if hasattr(locator, "first") else locator
                if await target.is_visible():
                    return True
            except Exception:
                continue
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
            "[data-testid='tile']:has-text('Send a code to'), [aria-label*='Send a code to']"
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
                "button[type='submit'][data-testid='primaryButton'], button:has-text('Send code')"
            )
            await page.locator(send_code_btn).first.click()
            if hasattr(page, "wait_for_selector") and callable(page.wait_for_selector):
                with contextlib.suppress(Exception):
                    await page.wait_for_selector(
                        "#codeEntry-0, input#floatingLabelInput9",
                        state="visible",
                        timeout=5000,
                    )
            await page.wait_for_timeout(1000)
        otp = await otp_provider.fetch_otp(otp_credential, requested_at, timeout_seconds=30.0)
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
                timeout_seconds=30.0,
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
        async with self._lock:
            if self._browser is not None:
                await self._browser.close()
                self._browser = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
