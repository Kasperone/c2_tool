"""mTLS transport: config plumbing, enforcement, and certificate pinning.

Stage 1 of #37. `mtls.enabled` defaults to false, so the existing HTTP path and
every test above this one are unchanged — these tests cover the opt-in path.

The handshake tests generate a throwaway CA and two leaf certificates with the
`openssl` binary, because the properties that matter (a client with no
certificate is refused; a pin mismatch aborts the connection) cannot be observed
without a real TLS handshake. They are skipped rather than failed when openssl is
missing, since the rest of the suite must run anywhere.
"""
import ssl
import threading
import http.server

import pytest

from config import Config, ConfigError
from c2.transport import mtls

openssl_missing = __import__("shutil").which("openssl") is None
needs_openssl = pytest.mark.skipif(openssl_missing, reason="needs the openssl binary")


# --------------------------------------------------------------------------
# Certificates
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def certs(tmp_path_factory):
    """A CA, a server cert for localhost, and a client cert."""
    directory = tmp_path_factory.mktemp("certs")
    return mtls.setup_certs(
        str(directory),
        "localhost",
        subject_alt_names=["localhost", "127.0.0.1"],
        key_bits=2048,
    )


class TestCertificateGeneration:
    @needs_openssl
    def test_setup_certs_produces_every_file(self, certs):
        import os

        for key in ("ca_cert", "ca_key", "server_cert", "server_key",
                    "client_cert", "client_key"):
            assert os.path.isfile(certs[key]), f"{key} missing: {certs[key]}"
            assert os.path.getsize(certs[key]) > 0

    @needs_openssl
    def test_server_cert_identity_matches_its_san(self, certs):
        """`CN=localhost.server` with `SAN=localhost` would verify, but it is confusing;
        the CN must be the hostname the peer dials."""
        import subprocess

        out = subprocess.run(
            ["openssl", "x509", "-in", certs["server_cert"], "-noout", "-subject"],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "CN = localhost" in out or "CN=localhost" in out
        assert ".server" not in out, f"CN was not normalised: {out!r}"

    @needs_openssl
    def test_leaf_keys_are_large_enough_for_openssl_3(self, certs):
        """1024-bit leaves fail with EE_KEY_TOO_SMALL; the setup helper must not emit them."""
        import subprocess

        out = subprocess.run(
            ["openssl", "x509", "-in", certs["server_cert"], "-noout", "-text"],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "Public-Key: (2048 bit)" in out

    @needs_openssl
    def test_fingerprint_is_lowercase_hex_without_separators(self, certs):
        fp = certs["server_fingerprint"]
        assert len(fp) == 64
        assert fp == fp.lower()
        assert ":" not in fp

    def test_missing_openssl_is_an_actionable_config_error(self, monkeypatch):
        def boom(*a, **k):
            raise FileNotFoundError("openssl")

        monkeypatch.setattr(mtls.subprocess, "run", boom)
        with pytest.raises(ConfigError, match="openssl"):
            mtls.generate_ca(".")


# --------------------------------------------------------------------------
# Config plumbing
# --------------------------------------------------------------------------

def mtls_config(tmp_path, **overrides) -> Config:
    block = {
        "enabled": True,
        "ca_cert": str(tmp_path / "ca.crt"),
        "server_cert": str(tmp_path / "server.crt"),
        "server_key": str(tmp_path / "server.key"),
        "client_cert": str(tmp_path / "client.crt"),
        "client_key": str(tmp_path / "client.key"),
        "pinned_server_fingerprint": None,
    }
    block.update(overrides)
    return Config({"mtls": block, "http": {"proxy": None}})


def touch(tmp_path, name: str) -> None:
    (tmp_path / name).write_text("placeholder")


class TestConfigPlumbing:
    def test_disabled_by_default(self):
        assert mtls.mtls_enabled(Config({})) is False
        assert mtls.server_ssl_context_from_config(Config({})) is None
        assert mtls.client_session_from_config(Config({})) is None

    def test_explicitly_disabled_returns_none(self, tmp_path):
        cfg = mtls_config(tmp_path, enabled=False)
        assert mtls.server_ssl_context_from_config(cfg) is None
        assert mtls.client_session_from_config(cfg) is None

    def test_enabled_with_missing_cert_names_the_field(self, tmp_path):
        cfg = mtls_config(tmp_path, server_cert=None)
        with pytest.raises(ConfigError, match="mtls.server_cert"):
            mtls.server_ssl_context_from_config(cfg)

    def test_enabled_with_missing_file_names_the_path(self, tmp_path):
        cfg = mtls_config(tmp_path)
        with pytest.raises(ConfigError, match="missing file"):
            mtls.server_ssl_context_from_config(cfg)

    def test_client_requires_its_own_cert(self, tmp_path):
        for name in ("ca.crt", "client_key"):
            touch(tmp_path, name)
        cfg = mtls_config(tmp_path, client_cert=None)
        with pytest.raises(ConfigError, match="mtls.client_cert"):
            mtls.client_session_from_config(cfg)

    def test_mtls_refuses_to_run_through_a_proxy(self, tmp_path):
        """A TLS-terminating proxy would drop the client cert and the pin."""
        for name in ("ca.crt", "client.crt", "client.key"):
            touch(tmp_path, name)
        cfg = mtls_config(tmp_path)
        cfg._data["http"] = {"proxy": "http://127.0.0.1:3128"}
        with pytest.raises(ConfigError, match="proxy"):
            mtls.client_session_from_config(cfg)

    def test_relative_cert_paths_resolve_against_the_config(self, tmp_path):
        """Same rule as the activity database: certs live next to the config."""
        cfg_dir = tmp_path / "cfg"
        cfg_dir.mkdir()
        path = cfg_dir / "config.yaml"
        path.write_text(
            "mtls:\n  enabled: true\n  ca_cert: ca.crt\n"
            "  server_cert: server.crt\n  server_key: server.key\n"
        )
        for name in ("ca.crt", "server.crt", "server.key"):
            (cfg_dir / name).write_text("x")

        from config import load_config

        cfg = load_config(str(path))
        # It will fail to parse as a certificate, but the error must name the
        # resolved path, proving resolution happened against the config dir.
        with pytest.raises(Exception) as exc:
            mtls.server_ssl_context_from_config(cfg)
        assert "cfg" in str(exc.value) or "ca.crt" in str(exc.value)


# --------------------------------------------------------------------------
# Live handshake
# --------------------------------------------------------------------------

class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


@pytest.fixture
def mtls_server(certs):
    """A one-thread HTTPS server requiring a client certificate."""
    ctx = mtls.create_server_ssl_context(
        certs["server_cert"], certs["server_key"], certs["ca_cert"]
    )
    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Ok)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    port = httpd.socket.getsockname()[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        httpd.shutdown()
        httpd.server_close()


class TestHandshake:
    @needs_openssl
    def test_client_with_certificate_connects(self, certs, mtls_server):
        session = mtls.create_client_session(
            certs["client_cert"], certs["client_key"], certs["ca_cert"]
        )
        resp = session.get(f"https://localhost:{mtls_server}/", timeout=5)
        assert resp.status_code == 200
        assert resp.content == b"ok"

    @needs_openssl
    def test_client_without_certificate_is_refused(self, certs, mtls_server):
        """The property that makes it mutual: no client cert, no connection."""
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(certs["ca_cert"])
        ctx.maximum_version = ssl.TLSVersion.TLSv1_2  # surfaces the alert in-handshake
        with pytest.raises(ssl.SSLError):
            ctx.wrap_socket(
                __import__("socket").create_connection(("127.0.0.1", mtls_server), timeout=5),
                server_hostname="localhost",
            )

    @needs_openssl
    def test_correct_pin_is_accepted(self, certs, mtls_server):
        session = mtls.create_client_session(
            certs["client_cert"], certs["client_key"], certs["ca_cert"],
            pinned_fingerprint=certs["server_fingerprint"],
        )
        assert session.get(f"https://localhost:{mtls_server}/", timeout=5).status_code == 200

    @needs_openssl
    def test_wrong_pin_is_rejected(self, certs, mtls_server):
        """Pinning is the defence against a MITM holding a valid CA-signed cert."""
        session = mtls.create_client_session(
            certs["client_cert"], certs["client_key"], certs["ca_cert"],
            pinned_fingerprint="0" * 64,
        )
        with pytest.raises(Exception) as exc:
            session.get(f"https://localhost:{mtls_server}/", timeout=5)
        assert "SSL" in type(exc.value).__name__ or "SSL" in str(exc.value)

    @needs_openssl
    def test_pin_with_colons_is_normalised(self, certs, mtls_server, tmp_path):
        """A fingerprint pasted from `openssl x509 -fingerprint` keeps its colons."""
        colonised = ":".join(
            certs["server_fingerprint"][i:i + 2]
            for i in range(0, 64, 2)
        ).upper()
        for name in ("ca.crt", "client.crt", "client.key"):
            (tmp_path / name).write_text("x")
        import shutil
        for key, name in (("ca_cert", "ca.crt"), ("client_cert", "client.crt"),
                          ("client_key", "client.key")):
            shutil.copy(certs[key], tmp_path / name)

        cfg = mtls_config(tmp_path, pinned_server_fingerprint=colonised)
        session = mtls.client_session_from_config(cfg)
        assert session is not None
        assert session.get(f"https://localhost:{mtls_server}/", timeout=5).status_code == 200
