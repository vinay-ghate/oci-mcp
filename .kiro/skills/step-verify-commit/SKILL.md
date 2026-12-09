---
name: step-verify-commit
description: Run after finishing any small development step in this repo. Tests in WSL, lints, fixes failures, suggests improvements, then commits and pushes to origin if everything passes.
---

# Step verify and commit

## Procedure

1. **Scope**: run `git status --short` and `git diff --stat`. Identify the files that belong to this step.
2. **Commands**: read the Commands section of `.kiro/steering/project.md`. Run every check inside WSL (Ubuntu-24.04) using the wrapper given there, never with the Windows Python.
3. **Run** tests, lint, type check. If no tests exist for the new code, write them first.
4. **Fix loop**: on failure, find the root cause, fix it, rerun everything. Maximum 3 rounds. After that, stop, show the failing output and do not commit.
5. **Secret check**: scan the staged candidates for private keys, tokens, OCIDs of real tenancies, and `.env` files. Abort the commit if found.
6. **Suggest**: write up to 5 short suggestions (design, security, test gaps, next step). Mark each as `now` (blocking) or `later`. Fix only `now` items, then rerun step 3.
7. **Commit** (only when all checks pass):
   - `git add <specific paths>`
   - `git commit -m "<type>: <summary>" -m "Tested: <commands run and result>"`
8. **Push**: run `git push origin <current-branch>` (use `-u` if no upstream). Do this only after step 7 succeeded. If the push is rejected, do not force. Report it.
9. **Report** in this format:
   - Result: passed / failed
   - Checks run: command and outcome
   - Fixes made
   - Suggestions
   - Commit: short hash and message, or "not committed" with the reason
   - Push: pushed to origin/<branch>, or not pushed with the reason

## Hard rules
- Never force push, push to another remote or branch, `reset --hard`, `clean`, or change remotes.
- Never commit with failing checks, never skip hooks with `--no-verify`.
- Never weaken or delete a test just to make it pass.
