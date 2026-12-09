# Prompts used to build this project

These are the prompts that guided the AI assistant while building oci-mcp, in order. The spelling, grammar and punctuation have been corrected. The meaning is unchanged.

Use them as a record of how the project grew, or as a template for building something similar.

## 1. Set up the way of working

> I want to set up agents, skills and steering files in this workspace. I am building an MCP project with AI. After each small step, the AI should test, fix, suggest improvements, and, if everything passes, run `git add` and commit. Do not push. Build the skills and agents first, and anything else that is needed.

Result: the `.kiro/` steering files, the `step-verify-commit` and `mcp-tool-authoring` skills, and the `mcp-dev` and `step-reviewer` agents.

## 2. Describe the project

> I want to create this repository so that I can set up an MCP server on a server and use it with proper authorization. The server will create an API key per user, and what a person can change depends on their key.
>
> Initially, the purpose of this MCP server is to read resources: show usage, show storage and folders, and search anything in a folder. It should also be able to install and remove things, and I will add some more specific commands later.
>
> Please suggest more tools, resources and prompts that I could add on the MCP side.

Result: the key, scope and audit design, and the first list of suggested tools, resources and prompts.

## 3. Widen the scope

> It was originally meant for Oracle Cloud, but I will use it with any CLI-based application.

Result: the design changed from a single Oracle Cloud tool to a gateway made of adapters, with Oracle Cloud as the first one.

## 4. Describe the target server

> The server is apt-based. I may want to manage packages, applications and images. I may also ask to open ports, start pods, and edit config files. For now there is only one instance.

Result: the `apt`, `app`, `config` and `firewall` adapters, and the single-server assumption.

## 5. Choose the stack

> I use Docker, Kubernetes and iptables, and I want to use Python. Please also add MCP logging and metrics, and a tool to check them.

Result: Python with the official MCP SDK, the `docker`, `k8s` and `firewall` adapters, JSON logs, Prometheus metrics, and the `server_logs`, `server_metrics` and `audit_search` tools.

## 6. Connect the remote

```bash
git remote add origin https://github.com/vinay-ghate/oci-mcp.git
```

## 7. Test in WSL and push

> Use WSL to run the tests. I have also set the remote, so push after the tests pass.

Result: all checks run in Ubuntu under WSL, and each passing step is committed and pushed to `origin`.

## 8. Start building

> Go ahead.

Result: the project files and the first commit.

## 9. Ask for plain language

> Why do you keep saying "scaffold"?

Result: the assistant used plainer words ("project files", "initial setup") from then on.

## 10. Build the features

> Okay, now add the things I asked for.

Result: the key store, authentication, and every adapter, tool, resource and prompt, in small tested steps.

## 11. Write the documentation

> Please add documentation too: how people can set up and use it (`uvx` is preferred), a document on how I built it, and the prompts I used, with correct English and syntax before adding them.

Result: [getting-started.md](getting-started.md), [building.md](building.md) and this file.

---

## Tips for writing good prompts for this kind of project

- State the loop you want: test, fix, suggest, commit, push. Say what must never happen (for example, force-pushing).
- Describe the real environment early: operating system, package manager, container runtime, firewall tool.
- Ask for suggestions before building, then choose.
- Ask for the safe version first: read-only tools, dry runs, allowlists.
- Ask the assistant to test against the real thing (a live server run, `visudo`, `uvx`), not only against mocks. Several bugs in this project were found that way.
