import os

import yaml

DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "default.yaml")
DEFAULT_PORT = 8080

# Sections every consumer treats as a mapping; anything else is a scalar (e.g. `profile`).
MAPPING_SECTIONS = (
    "network",
    "encryption",
    "http",
    "beacon",
    "server",
    "logging",
    "persistence",
    "transport",
    "mtls",
    "operator_auth",
    "payload",
)


class ConfigError(Exception):
    """Raised when a config file is missing, unreadable, invalid, or incomplete."""


class ConfigSectionError(ConfigError, AttributeError):
    """A required config section/key is absent. Also an AttributeError so
    getattr(cfg, name, default) and hasattr() keep working."""


class Config:
    def __init__(self, data: dict | None = None, source_path: str | None = None):
        object.__setattr__(self, "_data", data or {})
        object.__setattr__(self, "_source_path", source_path)

    @property
    def source_path(self) -> str | None:
        """Absolute path of the YAML file this Config came from, or None.

        Relative paths in the config (notably `logging.database` and
        `server.storage_dir`) are resolved against this file's directory, not the
        process CWD: those files belong next to the config that names them,
        wherever the operator started the server.
        """
        return object.__getattribute__(self, "_source_path")

    def resolve_path(self, value: str) -> str:
        """Resolve a possibly-relative path from the config against its own directory."""
        if os.path.isabs(value):
            return value
        source = self.source_path
        if source is None:
            return os.path.abspath(value)
        return os.path.normpath(os.path.join(os.path.dirname(source), value))

    def __getattr__(self, name: str):
        if name.startswith("_"):
            return object.__getattribute__(self, name)
        data = object.__getattribute__(self, "_data")
        try:
            val = data[name]
        except KeyError:
            known = ", ".join(sorted(k for k in data if not k.startswith("_"))) or "none"
            raise ConfigSectionError(
                f"config is missing section '{name}' (present: {known})"
            ) from None
        if isinstance(val, dict):
            return Config(val, source_path=self._source_path)
        return val

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, dotted_key: str, value) -> None:
        """Set a nested value such as 'network.port'. A value of None is ignored."""
        if value is None:
            return
        keys = dotted_key.split(".")
        data = object.__getattribute__(self, "_data")
        for key in keys[:-1]:
            child = data.get(key)
            if not isinstance(child, dict):
                child = {}
                data[key] = child
            data = child
        data[keys[-1]] = value

    def __repr__(self):
        return f"Config({list(self._data.keys())})"


def load_config(path: str | os.PathLike | None = None) -> Config:
    """Load a YAML config file.

    Without an explicit path, resolution is: $C2_CONFIG, then ./config.yaml,
    then the bundled config/default.yaml. An explicitly named path must exist -
    silently falling back to the defaults would hide a typo.
    """
    explicit = path is not None or bool(os.environ.get("C2_CONFIG"))
    if path is None:
        path = os.environ.get("C2_CONFIG")
    if path is None:
        path = "config.yaml" if os.path.exists("config.yaml") else DEFAULT_CONFIG_PATH
    if isinstance(path, Config):
        raise TypeError(
            "load_config() takes a file path; pass the Config object straight through "
            "to run_server()/run_client() instead of loading it again"
        )
    path = os.fspath(path)

    if not os.path.exists(path):
        if explicit:
            raise ConfigError(f"config file not found: {path}")
        raise ConfigError(
            "no config file found: set $C2_CONFIG, create ./config.yaml, "
            f"or use the bundled {DEFAULT_CONFIG_PATH}"
        )

    source_path = os.path.abspath(path)

    try:
        with open(path) as f:
            data = yaml.safe_load(f)
    except OSError as exc:
        raise ConfigError(f"cannot read config file '{path}': {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in config file '{path}': {exc}") from exc

    if data is None:
        raise ConfigError(f"config file '{path}' is empty")
    if not isinstance(data, dict):
        raise ConfigError(f"config file '{path}' must contain a YAML mapping")

    for section in MAPPING_SECTIONS:
        value = data.get(section)
        if value is not None and not isinstance(value, dict):
            raise ConfigError(
                f"config file '{path}': section '{section}' must be a mapping, "
                f"got {type(value).__name__}"
            )

    return Config(data, source_path=source_path)


def ensure_config(config: str | os.PathLike | Config | None = None) -> Config:
    """Accept either an already-loaded Config or a path, and return a Config."""
    if isinstance(config, Config):
        return config
    return load_config(config)


def get_port(cfg: Config, override: int | None = None) -> int:
    """Effective port: CLI override, then network.port, then DEFAULT_PORT."""
    if override is not None:
        port = override
    else:
        port = cfg.get("network", {}).get("port", DEFAULT_PORT)
    try:
        port = int(port)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"network.port must be an integer, got {port!r}") from exc
    if not 0 <= port <= 65535:
        raise ConfigError(f"port must be between 0 and 65535, got {port}")
    return port
