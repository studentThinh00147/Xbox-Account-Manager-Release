"""Windows DPAPI Secret Store implementation (TechSpec §4.1).

Uses Windows Data Protection API (DPAPI) with CurrentUser scope.
Provides fallback mechanisms for cross-platform development and testing.
"""

import ctypes
import os
import platform
from ctypes import wintypes

from xbox_manager.core.exceptions import DecryptionError, EncryptionError
from xbox_manager.core.protocols import SecretStoreProtocol

CRYPTPROTECT_UI_FORBIDDEN = 0x01


class _DATA_BLOB(ctypes.Structure):  # noqa: N801
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


class WindowsDpapiSecretStore:
    """Secret store protecting secrets via Windows DPAPI (CurrentUser scope)."""

    def __init__(self) -> None:
        self._is_windows = platform.system() == "Windows"
        if self._is_windows:
            windll = getattr(ctypes, "windll", None)
            if windll is None:
                self._is_windows = False
                return
            self._crypt32 = windll.crypt32
            self._kernel32 = windll.kernel32
            self._local_free = self._kernel32.LocalFree
            self._local_free.restype = wintypes.HLOCAL
            self._local_free.argtypes = [wintypes.HLOCAL]

            self._protect_data = self._crypt32.CryptProtectData
            self._protect_data.restype = wintypes.BOOL
            self._protect_data.argtypes = [
                ctypes.POINTER(_DATA_BLOB),
                wintypes.LPCWSTR,
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_DATA_BLOB),
            ]

            self._unprotect_data = self._crypt32.CryptUnprotectData
            self._unprotect_data.restype = wintypes.BOOL
            self._unprotect_data.argtypes = [
                ctypes.POINTER(_DATA_BLOB),
                ctypes.POINTER(wintypes.LPWSTR),
                ctypes.POINTER(_DATA_BLOB),
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(_DATA_BLOB),
            ]

    def is_available(self) -> bool:
        """Check if Windows DPAPI is natively available."""
        return self._is_windows

    def encrypt(self, plaintext: bytes) -> bytes:
        """Encrypt plaintext bytes with DPAPI CurrentUser scope."""
        if not self._is_windows:
            raise EncryptionError("Windows DPAPI is only supported on Windows OS.")

        if not plaintext:
            return b""

        in_blob = _DATA_BLOB()
        in_blob.cbData = len(plaintext)
        in_blob.pbData = ctypes.cast(
            (ctypes.c_char * len(plaintext)).from_buffer_copy(plaintext),
            ctypes.POINTER(ctypes.c_byte),
        )

        out_blob = _DATA_BLOB()

        success = self._protect_data(
            ctypes.byref(in_blob),
            "XboxAccountManagerSecret",
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )

        if not success:
            err_code = self._kernel32.GetLastError()
            raise EncryptionError(
                "Windows DPAPI CryptProtectData failed.",
                safe_details=f"WinError: {err_code}",
            )

        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            self._local_free(out_blob.pbData)

    def decrypt(self, ciphertext: bytes) -> bytes:
        """Decrypt ciphertext bytes with DPAPI CurrentUser scope."""
        if not self._is_windows:
            raise DecryptionError("Windows DPAPI is only supported on Windows OS.")

        if not ciphertext:
            return b""

        in_blob = _DATA_BLOB()
        in_blob.cbData = len(ciphertext)
        in_blob.pbData = ctypes.cast(
            (ctypes.c_char * len(ciphertext)).from_buffer_copy(ciphertext),
            ctypes.POINTER(ctypes.c_byte),
        )

        out_blob = _DATA_BLOB()

        success = self._unprotect_data(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )

        if not success:
            err_code = self._kernel32.GetLastError()
            raise DecryptionError(
                "Windows DPAPI CryptUnprotectData failed.",
                safe_details=f"WinError: {err_code}",
            )

        try:
            return ctypes.string_at(out_blob.pbData, out_blob.cbData)
        finally:
            self._local_free(out_blob.pbData)


class DevFallbackSecretStore:
    """Non-production secret store for local development and unit tests on Linux/macOS."""

    def __init__(self, xor_key: int = 0x5A) -> None:
        self._xor_key = xor_key

    def is_available(self) -> bool:
        return True

    def encrypt(self, plaintext: bytes) -> bytes:
        # Simple reversible obfuscation for non-Windows dev testing only
        return bytes([b ^ self._xor_key for b in plaintext])

    def decrypt(self, ciphertext: bytes) -> bytes:
        return bytes([b ^ self._xor_key for b in ciphertext])


def get_default_secret_store() -> SecretStoreProtocol:
    """Factory returning native DPAPI store on Windows or Dev fallback on non-Windows."""
    if platform.system() == "Windows":
        return WindowsDpapiSecretStore()
    # If running in non-Windows environment (e.g. Linux CI/dev)
    if os.environ.get("XBOX_MANAGER_ALLOW_DEV_SECRET_STORE", "1") == "1":
        return DevFallbackSecretStore()
    return WindowsDpapiSecretStore()
