# Make a change

1. Pick one GitHub issue across both repos. Move it to **In Progress** on [Engineering](https://github.com/users/unixteletype/projects/1).
2. Resume its PR or start one short-lived branch from clean, up-to-date `main`. Preserve local work. Keep deployment checkouts separate.
3. Review `git diff origin/main` and run `git diff --check origin/main HEAD`. Test the same trusted commit on both native hosts. Never run untrusted PRs on personal workers.

```sh
nix flake check --no-update-lock-file
nix build --no-update-lock-file
```

## Merge

Link the PR with `Refs #42`. Record tests, limits and rollback. Resolve comments. Solo merges are allowed. Never bypass protection or claim independent approval.

Set `pr` to the PR number. Verify the head matches the tested commit and the base is the tested `main`. Retest if either changes.

```sh
gh pr view "$pr" --json baseRefOid,headRefOid,reviewDecision,mergeStateStatus
gh pr merge "$pr" --merge --match-head-commit "$(git rev-parse HEAD)"
gh pr view "$pr" --json mergeCommit --jq .mergeCommit.oid
```

## Finish before starting another change

- Confirm the merged tree matches the reviewed tree. Verify [both workers](docs/ci.md) on the merge SHA. Keep failures open for repair or revert.
- GitHub deletes the merged branch. Verify with `git ls-remote --heads origin "refs/heads/$branch"`. Investigate any remaining reference or worktree. Never force-delete.
- In the clean task clone, set `branch` to the merged branch name and run the commands below. Confirm clean main matches origin, then record results and close the issue as **Done**.

```sh
git fetch --prune origin
git switch main
git merge --ff-only origin/main
git merge-base --is-ancestor "$branch" main && git branch -d "$branch"
git status -sb
```

Keep release tags and Nix generations for rollback. Get separate approval for activation or automatic deployment.
