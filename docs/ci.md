# Native Nix checks and delivery

The Mac fetches trusted main commits and sends their Git history to the Victus over SSH. Both workers check the locked flake and build the default package in their native Nix stores. Only the commit status is sent back to GitHub. No hosted jobs or public PR builds run.

Keep databases and diagnostics outside the checkout. Review main before merging. To test locally run `nix flake check --no-update-lock-file` and `nix build --no-update-lock-file`.

Inspect ~/.local/state/native-ci/disk-explorer/status and build.log. The result link retains the latest successful package. Revert the commit to rebuild a previous version. No worker launches the application or migrates its database. See [worker operations](https://github.com/unixteletype/nixos/blob/main/docs/native-ci.md).

## Merge from the CLI

Use the authenticated GitHub CLI for authorized merges. Review the diff and verify the trusted branch on both native systems. Record the reviewed commit locally and compare it with GitHub before merging.

```sh
reviewed=$(git rev-parse HEAD)
gh pr view "$pr" --json baseRefName,headRefOid,reviewDecision,mergeStateStatus
gh pr merge "$pr" --merge --match-head-commit "$reviewed"
merged=$(gh pr view "$pr" --json mergeCommit --jq .mergeCommit.oid)
gh api "repos/unixteletype/disk-explorer/commits/$merged/status" --jq '.statuses[] | [.context,.state]'
```

Set `pr` to the reviewed PR number. Respect required reviews and checks. A self-review comment does not constitute independent approval. If the base changes, review and verify the new integration before merging. Confirm both native contexts and local worker records for the exact merge commit before closing the issue. Keep the issue in progress if either worker fails.

Finish the [branch cleanup checklist](../CONTRIBUTING.md#finish-before-starting-another-change) before closing the issue. The trusted-main jobs run after merge. Keep required pre-merge checks limited to jobs that actually run on PRs.
