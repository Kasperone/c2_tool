"""Which command channel the config asks for.

Kept dependency-free and separate from `websocket.py` so `run_server()` can read
the selector, print the chosen transport, and only then import the optional
`websockets` package when the answer is actually "websocket".
"""

from config import Config, ConfigError

TRANSPORT_HTTP = "http"
TRANSPORT_WEBSOCKET = "websocket"
VALID_TRANSPORTS = (TRANSPORT_HTTP, TRANSPORT_WEBSOCKET)

DEFAULT_WS_PORT = 8765
DEFAULT_WS_PATH = "/ws"


def transport_type(cfg: Config) -> str:
    """The configured command channel: "http" (default) or "websocket".

    An unknown value is an error rather than a fallback: silently beaconing over
    HTTP when the operator asked for WebSocket would look like success right up
    until the port they opened turns out to be unused.
    """
    block = cfg.get("transport") or {}
    value = block.get("type", TRANSPORT_HTTP)
    if value is None:
        return TRANSPORT_HTTP
    if not isinstance(value, str):
        raise ConfigError(
            f"transport.type must be a string, got {type(value).__name__} ({value!r})"
        )
    normalised = value.strip().lower()
    if normalised not in VALID_TRANSPORTS:
        choices = ", ".join(VALID_TRANSPORTS)
        raise ConfigError(f"transport.type must be one of: {choices} (got {value!r})")
    return normalised


def websocket_port(cfg: Config) -> int:
    """The WebSocket listener's port. 0 binds an ephemeral port; it is printed."""
    value = (cfg.get("transport") or {}).get("ws_port", DEFAULT_WS_PORT)
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"transport.ws_port must be an integer, got {value!r}") from exc
    if not 0 <= port <= 65535:
        raise ConfigError(f"transport.ws_port must be between 0 and 65535, got {port}")
    return port


def websocket_path(cfg: Config) -> str:
    """The request path the WebSocket handshake must use."""
    value = (cfg.get("transport") or {}).get("ws_path")
    if value is None:
        return DEFAULT_WS_PATH
    if not isinstance(value, str) or not value.startswith("/"):
        raise ConfigError(f"transport.ws_path must start with '/', got {value!r}")
    return value


def websocket_url(cfg: Config, host: str, port: int, secure: bool = False) -> str:
    """Full ws:// (or wss://) URL for an implant to dial."""
    scheme = "wss" if secure else "ws"
    return f"{scheme}://{host}:{port}{websocket_path(cfg)}"
