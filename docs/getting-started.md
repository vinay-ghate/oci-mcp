# Getting started

This guide shows how to install oci-mcp, create an API key, start the server, and connect an AI client. It uses [`uv`](https://docs.astral.sh/uv/) and `uvx`, so there is nothing to clone or install by hand.

Contents: [Choose a mode](#choose-a-mode) · [Install uv](#1-install-uv) · [Settings](#2-write-a-settings-file) · [Keys](#3-create-an-api-key) · [Run](#4-run-it) · [Connect a client](#5-connect-a-client) · [First calls](#6-first-calls) · [Troubleshooting](#troubleshooting)

## Choose a mode

| Mode | Use it when | How the client connects |
|---|---|---|
| **HTTP server** (recommended) | Several people share one Ubuntu server, each with their own key. | The client sends `Authorization: Bearer <key>` to `https://your-host/mcp`. |
| **stdio** | You run the tools on your own machine, for one user. | The client starts `uvx ... serve --transport stdio` and passes the key in `OCI_MCP_API_KEY`. |

Remote clients must use `https://`. See [Set up HTTPS](#set-up-https-required-by-kiro).

The tools that manage packages, services, firewall, Docker and Kubernetes need Linux. The `host_*` and `config_*` tools work on any system.

## 1. Install uv

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 | iex"`.

On a server with an older Ubuntu, `uv` is the easiest route because it installs Python 3.12 itself. Add `--python 3.12` to the `uvx` or `uv tool install` commands.

Every command below starts with `uvx --from git+https://github.com/vinay-ghate/oci-mcp oci-mcp`. That is long, so this guide writes it as `oci-mcp`. Either define a shell alias, or install once and get a real `oci-mcp` command:

```bash
uv tool install git+https://github.com/vinay-ghate/oci-mcp
oci-mcp --help
```

To pin a version, add a tag or commit: `git+https://github.com/vinay-ghate/oci-mcp@<tag>`. To update an installed tool: `uv tool upgrade oci-mcp`.

Without installing, a single command looks like this:

```bash
uvx --from git+https://github.com/vinay-ghate/oci-mcp oci-mcp keys list
```

## 2. Write a settings file

Settings live in one JSON file. Without a file, the server runs with safe defaults: nothing that changes state is allowed, and data is stored in `~/.oci-mcp/`.

```bash
mkdir -p ~/.oci-mcp
curl -o ~/.oci-mcp/settings.json \
  https://raw.githubusercontent.com/vinay-ghate/oci-mcp/master/docs/settings.example.json
```

Edit the file. The important parts are the allowlists. **An empty allowlist means "allow nothing".**

| Setting | What it allows | Example |
|---|---|---|
| `package_allowlist` | Packages that `apt_install` and `apt_remove` may touch | `["htop", "curl"]` |
| `service_allowlist` | systemd services that `app_start`, `app_stop` and `app_restart` may control | `["nginx"]` |
| `registry_allowlist` | Registries that `docker_pull` and `k8s_run_pod` may use | `["docker.io", "ghcr.io"]` |
| `k8s_namespace_allowlist` | Namespaces where Kubernetes changes are allowed | `["apps"]` |
| `config_files` | Config files that `config_write` may edit, each with an optional validator command (`{file}` is replaced by the file to check) | `{"/etc/nginx/conf.d/app.conf": ["/usr/sbin/nginx", "-t", "-c", "{file}"]}` |
| `protected_ports` | Ports the firewall tools can never close | `[22]` |
| `allowed_hosts` | Public host names, when you run behind a reverse proxy | `["mcp.example.com"]` |
| `read_only` | If true, every tool that changes state is disabled | `false` |

Pass the file with `--config` or the `OCI_MCP_CONFIG` environment variable:

```bash
export OCI_MCP_CONFIG=~/.oci-mcp/settings.json
```

## 3. Create an API key

Each person gets a separate key. The scope decides what the key can do.

| Scope | Allows |
|---|---|
| `read` | Look at things: disk, files, packages, services, containers, pods, logs, metrics |
| `write` | Everything in `read`, plus changes (install, restart, open a port, edit a config) |
| `admin` | Everything, plus seeing every user's logs and audit entries |

```bash
oci-mcp keys create --user alice --scopes read,write \
  --paths /srv/data,/var/log \
  --adapters host,apt,app \
  --expires-days 90
```

- `--paths` lists the folders the `host_*` tools may see. With no paths, a key sees no folders.
- `--adapters` limits the key to some tool groups: `host`, `apt`, `app`, `docker`, `k8s`, `firewall`, `config`, `oci`. Leave it out to allow all.
- The token is shown **once**. Copy it now. Only a hash is stored.

Other key commands: `oci-mcp keys list` and `oci-mcp keys revoke <key-id>`.

## 4. Run it

### HTTP server

```bash
oci-mcp serve
```

The server listens on `127.0.0.1:8000` (path `/mcp`) and Prometheus metrics on `127.0.0.1:9464`. For a real deployment (a dedicated user, sudo rules, systemd, TLS), follow [deploy.md](deploy.md).

To allow no changes at all, add `--read-only`.

### stdio (local, one user)

You do not run this by hand. Your client starts it. See the next section.

## 5. Connect a client

### HTTP

Most clients that support the streamable HTTP transport accept a URL and headers. In Kiro, add this to `.kiro/settings/mcp.json`:

```json
{
  "mcpServers": {
    "my-server": {
      "url": "https://mcp.example.com/mcp",
      "headers": { "Authorization": "Bearer ocimcp_xxxxxxxxxxxx.yyyyyyyy" }
    }
  }
}
```

Keep the token out of version control. Do not commit this file if it contains a real token.

### Set up HTTPS (required by Kiro)

Kiro accepts `https://` URLs for remote servers, and plain `http://` only for `localhost`. A URL such as `http://203.0.113.10:8000/mcp` will not work in Kiro. HTTPS is also the right choice anyway: it keeps the API key encrypted on the network.

1. **Get a name for the server.** Use your own domain, or a free DuckDNS name, and point its `A` record at the server's public IP. Check with `nslookup mcp.example.com`.
2. **Open ports 80 and 443** to the server (cloud firewall rule and `iptables`). Caddy needs them to get its certificate.
3. **Make the MCP server local-only** in `settings.json`, and tell it the public name:
   ```json
   "host": "127.0.0.1",
   "allowed_hosts": ["mcp.example.com"],
   ```
   Restart the service afterwards. The MCP server now accepts requests only from the proxy on the same machine.
4. **Put Caddy in front.** Caddy gets and renews the certificate on its own.
   - New install: `sudo apt install caddy`, then put the block below into `/etc/caddy/Caddyfile`.
   - Caddy already running for other sites: **append** the block, so the other sites are unchanged.
   ```
   mcp.example.com {
       reverse_proxy 127.0.0.1:8000
   }
   ```
   Then check and apply it: `caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile && sudo systemctl reload caddy`. The log should say `certificate obtained successfully` (`journalctl -u caddy -n 20`).
5. **Test.** `curl -i https://mcp.example.com/mcp` should return `401`. That means HTTPS works and the server wants a key.
6. **Set the client URL** to `https://mcp.example.com/mcp`.
7. **Close port 8000** in the cloud firewall. It is no longer needed from outside.

Without a domain, you can use an SSH tunnel instead. Keep this running in a terminal, then use `http://localhost:8000/mcp` as the URL (Kiro allows `http` for localhost):

```bash
ssh -N -L 8000:127.0.0.1:8000 user@your-server
```

Other proxies work too. See [deploy.md](deploy.md#5-https-and-exposure) for an nginx example.
### stdio with uvx

```json
{
  "mcpServers": {
    "my-server": {
      "command": "uvx",
      "args": [
        "--from", "git+https://github.com/vinay-ghate/oci-mcp",
        "oci-mcp", "--config", "/home/you/.oci-mcp/settings.json",
        "serve", "--transport", "stdio"
      ],
      "env": { "OCI_MCP_API_KEY": "ocimcp_xxxxxxxxxxxx.yyyyyyyy" }
    }
  }
}
```

In stdio mode the metrics port is not opened (several clients would clash over it). Use the `server_metrics` tool instead.

## 6. First calls

Ask the assistant to run these, or just describe what you want:

1. `whoami`: shows your user, scopes, folders and adapters.
2. `list_adapters`: lists the tools your key can use.
3. `host_dir_size` on `/var/log`: finds what uses disk space.
4. `apt_install` for `htop` with the default `dry_run=true`: shows the plan without changing anything.

State-changing tools always work in two steps. First a dry run, then the real change with `dry_run=false` and `confirm=true`:

```
You:       Install htop.
Assistant: (apt_install, dry run) It would install htop and 1 other package. Shall I proceed?
You:       Yes.
Assistant: (apt_install, dry_run=false, confirm=true) Installed. now_installed: true.
```

Ready-made workflows are available as prompts: `safe_install`, `safe_remove`, `open_port_checklist`, `disk_cleanup_report`, `find_and_summarize`, `deploy_pod`, `restart_service`, `config_change`, `server_health_check`, `cost_review` and `audit_review`.

### Watching the server

- `server_metrics`: health, error rate, denied calls, auth failures, slowest tools.
- `server_logs`: recent log entries. Non-admin keys only see their own.
- `audit_search`: who ran which tool, with redacted arguments.
- Prometheus: scrape `http://127.0.0.1:9464/metrics` (HTTP mode only).

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| HTTP 401 | The key is missing, wrong, expired or revoked. Create a new one. |
| HTTP 421 "Invalid Host header" | The public host name is not listed. Add it to `allowed_hosts` and restart the server. If it still happens, an older process may still hold port 8000: `ss -ltnp \| grep :8000`. |
| Kiro says the URL must be HTTPS | Kiro only allows `http` for localhost. Set up HTTPS (see above) or use the SSH tunnel. |
| systemd shows `status=203/EXEC` | The path in `ExecStart` does not exist. Find the real path with `which oci-mcp` and fix the unit file, then `systemctl daemon-reload`. |
| HTTP 429 | The key hit `rate_limit_per_minute` (default 120). Wait a minute or raise it. |
| "lacks the 'write' scope" | The key is read-only. Create a key with `--scopes read,write`. |
| "cannot use the '...' adapter" | The key was created with `--adapters`. Create a new key that includes it. |
| "path is outside the roots allowed for this key" | Add the folder with `--paths` when creating the key. |
| "... is not in the server's ..._allowlist" | Add the item to the settings file and restart the server. |
| "the server is in read-only mode" | The server was started with `--read-only` or `"read_only": true`. |
| `sudo: a password is required` | The sudo rules are not installed. See [deploy.md](deploy.md#2-sudo-rules). |
| "command not found on the server" | The tool (`docker`, `kubectl`, `oci`, `iptables`) is not installed for the server user. |
| `pip install -e .` fails with "setup.py not found" | `pip` is too old (older than 21.3). Run `pip install -U pip setuptools` inside the virtual environment, or use `uv` as described above, which avoids the problem. |
| "requires a different Python" or syntax errors on start | The server's Python is older than 3.12 (Ubuntu 20.04 has 3.8, 22.04 has 3.10). Use `uv`, which downloads Python 3.12 for you: `uv tool install --python 3.12 git+https://github.com/vinay-ghate/oci-mcp`. Check with `python3 --version`. |
| First `uvx` call is slow | It is downloading and building the package. Later calls use the cache. |
