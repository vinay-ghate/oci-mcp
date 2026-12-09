---
inclusion: always
---

# oci-mcp project

A self-hosted MCP (Model Context Protocol) server that exposes command-line applications as MCP tools, with per-user API keys and scope-based authorization. The first adapter is the Oracle Cloud (OCI) CLI. Later adapters can wrap any CLI (docker, kubectl, git, package managers, and so on), plus built-in host tools (disk usage, folder listing, file search).

## Architecture
- **Transport**: streamable HTTP with `Authorization: Bearer <api-key>`, behind TLS. stdio is allowed for local development only.
- **Auth**: each user has API keys. Only a hash is stored. Keys have a role, scopes (`read`, `write`, `admin`), optional expiry, an allowed-path list and an allowed-adapter list. Keys can be revoked.
- **Adapters**: each CLI is described declaratively (binary, allowed subcommands, typed arguments, required scope, output format, timeout). Tools are generated from the adapter definition. Anything not listed in the definition cannot be run.
- **Executor**: runs a binary with an argument array. It never uses a shell and never joins user input into a string. It enforces a timeout and an output size cap, and uses a minimal environment.
- **Audit log**: every call records user, key id, tool, arguments (secrets redacted), result status and time.
- **Admin CLI**: key management (`keys create|list|revoke`) lives in a CLI, not in an MCP tool.

## Target environment
- One server, Debian/Ubuntu (apt based). No multi-host support for now.
- Adapters (all implemented): `oci` (Oracle CLI), `host` (disk, folders, search, system info), `apt` (packages), `app` (applications and services via systemd), `docker` (images and containers), `k8s` (kubectl: pods, deployments, logs), `firewall` (iptables: open and close ports), `config` (read and edit config files in an allowlist).
- The MCP server runs as an unprivileged user. Commands that need root go through a narrow `sudoers` allowlist for exact commands, never a root shell and never a root server process.

## Principles
- Build in small steps. One step = one tool, one adapter command, one fix, or one refactor that can be tested alone.
- Read-only first. A tool that changes state needs scope `write` or `admin`, a `dry_run` option where the CLI supports one, and an explicit `confirm` parameter. Ask the user before adding any mutating tool.
- Never hardcode or log credentials, API keys, tenancy OCIDs or private key paths. Use environment variables or the CLI's own profile config.
- Tests must not call real cloud services or install real software. Fake the executor or the CLI binary.
- Validate all tool input at the boundary. Errors return a clear message and never a raw stack trace or secret.

## Stack
- Python 3.12+ (dev machine has 3.14), official `mcp` SDK (FastMCP) with streamable HTTP, `pydantic` for schemas, `prometheus_client` for metrics, `structlog` for JSON logs, SQLite for keys and audit.
- Layout: `src/oci_mcp/` (server, auth, executor, adapters/, observability/, cli), `tests/`, `pyproject.toml`.
- Dev runs on Windows, the target is Ubuntu. Code must be OS-neutral. Tests use a fake executor and never need Linux binaries.
- Use a virtualenv at `.venv` (`python -m venv .venv`, `pip install -e ".[dev]"`). Keep `.venv` out of git.

## Observability
- Structured JSON logs to stderr with a request id, key id and tool name. No secrets.
- Prometheus metrics: `mcp_tool_calls_total{tool,status}`, `mcp_tool_duration_seconds{tool}`, `mcp_auth_failures_total{reason}`, `mcp_rate_limited_total`, `mcp_active_requests`. Exposed on a separate localhost-only port, not on the MCP port.
- Built-in tools `server_logs` (recent log entries, filtered, capped, scope `read`) and `server_metrics` (metrics snapshot and a health summary, scope `read`). Callers only see their own entries unless they have `admin`.

## Commands
Tests run in WSL (Ubuntu 24.04, Python 3.12) because the target is Ubuntu. Source stays on the Windows drive at `/mnt/d/Programming/AI/oci-mcp`. The virtualenv lives on the Linux filesystem at `~/.venvs/oci-mcp` for speed and correct permissions.

Setup (once): `wsl -d Ubuntu-24.04 -e bash -lc "sudo apt-get install -y python3-venv && python3 -m venv ~/.venvs/oci-mcp"`, then install with `pip install -e '.[dev]'`.

Run each command as: `wsl -d Ubuntu-24.04 --cd /mnt/d/Programming/AI/oci-mcp -e bash -lc "source ~/.venvs/oci-mcp/bin/activate && <command>"`
- Test: `python -m pytest -q`
- Lint: `python -m ruff check .` and `python -m ruff format --check .`
- Type check: `python -m mypy src`

Do not use the Windows Python for tests. Docker, kubectl and iptables are not installed in WSL, so tests must fake them.