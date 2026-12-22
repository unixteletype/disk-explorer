# Engineering rules

Follow [CONTRIBUTING.md](CONTRIBUTING.md) for every change through native verification, remote branch deletion and local cleanup.


- One issue in progress at a time; deliver small, verifiable changes.
- GitHub Issues is the engineering backlog; Projects visualizes those issues. Taskwarrior is personal next actions, Calendar is time blocks only.
- Nix flakes and flake-parts own dependencies, builds, checks and deployment. No pip installs, Docker, or additional CI runtime unless a concrete need is documented.
- Keep Apple HIG progressive disclosure, accessible controls and restrained presentation.
- Local-first, metadata only. Never upload filesystem paths, scan databases, credentials or private diagnostics. Bind web service to loopback.
- Preserve existing indexes; no deletion, privilege changes, credential changes or activation without explicit approval.
- Run nix flake check and nix build before declaring changes complete. Verify native macOS and Linux independently; never claim unrun tests passed.
- Record limitations and rollback steps. Keep mutable databases outside the Nix store and repo.
- Keep CI orchestration separate from Nix-defined checks. Never run untrusted pull requests on personal machines.
