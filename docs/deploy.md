# Deploying on Ubuntu

## 1. User and install

```bash
sudo useradd --system --create-home --shell /usr/sbin/nologin mcp
sudo mkdir -p /opt/oci-mcp /var/lib/oci-mcp /etc/oci-mcp
sudo chown mcp:mcp /var/lib/oci-mcp
sudo python3 -m venv /opt/oci-mcp/venv
sudo /opt/oci-mcp/venv/bin/pip install /path/to/oci-mcp      # or pip install -e from a checkout
sudo cp docs/settings.example.json /etc/oci-mcp/settings.json  # then edit the allowlists
```

The server runs as `mcp`, not as root. Root-level commands go through `sudo` rules (step 2).

## 2. Sudo rules

The generator lists exact commands for each allowlisted package and service, so there is no wildcard on `apt-get` or `systemctl`. The only wildcard is for rules inside the `MCP-INPUT` iptables chain.

```bash
/opt/oci-mcp/venv/bin/oci-mcp --config /etc/oci-mcp/settings.json sudoers --user mcp \
  | sudo tee /etc/sudoers.d/oci-mcp
sudo chmod 440 /etc/sudoers.d/oci-mcp && sudo visudo -cf /etc/sudoers.d/oci-mcp
```

Run the generator again whenever you change `package_allowlist` or `service_allowlist`.

## 3. Access for Docker, Kubernetes and OCI

- Docker: add `mcp` to the `docker` group. That grants root-equivalent access, so keep `registry_allowlist` tight. Rootless Docker or Podman is safer.
- Kubernetes: give `mcp` a kubeconfig (`/home/mcp/.kube/config`) bound to a Role limited to the namespaces in `k8s_namespace_allowlist`.
- OCI: install the OCI CLI and configure `/home/mcp/.oci/config` with a user that has read-only policies, or use instance principals. Set `OCI_CLI_AUTH=instance_principal` in the unit file if you use them.
- Config files: the `mcp` user needs write access to each file in `config_files` and to its directory (for the atomic replace). A group-writable file is enough.

## 4. systemd unit

`/etc/systemd/system/oci-mcp.service`:

```ini
[Unit]
Description=oci-mcp server
After=network-online.target

[Service]
User=mcp
ExecStart=/opt/oci-mcp/venv/bin/oci-mcp --config /etc/oci-mcp/settings.json serve
Restart=on-failure
# Do not set NoNewPrivileges=true: it blocks sudo.
ProtectHome=read-only
PrivateTmp=true

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload && sudo systemctl enable --now oci-mcp
```

If you installed with `uv tool install` instead of a virtual environment, use that path in `ExecStart` (find it with `which oci-mcp`, for example `/root/.local/bin/oci-mcp`). Status `203/EXEC` in `systemctl status oci-mcp` means the path in `ExecStart` does not exist.

## 5. HTTPS and exposure

Kiro and most remote clients need `https://`. The MCP server itself speaks plain HTTP and listens only on the machine. Put a TLS proxy in front, and keep the metrics port (9464) on localhost.

In `settings.json`:

```json
"host": "127.0.0.1",
"allowed_hosts": ["mcp.example.com"],
```

The server rejects requests whose `Host` header it does not know (HTTP 421, DNS-rebinding protection), so your public name must be listed. Restart the service after changing it.

### Caddy (recommended, certificates are automatic)

Point a DNS name at the server and open ports 80 and 443. Then add this block to `/etc/caddy/Caddyfile`. If Caddy already serves other sites, append it and leave the rest unchanged:

```
mcp.example.com {
    reverse_proxy 127.0.0.1:8000
}
```

```bash
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
sudo systemctl reload caddy
journalctl -u caddy -n 20 --no-pager     # look for "certificate obtained successfully"
curl -i https://mcp.example.com/mcp      # expect 401
```

Caddy keeps the original `Host` header and streams server-sent events without extra settings. If Caddy runs in Docker, `127.0.0.1` inside the container is the container itself. Proxy to the host's address instead and bind the MCP server to it.

### nginx (alternative)

```nginx
server {
  listen 443 ssl;
  server_name mcp.example.com;
  # ssl_certificate / ssl_certificate_key ...
  location /mcp {
    proxy_pass http://127.0.0.1:8000;
    proxy_http_version 1.1;
    proxy_buffering off;
    proxy_set_header Host $host;
    proxy_read_timeout 600s;
  }
}
```

Keep `proxy_set_header Host $host;` so the host check sees the public name.

### After HTTPS works

- Remove any cloud firewall rule that exposes port 8000 to the internet.
- Use `https://mcp.example.com/mcp` as the client URL, and test with `scripts/smoke.py https://mcp.example.com/mcp <token> <folder>`.
## 6. First keys

```bash
sudo -u mcp /opt/oci-mcp/venv/bin/oci-mcp --config /etc/oci-mcp/settings.json keys create \
  --user alice --scopes read,write --paths /srv/data --expires-days 90
```

The token is printed once. Revoke with `keys revoke <id>`.

## 7. Known limits

- iptables rules are not saved across reboots. Persist them with `netfilter-persistent` or re-open ports after boot.
- Only IPv4 rules are managed.
- Keys and audit entries live in one SQLite file. Back up `/var/lib/oci-mcp`.
- The rate limiter is in memory and per process. It resets on restart.
