# Disk Explorer

[Open Disk Explorer](http://127.0.0.1:8766/) on the computer running the viewer.

| I want to… | Open |
| --- | --- |
| Compare large folders | [Overview](http://127.0.0.1:8766/) |
| Explore a folder | [Browse](http://127.0.0.1:8766/?section=browse) |
| Decide what to keep | [Review](http://127.0.0.1:8766/?section=review) |

In **Review**, select up to 10 personal files. Check the estimate, choose **Move to Trash**, then confirm the paths in the desktop dialog. On Mac, use **Reveal in Finder** to inspect a file first.

- **Consider removing** only saves a decision in this browser. Changing filters clears hidden selections.
- Restore mistakes from Trash. Space stays occupied until you empty it yourself. Confirmed Trash moves update saved folder estimates without a full scan. Restore or other external changes still require a rescan. Unverified changes remain flagged for recovery.
- Actions require a desktop session and an unchanged file from this computer. System paths, the Nix store, hard links and hidden files stay protected from removal. Hard-linked files and verified Git object packs can be revealed in Finder for inspection; manage Git storage as a repository, not by deleting individual pack files.

## If the viewer is offline

With an existing index, run this from the checkout.

```sh
nix run . -- --db "$HOME/disk-index-v2.sqlite3"
```

If the login service owns the port, [check the service](docs/user-services.md) instead.

<details>
<summary>Create or refresh an index</summary>

Keep the database outside Git and the scanned folder. Pick a new filename for the first scan.

```sh
nix run .#scan -- --incremental --root "$HOME/Downloads" --db "$HOME/downloads-refresh.sqlite3" --max-db-mib 1024
nix run . -- --db "$HOME/downloads-refresh.sqlite3" --port 8767
```

Open [the folder viewer](http://127.0.0.1:8767/). Repeat the first command to refresh. Use one readable folder on the same host. Replaced roots and full scans need separate databases.

Each refresh rechecks metadata and commits changes together. Changed or renamed files need fresh decisions. Readers may briefly block. Allow extra space for the journal and temporary IDs. After interruption, fix the cause and retry. The last complete inventory survives. Keep older scanners away from incremental databases.

To replace the **existing full index** rather than create another permanent index,
stop all viewers and scanners first, then run:

```sh
nix run '.#rescan' -- --db "$HOME/disk-index-v2.sqlite3" --replace
```

This scans the same roots into a private temporary database, checks SQLite
integrity and root coverage, then atomically replaces the existing path.
It retains one rollback index at the same path with `.previous` appended.
If macOS blocks some folders, the command refuses promotion by default.
Use `--allow-skipped` only if you accept incomplete results (unreadable
or missing roots still fail). Future rescans require `--rotate-backup`
to explicitly replace the previous rollback index. The temporary database
is capped at 4 GiB by default and the command requires extra free space.

A rescan does not grant permissions or remove protections. Browser decisions
do not carry over to a fresh full scan. Reopen the viewer at its existing
address after success. See [recovery steps](docs/upgrade.md).

For a separate full scan, run `nix run .#scan -- --db "$HOME/disk-index-new.sqlite3" --max-db-mib 4096`. Pass that same filename to the viewer. Scanner and viewer defaults differ.

</details>

<details>
<summary>Understand the numbers</summary>

Overview compares up to five folders with saved positive totals under one root. The rectangles show their relative sizes. Tab and Return open a folder. The list includes small tiles.

Review starts with personal files among the largest 200. Other locations are read-only. Modification time does not show last use. Estimates exclude hard links. Partial scans, shared blocks, snapshots and later edits affect recovery. Verify backups first. Clearing site data removes saved choices.

</details>

<details>
<summary>Check Nix store usage</summary>

```sh
nix run . -- --store-summary
nix run . -- --generations
```

Both commands use the local Nix daemon and leave the store intact. No index required. Run while builds are idle. Store queries time out after five minutes each. The report counts missing sizes separately and rejects a completely unmatched dead list.

Nix archive sizes estimate serialized data. Keep them separate from scanned disk usage. Compression, shared files and other roots affect recovery.

**Reachable** includes dependencies. **Shared** overlaps generations. **Only here** compares listed generations only. Use the combined total to avoid double counting. Direct references count immediate dependencies. The profile marker can differ from the running generation. Check broken links if the report fails.

</details>

[Upgrade or recover](docs/upgrade.md) · [Development](CONTRIBUTING.md) · [Roadmap](ROADMAP.md) · [Delivery](docs/delivery.md)
