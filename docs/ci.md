# Native Nix checks and delivery

The Mac fetches trusted main commits and sends their Git history to the Victus over SSH. Both workers check the locked flake and build the default package in their native Nix stores. Only the commit status is sent back to GitHub. No hosted jobs or public PR builds run.

Keep databases and diagnostics outside the checkout. Review main before merging. To test locally run `nix flake check --no-update-lock-file` and `nix build --no-update-lock-file`.

Inspect ~/.local/state/native-ci/disk-explorer/status and build.log. The result link retains the latest successful package. Revert the commit to rebuild a previous version. No worker launches the application or migrates its database. See [worker operations](https://github.com/unixteletype/nixos/blob/main/docs/native-ci.md).
