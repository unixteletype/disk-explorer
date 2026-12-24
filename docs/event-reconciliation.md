# External change reconciliation (experimental)

- Native FSEvents and inotify deliver bounded change hints; only file metadata is read.
- A selected, already indexed leaf directory (at most 4,096 single-link regular files) can reconcile additions, renames, edits and removals transactionally. Directory and ancestor estimates update without walking unrelated trees. Unknown paths, links, subdirectories, mount boundaries and queue overflow preserve the prior index and mark it stale.
- Finite sessions mark the scope stale on exit or interruption. Offline replay, recursive watch coverage and integration with the live viewer are not implemented; no daemon runs by default. Full rescan is the recovery path for a known gap.

The native adapters and scoped engine are tested with synthetic fixtures. Do not deploy the experimental flow to a personal index until recursive coverage, gap handling, replay and long-running recovery have been reviewed. Existing Trash and full-scan workflows remain available.
