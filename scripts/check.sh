#!/usr/bin/env bash
# Run all checks. Intended to run in WSL (Ubuntu) from the repo root.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck disable=SC1090
source "${OCI_MCP_VENV:-$HOME/.venvs/oci-mcp}/bin/activate"
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
python -m mypy src
echo "ALL CHECKS PASSED"
