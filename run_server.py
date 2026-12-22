#!/usr/bin/env python3
"""C2 Server entry point."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import DEFAULT_PORT, ConfigError, load_config
from c2.server.server import run_server
from c2.version import version_label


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
    parser.add_argument("--create-operator", default=None, metavar="USERNAME",
                        help="create an operator in operator_auth.database, print the token once, and exit")
    parser.add_argument("--list-operators", action="store_true",
                        help="list operators in operator_auth.database and exit (no tokens are shown)")
    parser.add_argument("--token", default=None,
                        help="operator token for this console session when operator_auth.enabled is true "
                             "(otherwise $C2_OPERATOR_TOKEN, or an interactive prompt)")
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

        if args.create_operator or args.list_operators:
            return _manage_operators(cfg, args)

        run_server(cfg, host=args.host, port=args.port, profile=args.profile, token=args.token)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        pass
    return 0


def _manage_operators(cfg, args: argparse.Namespace) -> int:
    """`--create-operator` / `--list-operators`: console-credential housekeeping."""
    from c2.server.operator_auth import (
        TOKEN_ENV_VAR,
        OperatorAuth,
        create_operator,
        operator_db_path,
    )

    db_path = operator_db_path(cfg)

    if args.list_operators:
        if not os.path.isfile(db_path):
            print(f"no operator database at {db_path}")
            return 0
        operators = OperatorAuth(db_path).list_operators()
        if not operators:
            print(f"no operators in {db_path}")
            return 0
        for op in operators:
            print(
                f"  {op['username']}  created {op['created_at']}  "
                f"last login {op['last_login'] or 'never'}"
            )
        return 0

    try:
        token = create_operator(cfg, args.create_operator)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"Operator '{args.create_operator}' created in {db_path}")
    print(f"Token (shown once, cannot be recovered): {token}")
    print(f"Start the server with --token <token>, or export {TOKEN_ENV_VAR}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
