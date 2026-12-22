# Git workflow

## Start with one issue

Keep one implementation issue In Progress across both repositories on the private Engineering board. Inspect open PRs, worktrees and local changes first. Resume an existing branch for the issue. Never create a parallel branch just to address review feedback.

Use a clean development clone. Leave deployment checkouts on main and preserve any unexpected edits, commits or checked-out branches. Fetch with pruning, fast-forward main and create one short-lived branch such as `fix/42-folder-navigation` from that exact tip. Use a single focused PR into main. Keep commits small and explain behavior changes. Never commit inventories, credentials, local paths or private logs.

## Review and merge

1. Inspect the entire diff against current main. Run `git diff --check origin/main HEAD`, `nix flake check --no-update-lock-file` and the relevant locked native builds on macOS arm64 and NixOS x86_64. Build the default application or the respective full host targets. Never run untrusted code on personal workers.
2. Link the issue with `Refs #42` so it stays open through verification. Record the tested commit, checks, limitations and rollback in the PR. Resolve review threads. GitHub requires a PR and permits solo review. Never bypass the rules or claim independent approval for a self-review.
3. Fetch again. Verify the PR targets main, its head matches the tested SHA and its base is the tested main tip. If either moved, integrate, review and retest. Merge through the CLI with `gh pr merge "$pr" --merge --match-head-commit "$reviewed"`. Use a merge commit to preserve ancestry. Never force-push main. Do not require the trusted-main worker statuses before merge.

## Finish before starting another change

- Get the merge SHA with `gh pr view "$pr" --json mergeCommit --jq .mergeCommit.oid`. Confirm the merged tree matches the reviewed tree. Check the worker records, result links and both GitHub contexts (`native/aarch64-darwin`, `native/x86_64-linux`) for that exact SHA. Stale or missing results are pending. On failure keep the issue open and fix or revert through a PR.
- GitHub auto-deletes merged PR branches. Check the branch is actually gone with `git ls-remote --heads origin "refs/heads/$branch"`. If it remains, inspect worktrees, references, dependent PRs and any new commits before considering deletion. Never force-delete or discard unknown work.
- In the clean task clone, run `git fetch --prune origin`, `git switch main` and `git merge --ff-only origin/main`. Confirm `git merge-base --is-ancestor "$branch" main` before `git branch -d "$branch"`. Verify clean status, main equals origin/main, and no orphan task worktree remains.
- Record verification on the issue and mark it Done. Track exceptions explicitly. Use reviewed release tags and retained Nix generations for rollback. Host activation and automatic deployment require separate approval.
