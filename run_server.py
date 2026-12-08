#!/usr/bin/env python3
"""C2 Server entry point."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import DEFAULT_PORT, ConfigError, load_config
from c2.server.server import run_server


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Start the C2 team server.",
        epilog=f"Config resolution: --config, then $C2_CONFIG, then ./config.yaml, "
               f"then the bundled config/default.yaml. Default port is {DEFAULT_PORT}.",
    )
    parser.add_argument("config_path", nargs="?", default=None, metavar="CONFIG",
                        help="config file path (positional form of --config)")
    parser.add_argument("-c", "--config", default=None, help="config file path")
    parser.add_argument("--host", default=None, help="bind address (default: network.bind_address, all interfaces)")
    parser.add_argument("--port", type=int, default=None,
                        help=f"listen port (default: network.port in the config, else {DEFAULT_PORT})")
    parser.add_argument("--profile", default=None,
                        help="malleable profile name from config/profiles/ (overrides $C2_PROFILE)")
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
        run_server(cfg, host=args.host, port=args.port, profile=args.profile)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
