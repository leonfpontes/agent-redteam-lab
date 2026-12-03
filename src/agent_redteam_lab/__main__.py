"""`redteam-lab serve --port 8080`: starts the API. A busy port is an error, never the next port."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

import uvicorn

from agent_redteam_lab.api import create_app
from agent_redteam_lab.settings import ServerSettings, SettingsError, parse_port


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="redteam-lab")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="start the API")
    serve.add_argument("--host", help="default: HOST or 127.0.0.1")
    serve.add_argument("--port", help="default: PORT or 8080")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = ServerSettings.from_env()
        host = args.host or settings.host
        port = parse_port(args.port) if args.port else settings.port
        app = create_app()
    except SettingsError as error:
        print(f"redteam-lab: {error}", file=sys.stderr)
        return 2
    # A taken port makes uvicorn exit with its startup-failure code (3), never try the next one.
    # proxy_headers=False: only the app reads X-Forwarded-For, and only with TRUSTED_PROXY_HOPS.
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False, proxy_headers=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
