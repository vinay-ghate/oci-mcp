"""End-to-end smoke test against a running server. Usage:
    python scripts/smoke.py http://127.0.0.1:8000/mcp <token> [<allowed-dir>]
Uses real tools with the real executor. Meant for a dev machine or the target server.
"""

import json
import sys
from typing import Any

import httpx

HEADERS = {"accept": "application/json, text/event-stream", "content-type": "application/json"}


def call(client: httpx.Client, url: str, token: str, method: str, params: dict[str, Any]) -> Any:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    resp = client.post(url, json=body, headers={**HEADERS, "authorization": f"Bearer {token}"})
    if resp.status_code != 200:
        return {"http_status": resp.status_code}
    text = resp.text
    if resp.headers.get("content-type", "").startswith("text/event-stream"):
        text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


def main() -> int:
    url, token = sys.argv[1], sys.argv[2]
    folder = sys.argv[3] if len(sys.argv) > 3 else "."
    with httpx.Client(timeout=60) as client:
        checks = {
            "tools/list": ("tools/list", {}),
            "whoami": ("tools/call", {"name": "whoami", "arguments": {}}),
            "host_system_info": ("tools/call", {"name": "host_system_info", "arguments": {}}),
            "host_dir_size": (
                "tools/call",
                {"name": "host_dir_size", "arguments": {"path": folder, "top_n": 3}},
            ),
            "apt_search": (
                "tools/call",
                {"name": "apt_search", "arguments": {"query": "htop", "limit": 3}},
            ),
            "apt_install dry run": (
                "tools/call",
                {"name": "apt_install", "arguments": {"package": "htop"}},
            ),
            "server_metrics": ("tools/call", {"name": "server_metrics", "arguments": {}}),
        }
        for label, (method, params) in checks.items():
            out = call(client, url, token, method, params)
            result = out.get("result", out)
            is_error = bool(result.get("isError")) if isinstance(result, dict) else False
            summary = json.dumps(result)[:300]
            print(f"[{'ERR' if is_error or 'http_status' in out else 'ok '}] {label}: {summary}")
        bad = call(client, url, "ocimcp_" + "0" * 12 + "." + "a" * 43, "tools/list", {})
        print(f"[{'ok ' if bad.get('http_status') == 401 else 'ERR'}] bad token -> {bad}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
