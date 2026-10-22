"""Run a direct Microsoft balance lookup for a single account."""

import argparse
import asyncio
import getpass
import os
from pathlib import Path

from xbox_manager.core.entities import Account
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
    harvester = (
        PatchrightSessionHarvester(headless=not arguments.headed) if arguments.harvest else None
    )
    try:
        adapter = MicrosoftBalanceAdapter(
            store,
            transport,
            JitterPolicy(enabled=not arguments.no_jitter),
            harvester=harvester,
        )
        amount, currency, _ = await adapter.fetch_balance(account)
        if arguments.save_session and account.encrypted_secret_blob is not None:
            arguments.save_session.write_bytes(account.encrypted_secret_blob)
        print(f"Account: {mask_email(email)}")
        country = None
        if account.encrypted_secret_blob:
            session_data = MicrosoftSessionData.deserialize(
                store.decrypt(account.encrypted_secret_blob)
            )
            country = session_data.country_code
            if country is None and session_data.pifd_token:
                country = await adapter._read_country(session_data)
                if country:
                    session_data.country_code = country
                    account.encrypted_secret_blob = store.encrypt(session_data.serialize())
                    if arguments.save_session:
                        arguments.save_session.write_bytes(account.encrypted_secret_blob)
        country_display = country or "unknown"
        if amount is None:
            print(f"Stored value: none; country: {country_display}")
        else:
            currency_display = f" {currency}" if currency else ""
            print(f"Stored value: {amount:.2f}{currency_display}; country: {country_display}")
        return 0
    finally:
        if harvester is not None:
            await harvester.close()
        await transport.close()


def main() -> int:
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
