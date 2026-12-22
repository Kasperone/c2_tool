#!/usr/bin/env python3
"""C2 Client entry point."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import DEFAULT_PORT, ConfigError, load_config
from c2.client.client import run_client
from c2.version import version_label


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start the C2 implant (beacon loop).",
        epilog="For a local test run server and client in two terminals with the same "
               "config and the same --port.",
    )
    parser.add_argument("config_path", nargs="?", default=None, metavar="CONFIG",
                        help="config file path (positional form of --config)")
    parser.add_argument("-c", "--config", default=None, help="config file path")
    parser.add_argument("--host", default=None,
                        help="server host to call back to (default: network.c2_server in the config)")
    parser.add_argument("--port", type=int, default=None,
                        help=f"server port (default: network.port in the config, else {DEFAULT_PORT})")
    parser.add_argument("--profile", default=None,
                        help="malleable profile name from config/profiles/ (overrides $C2_PROFILE)")
    parser.add_argument("--sleep", type=float, default=None, metavar="SECONDS",
                        help="beacon interval override (default: beacon.sleep_seconds)")
    parser.add_argument("--version", action="version", version=version_label(),
                        help="print the c2-tool version and exit")
    args = parser.parse_args(argv)
    if args.config is not None and args.config_path is not None and args.config != args.config_path:
        parser.error("give the config path either positionally or with -c/--config, not both")
    if args.config is None:
        args.config = args.config_path
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        cfg = load_config(args.config)
        if args.sleep is not None:
            if args.sleep <= 0:
                raise ConfigError("--sleep must be greater than zero")
            cfg.set("beacon.sleep_seconds", args.sleep)
        run_client(cfg, host=args.host, port=args.port, profile=args.profile)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
