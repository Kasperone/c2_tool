"""Upload handling in C2Handler.do_PUT.

Covers the guards added for the missing size limit: the server must reject an
oversized or malformed Content-Length *before* reading the body, must not answer
200 when decryption fails, and must never leave a truncated file behind.
"""
import io
from urllib.parse import quote

import pytest

from c2.crypto.encryption import create_cipher
from c2.server.handler import C2Handler, DEFAULT_MAX_UPLOAD_BYTES


@pytest.fixture(autouse=True)
def _reset_uri_map():
    C2Handler.uri_map = None
    yield
    C2Handler.uri_map = None


@pytest.fixture
def cipher():
    return create_cipher("test-key")


def encrypted_name(cipher, name="notes.txt") -> str:
    return quote(cipher.encrypt(name.encode()).decode(), safe="")


def make(minimal_config, cipher, body=b"", name="notes.txt",
         content_length="auto", storage=None, max_bytes="unset"):
    """A real C2Handler object with only the socket parts stubbed out."""
    cfg = minimal_config
    if storage is not None:
        cfg.set("server.storage_dir", str(storage))
    if max_bytes != "unset":
        cfg._data["server"]["max_upload_bytes"] = max_bytes

    h = object.__new__(C2Handler)
    h.path = f"/reviews/{encrypted_name(cipher, name)}"
    h.config = cfg
    h.profile = None
    h.rfile = io.BytesIO(body)
    h.wfile = io.BytesIO()
    h.client_address = ("127.0.0.1", 12345)
    h.headers = {}
    if content_length == "auto":
        content_length = str(len(body))
    if content_length is not None:
        h.headers["Content-Length"] = content_length
    h._cipher = cipher
    h.status = None

    def send_response(code, message=None):
        h.status = code

    h.send_response = send_response
    h.end_headers = lambda: None
    return h


class TestSuccessfulUpload:
    def test_writes_the_decrypted_file(self, minimal_config, cipher, tmp_path):
        plaintext = b"hello from the implant"
        h = make(minimal_config, cipher, body=cipher.encrypt(plaintext), storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.status == 200
        assert (tmp_path / "notes.txt").read_bytes() == plaintext

    def test_no_leftover_part_file(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=cipher.encrypt(b"x"), storage=tmp_path)
        C2Handler.do_PUT(h)
        assert not list(tmp_path.glob("*.part"))

    def test_filename_is_basename_only(self, minimal_config, cipher, tmp_path):
        """Path traversal in the encrypted name must not escape storage_dir."""
        h = make(minimal_config, cipher, body=cipher.encrypt(b"x"),
                 name="../../etc/evil", storage=tmp_path)
        C2Handler.do_PUT(h)
        assert (tmp_path / "evil").exists()
        assert not (tmp_path.parent / "etc").exists()


class TestSizeLimit:
    def test_oversized_is_refused_before_reading(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=b"", content_length="9999999999",
                 storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.status == 413
        assert not list(tmp_path.iterdir())

    def test_body_is_not_consumed_when_refused(self, minimal_config, cipher, tmp_path):
        # If the server read first, rfile would be drained.
        h = make(minimal_config, cipher, body=b"1234567890",
                 content_length="9999999999", storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.rfile.tell() == 0

    def test_at_the_limit_is_allowed(self, minimal_config, cipher, tmp_path):
        body = cipher.encrypt(b"x" * 10)
        h = make(minimal_config, cipher, body=body, content_length=str(len(body)),
                 storage=tmp_path, max_bytes=len(body))
        C2Handler.do_PUT(h)
        assert h.status == 200

    def test_one_over_the_limit_is_refused(self, minimal_config, cipher, tmp_path):
        body = cipher.encrypt(b"x" * 10)
        h = make(minimal_config, cipher, body=body, content_length=str(len(body)),
                 storage=tmp_path, max_bytes=len(body) - 1)
        C2Handler.do_PUT(h)
        assert h.status == 413

    def test_zero_means_unlimited(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=cipher.encrypt(b"x"),
                 content_length="100000000", storage=tmp_path, max_bytes=0)
        # Would be refused under a cap; with 0 it gets as far as reading, and the
        # short body then fails to decrypt rather than returning 413.
        C2Handler.do_PUT(h)
        assert h.status != 413

    def test_absent_key_uses_the_default(self, minimal_config):
        minimal_config._data["server"].pop("max_upload_bytes", None)
        assert C2Handler._max_upload_bytes(
            type("H", (), {"config": minimal_config})()
        ) == DEFAULT_MAX_UPLOAD_BYTES

    def test_garbage_value_falls_back(self, minimal_config):
        minimal_config._data["server"]["max_upload_bytes"] = "not-a-number"
        h = type("H", (), {"config": minimal_config})()
        assert C2Handler._max_upload_bytes(h) == DEFAULT_MAX_UPLOAD_BYTES

    def test_none_means_unlimited(self, minimal_config):
        # Assign directly: Config.set() ignores None by design.
        minimal_config._data["server"]["max_upload_bytes"] = None
        h = type("H", (), {"config": minimal_config})()
        assert C2Handler._max_upload_bytes(h) == 0


class TestBadInput:
    def test_missing_content_length(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=b"x", content_length=None, storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.status == 400

    def test_non_numeric_content_length(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=b"x", content_length="eighty", storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.status == 400

    def test_negative_content_length(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=b"x", content_length="-5", storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.status == 400

    def test_undecryptable_body_is_400_not_200(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=b"not-a-fernet-token", storage=tmp_path)
        C2Handler.do_PUT(h)
        assert h.status == 400
        assert not list(tmp_path.iterdir())

    def test_undecryptable_filename_is_400(self, minimal_config, cipher, tmp_path):
        cfg = minimal_config
        cfg.set("server.storage_dir", str(tmp_path))
        h = object.__new__(C2Handler)
        h.path = "/reviews/%%%not-a-token%%%"
        h.config = cfg
        h.profile = None
        h.rfile = io.BytesIO(b"")
        h.wfile = io.BytesIO()
        h.client_address = ("127.0.0.1", 1)
        h.headers = {"Content-Length": "0"}
        h._cipher = cipher
        h.status = None
        h.send_response = lambda code, message=None: setattr(h, "status", code)
        h.end_headers = lambda: None
        C2Handler.do_PUT(h)
        assert h.status == 400

    def test_unwritable_storage_is_500(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, body=cipher.encrypt(b"x"),
                 storage=tmp_path / "missing" / "deep")
        C2Handler.do_PUT(h)
        assert h.status == 500
