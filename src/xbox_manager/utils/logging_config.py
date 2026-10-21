"""Safe logging configuration with automatic redaction and log rotation (TechSpec §7).

Implements LocalAppData directory storage, RotatingFileHandler, and SafeLogFilter
to eliminate token/password leaks into log files.
"""

import logging
import os
import platform
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from xbox_manager.infrastructure.security.sanitizer import mask_token_patterns

DEFAULT_LOG_FORMAT = "[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s"
DEFAULT_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_EXCEPTION_FORMATTER = logging.Formatter()


def get_default_log_dir() -> Path:
    """Determine OS-specific application directory for logs."""
    env_override = os.environ.get("XBOX_MANAGER_LOG_DIR")
    if env_override:
        return Path(env_override)

    system = platform.system()
    if system == "Windows":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base_dir = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base_dir / "XboxAccountManager" / "logs"

    xdg_state = os.environ.get("XDG_STATE_HOME")
    base_dir = Path(xdg_state) if xdg_state else Path.home() / ".local" / "state"
    return base_dir / "XboxAccountManager" / "logs"


class SafeLogFilter(logging.Filter):
    """Filter intercepting and redacting sensitive data in log records before output."""

    def filter(self, record: logging.LogRecord) -> bool:
        formatted_message = record.getMessage()
        record.msg = mask_token_patterns(formatted_message)
        record.args = None
        if record.exc_info:
            record.exc_text = mask_token_patterns(
                _EXCEPTION_FORMATTER.formatException(record.exc_info)
            )
            record.exc_info = None
        if record.stack_info:
            record.stack_info = mask_token_patterns(record.stack_info)
        return True


def setup_logging(
    log_level: int = logging.INFO,
    log_file_path: Path | str | None = None,
    console_output: bool = True,
) -> logging.Logger:
    """Configure root or application logger with SafeLogFilter and rotating handler."""
    logger = logging.getLogger("xbox_manager")
    logger.setLevel(log_level)
    logger.handlers.clear()

    formatter = logging.Formatter(fmt=DEFAULT_LOG_FORMAT, datefmt=DEFAULT_DATE_FORMAT)
    safe_filter = SafeLogFilter()

    if console_output:
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(log_level)
        console_handler.setFormatter(formatter)
        console_handler.addFilter(safe_filter)
        logger.addHandler(console_handler)

    if log_file_path is None:
        log_dir = get_default_log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        target_log_file = log_dir / "xbox_manager.log"
    else:
        target_log_file = Path(log_file_path)
        target_log_file.parent.mkdir(parents=True, exist_ok=True)

    file_handler = RotatingFileHandler(
        str(target_log_file),
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(safe_filter)
    logger.addHandler(file_handler)

    return logger
