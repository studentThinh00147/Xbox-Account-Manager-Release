"""Diagnostic runner using PatchrightSessionHarvester with detailed instrumentation."""

import asyncio
import logging
import re
import ssl
from pathlib import Path

from xbox_manager.core.dto import MailAccountCredential
from xbox_manager.infrastructure.mail.imap_client import ImapClient
from xbox_manager.infrastructure.mail.imap_otp_provider import ImapOtpProvider
from xbox_manager.infrastructure.microsoft.harvester import (
    PatchrightSessionHarvester,
)
from xbox_manager.infrastructure.microsoft.harvester import (
    logger as harvester_logger,
)
from xbox_manager.infrastructure.microsoft.jitter import JitterPolicy

logging.basicConfig(level=logging.DEBUG, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
harvester_logger.setLevel(logging.DEBUG)


def load_account_from_message_file(email_prefix: str) -> dict[str, str]:
    path = Path("message.txt")
    if not path.is_file():
        raise FileNotFoundError("message.txt not found")
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"\s+", line)
        if len(parts) >= 4 and email_prefix.lower() in parts[0].lower():
            return {
                "email": parts[0],
                "password": parts[1],
                "recovery_email": parts[2],
                "recovery_password": parts[3],
                "domain": parts[2].split("@")[-1],
            }
    raise ValueError(f"Account with prefix {email_prefix} not found in message.txt")


async def run_harvester_diagnostic(email_prefix: str) -> None:
    acc = load_account_from_message_file(email_prefix)
    print("=" * 80)
    print(f"RUNNING HARVESTER DIAGNOSTIC FOR: {acc['email']}")
    print("=" * 80)

    target_host = f"mail.{acc['domain']}"
    target_port = 993

    def _client_factory(host: str, port: int, timeout: float) -> ImapClient:
        ssl_ctx = ssl.create_default_context()
        ssl_ctx.check_hostname = False
        ssl_ctx.verify_mode = ssl.CERT_NONE
        return ImapClient(
            host=target_host or host,
            port=target_port or port,
            timeout=timeout,
            ssl_context=ssl_ctx,
        )

    otp_credential = MailAccountCredential(
        account_id=1,
        mailbox_address=acc["recovery_email"],
        password=acc["recovery_password"],
    )
    otp_provider = ImapOtpProvider(client_factory=_client_factory)

    harvester = PatchrightSessionHarvester(
        headless=True,
        jitter=JitterPolicy(enabled=False),
        recovery_email=acc["recovery_email"],
        otp_credential=otp_credential,
        otp_provider=otp_provider,
        navigation_timeout_ms=30000,
    )

    # Monkey-patch _handle_post_login_state to inspect DOM on each loop tick
    original_handle_post = harvester._handle_post_login_state
    original_fill_password = harvester._fill_password

    async def patched_fill_password(page, password):
        print("\n>>> ENTERING _fill_password. Current URL:", page.url)
        try:
            headings = await page.evaluate(
                "() => Array.from(document.querySelectorAll('h1, h2, #kmsiTitle')).map(e => e.innerText.trim()).filter(Boolean)"
            )
            print(">>> Headings in _fill_password:", headings)
        except Exception:
            pass
        return await original_fill_password(page, password)

    async def patched_handle_post(
        page, recovery_email=None, otp_credential=None, otp_provider=None
    ):
        print("\n>>> ENTERING _handle_post_login_state. Current URL:", page.url)
        tick = 0
        while True:
            tick += 1
            url = page.url
            try:
                title = await page.title()
                headings = await page.evaluate(
                    "() => Array.from(document.querySelectorAll('h1, h2, #kmsiTitle')).map(e => e.innerText.trim()).filter(Boolean)"
                )
                buttons = await page.evaluate(
                    """() => Array.from(document.querySelectorAll('button, input[type="submit"]'))
                        .filter(e => {
                            const s = window.getComputedStyle(e);
                            return s.display !== 'none' && s.visibility !== 'hidden';
                        })
                        .map(e => ({ id: e.id, text: e.innerText.trim() || e.value, dataTestId: e.getAttribute('data-testid') }))"""
                )
                print(f"\n[Post-Login Tick {tick}] URL: {url} | Title: {title}")
                print(f"  Headings: {headings}")
                print(f"  Buttons: {buttons}")

                server_data = await page.evaluate(
                    "() => window.ServerData ? { fKMSI: window.ServerData.fKMSI, sErrorCode: window.ServerData.sErrorCode } : null"
                )
                if server_data:
                    print(f"  ServerData: {server_data}")
            except Exception as e:
                print(f"  Error inspecting: {e}")

            # Let the original logic run one small step or run original_handle_post directly
            break

        return await original_handle_post(page, recovery_email, otp_credential, otp_provider)

    harvester._fill_password = patched_fill_password
    harvester._handle_post_login_state = patched_handle_post

    try:
        cookies = await harvester.harvest_session(
            acc["email"],
            acc["password"],
            recovery_email=acc["recovery_email"],
            otp_credential=otp_credential,
            otp_provider=otp_provider,
        )
        print("\nSUCCESS! Harvested cookies count:", len(cookies))
        print("Cookies keys:", list(cookies.keys()))
    except Exception as exc:
        print(f"\nFAILED with exception: {type(exc).__name__}: {exc}")
        import traceback

        traceback.print_exc()


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "NicholasVargas"
    asyncio.run(run_harvester_diagnostic(target))
