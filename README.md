# Disk Explorer

Local filesystem metadata explorer. Python + SQLite + Django, managed by Nix.

## Use existing data

```sh
nix run . -- --db "$HOME/disk-index-v2.sqlite3"
```

Open http://127.0.0.1:8766. Stop the old web process first if port 8766 is occupied. No new scan is required.

To explicitly create a separate new index (optional):

```sh
nix run .#scan -- --db "$HOME/disk-index-new.sqlite3" --max-db-mib 4096
```

Default application DB path remains `~/disk-index-v2.sqlite3`. Scanner has its own existing default `~/disk-index.sqlite3`; specify an explicit database. Scan metadata may be sensitive. Keep it outside the repo.

## Develop and test

```sh
nix develop
nix flake check
nix build
```

Bootstrap remote repo and project after generating/reviewing the lock and committing. See `scripts/bootstrap-github.sh`. It creates a private repository if absent; requires existing GitHub login and Projects authorization. It does not install services or alter system configuration.

See ROADMAP.md and docs/ci.md. Native macOS and NixOS verification is still pending. APFS snapshots, shared blocks, permissions and concurrent filesystem changes limit disk accounting accuracy.
