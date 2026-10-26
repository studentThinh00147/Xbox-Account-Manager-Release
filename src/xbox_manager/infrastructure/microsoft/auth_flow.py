"""Microsoft login, web authentication, and silent delegation flow."""

import json
import math
import re
from urllib.parse import urlencode

from xbox_manager.core.exceptions import (
    AccessDeniedError,
    AccountRestrictedError,
    AuthenticationError,
    BalanceApiUnavailableError,
    RateLimitedError,
    StepUpRequiredError,
    TokenExpiredError,
)
from xbox_manager.infrastructure.microsoft.cooldown import HostCooldownTracker, parse_retry_after
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy, JitterStage
from xbox_manager.infrastructure.microsoft.parser import (
    extract_fmhf_params,
    extract_ppft_and_url_post,
    extract_server_data,
)
from xbox_manager.infrastructure.microsoft.transport import HttpResponseDTO, HttpTransportProtocol
from xbox_manager.infrastructure.microsoft.url_utils import (
    MicrosoftUrlCategory,
    MicrosoftUrlClassifier,
    resolve_microsoft_redirect,
    validate_microsoft_redirect_url,
)

LOGIN_URL = "https://login.live.com/oauth20_authorize.srf?client_id=000000004C12AE6F&response_type=token&scope=service::user.auth.xboxlive.com::MBI_SSL&redirect_uri=https://login.live.com/oauth20_desktop.srf"
PIFD_URL = "https://login.live.com/oauth20_authorize.srf"
PIFD_CLIENT_ID = "000000000004773A"
PIFD_SCOPE = "PIFD.Read PIFD.Create PIFD.Update PIFD.Delete"
PIFD_REDIRECT = "https://account.microsoft.com/auth/complete-silent-delegate-auth"


def _retry_after_seconds(response: HttpResponseDTO) -> int | None:
    parsed = parse_retry_after(response.get_header("Retry-After"))
    return math.ceil(parsed) if parsed is not None else None


def _raise_http_error(response: HttpResponseDTO, tracker: HostCooldownTracker, url: str) -> None:
    if response.status_code == 429:
        retry_header = response.get_header("Retry-After")
        tracker.activate(url, retry_after=retry_header, status_code=429)
        raise RateLimitedError(
            "Bị giới hạn tần suất yêu cầu.", retry_after_seconds=_retry_after_seconds(response)
        )
    if response.status_code == 403:
        retry_header = response.get_header("Retry-After")
        tracker.activate(url, retry_after=retry_header, status_code=403)
        raise AccessDeniedError(
            "Microsoft từ chối quyền truy cập yêu cầu.",
            retry_after_seconds=_retry_after_seconds(response),
        )
    if response.status_code >= 500:
        raise BalanceApiUnavailableError("Máy chủ Microsoft không phản hồi.")


class MicrosoftAuthFlow:
    def __init__(
        self,
        transport: HttpTransportProtocol,
        jitter: JitterPolicy | None = None,
        cooldown_tracker: HostCooldownTracker | None = None,
    ) -> None:
        self.transport = transport
        self.jitter = jitter or JitterPolicy()
        self.cooldown_tracker = cooldown_tracker or HostCooldownTracker()

    async def initialize_login_session(self) -> tuple[str, str, dict[str, str]]:
        self.cooldown_tracker.ensure_available(LOGIN_URL)
        response = await self.transport.request("GET", LOGIN_URL)
        _raise_http_error(response, self.cooldown_tracker, LOGIN_URL)
        try:
            server_data = extract_server_data(response.text)
            ppft, url_post = extract_ppft_and_url_post(server_data)
        except (ValueError, TypeError) as error:
            raise AuthenticationError("Không thể khởi tạo phiên đăng nhập Microsoft.") from error
        return ppft, url_post, response.cookies

    async def authenticate_credentials(
        self, email: str, password: str, ppft: str, url_post: str, cookies: dict[str, str]
    ) -> dict[str, str]:
        await self.jitter.apply_jitter(JitterStage.FORM_FILL)
        headers = {"Content-Type": "application/x-www-form-urlencoded", "Referer": LOGIN_URL}
        self.cooldown_tracker.ensure_available(url_post)
        response = await self.transport.request(
            "POST",
            url_post,
            headers=headers,
            data=urlencode({"login": email, "loginfmt": email, "passwd": password, "PPFT": ppft}),
            cookies=cookies,
        )
        _raise_http_error(response, self.cooldown_tracker, url_post)
        combined_cookies = {**cookies, **response.cookies}
        if response.status_code == 302:
            location = response.get_header("Location", response.url) or response.url
            destination = resolve_microsoft_redirect(response.url or url_post, location)
            category = MicrosoftUrlClassifier.classify(destination)
            if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
            if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
                raise StepUpRequiredError("Tài khoản yêu cầu xác thực bổ sung.")
            return combined_cookies
        try:
            server_data = extract_server_data(response.text)
        except ValueError:
            server_data = {}
        if server_data.get("fHasError") or server_data.get("sErrTxt"):
            error_text = str(server_data.get("sErrTxt", "")).lower()
            if any(
                word in error_text
                for word in ("locked", "suspended", "temporarily blocked", "too many times")
            ):
                raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
            raise AuthenticationError("Sai tên đăng nhập hoặc mật khẩu.")
        lowered = response.text.lower()
        if "urlarkoseenforcement" in lowered or "ocaptchainfo" in lowered:
            raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")
        if re.search(r"<form\b[^>]*id\s*=\s*['\"]fmHF", response.text, re.I):
            try:
                action, ipt, pprid, uaid = extract_fmhf_params(
                    response.text, response.url or url_post
                )
            except ValueError as error:
                raise AuthenticationError(
                    "Không thể tiếp tục phiên đăng nhập Microsoft."
                ) from error
            continuation_action = resolve_microsoft_redirect(response.url or url_post, action)
            await self.jitter.apply_jitter(JitterStage.NAVIGATION)
            self.cooldown_tracker.ensure_available(continuation_action)
            continuation = await self.transport.request(
                "POST",
                continuation_action,
                headers=headers,
                data=urlencode({"ipt": ipt, "pprid": pprid, "uaid": uaid}),
                cookies=combined_cookies,
            )
            _raise_http_error(continuation, self.cooldown_tracker, continuation_action)
            combined_cookies.update(continuation.cookies)
            continuation_destination = continuation.get_header("Location")
            if continuation_destination:
                final_url = resolve_microsoft_redirect(
                    continuation.url or continuation_action, continuation_destination
                )
                self.cooldown_tracker.ensure_available(final_url)
                final = await self.transport.request(
                    "GET",
                    final_url,
                    cookies=combined_cookies,
                )
                _raise_http_error(final, self.cooldown_tracker, final_url)
                combined_cookies.update(final.cookies)
            return combined_cookies
        raise AuthenticationError("Microsoft không hoàn tất xác thực tài khoản.")

    async def acquire_pifd_token(self, cookies: dict[str, str]) -> tuple[str, int]:
        params = {
            "client_id": PIFD_CLIENT_ID,
            "response_type": "token",
            "scope": PIFD_SCOPE,
            "redirect_uri": PIFD_REDIRECT,
            "state": json.dumps({"scopeSet": "pidl"}, separators=(",", ":")),
            "prompt": "none",
        }
        url = f"{PIFD_URL}?{urlencode(params)}"
        self.cooldown_tracker.ensure_available(url)
        response = await self.transport.request("GET", url, cookies=cookies)
        _raise_http_error(response, self.cooldown_tracker, url)
        location = response.get_header("Location")
        destination = (
            resolve_microsoft_redirect(response.url or url, location) if location else response.url
        )
        fragment = MicrosoftUrlClassifier.extract_fragment_params(destination)
        token = fragment.get("access_token")
        expiry = fragment.get("expires_in", "86400")
        category = MicrosoftUrlClassifier.classify(destination)
        if token:
            try:
                return token, int(expiry)
            except ValueError as error:
                raise AuthenticationError(
                    "Microsoft trả về thời hạn token không hợp lệ."
                ) from error
        if category == MicrosoftUrlCategory.SESSION_EXPIRED or response.status_code == 401:
            raise TokenExpiredError("Phiên đăng nhập đã hết hạn, cần xác thực lại.")
        if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
            raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
        if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE or "captcha" in response.text.lower():
            raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")
        raise AuthenticationError("Không thể cấp token thanh toán Microsoft.")

    async def exchange_amc_jwt(self, cookies: dict[str, str]) -> tuple[str | None, dict[str, str]]:
        current_url = validate_microsoft_redirect_url("https://account.microsoft.com/")
        merged_cookies = dict(cookies)
        for _ in range(5):
            self.cooldown_tracker.ensure_available(current_url)
            try:
                await self.jitter.apply_jitter(JitterStage.NAVIGATION)
                response = await self.transport.request("GET", current_url, cookies=merged_cookies)
            except Exception:
                break
            try:
                _raise_http_error(response, self.cooldown_tracker, current_url)
            except (RateLimitedError, AccessDeniedError):
                raise
            except BalanceApiUnavailableError:
                break
            merged_cookies.update(response.cookies)
            if "AMCSecAuthJWT" in merged_cookies:
                return merged_cookies["AMCSecAuthJWT"], merged_cookies
            location = response.get_header("Location")
            if not location:
                break
            current_url = resolve_microsoft_redirect(response.url or current_url, location)
        return None, merged_cookies
