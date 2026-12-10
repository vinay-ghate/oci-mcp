# oci-mcp

A self-hosted MCP server that lets AI clients inspect and manage one Ubuntu server: disk and folders, file search, packages, services, Docker, Kubernetes, firewall ports, config files and Oracle Cloud (OCI) resources. Every user gets their own API key with scopes, allowed folders and allowed adapters. All calls are audited, logged and measured.

## How access is controlled

| Layer | What it does |
|---|---|
| API key | `Authorization: Bearer ocimcp_<id>.<secret>`. Only a SHA-256 hash is stored. Keys can expire or be revoked. |
| Scope | `read` (view), `write` (change state), `admin` (everything, plus see all users' logs and audit). |
| Adapter list | A key can be limited to some adapters, for example `host,apt`. |
| Allowed folders | `host_*` tools only see folders listed on the key. Symlinks and `..` are resolved first. |
| Server allowlists | Packages, services, registries, namespaces and config files must be named in the settings file. Empty means nothing is allowed. |
| Dry run and confirm | Every state-changing tool defaults to `dry_run=true` and needs `confirm=true` for a real change. |
| Read-only switch | `serve --read-only` disables every state-changing tool. |
| Audit and rate limit | Each call is written to the audit table with secrets redacted. Each key has a per-minute limit. |

## Tools

A `*` marks tools that change state (they need the `write` scope).

| Adapter | Tools |
|---|---|
| core | `whoami`, `list_adapters`, `server_logs`, `server_metrics`, `audit_search` |
| host | `host_disk_usage`, `host_list_mounts`, `host_list_directory`, `host_dir_size`, `host_search_files`, `host_search_content`, `host_read_file`, `host_system_info` |
| apt | `apt_search`, `apt_show`, `apt_list_installed`, `apt_list_upgradable`, `apt_install*`, `apt_remove*` |
| app (systemd) | `app_list_services`, `app_status`, `app_logs`, `app_start*`, `app_stop*`, `app_restart*` |
| docker | `docker_list_images`, `docker_list_containers`, `docker_container_logs`, `docker_pull*`, `docker_remove_image*`, `docker_start_container*`, `docker_stop_container*` |
| k8s | `k8s_list_pods`, `k8s_list_deployments`, `k8s_pod_logs`, `k8s_describe_pod`, `k8s_run_pod*`, `k8s_scale_deployment*`, `k8s_restart_deployment*`, `k8s_delete_pod*` |
| firewall (iptables) | `firewall_list_listening`, `firewall_list_rules`, `firewall_open_port*`, `firewall_close_port*` |
| config | `config_list`, `config_read`, `config_list_backups`, `config_write*`, `config_restore*` |
| oci | `oci_list_compartments`, `oci_list_instances`, `oci_list_volumes`, `oci_list_buckets`, `oci_list_objects`, `oci_cost_summary` |

Resources: `server://health`, `server://tools`, `server://audit/recent`.

Prompts: `safe_install`, `safe_remove`, `open_port_checklist`, `disk_cleanup_report`, `find_and_summarize`, `deploy_pod`, `restart_service`, `config_change`, `server_health_check`, `cost_review`, `audit_review`.

## Observability

- Logs: JSON lines on stderr, with user, key id, tool, status and duration. Arguments are never logged.
- Metrics: Prometheus on `127.0.0.1:<metrics_port>` (default 9464): `mcp_tool_calls_total{tool,status}`, `mcp_tool_duration_seconds{tool}`, `mcp_auth_failures_total{reason}`, `mcp_rate_limited_total`, `mcp_active_requests`.
- Check it from the client: `server_metrics` (health, error rate, denied calls, slowest tools), `server_logs` (recent entries) and `audit_search`.

## Quick start

The easiest way is `uvx`, which needs no clone and no manual install (install [uv](https://docs.astral.sh/uv/) first):

```bash
uv tool install git+https://github.com/vinay-ghate/oci-mcp      # gives you the `oci-mcp` command
oci-mcp keys create --user alice --scopes read --paths /srv/data  # prints a token once
oci-mcp serve                                                   # http://127.0.0.1:8000/mcp
```

Or without installing: `uvx --from git+https://github.com/vinay-ghate/oci-mcp oci-mcp serve`.

Client configuration (any MCP client with streamable HTTP and custom headers). Kiro needs an `https://` URL for remote servers, so put Caddy or nginx in front: see [Getting started](docs/getting-started.md#set-up-https-required-by-kiro).

```json
{ "mcpServers": { "server": { "url": "https://host.example.com/mcp",
    "headers": { "Authorization": "Bearer ocimcp_..." } } } }
```

For a local, single-user setup the client can start the server itself over stdio. See the full guide.

## Documentation

| Document | Contents |
|---|---|
| [Getting started](docs/getting-started.md) | Install with `uvx`, settings, keys, client configuration, first calls, troubleshooting |
| [Deployment](docs/deploy.md) | Ubuntu server setup: dedicated user, sudo rules, systemd, TLS, limits |
| [Building](docs/building.md) | Build and test from source, project layout, how it was built with AI |
| [Prompts](docs/prompts.md) | The prompts used to build the project, with corrected English |
## Development

Tests run in WSL (Ubuntu 24.04):

```bash
python3 -m venv ~/.venvs/oci-mcp && . ~/.venvs/oci-mcp/bin/activate
pip install -e '.[dev]'
bash scripts/check.sh          # pytest, ruff, ruff format, mypy
python scripts/smoke.py http://127.0.0.1:8000/mcp <token> <folder>   # against a running server
```

Design notes are in `.kiro/steering/`. New tools follow `.kiro/skills/mcp-tool-authoring`.
