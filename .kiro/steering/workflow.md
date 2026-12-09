---
inclusion: always
---

# Step workflow

After every small step, run this loop before moving on:

1. **Test**: run in WSL (see Commands in `project.md`) the project's tests, lint and type check. Add or update a test for the step if it has none.
2. **Fix**: if anything fails, fix the cause and rerun. Stop after 3 failed attempts and report the problem to the user instead of looping.
3. **Suggest**: list improvements or risks you noticed (max 5, ordered by value). Do not implement them unless they are needed for the step to pass.
4. **Commit**: only if everything passes, run `git add` on the files for this step and `git commit`.
5. **Push**: after the commit and a fully passing run in WSL, run `git push origin <current-branch>` (add `-u` on the first push). Push only what passed.

## Git rules
- Push is allowed only as a plain `git push origin <current-branch>` after all checks passed in WSL. Never force push, never push to another remote or branch, never run `git reset --hard` or `git clean`, and never change remotes.
- Stage specific paths, not `git add -A`. Check `git status` first and never stage `.env`, keys, `*.pem`, `.oci/`, or build artifacts.
- Commit messages use Conventional Commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`, `refactor:`), subject under 72 characters, with a body line saying what was tested.
- One step is one commit. If the working tree has unrelated changes you did not make, leave them unstaged.
- If tests fail and cannot be fixed, do not commit. Do not push either. Report instead.

The `step-verify-commit` skill contains the detailed procedure.
