---
name: mcp-tool-authoring
description: Add a new MCP tool or CLI adapter command to this server, with schema, scope, handler, fake-executor tests and docs. Use when asked to add or extend a tool, adapter, resource or prompt.
---

# Add an MCP tool or adapter command

Follow `.kiro/steering/mcp-conventions.md` and `.kiro/steering/security.md`. One tool per step.

1. **Confirm the command**: run the CLI's `--help` for the subcommand, and note its JSON output option, exit codes and whether it changes state. If it changes state, ask the user before continuing.
2. **Define the contract**: tool name, LLM-facing description, typed parameters with constraints, required scope, timeout, and return shape.
3. **Write failing tests first** using a fake executor: success, invalid input, CLI failure or timeout, authorization denied (missing scope, path outside allowed roots), and pagination for list calls.
4. **Implement** through the adapter definition and shared executor. Do not add a one-off subprocess call.
5. **Register** the tool and check it appears in `tools/list` with the right schema.
6. **Smoke test over MCP**: start the server and call the tool with a valid key and a key lacking the scope (for example with the MCP Inspector or a small client script).
7. **Docs**: add the tool to the README tool table with its scope and an example call.
8. Hand off to the `step-verify-commit` skill.

## Resources and prompts
- Resource: read-only, scoped to allowed paths, with a size cap and a MIME type.
- Prompt: a named workflow with typed arguments that tells the model which tools to call in order. It never runs commands itself.
