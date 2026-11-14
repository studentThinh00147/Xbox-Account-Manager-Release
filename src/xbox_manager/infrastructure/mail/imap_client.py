"""Blocking IMAP SSL operations wrapped in asyncio.to_thread."""

import asyncio
import contextlib
import imaplib
import ssl
from datetime import UTC, date, datetime
from typing import Any, Protocol

from xbox_manager.core.exceptions import MailAuthError, MailServerError

DEFAULT_IMAP_PORT = 993
DEFAULT_COMMAND_TIMEOUT_SECONDS = 15.0

_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)


class ImapClientProtocol(Protocol):
    async def connect(self) -> None: ...

    async def login(self, username: str, password: str) -> None: ...

    async def select_readonly(self, mailbox: str = "INBOX") -> None: ...

    async def search_uids(self, sender: str, since: date) -> list[str]: ...

    async def fetch_raw(self, uid: str) -> bytes: ...

    async def logout(self) -> None: ...


def format_imap_date(value: date | datetime) -> str:
    day = value.day
    month = _MONTHS[value.month - 1]
    year = value.year
    return f"{day:02d}-{month}-{year}"


def _quote_sender(sender: str) -> str:
    sanitized = sender.replace("\\", "").replace('"', "").strip()
    return f'"{sanitized}"'


def create_imap_ssl_context(verify_ssl: bool = False) -> ssl.SSLContext:
    """Create an SSL context for IMAP TLS connections.

    When verify_ssl is False, certificate validation and hostname checking
    are disabled to support self-signed and custom domain mail certificates.
    """
    ctx = ssl.create_default_context()
    if not verify_ssl:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    return ctx


class ImapClient:
    """Minimal IMAP SSL client using EXAMINE and BODY.PEEK semantics."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_IMAP_PORT,
        timeout: float = DEFAULT_COMMAND_TIMEOUT_SECONDS,
        ssl_context: ssl.SSLContext | None = None,
        verify_ssl: bool = False,
    ) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._ssl_context = ssl_context
        self._verify_ssl = verify_ssl
        self._connection: imaplib.IMAP4_SSL | None = None

    @property
    def is_connected(self) -> bool:
        return self._connection is not None

    def _require_connection(self) -> imaplib.IMAP4_SSL:
        if self._connection is None:
            raise MailServerError("IMAP connection has not been established.")
        return self._connection

    async def connect(self) -> None:
        context = self._ssl_context or create_imap_ssl_context(self._verify_ssl)
        host = self._host
        port = self._port
        timeout = self._timeout

        def _open() -> imaplib.IMAP4_SSL:
            return imaplib.IMAP4_SSL(host, port, ssl_context=context, timeout=timeout)

        try:
            connection = await asyncio.to_thread(_open)
            sock = getattr(connection, "sock", None)
            if sock is not None:
                sock.settimeout(timeout)
            self._connection = connection
        except (imaplib.IMAP4.error, OSError) as exc:
            raise MailServerError(
                f"Unable to connect to IMAP server {host}:{port}.",
                safe_details=type(exc).__name__,
            ) from exc

    async def login(self, username: str, password: str) -> None:
        connection = self._require_connection()
        try:
            await asyncio.to_thread(connection.login, username, password)
        except imaplib.IMAP4.error as exc:
            raise MailAuthError(
                "Mailbox authentication was rejected.",
                safe_details=type(exc).__name__,
            ) from exc
        except OSError as exc:
            raise MailServerError(
                "Mail server connection failed during authentication.",
                safe_details=type(exc).__name__,
            ) from exc

    async def select_readonly(self, mailbox: str = "INBOX") -> None:
        connection = self._require_connection()
        try:
            status, _ = await asyncio.to_thread(connection.select, mailbox, True)
        except (imaplib.IMAP4.error, OSError) as exc:
            raise MailServerError(
                "Unable to select the mailbox in read-only mode.",
                safe_details=type(exc).__name__,
            ) from exc
        if status != "OK":
            raise MailServerError("Mail server rejected the read-only mailbox selection.")

    async def search_uids(self, sender: str, since: date) -> list[str]:
        connection = self._require_connection()
        quoted_sender = _quote_sender(sender)
        since_value = format_imap_date(since)
        try:
            status, data = await asyncio.to_thread(
                connection.uid,
                "SEARCH",
                "FROM",
                quoted_sender,
                "SINCE",
                since_value,
            )
        except (imaplib.IMAP4.error, OSError) as exc:
            raise MailServerError(
                "IMAP UID SEARCH failed.",
                safe_details=type(exc).__name__,
            ) from exc
        if status != "OK":
            raise MailServerError("Mail server rejected the UID SEARCH command.")
        return _parse_search_uids(data)

    async def fetch_raw(self, uid: str) -> bytes:
        connection = self._require_connection()
        try:
            status, data = await asyncio.to_thread(
                connection.uid,
                "FETCH",
                uid,
                "(BODY.PEEK[])",
            )
        except (imaplib.IMAP4.error, OSError) as exc:
            raise MailServerError(
                "IMAP UID FETCH failed.",
                safe_details=type(exc).__name__,
            ) from exc
        if status != "OK":
            raise MailServerError("Mail server rejected the UID FETCH command.")
        for item in data or []:
            if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], bytes):
                return item[1]
        return b""

    async def logout(self) -> None:
        connection = self._connection
        self._connection = None
        if connection is None:
            return

        def _close() -> None:
            with contextlib.suppress(imaplib.IMAP4.error, OSError):
                connection.logout()
            # Force the socket closed when logout blocks or the server already
            # dropped the connection, preventing CLOSE_WAIT descriptor leaks.
            sock = getattr(connection, "sock", None)
            if sock is not None:
                with contextlib.suppress(OSError):
                    sock.shutdown(2)
                with contextlib.suppress(OSError):
                    sock.close()

        await asyncio.to_thread(_close)

    async def __aenter__(self) -> "ImapClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.logout()


def _parse_search_uids(data: list[Any] | None) -> list[str]:
    uids: list[str] = []
    for item in data or []:
        if isinstance(item, bytes):
            tokens = item.decode("ascii", errors="ignore").split()
        elif isinstance(item, str):
            tokens = item.split()
        else:
            continue
        for token in tokens:
            if token.isdigit() and token not in uids:
                uids.append(token)
    return uids


def utc_today(value: datetime) -> date:
    normalized = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
    return normalized.date()
