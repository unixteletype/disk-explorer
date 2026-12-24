# Upgrade or recover

Pause scans. From a verified checkout, back up the index and try the new viewer on a free port. Set `db` to your existing index. Use a private, persistent directory outside Git.

```sh
db="$HOME/disk-index-v2.sqlite3"
backup=$(mktemp -d "$HOME/disk-backup.XXXXXXXX") &&
  printf '%s\n' "$backup" &&
  nix develop -c sqlite3 -readonly "$db" ".backup '$backup/index.sqlite3'" &&
  test "$(nix develop -c sqlite3 -readonly "$backup/index.sqlite3" 'PRAGMA integrity_check')" = ok &&
  nix run . -- --db "$backup/index.sqlite3" --port 8767
```

Check [Overview](http://127.0.0.1:8767/) and open a known folder. Press Ctrl+C to stop. The copy excludes browser choices. Keep the original database path, browser and address for normal use.

- **Upgrade** the [login service](user-services.md) by updating its pin, building both hosts and getting approval before activation. Keep the old pin. [Automatic delivery](delivery.md) defaults off.
- **Roll back** the viewer by restoring the old pin with delivery disabled. Get approval before activation. Check the running revision at [healthz](http://127.0.0.1:8766/healthz).
- **Recover an index** by opening the verified backup read-only as above. Preserve the damaged file. Use a separate working copy for new scans.

Full and incremental indexes are separate. Refresh an incremental copy only on the original host with the same root and a compatible scanner. A fresh scan cannot restore browser decisions.


## Roll back a full rescan

Stop all scanners and viewers. Check SQLite integrity on the `.previous` index
before restoring it. The following recovery keeps the current index at a new
private recovery path, so neither inventory is destroyed. Do not run it if
either index has SQLite sidecar files.

```sh
db="$HOME/disk-index-v2.sqlite3"
test "$(nix develop -c sqlite3 -readonly "$db.previous" 'PRAGMA integrity_check')" = ok &&
  recovery=$(mktemp -d "$HOME/disk-recovery.XXXXXXXX") &&
  ln "$db" "$recovery/index.sqlite3" &&
  mv "$db.previous" "$db"
```

The original index path and the browser address stay the same. Recovery does not
restore browser data that has been cleared. If a process is forcibly killed,
check for abandoned private `.disk-rescan-*` directories next to the index;
do not remove them until no scanner uses them. The rescan lock file is tiny
and reused.
