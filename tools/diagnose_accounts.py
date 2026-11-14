"""Diagnostic script to inspect Microsoft login flow and intermediate pages for specific accounts."""

import asyncio
import logging
import re
from pathlib import Path

from patchright.async_api import async_playwright

from xbox_manager.infrastructure.microsoft.harvester import (
    LOGIN_START_URL,
    configure_browser_environment,
)
from xbox_manager.infrastructure.microsoft.url_utils import (
    MicrosoftUrlClassifier,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("diagnostic")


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


async def inspect_account(email_prefix: str) -> None:
    acc = load_account_from_message_file(email_prefix)
    print("=" * 80)
    print(f"DIAGNOSING ACCOUNT: {acc['email']}")
    print("=" * 80)

    configure_browser_environment()
    pw = await async_playwright().start()
    browser = await pw.chromium.launch(
        headless=True,
        args=[
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-infobars",
        ],
    )
    context = await browser.new_context(
        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        viewport={"width": 1280, "height": 720},
    )
    page = await context.new_page()

    async def log_state(step_name: str) -> None:
        url = page.url
        category = MicrosoftUrlClassifier.classify(url)
        title = await page.title()
        print(f"\n--- [STEP: {step_name}] ---")
        print(f"URL: {url}")
        print(f"Classifier category: {category.value}")
        print(f"Title: {title}")

        # Check ServerData
        try:
            server_data = await page.evaluate(
                "() => window.ServerData || (window.$Config && window.$Config.ServerData) || null"
            )
            if server_data:
                keys = list(server_data.keys())
                print(f"ServerData available. Keys ({len(keys)}): {keys[:15]}...")
                for k in [
                    "sErrorCode",
                    "sError",
                    "sErrTxt",
                    "fKMSI",
                    "sKmsiDisplay",
                    "iKmsiInterval",
                    "sAction",
                    "iAction",
                ]:
                    if k in server_data:
                        print(f"  ServerData.{k} = {server_data[k]}")
        except Exception as e:
            print(f"ServerData check error: {e}")

        # Check for visible text headings
        try:
            headings = await page.evaluate(
                """() => {
                    const elements = Array.from(document.querySelectorAll('h1, h2, [role="heading"], .text-title, #kmsiTitle, [data-testid="title"]'));
                    return elements.map(el => ({ tag: el.tagName, id: el.id, class: el.className, text: el.innerText.trim() })).filter(x => x.text);
                }"""
            )
            print(f"Headings: {headings}")
        except Exception as e:
            print(f"Headings error: {e}")

        # Check visible buttons and inputs
        try:
            interactives = await page.evaluate(
                """() => {
                    const els = Array.from(document.querySelectorAll('button, input[type="submit"], input[type="button"], a[role="button"], input[type="checkbox"], input[type="email"], input[type="password"], input[type="text"]'));
                    return els.filter(el => {
                        const style = window.getComputedStyle(el);
                        return style.display !== 'none' && style.visibility !== 'hidden' && style.opacity !== '0';
                    }).map(el => ({
                        tag: el.tagName,
                        type: el.type,
                        id: el.id,
                        name: el.name,
                        value: el.value,
                        text: el.innerText.trim(),
                        ariaLabel: el.getAttribute('aria-label'),
                        dataTestId: el.getAttribute('data-testid')
                    }));
                }"""
            )
            print("Visible Interactive Elements:")
            for item in interactives:
                print(f"  - {item}")
        except Exception as e:
            print(f"Interactives error: {e}")

        # Check 2FA challenge selectors
        two_fa_selectors = [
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
        matched_2fa = []
        for sel in two_fa_selectors:
            try:
                loc = page.locator(sel)
                if await loc.first.is_visible():
                    matched_2fa.append(sel)
            except Exception:
                pass
        print(f"2FA Selectors Matched: {matched_2fa}")

        # Check KMSI selectors
        kmsi_selectors = [
            "input[name='DontShowAgain']",
            "#kmsiTitle",
            "#idSIButton9",
            "#idBtn_Back",
            "#acceptButton",
            "button[data-testid='kmsi-yes']",
            ":text('Stay signed in?')",
            ":text('Stay signed in')",
            ":text('Duy trì đăng nhập')",
        ]
        matched_kmsi = []
        for sel in kmsi_selectors:
            try:
                loc = page.locator(sel)
                if await loc.first.is_visible():
                    matched_kmsi.append(sel)
            except Exception:
                pass
        print(f"KMSI Selectors Matched: {matched_kmsi}")

    try:
        # Step 1: Navigate to start URL
        print("\nNavigating to start URL...")
        await page.goto(LOGIN_START_URL, wait_until="domcontentloaded")
        await page.wait_for_timeout(1000)
        await log_state("START_URL")

        # Step 2: Fill Identifier
        email_selector = "input[type='email'], input[name='loginfmt']"
        await page.wait_for_selector(email_selector, state="visible", timeout=10000)
        await page.fill(email_selector, acc["email"])
        await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
        await page.wait_for_timeout(2000)
        await log_state("AFTER_EMAIL_SUBMIT")

        # Step 3: Fill Password
        password_selector = "input[type='password'], input[name='passwd']"
        await page.wait_for_selector(password_selector, state="visible", timeout=10000)
        await page.fill(password_selector, acc["password"])
        await page.click("input[type='submit'], button[type='submit'], #idSIButton9")
        await page.wait_for_timeout(3000)
        await log_state("AFTER_PASSWORD_SUBMIT")

        # Wait and observe next 3 cycles (e.g. intermediate screens or redirects)
        for i in range(1, 6):
            await page.wait_for_timeout(2000)
            await log_state(f"OBSERVE_CYCLE_{i}")
            if MicrosoftUrlClassifier.is_oauth_desktop_redirect(page.url):
                print("\nSUCCESS: Reached OAuth Desktop Redirect!")
                break

    finally:
        await page.close()
        await context.close()
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    import sys

    target = sys.argv[1] if len(sys.argv) > 1 else "NicholasVargas"
    asyncio.run(inspect_account(target))
