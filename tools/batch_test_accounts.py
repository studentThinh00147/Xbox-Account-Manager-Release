"""Batch test all accounts in message.txt and categorize their statuses."""

import asyncio
import json
import logging
import re
import ssl
import time
from pathlib import Path

from xbox_manager.core.dto import MailAccountCredential
from xbox_manager.core.exceptions import (
    AccountRestrictedError,
    AuthenticationError,
    InvalidOtpError,
    MailAuthError,
    MailServerError,
    OtpTimeoutError,
    RateLimitedError,
    StepUpRequiredError,
    UnsupportedProofTypeError,
)
from xbox_manager.infrastructure.mail.imap_client import ImapClient
from xbox_manager.infrastructure.mail.imap_otp_provider import ImapOtpProvider
from xbox_manager.infrastructure.microsoft.harvester import (
    PatchrightSessionHarvester,
)
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("batch_tester")


def load_all_accounts(file_path: str = "message.txt") -> list[dict[str, str]]:
    accounts = []
    lines = Path(file_path).read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines):
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"\s+", line)
        if len(parts) >= 4:
            accounts.append(
                {
                    "index": idx + 1,
                    "email": parts[0],
                    "password": parts[1],
                    "recovery_email": parts[2],
                    "recovery_password": parts[3],
                    "expected_balance": parts[4] if len(parts) > 4 else "0",
                    "domain": parts[2].split("@")[-1],
                }
            )
    return accounts


def _client_factory(host: str, port: int, timeout: float) -> ImapClient:
    ssl_ctx = ssl.create_default_context()
    ssl_ctx.check_hostname = False
    ssl_ctx.verify_mode = ssl.CERT_NONE
    return ImapClient(
        host=host,
        port=port,
        timeout=timeout,
        ssl_context=ssl_ctx,
    )


async def fixed_fill_password(harvester, page, password):
    from xbox_manager.infrastructure.microsoft.jitter import JitterStage
    from xbox_manager.infrastructure.microsoft.url_utils import (
        MicrosoftUrlClassifier,
        MicrosoftUrlCategory,
    )

    password_selector = "input[type='password'], input[name='passwd']"
    use_pwd_selector = (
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
    deadline = asyncio.get_running_loop().time() + 30.0
    while asyncio.get_running_loop().time() < deadline:
        category = MicrosoftUrlClassifier.classify(page.url)
        if category == MicrosoftUrlCategory.ACCOUNT_RESTRICTED:
            raise AccountRestrictedError("Tài khoản bị khóa hoặc cần xác minh danh tính.")
        if category == MicrosoftUrlCategory.STEP_UP_CHALLENGE:
            raise StepUpRequiredError("Tài khoản yêu cầu xác thực bổ sung.")
        if await harvester._check_rate_limit_error(page):
            raise RateLimitedError(
                "Bị giới hạn tần suất đăng nhập từ IP này (Smart Lockout). Vui lòng thử lại sau."
            )
        if await page.locator("#usernameError").is_visible():
            raise AuthenticationError("Tài khoản Microsoft không tồn tại.")
        if await page.locator(
            "iframe[src*='arkoselabs'], iframe[src*='arkose'], #enforcementFrame"
        ).is_visible():
            raise StepUpRequiredError("Yêu cầu giải mã Arkose CAPTCHA.")
        if await page.locator("#serviceAbuse, #idDiv_SAError_Title").is_visible():
            raise AccountRestrictedError("Tài khoản bị tạm khóa do vi phạm hoặc bất thường.")

        # Check password input FIRST
        pwd_loc = page.locator(password_selector).first
        if await pwd_loc.is_visible():
            await harvester._jitter.apply_jitter(JitterStage.FORM_FILL)
            await pwd_loc.fill(password)
            await harvester._jitter.apply_jitter(JitterStage.NAVIGATION)
            await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
            await page.wait_for_timeout(1000)
            return

        use_pwd_loc = page.locator(use_pwd_selector).first
        if await use_pwd_loc.is_visible():
            await harvester._jitter.apply_jitter(JitterStage.NAVIGATION)
            await use_pwd_loc.click()
            await page.wait_for_timeout(500)
            continue

        other_ways_loc = page.locator(other_ways_selector).first
        if await other_ways_loc.is_visible():
            await harvester._jitter.apply_jitter(JitterStage.NAVIGATION)
            await other_ways_loc.click()
            await page.wait_for_timeout(500)
            continue

        show_more_loc = page.locator(show_more_selector).first
        if await show_more_loc.is_visible():
            await harvester._jitter.apply_jitter(JitterStage.NAVIGATION)
            await show_more_loc.click()
            await page.wait_for_timeout(500)
            continue

        # If 2FA challenge is directly visible on screen without password option
        if await harvester._is_2fa_challenge_visible(page, category):
            return

        await page.wait_for_timeout(250)
    raise TimeoutError("Quá thời gian phản hồi khi kiểm tra tài khoản.")


async def test_single_account(
    harvester: PatchrightSessionHarvester,
    acc: dict[str, str],
    otp_provider: ImapOtpProvider,
) -> dict[str, str]:
    otp_credential = MailAccountCredential(
        account_id=acc["index"],
        mailbox_address=acc["recovery_email"],
        password=acc["recovery_password"],
    )
    start_time = time.perf_counter()
    status = "UNKNOWN"
    details = ""
    cookies_count = 0
    try:
        cookies = await harvester.harvest_session(
            identifier=acc["email"],
            password=acc["password"],
            recovery_email=acc["recovery_email"],
            otp_credential=otp_credential,
            otp_provider=otp_provider,
        )
        cookies_count = len(cookies)
        status = "SUCCESS"
        details = f"Cookies: {cookies_count}"
    except AuthenticationError as e:
        status = "SAI_PASS"
        details = str(e)
    except AccountRestrictedError as e:
        status = "BLOCKED"
        details = str(e)
    except (StepUpRequiredError, OtpTimeoutError, InvalidOtpError, UnsupportedProofTypeError) as e:
        status = "2FA_FAIL"
        details = f"{type(e).__name__}: {e}"
    except (MailAuthError, MailServerError) as e:
        status = "MAIL_ERROR"
        details = f"{type(e).__name__}: {e}"
    except RateLimitedError as e:
        status = "RATE_LIMITED"
        details = str(e)
    except TimeoutError as e:
        status = "TIMEOUT"
        details = str(e)
    except Exception as e:
        err_msg = str(e)
        if "timeout" in err_msg.lower() or "quá thời gian" in err_msg.lower():
            status = "TIMEOUT"
        else:
            status = f"ERROR_{type(e).__name__}"
        details = f"{type(e).__name__}: {e}"

    elapsed = time.perf_counter() - start_time
    result = {
        "index": acc["index"],
        "email": acc["email"],
        "status": status,
        "details": details,
        "elapsed_seconds": round(elapsed, 2),
    }
    logger.info(
        "[%d/%d] %s => %s (%.1fs) | %s",
        acc["index"],
        50,
        acc["email"],
        status,
        elapsed,
        details,
    )
    return result


async def run_batch(concurrency: int = 3, start: int = 0, limit: int | None = None) -> None:
    accounts = load_all_accounts()
    if start:
        accounts = accounts[start:]
    if limit:
        accounts = accounts[:limit]

    logger.info(
        "Starting batch test for %d accounts (concurrency=%d)...", len(accounts), concurrency
    )

    otp_provider = ImapOtpProvider(client_factory=_client_factory)
    harvester = PatchrightSessionHarvester(
        headless=True,
        jitter=JitterPolicy(enabled=False),
        navigation_timeout_ms=35000,
        max_concurrent_sessions=concurrency,
    )
    # Monkey-patch _fill_password with the fixed version
    harvester._fill_password = lambda p, pwd: fixed_fill_password(harvester, p, pwd)

    sem = asyncio.Semaphore(concurrency)

    async def worker(acc: dict[str, str]) -> dict[str, str]:
        async with sem:
            return await test_single_account(harvester, acc, otp_provider)

    try:
        tasks = [worker(acc) for acc in accounts]
        results = await asyncio.gather(*tasks)
    finally:
        await harvester.close()

    summary: dict[str, int] = {}
    for r in results:
        status = r["status"]
        summary[status] = summary.get(status, 0) + 1

    print("\n" + "=" * 60)
    print("BATCH TEST SUMMARY:")
    print("=" * 60)
    for status, count in sorted(summary.items()):
        print(f"  {status:20s}: {count:2d}")
    print("=" * 60)

    output_path = Path("batch_test_results.json")
    output_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Detailed results saved to {output_path.resolve()}")


if __name__ == "__main__":
    import sys

    conc = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    lim = int(sys.argv[3]) if len(sys.argv) > 3 else None
    asyncio.run(run_batch(concurrency=conc, start=start, limit=lim))
