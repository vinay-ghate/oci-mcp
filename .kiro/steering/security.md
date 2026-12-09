---
inclusion: always
---

# Security rules

- API keys: generate with a cryptographically secure random source (at least 32 bytes), store only a hash, compare in constant time, show the key once at creation.
- Never run commands through a shell. Pass an argument array. Reject arguments that look like option injection (a value starting with `-` where a value is expected) unless the schema allows it.
- Paths: resolve symlinks and `..` first, then check the result is inside one of the key's allowed roots. Check again at use time.
- Adapters are allowlists. A subcommand or flag that is not defined cannot be called.
- Every call has a timeout, an output size cap and a per-key rate limit.
- Redact secrets (tokens, passwords, private keys, key material) from logs, audit entries and tool output.
- Deny by default: a missing scope, missing allowed path or unknown adapter means the call is refused.
- Add a `--read-only` server flag that disables all tools requiring `write` or `admin`.
- Authorization failures and mutating calls are always audited.
- Any change in this area needs a test that shows the denied case.
