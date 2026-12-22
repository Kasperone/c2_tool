"""The one source for the version every entry point reports (#87).

`pyproject.toml` declares the version, and the build backend copies it into the
installed distribution's metadata, so `importlib.metadata.version()` answers without
a second copy of the number that could drift. Nothing in this repository hardcodes a
version string.

A checkout that was never installed has no metadata — `tests/` imports the modules
directly and the loopback walkthrough runs from a clone — so `PackageNotFoundError`
is a normal answer there, not an error: the resolver returns "unknown" instead of
raising. A PyInstaller payload bundles this package but not the `c2_tool-*.dist-info`
directory, so a compiled implant reports "unknown" the same way.
"""
import importlib.metadata

DISTRIBUTION_NAME = "c2-tool"
UNKNOWN_VERSION = "unknown"


def get_version() -> str:
    """The installed distribution's version, or "unknown" when it is not installed."""
    try:
        return importlib.metadata.version(DISTRIBUTION_NAME)
    except importlib.metadata.PackageNotFoundError:
        return UNKNOWN_VERSION


def version_label() -> str:
    """The form the startup banners print: `c2-tool <version>`, e.g. `c2-tool 1.2.3`."""
    return f"{DISTRIBUTION_NAME} {get_version()}"
