"""`server.storage_dir` resolves beside the config file, like every other path (#126).

The server creates the directory at startup and the handler writes uploads into it.
If either uses the process CWD, the two can disagree and evidence lands somewhere
neither the operator nor the config points at.
"""
import io
from urllib.parse import quote

import pytest
import yaml

from c2.crypto.encryption import create_cipher
from c2.server import server as server_module
from c2.server.handler import C2Handler


@pytest.fixture(autouse=True)
def _reset_uri_map():
    C2Handler.uri_map = None
    yield
    C2Handler.uri_map = None


@pytest.fixture
def cipher():
    return create_cipher("test-key")


def write_config(tmp_path, storage_dir="incoming"):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    path = cfg_dir / "config.yaml"
    server = {"input_timeout": None}
    if storage_dir is not None:
        server["storage_dir"] = storage_dir
    path.write_text(
        yaml.safe_dump(
            {
                "network": {"port": 0, "bind_address": "", "c2_server": "localhost"},
                "encryption": {"key": "test-key", "zip_password": "test-pass"},
                "http": {
                    "cmd_request_path": "/book?isbn=",
                    "file_request_path": "/author?name=",
                    "file_upload_path": "/reviews",
                    "response_path": "/inventory",
                    "cwd_response_path": "/title",
                    "response_key": "index",
                    "user_agent": "Mozilla/5.0 (test)",
                    "proxy": None,
                },
                "beacon": {"sleep_seconds": 60, "jitter_percent": 20},
                "server": server,
                "logging": {"enabled": False, "database": "c2_activity.db"},
                "transport": {"type": "http", "ws_port": 8765, "ws_path": "/ws"},
                "profile": None,
            }
        )
    )
    return path


def run_server_once(cfg, monkeypatch):
    """Start and immediately stop the server, returning the handler's storage path."""
    monkeypatch.setattr(server_module, "_operator_loop", lambda *a, **k: False)
    old_attrs = (
        C2Handler.config,
        C2Handler.session_mgr,
        C2Handler.activity_log,
        C2Handler.profile,
        C2Handler.uri_map,
    )
    try:
        server_module.run_server(cfg, host="127.0.0.1", port=0)
        return C2Handler.config.server.storage_dir
    finally:
        (
            C2Handler.config,
            C2Handler.session_mgr,
            C2Handler.activity_log,
            C2Handler.profile,
            C2Handler.uri_map,
        ) = old_attrs
        C2Handler.uri_map = None


class TestStorageDirResolution:
    def test_handler_resolves_relative_storage_beside_config(
        self, tmp_path, monkeypatch, cipher
    ):
        from config import load_config

        cfg = load_config(write_config(tmp_path))
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        (tmp_path / "cfg" / "incoming").mkdir()
        monkeypatch.chdir(run_dir)

        plaintext = b"evidence"
        name = quote(cipher.encrypt(b"notes.txt").decode(), safe="")
        body = cipher.encrypt(plaintext)
        h = object.__new__(C2Handler)
        h.path = f"/reviews/{name}"
        h.config = cfg
        h.profile = None
        h.rfile = io.BytesIO(body)
        h.wfile = io.BytesIO()
        h.client_address = ("127.0.0.1", 1)
        h.headers = {"Content-Length": str(len(body))}
        h._cipher = cipher
        h.status = None
        h.send_response = lambda code, message=None: setattr(h, "status", code)
        h.end_headers = lambda: None

        C2Handler.do_PUT(h)

        assert h.status == 200
        assert (tmp_path / "cfg" / "incoming" / "notes.txt").read_bytes() == plaintext
        assert not (run_dir / "incoming").exists()

    def test_run_server_creates_storage_beside_config(
        self, tmp_path, monkeypatch
    ):
        from config import load_config

        path = write_config(tmp_path, storage_dir="uploads")
        cfg = load_config(path)
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        monkeypatch.chdir(run_dir)

        resolved = run_server_once(cfg, monkeypatch)

        expected = tmp_path / "cfg" / "uploads"
        assert expected.is_dir()
        assert not (run_dir / "uploads").exists()
        assert resolved == str(expected)

    def test_omitted_storage_dir_defaults_beside_config(self, tmp_path, monkeypatch):
        from config import load_config

        cfg = load_config(write_config(tmp_path, storage_dir=None))
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        monkeypatch.chdir(run_dir)

        resolved = run_server_once(cfg, monkeypatch)

        expected = tmp_path / "cfg" / "incoming"
        assert expected.is_dir()
        assert not (run_dir / "incoming").exists()
        assert resolved == str(expected)

    def test_absolute_storage_dir_is_left_unchanged(self, tmp_path, monkeypatch):
        from config import load_config

        absolute = tmp_path / "elsewhere" / "loot"
        cfg = load_config(write_config(tmp_path, storage_dir=str(absolute)))
        run_dir = tmp_path / "run"
        run_dir.mkdir()
        monkeypatch.chdir(run_dir)

        resolved = run_server_once(cfg, monkeypatch)

        assert absolute.is_dir()
        assert not (tmp_path / "cfg" / "loot").exists()
        assert not (run_dir / "loot").exists()
        assert resolved == str(absolute)
