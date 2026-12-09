---
inclusion: auto
name: mcp-conventions
description: Conventions for writing MCP tools, resources and prompts for this server. Use when adding or editing MCP tools, adapters or server code.
---

# MCP conventions

- Tool names: `snake_case`, adapter prefix first, then verb (`oci_compute_list_instances`, `host_disk_usage`, `host_search_files`).
- Every tool has a description written for an LLM: what it does, when to use it, what it returns, and any side effects.
- Every parameter has a type, description, and constraints (enums, min/max, patterns). Reject unknown parameters.
- Every tool declares its required scope (`read`, `write`, `admin`). The server checks it on every call, and the tool body never checks it itself.
- List tools are paginated or bounded (`limit`, cursor) and return a bounded result size.
- Return structured JSON. Parse CLI output (use the CLI's JSON output mode when it has one) instead of returning raw text.
- Map CLI failures (non-zero exit, timeout, missing binary) to a short error with a code and message. Do not include environment variables or credentials.
- Mutating tools take `confirm: bool` and, when possible, `dry_run: bool`. Use MCP elicitation for destructive actions.
- In stdio mode never write logs to stdout. Use stderr.
- Resources are read-only and scoped to the caller's allowed paths. Prompts only describe a workflow and never run anything themselves.
- Each tool has at least: a success test, an invalid-input test, a CLI-failure test, and an authorization-denied test, all using a fake executor.
