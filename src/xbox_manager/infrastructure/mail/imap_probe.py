"""IMAP connection probe for DNS, TCP, TLS, and greeting availability."""

import contextlib
import imaplib
import logging
import socket
import ssl
import time

from xbox_manager.core.dto import (
    MailConnectionTestResult,
    MailProbeErrorCode,
    MailProbeStage,
)
from xbox_manager.infrastructure.mail.imap_client import create_imap_ssl_context

DEFAULT_PROBE_TIMEOUT_SECONDS = 5.0

_ERROR_MESSAGES: dict[MailProbeErrorCode, str] = {
    MailProbeErrorCode.DNS_NOT_FOUND: "Không tìm thấy địa chỉ IP của máy chủ. Kiểm tra tên miền.",
    MailProbeErrorCode.CONNECTION_REFUSED: ("Máy chủ từ chối kết nối. Kiểm tra cổng và tường lửa."),
    MailProbeErrorCode.TIMEOUT: "Hết thời gian chờ. Máy chủ không phản hồi.",
    MailProbeErrorCode.TLS_HANDSHAKE_FAILED: (
        "Không thể thiết lập TLS. Cổng có thể không phải IMAPS hoặc cần STARTTLS."
    ),
    MailProbeErrorCode.TLS_CERTIFICATE_INVALID: (
        "Chứng chỉ TLS không hợp lệ hoặc không khớp tên miền."
    ),
    MailProbeErrorCode.IMAP_GREETING_INVALID: (
        "Kết nối thành công nhưng máy chủ không trả về lời chào IMAP hợp lệ."
    ),
    MailProbeErrorCode.HOST_UNREACHABLE: "Không thể kết nối tới máy chủ. Kiểm tra mạng.",
    MailProbeErrorCode.UNKNOWN: "Không thể kiểm tra kết nối do lỗi không xác định.",
}

logger = logging.getLogger("xbox_manager.mail_probe")


class ImapConnectionProbe:
    """Probe an IMAPS endpoint without authenticating any mailbox."""

    def __init__(
        self, timeout_seconds: float = DEFAULT_PROBE_TIMEOUT_SECONDS, verify_ssl: bool = False
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive.")
        self._timeout_seconds = timeout_seconds
        self._verify_ssl = verify_ssl

    @property
    def timeout_seconds(self) -> float:
        return self._timeout_seconds

    def test(self, host: str, port: int) -> MailConnectionTestResult:
        started = time.perf_counter()
        connection: imaplib.IMAP4_SSL | None = None
        try:
            context = create_imap_ssl_context(self._verify_ssl)
            connection = imaplib.IMAP4_SSL(
                host, port, ssl_context=context, timeout=self._timeout_seconds
            )
            latency_ms = int((time.perf_counter() - started) * 1000)
            return MailConnectionTestResult(
                ok=True,
                stage=MailProbeStage.DONE,
                latency_ms=latency_ms,
            )
        except socket.gaierror as exc:
            return self._failure(MailProbeStage.DNS, MailProbeErrorCode.DNS_NOT_FOUND, exc)
        except ConnectionRefusedError as exc:
            return self._failure(MailProbeStage.TCP, MailProbeErrorCode.CONNECTION_REFUSED, exc)
        except TimeoutError as exc:
            return self._failure(MailProbeStage.TCP, MailProbeErrorCode.TIMEOUT, exc)
        except ssl.SSLCertVerificationError as exc:
            return self._failure(
                MailProbeStage.TLS, MailProbeErrorCode.TLS_CERTIFICATE_INVALID, exc
            )
        except ssl.SSLError as exc:
            return self._failure(MailProbeStage.TLS, MailProbeErrorCode.TLS_HANDSHAKE_FAILED, exc)
        except imaplib.IMAP4.error as exc:
            return self._failure(
                MailProbeStage.GREETING, MailProbeErrorCode.IMAP_GREETING_INVALID, exc
            )
        except OSError as exc:
            return self._failure(MailProbeStage.TCP, MailProbeErrorCode.HOST_UNREACHABLE, exc)
        except Exception as exc:
            logger.debug("Unexpected IMAP probe failure", exc_info=True)
            return self._failure(MailProbeStage.DNS, MailProbeErrorCode.UNKNOWN, exc)
        finally:
            if connection is not None:
                with contextlib.suppress(Exception):
                    connection.logout()

    def _failure(
        self,
        stage: MailProbeStage,
        error_code: MailProbeErrorCode,
        exc: BaseException,
    ) -> MailConnectionTestResult:
        logger.debug("IMAP probe failed at stage %s with %s", stage.value, type(exc).__name__)
        return MailConnectionTestResult(
            ok=False,
            stage=stage,
            latency_ms=None,
            error_code=error_code,
            error_message=_ERROR_MESSAGES[error_code],
        )
