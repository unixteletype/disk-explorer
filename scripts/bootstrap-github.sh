#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
owner=unixteletype
repo="$owner/disk-explorer"
[[ $(gh api user --jq .login) == "$owner" ]] || { echo 'Wrong GitHub account'; exit 1; }
[[ -f flake.lock ]] || { echo 'Generate flake.lock and verify checks first'; exit 1; }
git rev-parse --verify HEAD >/dev/null
[[ -z $(git status --porcelain) ]] || { echo 'Commit reviewed files before publishing'; exit 1; }
if gh repo view "$repo" --json name >/dev/null 2>&1; then
  echo "Repository exists; refusing automatic push to an existing remote. Review it first."
  exit 1
fi
gh repo create "$repo" --private --source=. --remote=origin --push
# Project scope is deliberately not escalated automatically.
project=$(gh project create --owner "$owner" --title 'Disk Explorer' --format json --jq .number) || {
  echo "Repository created: https://github.com/$repo. Project creation failed; inspect gh auth status and project permissions. No token changes made."
  exit 1
}
while IFS='|' read -r title body; do
  url=$(gh issue create --repo "$repo" --title "$title" --body "$body")
  gh project item-add "$project" --owner "$owner" --url "$url" >/dev/null
done <<'ISSUES'
v0.5: Verify Nix package on both machines|Run nix flake check and nix build natively on macOS and NixOS; record evidence and confirm existing DB opens without modification.
v0.5: Set up Nix-first CI|Evaluate Hydra for trusted commits; document native Darwin builds, disk budget, isolation and rollback. No activation before approval.
v0.6: Accessible storage treemap|Prototype a visual hierarchy with progressive disclosure and keyboard navigation.
v0.7: Nix store analytics|Show live and reclaimable store estimates without garbage collection.
v0.8: Incremental scans|Design bounded, interruption-safe metadata updates and test them.
v0.9: System integration|Provide optional user-level launchd and systemd modules; document rollback and data migration.
v1.0: Release readiness|Verify both systems and document limitations, upgrade and recovery.
ISSUES
printf 'Repo: https://github.com/%s\nProject: https://github.com/users/%s/projects/%s\n' "$repo" "$owner" "$project"
