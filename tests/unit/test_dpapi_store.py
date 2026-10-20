"""Unit tests for Windows DPAPI Secret Store and DevFallbackSecretStore."""

import pytest

from xbox_manager.core.exceptions import DecryptionError, EncryptionError
from xbox_manager.infrastructure.security.dpapi_store import (
    DevFallbackSecretStore,
    WindowsDpapiSecretStore,
    get_default_secret_store,
)


@pytest.mark.unit
class TestSecretStores:
    """Verify DevFallbackSecretStore roundtrip and WindowsDpapiSecretStore guard rails."""

    def test_dev_fallback_secret_store_roundtrip(self) -> None:
        store = DevFallbackSecretStore(xor_key=0x42)
        assert store.is_available() is True

        original = b"super_secret_auth_token_12345"
        ciphertext = store.encrypt(original)
        assert ciphertext != original
        decrypted = store.decrypt(ciphertext)
        assert decrypted == original

    def test_get_default_secret_store(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("XBOX_MANAGER_ALLOW_DEV_SECRET_STORE", "1")
        store = get_default_secret_store()
        assert store.is_available() is True

    def test_windows_dpapi_store_on_non_windows(self) -> None:
        store = WindowsDpapiSecretStore()
        if not store.is_available():
            with pytest.raises(EncryptionError):
                store.encrypt(b"test")
            with pytest.raises(DecryptionError):
                store.decrypt(b"test")
