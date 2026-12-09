# Building oci-mcp

Part 1 explains how to build, test and package the project from source. Part 2 explains how the project itself was built with AI, and why it is structured the way it is.

## Part 1. Build and test from source

### Requirements

- Python 3.12 or newer. Check with `python3 --version`. Ubuntu 22.04 ships 3.10 and 20.04 ships 3.8, so on those use `uv` (`uv venv --python 3.12`), which downloads Python for you.
- A Linux environment for the tests. On Windows, use WSL (Ubuntu 24.04). The code is OS-neutral, but the tests are run on Ubuntu because that is the deployment target.
- Optional: [`uv`](https://docs.astral.sh/uv/) for building and running.

### Set up

```bash
git clone https://github.com/vinay-ghate/oci-mcp.git
cd oci-mcp
python3 -m venv ~/.venvs/oci-mcp          # on Ubuntu you may first need: sudo apt install python3-venv
. ~/.venvs/oci-mcp/bin/activate
pip install -U pip setuptools            # old pip cannot install from pyproject.toml
pip install -e '.[dev]'
```

### Run all checks

```bash
bash scripts/check.sh
```

This runs, in order: `pytest`, `ruff check`, `ruff format --check` and `mypy --strict`. It prints `ALL CHECKS PASSED` on success. The tests never call a real cloud service, install a package, or open a port. They use a fake command executor.

To run one file or one test: `python -m pytest tests/test_firewall_tools.py -q` or `python -m pytest -k dry_run -q`.

### Run against a real server

```bash
oci-mcp --config settings.json keys create --user dev --scopes read --paths "$PWD"
oci-mcp --config settings.json serve &
python scripts/smoke.py http://127.0.0.1:8000/mcp <token> "$PWD"
```

`scripts/smoke.py` calls real tools through HTTP (including a real `apt` search and an `apt` dry run) and checks that a bad token gets a 401.

### Build a package

```bash
uv build                      # creates dist/oci_mcp-0.1.0-py3-none-any.whl and a source archive
uvx --from dist/oci_mcp-0.1.0-py3-none-any.whl oci-mcp --help
```

Without `uv`: `pip install build && python -m build`.

To publish to PyPI (not done yet), run `uv publish`. After that, users can run `uvx oci-mcp` without the `--from git+...` part.

### Project layout

```
src/oci_mcp/
  cli.py            command line: serve, keys, sudoers
  server.py         builds the MCP server and registers every adapter
  http.py           ASGI middleware: bearer key check, rate limit, allowed hosts
  runtime.py        the guard that wraps every tool; shared state
  keystore.py       API keys (hashed), create, verify, revoke
  principal.py      who is calling; scope checks; safe path resolution
  audit.py          audit log with secret redaction
  observability.py  JSON logs, in-memory log buffer, Prometheus metrics
  executor.py       runs commands: no shell, timeout, output cap, sudo prefix
  settings.py       settings file and allowlists
  hostfs.py         bounded file helpers used by the host and config adapters
  sudoers.py        generates exact sudo rules from the allowlists
  resources.py      MCP resources
  prompts.py        MCP prompts
  adapters/         core, host, apt, app, docker, k8s, firewall, config, oci
tests/              one test file per adapter, plus guard, HTTP, keys and CLI tests
scripts/            check.sh (all checks), smoke.py (live test)
docs/               this documentation
.kiro/              agents, skills and steering used to build the project
```

### How a tool call flows

```
client ── HTTP + Bearer key ──► AuthMiddleware      (verify key, rate limit)
                                   │ sets the caller for this request
                                   ▼
                              MCP server ──► guard (runtime.py)
                                   checks: logged in? adapter allowed? scope? read-only mode?
                                   │
                                   ▼
                              tool function         validates input, checks allowlists
                                   │
                                   ▼
                              executor              argument list, no shell, timeout, sudo only if needed
                                   │
                              guard (after)         metrics, log line, audit entry
```

### Adding a tool

Follow `.kiro/skills/mcp-tool-authoring/SKILL.md`. In short:

1. Write the tool inside the adapter's `register(mcp, rt)` function, decorated with `@mcp.tool(...)` and `@rt.guarded(name, scope=..., adapter=..., mutating=...)`.
2. Validate every input. Use the checks in `adapters/common.py`. Never build a shell string.
3. If it changes state: add `dry_run=True` and `confirm=False` parameters, call `require_confirm`, and set `mutating=True`.
4. Write tests with the fake executor: success, bad input, command failure, and a denied case (wrong scope or not on the allowlist).
5. Run `bash scripts/check.sh`.

Two rules for tool modules: do not use `from __future__ import annotations` (the MCP SDK reads the real annotations), and raise `ToolFailure` for errors the caller may see.

---

## Part 2. How the project was built

The project was built in conversation with an AI assistant (Kiro). The goal was to make the work repeatable: every small step is tested, reviewed, committed and pushed in the same way.

### 1. Set up the way of working first

Before any code, three kinds of files were added under `.kiro/`:

| Kind | Files | Purpose |
|---|---|---|
| Steering | `project.md`, `workflow.md`, `security.md`, `mcp-conventions.md` | Always-on rules: what the project is, the step loop, security rules, MCP naming and testing conventions. |
| Skills | `step-verify-commit`, `mcp-tool-authoring` | Step-by-step procedures the AI follows: how to verify and commit a step, and how to add a tool. |
| Agents | `mcp-dev`, `step-reviewer` | `mcp-dev` builds in small steps and may not force-push or rewrite history. `step-reviewer` is read-only and reviews a diff. |

### 2. The step loop

Every step follows the same loop:

1. **Test** in WSL: `pytest`, `ruff`, `mypy --strict`.
2. **Fix** failures. After three failed attempts, stop and report.
3. **Suggest** improvements, but only fix the ones that block the step.
4. **Commit** the files of that step (never `git add -A`, never secrets), using a Conventional Commit message that says what was tested.
5. **Push** to `origin` after everything passed. Never force-push.

### 3. The order things were built

| Step | What was added |
|---|---|
| 1 | Project files, the first test |
| 2 | Key store, audit log, safe command executor, path checks, settings |
| 3 | The guard, HTTP authentication, logging, metrics, core tools, CLI |
| 4 | `host` tools (disk, folders, search, read) |
| 5 | `apt` tools (install and remove with allowlist, dry run, confirm) |
| 6 | `docker` and `k8s` tools |
| 7 | `firewall` tools (own iptables chain, protected ports) |
| 8 | `config` tools (validate, back up, atomic write, restore) |
| 9 | `oci` tools (read-only) |
| 10 | `app` tools (systemd) |
| 11 | Resources and prompts |
| 12 | Sudoers generator and the live smoke script |
| 13 | Documentation |

Reading order for the code: `runtime.py` (the guard), then `adapters/apt.py` (a typical adapter), then `tests/test_apt_tools.py`.

### 4. Design decisions

- **One guard for everything.** Authentication, scope, adapter access, read-only mode, metrics, logging and audit all happen in one place (`runtime.py`). A tool cannot forget to check them.
- **Deny by default.** Allowlists start empty. A key with no paths sees no folders.
- **No shell, ever.** Commands are argument lists, and every value is checked against a strict pattern before use. Values that start with `-` are rejected so they cannot become options.
- **Dry run, then confirm.** Every state-changing tool plans first and needs an explicit `confirm=true` to act.
- **Least privilege.** The server runs as a normal user. Root commands go through `sudo` rules generated from the allowlists, listing exact commands.
- **Own firewall chain.** The firewall tools only touch `MCP-INPUT`, so existing rules are safe.
- **Stateless HTTP.** Each request carries its own key, so the caller identity is set per request.
- **Fake executor in tests.** Tests check the exact command that would run, without running it.

### 5. Problems found along the way

These were found by testing and are worth knowing about:

- The MCP SDK version 2 renamed `FastMCP` to `MCPServer`, so the dependency is pinned to `mcp>=2.3,<3`.
- The SDK only shows an error message to the caller if the exception is a `ToolError`. `ToolFailure` extends it for that reason.
- A per-request caller identity needs stateless HTTP. In stateful mode the identity set by the middleware does not reach the tool.
- Behind a reverse proxy, requests with a public host name got HTTP 421. The `allowed_hosts` setting fixes it.
- `uvx` runs from any folder, so relative default paths broke. Data now defaults to `~/.oci-mcp/`.
- Two stdio clients crashed on the shared metrics port, so stdio mode does not open it.
- A `sudo` wildcard on `apt-get` would let a key add extra options, so the sudoers file lists one exact line per allowed package.

### 6. What was tested, and what was not

Tested with real programs: HTTP authentication, rate limiting, the metrics endpoint, a real `apt` search and dry run, `visudo` validating the generated rules, and a stdio session through `uvx`.

Tested only with a fake executor: `iptables`, `docker`, `kubectl`, `oci` and `systemctl` calls, and the real `sudo` path. Try them on the target server, starting with a read-only key.

### 7. Ideas for later

- OCI instance start and stop.
- Firewall rules that expire, and saving iptables rules across reboots.
- A rate limiter that survives restarts.
- Publishing to PyPI so users can run `uvx oci-mcp`.
