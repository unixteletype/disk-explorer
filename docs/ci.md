# Nix-first CI/CD

Stage 1: Run `nix flake check` and `nix build` on each supported native system. The flake owns the build and tests; CI calls them, not duplicate dependency setup. Review flake.lock changes and commit the lock.

Stage 2: Evaluate Hydra on NixOS for trusted revisions and expose appropriate build/check jobs. Use the Mac as a native Darwin builder only after permissions, isolation, disk budget and connectivity are reviewed. No automatic public PR execution on personal hosts. Hydra is not yet installed or configured.

Stage 3: Introduce a signed binary cache only if needed; decide retention and storage budget first. Keep credentials outside Git and use existing secret management. No automatic credential creation.

Stage 4: Add optional nix-darwin and NixOS modules for user-level services. Build system configurations before activation. Activate through existing rebuild wrapper only after approval; retain old generation. Rollback does not automatically roll back mutable SQLite data; handle schema migrations separately.

No automatic deployments, remote commands, privileged installs or garbage collection are enabled in this starter.
