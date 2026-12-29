import os
import yaml
import random
import string
from urllib.parse import quote
from typing import Optional

from config.config import ConfigError


def resolve_profile_name(cli_profile: Optional[str] = None, config=None) -> Optional[str]:
    """Pick the active profile: --profile wins, then $C2_PROFILE, then the config's `profile` key."""
    if cli_profile:
        return cli_profile
    if os.environ.get("C2_PROFILE"):
        return os.environ["C2_PROFILE"]
    if config is not None:
        return config.get("profile")
    return None


def load_profile(profile_name: Optional[str] = None) -> Optional[dict]:
    """Load a C2 profile from config/profiles/<name>.yaml"""
    if profile_name is None:
        profile_name = os.environ.get("C2_PROFILE")

    if profile_name is None:
        return None

    profile_dir = os.path.join(os.path.dirname(__file__), "profiles")
    profile_path = os.path.join(profile_dir, f"{profile_name}.yaml")

    if not os.path.exists(profile_path):
        available = []
        if os.path.isdir(profile_dir):
            available = sorted(f[:-5] for f in os.listdir(profile_dir) if f.endswith(".yaml"))
        choices = ", ".join(available) if available else "none found"
        raise ConfigError(
            f"profile '{profile_name}' not found in {profile_dir} (available: {choices})"
        )

    try:
        with open(profile_path) as f:
            return yaml.safe_load(f)
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in profile '{profile_path}': {exc}") from exc


def rotate_user_agent(profile: Optional[dict]) -> str:
    if not profile:
        return "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

    request = profile.get("http", {}).get("request", {})
    ua_rotation = request.get("user_agent_rotation", {})

    if ua_rotation.get("enabled") and ua_rotation.get("list"):
        return random.choice(ua_rotation["list"])

    return request.get("headers", {}).get("User-Agent", "Mozilla/5.0")


def rotate_accept_language(profile: Optional[dict]) -> str:
    if not profile:
        return "en-US,en;q=0.9"

    request = profile.get("http", {}).get("request", {})
    lang_rotation = request.get("accept_language_rotation", {})

    if lang_rotation.get("enabled") and lang_rotation.get("list"):
        return random.choice(lang_rotation["list"])

    return request.get("headers", {}).get("Accept-Language", "en-US,en;q=0.9")


def rotate_referer(profile: Optional[dict]) -> str:
    if not profile:
        return ""

    request = profile.get("http", {}).get("request", {})
    ref_rotation = request.get("referer_rotation", {})

    if ref_rotation.get("enabled") and ref_rotation.get("list"):
        return random.choice(ref_rotation["list"])

    return request.get("headers", {}).get("Referer", "")


def random_suffix(length: int = 8) -> str:
    return "".join(random.choices(string.ascii_lowercase + string.digits, k=length))


def build_request_headers(profile: Optional[dict], request_type: str = "request", config=None) -> dict:
    """Build headers for a request type with rotation applied."""
    if not profile:
        if config is None:
            from config import load_config
            config = load_config()
        return {"User-Agent": config.http.user_agent}

    http = profile.get("http", {})
    req_config = http.get(request_type, {})
    headers = dict(req_config.get("headers", {}))

    if request_type == "request":
        if "User-Agent" in headers and http.get("request", {}).get("user_agent_rotation", {}).get("enabled"):
            headers["User-Agent"] = rotate_user_agent(profile)
        if "Accept-Language" in headers and http.get("request", {}).get("accept_language_rotation", {}).get("enabled"):
            headers["Accept-Language"] = rotate_accept_language(profile)
        if "Referer" in headers and http.get("request", {}).get("referer_rotation", {}).get("enabled"):
            headers["Referer"] = rotate_referer(profile)

    return headers


def build_uri(profile: Optional[dict], request_type: str = "request", append: Optional[str] = None, config=None) -> str:
    """Build URI for a request type with optional random suffix and data append."""
    if not profile:
        if config is None:
            from config import load_config
            config = load_config()
        path_map = {
            "request": config.http.cmd_request_path,
            "file_request": config.http.file_request_path,
            "file_upload": config.http.file_upload_path,
            "response": config.http.response_path,
            "cwd_response": config.http.cwd_response_path,
        }
        uri = path_map.get(request_type, "/")
        if append is not None:
            uri = f"{uri}{quote(append, safe='')}"
        return uri

    http = profile.get("http", {})
    req_config = http.get(request_type, {})
    uri = req_config.get("uri_pattern", "/")

    if req_config.get("uri_random_suffix"):
        separator = "&" if "?" in uri else "?"
        uri = f"{uri}{separator}v={random_suffix(6)}"

    if append is not None:
        if "?" in uri:
            uri = f"{uri}&data={quote(append, safe='')}"
        else:
            uri = f"{uri}?data={quote(append, safe='')}"

    return uri

def _profile_http_block(profile: Optional[dict], request_type: Optional[str]) -> dict:
    """Pick the block that shapes a server response.

    `None` selects the profile's `default_response` block, used for requests that
    match no protocol endpoint (unknown paths, scanner probes).
    """
    http = profile.get("http", {}) if profile else {}
    key = "default_response" if request_type is None else request_type
    block = http.get(key, {})
    return block if isinstance(block, dict) else {}


def build_response_headers(
    profile: Optional[dict], request_type: Optional[str] = "response", config=None
) -> dict:
    """Server-side counterpart to `build_request_headers()`.

    Reads `response_headers` from the profile's block for the request type. For
    profiles written before response shaping existed, an explicit `Content-Type`
    under the request block's `headers` is reused as the response Content-Type,
    so the shipped Content-Type keys are no longer decorative on either side.
    """
    if not profile:
        return {}
    block = _profile_http_block(profile, request_type)
    headers = block.get("response_headers") or {}
    if headers:
        return dict(headers)
    content_type = (block.get("headers") or {}).get("Content-Type")
    return {"Content-Type": content_type} if content_type else {}


def build_server_response(
    profile: Optional[dict],
    request_type: Optional[str] = "response",
    code: int = 200,
    body: bytes | str | None = None,
    config=None,
) -> tuple[int, dict, bytes]:
    """Resolve `(status, headers, body_bytes)` for one server reply.

    A handler that has a protocol body (an encrypted command, file content) passes
    it in `body`; otherwise the profile's `response_body` is used as a decoy.
    `response_status` overrides the success status only — error codes (`400`,
    `404`, `413`, `500`) must stay truthful so the implant can react to them.
    """
    if not profile:
        if body is None:
            return code, {}, b""
        return code, {}, body.encode() if isinstance(body, str) else body

    block = _profile_http_block(profile, request_type)
    headers = build_response_headers(profile, request_type, config)

    if body is not None:
        payload = body.encode() if isinstance(body, str) else body
    else:
        configured = block.get("response_body", "")
        if isinstance(configured, str):
            payload = configured.encode()
        elif configured:
            payload = bytes(configured)
        else:
            payload = b""

    status = code
    configured_status = block.get("response_status")
    if code < 400 and isinstance(configured_status, int):
        status = configured_status
    return status, headers, payload
