"""Command line entry point: `oci-mcp serve` and `oci-mcp keys ...`."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from oci_mcp.errors import AuthenticationError
from oci_mcp.keystore import KeyStore
from oci_mcp.observability import start_metrics_server
from oci_mcp.runtime import create_runtime, current_principal
from oci_mcp.server import build_server
from oci_mcp.settings import Settings, load_settings


def _csv(value: str | None) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()] if value else []


def _settings(args: argparse.Namespace) -> Settings:
    path = args.config or os.environ.get("OCI_MCP_CONFIG")
    settings = load_settings(Path(path) if path else None)
    if getattr(args, "read_only", False):
        settings = settings.model_copy(update={"read_only": True})
    return settings


def _fmt_ts(ts: int | None) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts)) if ts else "-"


def cmd_keys(args: argparse.Namespace) -> int:
    store = KeyStore(_settings(args).db_path)
    if args.keys_cmd == "create":
        try:
            key_id, token = store.create(
                args.user,
                _csv(args.scopes),
                paths=_csv(args.paths),
                adapters=_csv(args.adapters) or None,
                expires_in_days=args.expires_days,
            )
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        print(f"key id: {key_id}")
        print(f"token:  {token}")
        print("Store the token now. It cannot be shown again.")
        return 0
    if args.keys_cmd == "list":
        for k in store.list():
            state = "revoked" if k["revoked_at"] else "active"
            print(
                f"{k['key_id']}  {k['user']:<16} {state:<8} scopes={','.join(k['scopes'])} "
                f"adapters={','.join(k['adapters'])} expires={_fmt_ts(k['expires_at'])}"
            )
        return 0
    if args.keys_cmd == "revoke":
        if store.revoke(args.key_id):
            print(f"revoked {args.key_id}")
            return 0
        print("no active key with that id", file=sys.stderr)
        return 1
    return 2


def cmd_sudoers(args: argparse.Namespace) -> int:
    from oci_mcp.sudoers import render

    print(render(_settings(args), args.user), end="")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    settings = _settings(args)
    rt = create_runtime(settings)
    mcp = build_server(rt)
    if args.transport == "stdio":
        # Each MCP client starts its own process, so they would fight over one metrics port.
        # `server_metrics` still works in this mode.
        token = os.environ.get("OCI_MCP_API_KEY", "")
        try:
            current_principal.set(rt.keys.verify(token))
        except AuthenticationError as exc:
            print(f"error: OCI_MCP_API_KEY is not valid ({exc.reason})", file=sys.stderr)
            return 1
        mcp.run("stdio")
        return 0

    start_metrics_server(rt.metrics, "127.0.0.1", settings.metrics_port)
    import uvicorn

    from oci_mcp.http import build_http_app

    uvicorn.run(
        build_http_app(rt, mcp),
        host=settings.host,
        port=settings.mcp_port,
        log_level="warning",
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="oci-mcp")
    parser.add_argument("--config", help="path to the JSON settings file (or OCI_MCP_CONFIG)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--transport", choices=["http", "stdio"], default="http")
    serve.add_argument("--read-only", action="store_true", help="disable all state-changing tools")
    serve.set_defaults(func=cmd_serve)

    sudoers = sub.add_parser("sudoers", help="print the sudoers rules this server needs")
    sudoers.add_argument("--user", required=True, help="the Linux user that runs the server")
    sudoers.set_defaults(func=cmd_sudoers)

    keys = sub.add_parser("keys", help="manage API keys")
    keys_sub = keys.add_subparsers(dest="keys_cmd", required=True)
    create = keys_sub.add_parser("create")
    create.add_argument("--user", required=True)
    create.add_argument("--scopes", required=True, help="comma list of read,write,admin")
    create.add_argument("--paths", help="comma list of absolute folders this key may access")
    create.add_argument("--adapters", help="comma list of adapters, default all")
    create.add_argument("--expires-days", type=int)
    keys_sub.add_parser("list")
    revoke = keys_sub.add_parser("revoke")
    revoke.add_argument("key_id")
    keys.set_defaults(func=cmd_keys)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
