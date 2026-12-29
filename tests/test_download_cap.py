"""GET download cap in C2Handler._handle_file_request (#137).

PUT uploads and POST results are refused with 413 before the body is read.
Download had no equivalent: `f.read()` on a path the implant names read the
whole file into memory before encrypting it. These pin that a file over
`server.max_upload_bytes` is refused before `read()`, that one under it still
serves, and that 0/null stays unlimited.
"""
import io
from urllib.parse import quote

import pytest

from c2.crypto.encryption import create_cipher
from c2.server.handler import C2Handler


@pytest.fixture(autouse=True)
def _reset_uri_map():
    C2Handler.uri_map = None
    yield
    C2Handler.uri_map = None


@pytest.fixture
def cipher():
    return create_cipher("test-key")


def make(minimal_config, cipher, filepath, max_bytes="unset"):
    cfg = minimal_config
    if max_bytes != "unset":
        cfg._data["server"]["max_upload_bytes"] = max_bytes

    token = cipher.encrypt(str(filepath).encode()).decode()
    h = object.__new__(C2Handler)
    h.path = f"/author?name={quote(token, safe='')}"
    h.config = cfg
    h.profile = None
    h.client_address = ("127.0.0.1", 12345)
    h.wfile = io.BytesIO()
    h._cipher = cipher
    h.status = None

    def send_response(code, message=None):
        h.status = code

    h.send_response = send_response
    h.send_header = lambda key, value: None
    h.end_headers = lambda: None
    return h


class TestDownloadSizeLimit:
    def test_file_over_the_cap_is_refused_before_reading(self, minimal_config, cipher, tmp_path):
        big = tmp_path / "big.bin"
        big.write_bytes(b"x" * 200)
        h = make(minimal_config, cipher, big, max_bytes=32)
        C2Handler._handle_file_request(h)
        assert h.status == 413
        # Nothing was served: no encrypted body was written.
        assert h.wfile.getvalue() == b""

    def test_file_under_the_cap_is_served(self, minimal_config, cipher, tmp_path):
        small = tmp_path / "small.bin"
        content = b"hello download"
        small.write_bytes(content)
        h = make(minimal_config, cipher, small, max_bytes=64)
        C2Handler._handle_file_request(h)
        assert h.status == 200
        assert cipher.decrypt(h.wfile.getvalue()) == content

    def test_zero_means_unlimited(self, minimal_config, cipher, tmp_path):
        big = tmp_path / "big.bin"
        content = b"x" * 200
        big.write_bytes(content)
        h = make(minimal_config, cipher, big, max_bytes=0)
        C2Handler._handle_file_request(h)
        assert h.status == 200
        assert cipher.decrypt(h.wfile.getvalue()) == content

    def test_missing_file_is_404(self, minimal_config, cipher, tmp_path):
        h = make(minimal_config, cipher, tmp_path / "does-not-exist.bin")
        C2Handler._handle_file_request(h)
        assert h.status == 404
