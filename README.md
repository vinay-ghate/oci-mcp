# oci-mcp

A self-hosted MCP server that exposes command-line applications (OCI CLI, apt, docker, kubectl, iptables, host tools) as tools, with per-user API keys and scope-based authorization.

Status: early development. See `.kiro/steering/project.md` for the design.

## Development

Tests run in WSL (Ubuntu 24.04):

```bash
python3 -m venv ~/.venvs/oci-mcp
source ~/.venvs/oci-mcp/bin/activate
pip install -e '.[dev]'
python -m pytest -q
python -m ruff check . && python -m ruff format --check .
python -m mypy src
```
