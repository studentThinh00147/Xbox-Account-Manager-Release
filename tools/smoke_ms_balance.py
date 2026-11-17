"""Run a direct Microsoft balance lookup for a single account."""

import argparse
import asyncio
import getpass
import os
import ssl
from pathlib import Path

from xbox_manager.core.dto import MailAccountCredential
from xbox_manager.core.entities import Account
from xbox_manager.infrastructure.mail.imap_client import ImapClient
from xbox_manager.infrastructure.mail.imap_otp_provider import ImapOtpProvider
from xbox_manager.infrastructure.microsoft import (
    CurlCffiTransport,
    JitterPolicy,
    MicrosoftBalanceAdapter,
    MicrosoftSessionData,
    PatchrightSessionHarvester,
)
from xbox_manager.infrastructure.security.dpapi_store import (
    DevFallbackSecretStore,
    WindowsDpapiSecretStore,
)
from xbox_manager.infrastructure.security.sanitizer import mask_email


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Query Microsoft stored value balance.")
    parser.add_argument("--email", default=os.environ.get("MS_EMAIL"))
    parser.add_argument("--password", default=os.environ.get("MS_PASSWORD"))
    parser.add_argument("--no-jitter", action="store_true")
    parser.add_argument("--dev-store", action="store_true")
    parser.add_argument("--save-session", type=Path)
    parser.add_argument("--load-session", type=Path)
    parser.add_argument("--headed", action="store_true")
    parser.add_argument(
        "--harvest",
        action="store_true",
        help="Use Patchright harvester if no session is loaded",
    )
    parser.add_argument("--recovery-email", default=os.environ.get("RECOVERY_EMAIL"))
    parser.add_argument("--recovery-password", default=os.environ.get("RECOVERY_PASSWORD"))
    parser.add_argument("--mail-host", default=None)
    parser.add_argument("--mail-port", type=int, default=993)
    parser.add_argument(
        "--orders", "--history", action="store_true", help="Fetch and print order history"
    )
    return parser.parse_args()


async def run() -> int:
    arguments = parse_arguments()
    store = DevFallbackSecretStore() if arguments.dev_store else WindowsDpapiSecretStore()
    if not store.is_available():
        raise RuntimeError("Windows DPAPI is required to encrypt account credentials and sessions.")
    email = arguments.email or input("Microsoft email: ")
    account = Account(identifier=email)
    if arguments.load_session:
        account.encrypted_secret_blob = arguments.load_session.read_bytes()
    else:
        password = arguments.password or getpass.getpass("Microsoft password: ")
        account.encrypted_password_blob = store.encrypt(password.encode("utf-8"))
    transport = CurlCffiTransport()

    otp_credential: MailAccountCredential | None = None
    otp_provider: ImapOtpProvider | None = None
    if arguments.recovery_email and arguments.recovery_password:
        otp_credential = MailAccountCredential(
            account_id=account.id or 1,
            mailbox_address=arguments.recovery_email,
            password=arguments.recovery_password,
        )
        domain = arguments.recovery_email.rpartition("@")[2].strip().lower()
        target_host = arguments.mail_host or f"mail.{domain}"
        target_port = arguments.mail_port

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

        otp_provider = ImapOtpProvider(client_factory=_client_factory)

    harvester_kwargs: dict[str, object] = {"headless": not arguments.headed}
    if arguments.recovery_email:
        harvester_kwargs["recovery_email"] = arguments.recovery_email
    if otp_credential is not None:
        harvester_kwargs["otp_credential"] = otp_credential
    if otp_provider is not None:
        harvester_kwargs["otp_provider"] = otp_provider

    harvester = PatchrightSessionHarvester(**harvester_kwargs) if arguments.harvest else None
    adapter: MicrosoftBalanceAdapter | None = None
    try:
        adapter = MicrosoftBalanceAdapter(
            store,
            transport,
            JitterPolicy(enabled=not arguments.no_jitter),
            harvester=harvester,
        )
        amount, currency, _ = await adapter.fetch_balance(account)
        if account.encrypted_secret_blob:
            session_data = MicrosoftSessionData.deserialize(
                store.decrypt(account.encrypted_secret_blob)
            )
            if account.display_name is None and await adapter.enrich_profile(account, session_data):
                account.encrypted_secret_blob = store.encrypt(session_data.serialize())
        if arguments.save_session and account.encrypted_secret_blob is not None:
            arguments.save_session.write_bytes(account.encrypted_secret_blob)
        orders = []
        if arguments.orders:
            orders = await adapter.fetch_order_history(account)
        print(f"Account: {mask_email(email)}")
        print(f"Name: {account.display_name or 'unknown'}")
        print(f"Country: {account.country or 'unknown'}")
        if amount is None:
            print("Stored value: none")
        else:
            currency_display = f" {currency}" if currency else ""
            print(f"Stored value: {amount:.2f}{currency_display}")
        if arguments.orders:
            print(f"[ORDERS] Total Orders Found: {len(orders)}")
            for idx, order in enumerate(orders, start=1):
                items = (
                    ", ".join(
                        f"{it.description} ({it.classified_type.name})" for it in order.line_items
                    )
                    if order.line_items
                    else order.description
                )
                print(
                    f"  {idx}. Date: {order.ordered_date.isoformat()} | "
                    f"Amount: {order.amount:.2f} {order.currency} | "
                    f"State: {order.order_state.name} | Items: {items}"
                )
        flow_audit = getattr(adapter, "flow_audit", None)
        fast_path = "YES" if flow_audit and flow_audit.fast_path_auth else "NO"
        if flow_audit and flow_audit.jwt_profile_extracted:
            jwt_info = f"YES ({flow_audit.jwt_name or 'None'}, {flow_audit.jwt_country or 'None'})"
        else:
            jwt_info = "NO (None, None)"
        if flow_audit and flow_audit.fallback_address_called:
            address_info = f"YES ({flow_audit.fallback_address_reason})"
        else:
            reason = flow_audit.fallback_address_reason if flow_audit else "Not needed"
            address_info = f"NO ({reason})"
        if flow_audit and flow_audit.balance_api_called:
            balance_display = f"{amount:.2f}" if amount is not None else "None"
            curr_display = currency or "None"
            balance_info = f"YES ({balance_display}, {curr_display})"
        else:
            balance_display = f"{amount:.2f}" if amount is not None else "None"
            curr_display = currency or "None"
            balance_info = (
                f"YES ({balance_display}, {curr_display})"
                if amount is not None
                else "NO (None, None)"
            )
        print(f"[FLOW AUDIT] Fast Path Auth: {fast_path}")
        print(f"[FLOW AUDIT] JWT Profile Extraction: {jwt_info}")
        print(f"[FLOW AUDIT] Fallback Address API: {address_info}")
        print(f"[FLOW AUDIT] Balance API: {balance_info}")
        return 0
    finally:
        if harvester is not None:
            await harvester.close()
        if adapter is not None and hasattr(adapter, "close") and callable(adapter.close):
            await adapter.close()
        else:
            await transport.close()
        print("[FLOW AUDIT] Transport Closed: YES")


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
