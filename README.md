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

## Review files

Open [Review](http://127.0.0.1:8766/?section=review) to plan what to keep, archive or consider removing. The queue starts with personal folders among the 200 largest files by accounted space. Other locations are inspect-only. The modification date does not indicate when a file was last used.

Choices are stored per scan in this browser using entry IDs. Use the same browser, hostname and port to resume. Replacing an index or switching scans can reset the visible choices. No action moves or deletes a file. Clear site data to forget choices.

Totals exclude multi-link entries. Verify files and backups before acting. Shared blocks, skipped paths, snapshots and changes since the scan affect recoverable space.

See [native builds and rollback](docs/ci.md) and [roadmap](ROADMAP.md).

## Compare folders

On Overview, each rectangle represents a share of the combined size of the displayed folders. The map covers up to five positive, finalized folder totals under the preferred root. Files, smaller folders and other roots are outside that comparison. Partial scans can undercount usage.

Tab to a folder and press Return to browse it. The list repeats every link and size, including small tiles. Use Parent to move up or Overview to return to the map.

## Estimate Nix store usage

Run `nix run . -- --store-summary` with the host Nix CLI, flakes enabled and access to the local daemon. No scan or SQLite index is needed. Only aggregate counts and estimates go to the terminal. The viewer does not start.

The report sums each registered path's serialized Nix archive (NAR) size once. Nix lists dead paths in print-only mode. The remaining paths are estimated live, including dependencies retained by roots such as old generations. No paths or generations are removed.

These are separate queries. Dead entries without matching registered sizes are counted separately and excluded from byte totals. If no listed dead entries match a size, the report fails instead of guessing. Run while builds and profile changes are idle. A large store may take minutes and each query times out after five minutes. Retry if the daemon is unavailable or the inventory changes. Compression, shared files, snapshots and filesystem overhead can make actual recoverable space differ considerably. Do not add these estimates to scanned disk totals.

## Compare system generations

Run `nix run . -- --generations` to compare the local NixOS or nix-darwin system profile. The profile marker identifies the selected symlink. A different generation may be running. A missing profile, broken generation link or unresolved dependency stops the report.

| Column | Meaning |
| --- | --- |
| Reachable | NAR sizes of the generation and its entire dependency graph, counted once within that generation |
| Shared | Portion also reachable from another listed generation |
| Only here | Portion unique among the listed generations |
| Direct references | Number of immediate dependencies, excluding self-references |

Use the combined total instead of adding rows. The five largest shared dependencies show their own NAR sizes and the generations that reference them directly or indirectly. Package names and generation numbers stay in your terminal. Other profiles, development shells and build results may still retain even the “Only here” paths. This report does not remove anything or predict freed space.

## Refresh a single folder

Choose a new database outside the folder. Repeat the first command whenever you want to refresh it.

```sh
nix run .#scan -- --incremental --root "$HOME/Downloads" --db "$HOME/downloads-refresh.sqlite3" --max-db-mib 1024
nix run . -- --db "$HOME/downloads-refresh.sqlite3" --port 8767
```

Open http://127.0.0.1:8767/. This mode rechecks every entry, including files inside unchanged directories. It writes changed metadata and drops obsolete index rows in one transaction. It never moves or removes files. Unchanged files retain their review IDs. Changed or renamed files need fresh decisions.

The main database has a size cap. Allow additional space for the rollback journal and temporary visited IDs. Readers may briefly block during a refresh. If interrupted or over budget, rerun the command after correcting the problem. SQLite recovers the previous committed inventory. A failed first pass has no completed inventory. Directory changes during a walk can still affect results.

Use one readable root on the same host. A different root, a replaced root, or an existing full-scan database requires a separate index. To roll back, stop refreshing and reopen your original inventory. Do not run older scanners against an incremental database.

## Start at login

[Optional Home Manager integration](docs/user-services.md) provides a launchd agent on macOS and a systemd user service on Linux. Both are disabled by default and use an existing index.

[Verified delivery](docs/delivery.md) is a separate opt-in for native CI users. The default viewer remains pinned. Use `--version` or the loopback `/healthz` endpoint to check its revision.
