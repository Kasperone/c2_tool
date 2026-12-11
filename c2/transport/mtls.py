"""mTLS support — mutual TLS with certificate pinning.

Wired into both entry points, behind `mtls.enabled` in the config:

- `run_server()` calls `server_ssl_context_from_config()` and wraps the listening
  socket, so a handshake is required before any HTTP is parsed.
- `run_client()` calls `client_session_from_config()` and issues every request
  through that `requests.Session`, over `https://`.

The wire payload is unchanged: the Fernet envelope, the paths and the command
semantics are identical. mTLS only puts the existing HTTP inside a mutually
authenticated TLS tunnel, so a captured packet reveals no more than before and a
MITM cannot impersonate either side even with the Fernet key.

Why certificate pinning is an adapter and not an `SSLContext` tweak: `requests`
rejects an `SSLContext` passed as `verify=`, so the only supported route is
mounting an adapter that hands the context to urllib3. Pinning then uses
urllib3's `assert_fingerprint`, which compares the SHA-256 of the peer's
certificate — the same hex form `get_cert_fingerprint()` prints.
"""

import os
import ssl
import subprocess
from typing import Optional

import requests
from requests.adapters import HTTPAdapter

from config import Config, ConfigError

# Enforced on both sides. TLS 1.2 is the floor; a teaching repo should not be
# demonstrating 1.0/1.1 handshakes.
MIN_TLS_VERSION = ssl.TLSVersion.TLSv1_2


# --------------------------------------------------------------------------
# Certificate generation (development helper; needs the openssl binary)
# --------------------------------------------------------------------------

def _openssl(args: list[str]) -> None:
    """Run openssl, converting a missing binary into an actionable error."""
    try:
        subprocess.run(args, check=True, capture_output=True)
    except FileNotFoundError as exc:
        raise ConfigError(
            "mTLS certificate generation needs the `openssl` binary on PATH"
        ) from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or b"").decode(errors="replace").strip()
        raise ConfigError(f"openssl failed: {detail or exc.returncode}") from exc


def _san_extension(hostnames: list[str], path: str) -> str:
    """Write a subjectAltName extension file and return its path."""
    entries = []
    for name in hostnames:
        kind = "IP" if name.replace(".", "").isdigit() else "DNS"
        entries.append(f"{kind}:{name}")
    with open(path, "w") as f:
        f.write("subjectAltName=" + ",".join(entries) + "\n")
    return path


def generate_ca(root_dir: str = ".", key_bits: int = 4096) -> tuple[str, str]:
    """Generate a self-signed CA certificate and private key.

    Returns (ca_cert_path, ca_key_path).
    """
    ca_key = os.path.join(root_dir, "ca.key")
    ca_cert = os.path.join(root_dir, "ca.crt")

    _openssl([
        "openssl", "req", "-x509", "-newkey", f"rsa:{key_bits}",
        "-keyout", ca_key,
        "-out", ca_cert,
        "-days", "3650",
        "-nodes",
        "-subj", "/C=US/ST=State/L=City/O=C2/OU=Operations/CN=C2 Root CA",
    ])

    print(f"CA certificate: {ca_cert}")
    print(f"CA private key: {ca_key}")
    return ca_cert, ca_key


def generate_implant_cert(
    ca_cert: str,
    ca_key: str,
    hostname: str = "implant",
    output_dir: str = ".",
    key_bits: int = 2048,
    subject_alt_names: Optional[list[str]] = None,
    file_prefix: Optional[str] = None,
) -> tuple[str, str]:
    """Generate a certificate signed by the CA.

    Returns (cert_path, key_path). `subject_alt_names` is what makes hostname
    verification succeed: a certificate whose only identity is the legacy
    `CN=` fails modern verification against `https://127.0.0.1`, and the
    handshake error ("IP address mismatch") looks like a code bug rather than a
    certificate one. Pass the hostnames the peer will dial.

    `file_prefix` names the output files; it defaults to `hostname`, which keeps
    the common case simple while letting the server cert be `server.crt` with
    `CN=localhost` instead of a `CN=localhost.server` that matches nothing.
    """
    prefix = file_prefix or hostname
    key_path = os.path.join(output_dir, f"{prefix}.key")
    csr_path = os.path.join(output_dir, f"{prefix}.csr")
    cert_path = os.path.join(output_dir, f"{prefix}.crt")
    ext_path = os.path.join(output_dir, f"{prefix}.ext")

    _openssl([
        "openssl", "req", "-newkey", f"rsa:{key_bits}",
        "-keyout", key_path,
        "-out", csr_path,
        "-nodes",
        "-subj", f"/CN={hostname}",
    ])

    san = _san_extension(subject_alt_names or [hostname], ext_path)
    _openssl([
        "openssl", "x509", "-req",
        "-in", csr_path,
        "-CA", ca_cert,
        "-CAkey", ca_key,
        "-CAcreateserial",
        "-out", cert_path,
        "-days", "365",
        "-extfile", san,
    ])

    for scratch in (csr_path, ext_path):
        try:
            os.remove(scratch)
        except OSError:
            pass
    print(f"Certificate: {cert_path}")
    print(f"Private key: {key_path}")
    return cert_path, key_path


def generate_server_cert(
    ca_cert: str,
    ca_key: str,
    hostname: str,
    output_dir: str = ".",
    key_bits: int = 2048,
    subject_alt_names: Optional[list[str]] = None,
) -> tuple[str, str]:
    """Generate a certificate for the C2 server, signed by the CA.

    `hostname` is both the CN and the default SAN, so `https://<hostname>` verifies.
    """
    return generate_implant_cert(
        ca_cert, ca_key, hostname, output_dir,
        key_bits=key_bits,
        subject_alt_names=subject_alt_names or [hostname],
        file_prefix=f"{hostname}.server",
    )


def get_cert_fingerprint(cert_path: str) -> str:
    """SHA-256 fingerprint of a certificate, lowercase hex without separators."""
    result = subprocess.run(
        ["openssl", "x509", "-in", cert_path, "-noout", "-fingerprint", "-sha256"],
        capture_output=True,
        text=True,
        check=True,
    )
    output = result.stdout.strip()
    fp = output.split("=", 1)[1] if "=" in output else output
    return fp.replace(":", "").lower()


def setup_certs(
    ca_dir: str = ".",
    server_hostname: str = "c2server",
    subject_alt_names: Optional[list[str]] = None,
    key_bits: int = 4096,
) -> dict:
    """Generate a CA plus server and client certificates in one call.

    Leaf keys are 2048-bit: OpenSSL 3.0 refuses anything smaller with
    `EE_KEY_TOO_SMALL`, and 1024-bit RSA is not defensible anyway. The CA gets
    `key_bits`.

    Returns a dict with every path the `mtls:` config block wants, plus the
    server fingerprint for pinning.
    """
    leaf_bits = max(2048, key_bits // 2)
    ca_cert, ca_key = generate_ca(ca_dir, key_bits=key_bits)
    server_cert, server_key = generate_server_cert(
        ca_cert, ca_key, server_hostname, ca_dir,
        key_bits=leaf_bits,
        subject_alt_names=subject_alt_names or [server_hostname],
    )
    client_cert, client_key = generate_implant_cert(
        ca_cert, ca_key, "c2client", ca_dir,
        key_bits=leaf_bits,
        subject_alt_names=["c2client"],
        file_prefix="c2client",
    )
    return {
        "ca_cert": ca_cert,
        "ca_key": ca_key,
        "server_cert": server_cert,
        "server_key": server_key,
        "client_cert": client_cert,
        "client_key": client_key,
        "server_fingerprint": get_cert_fingerprint(server_cert),
    }


# --------------------------------------------------------------------------
# SSL contexts
# --------------------------------------------------------------------------

def _load_chain(ctx: ssl.SSLContext, cert: str, key: str) -> None:
    """load_cert_chain, with the path in the error when the PEM is unusable.

    OpenSSL reports this as `[SSL] PEM lib (_ssl.c:3845)` with no indication of
    which file it did not like, which is a miserable thing to debug on a config
    with four certificate paths.
    """
    try:
        ctx.load_cert_chain(cert, key)
    except ssl.SSLError as exc:
        raise ConfigError(
            f"cannot load the certificate/key pair ({cert}, {key}): {exc}. "
            "Both must be PEM files and the key must match the certificate."
        ) from exc


def _load_ca(ctx: ssl.SSLContext, ca_cert: str) -> None:
    try:
        ctx.load_verify_locations(ca_cert)
    except (ssl.SSLError, OSError) as exc:
        raise ConfigError(f"cannot load the CA certificate {ca_cert}: {exc}") from exc


def create_server_ssl_context(
    server_cert: str,
    server_key: str,
    ca_cert: str,
) -> ssl.SSLContext:
    """Server context that demands a client certificate signed by the CA."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    _load_chain(ctx, server_cert, server_key)
    _load_ca(ctx, ca_cert)
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = MIN_TLS_VERSION
    return ctx


def create_client_ssl_context(
    client_cert: str,
    client_key: str,
    ca_cert: str,
) -> ssl.SSLContext:
    """Client context that presents our certificate and verifies the server's."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    _load_chain(ctx, client_cert, client_key)
    _load_ca(ctx, ca_cert)
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = MIN_TLS_VERSION
    return ctx


# --------------------------------------------------------------------------
# requests integration
# --------------------------------------------------------------------------

class SSLContextAdapter(HTTPAdapter):
    """A transport adapter that uses a prepared `SSLContext`.

    `requests` refuses an `SSLContext` in `verify=`, so the context has to reach
    urllib3 this way. When a fingerprint is given it is handed to urllib3 as
    `assert_fingerprint`, which aborts the connection unless the peer's
    certificate hashes to exactly that value.
    """

    def __init__(self, ssl_context: ssl.SSLContext, pinned_fingerprint: str | None = None):
        self._ssl_context = ssl_context
        self._pinned_fingerprint = pinned_fingerprint
        super().__init__()

    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = self._ssl_context
        if self._pinned_fingerprint:
            kwargs["assert_fingerprint"] = self._pinned_fingerprint
        return super().init_poolmanager(*args, **kwargs)


def create_client_session(
    client_cert: str,
    client_key: str,
    ca_cert: str,
    pinned_fingerprint: str | None = None,
) -> requests.Session:
    """A `requests.Session` that speaks mTLS, optionally pinned."""
    ctx = create_client_ssl_context(client_cert, client_key, ca_cert)
    session = requests.Session()
    session.mount("https://", SSLContextAdapter(ctx, pinned_fingerprint))
    return session


# --------------------------------------------------------------------------
# Config plumbing
# --------------------------------------------------------------------------

def mtls_enabled(cfg: Config) -> bool:
    """Whether the config turns mTLS on. Absent block means off."""
    block = cfg.get("mtls") or {}
    return bool(block.get("enabled"))


def _resolve(cfg: Config, value: str | None, label: str) -> str:
    """Resolve a cert path from the config and check it exists."""
    if not value:
        raise ConfigError(
            f"mtls.enabled is true but mtls.{label} is not set; point it at a PEM file"
        )
    path = cfg.resolve_path(value) if hasattr(cfg, "resolve_path") else os.path.abspath(value)
    if not os.path.isfile(path):
        raise ConfigError(f"mtls.{label} points at a missing file: {path}")
    return path


def server_ssl_context_from_config(cfg: Config) -> ssl.SSLContext | None:
    """Server context from the `mtls:` block, or None when mTLS is off."""
    if not mtls_enabled(cfg):
        return None
    block = cfg.get("mtls") or {}
    ctx = create_server_ssl_context(
        _resolve(cfg, block.get("server_cert"), "server_cert"),
        _resolve(cfg, block.get("server_key"), "server_key"),
        _resolve(cfg, block.get("ca_cert"), "ca_cert"),
    )
    return ctx


def client_session_from_config(cfg: Config) -> requests.Session | None:
    """Client session from the `mtls:` block, or None when mTLS is off.

    Refuses to combine mTLS with `http.proxy`: a proxy that terminates TLS would
    bypass both the client certificate and the pin, which is exactly the silent
    downgrade this module exists to prevent. Failing loudly is the honest
    option until proxied mTLS is actually implemented and tested.
    """
    if not mtls_enabled(cfg):
        return None
    if (cfg.get("http") or {}).get("proxy"):
        raise ConfigError(
            "mtls.enabled cannot be combined with http.proxy yet: the proxy would "
            "terminate TLS, dropping the client certificate and the pin. Unset "
            "http.proxy or disable mTLS."
        )
    block = cfg.get("mtls") or {}
    pin = block.get("pinned_server_fingerprint")
    if pin:
        pin = str(pin).replace(":", "").lower()
    return create_client_session(
        _resolve(cfg, block.get("client_cert"), "client_cert"),
        _resolve(cfg, block.get("client_key"), "client_key"),
        _resolve(cfg, block.get("ca_cert"), "ca_cert"),
        pinned_fingerprint=pin,
    )


def client_ssl_context_from_config(cfg: Config) -> tuple[ssl.SSLContext | None, str | None]:
    """`(context, pin)` for a client that is not `requests` — the wss transport.

    Same validation and the same proxy refusal as `client_session_from_config`,
    returned as the pieces a WebSocket client can actually use. Pinning cannot be
    a `requests` adapter here, so the pin comes back for the caller to compare
    against the peer certificate it sees.
    """
    if not mtls_enabled(cfg):
        return None, None
    if (cfg.get("http") or {}).get("proxy"):
        raise ConfigError(
            "mtls.enabled cannot be combined with http.proxy yet: the proxy would "
            "terminate TLS, dropping the client certificate and the pin. Unset "
            "http.proxy or disable mTLS."
        )
    block = cfg.get("mtls") or {}
    pin = block.get("pinned_server_fingerprint")
    if pin:
        pin = str(pin).replace(":", "").lower()
    ctx = create_client_ssl_context(
        _resolve(cfg, block.get("client_cert"), "client_cert"),
        _resolve(cfg, block.get("client_key"), "client_key"),
        _resolve(cfg, block.get("ca_cert"), "ca_cert"),
    )
    return ctx, pin

