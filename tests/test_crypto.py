"""Fernet wrapper: key padding and encrypt/decrypt round trips."""
import pytest

from c2.crypto.encryption import create_cipher, pad_key


class TestPadKey:
    def test_pads_to_32_by_default(self):
        padded = pad_key("abc")
        assert padded.startswith("abc")
        assert len(padded) == 32
        assert set(padded[3:]) == {"P"}

    def test_exact_32_is_unchanged(self):
        key = "x" * 32
        assert pad_key(key) == key

    def test_empty_key_is_left_alone(self):
        # 0 is already a multiple of 32, so the loop never runs. An empty key is
        # rejected upstream: run_server() raises ConfigError("config is missing
        # encryption.key") before a cipher is ever built.
        assert pad_key("") == ""

    def test_empty_key_cannot_build_a_cipher(self):
        with pytest.raises(ValueError):
            create_cipher("")

    @pytest.mark.parametrize("length", [1, 5, 31, 32])
    def test_result_is_a_multiple_of_32(self, length):
        assert len(pad_key("k" * length)) % 32 == 0

    def test_over_32_key_pads_to_64(self):
        # 33 bytes rounds up to the next multiple of 32, not to 32.
        assert len(pad_key("x" * 33)) == 64


class TestCipher:
    def test_round_trip(self):
        cipher = create_cipher("test-key")
        assert cipher.decrypt(cipher.encrypt(b"hello")) == b"hello"

    def test_round_trip_unicode(self):
        cipher = create_cipher("test-key")
        text = "héllo wörld ✓".encode()
        assert cipher.decrypt(cipher.encrypt(text)) == text

    def test_round_trip_empty(self):
        cipher = create_cipher("test-key")
        assert cipher.decrypt(cipher.encrypt(b"")) == b""

    def test_tokens_differ_per_call(self):
        cipher = create_cipher("test-key")
        assert cipher.encrypt(b"same") != cipher.encrypt(b"same")

    def test_ciphertext_does_not_leak_plaintext(self):
        cipher = create_cipher("test-key")
        assert b"secret" not in cipher.encrypt(b"secret")

    def test_same_key_interoperates(self):
        a = create_cipher("shared")
        b = create_cipher("shared")
        assert b.decrypt(a.encrypt(b"x")) == b"x"

    def test_different_key_cannot_decrypt(self):
        a = create_cipher("key-one")
        b = create_cipher("key-two")
        with pytest.raises(Exception):
            b.decrypt(a.encrypt(b"x"))

    def test_token_is_urlsafe_and_quotes_cleanly(self):
        from urllib.parse import quote, unquote

        cipher = create_cipher("test-key")
        token = cipher.encrypt(b"payload").decode()
        # The handler unquotes path segments; that round trip must be lossless.
        assert unquote(quote(token, safe="")) == token

    def test_quoted_token_decrypts_after_unquote(self):
        from urllib.parse import quote, unquote

        cipher = create_cipher("test-key")
        token = cipher.encrypt(b"payload").decode()
        quoted = quote(token, safe="")
        assert cipher.decrypt(unquote(quoted).encode()) == b"payload"

    def test_quoted_token_is_not_decryptable_raw(self):
        # Regression guard: this is the bug that made every beacon 400.
        from urllib.parse import quote

        cipher = create_cipher("test-key")
        token = cipher.encrypt(b"payload").decode()
        quoted = quote(token, safe="")
        assert quoted != token
        with pytest.raises(Exception):
            cipher.decrypt(quoted.encode())
