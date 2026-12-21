# Roadmap

Goal: understand storage without exposing unnecessary complexity.

| Milestone | Deliverable | Acceptance |
|---|---|---|
| v0.5 | Package and consolidate | Locked flake, native builds, tests, two CLI entry points |
| v0.6 | Visual exploration | Accessible treemap, folder navigation, partial scan labels |
| v0.7 | Nix analytics | Distinguish store size, live/dead paths and limitations; read-only |
| v0.8 | Incremental indexing | Safe updates, bounded DB growth, interruptions recoverable |
| v0.9 | System integration | User-level launchd/systemd, rollback, native verification |
| v1.0 | Stable release | Tested on both platforms, documented upgrade and recovery |

v0.5 package and native checks verified in #1 and #2. File review shipped in #11. v0.6 merged in #13 with both native workers passing. Store summary #4 merged in #15 with both native workers passing. Generation analysis (#14) merged in #17 with both native workers passing. Overview performance (#16) shipped in #18. Incremental indexing (#5) supports one explicit root with atomic metadata updates. Application delivery (#12) follows system integration (#6) and requires tested rollback before v1.0. No deadline is assumed. GitHub issues track individual changes; this file tracks milestone acceptance only.

## Decisions

- Keep trusted-main native workers. Reconsider scheduling and caching after measuring demand in unixteletype/nixos#5.
- Render the overview treemap with server-computed rectangles and native links. Reuse the bounded query and list so small areas have an accessible alternative. This limits the comparison to one level. Revert the UI change to restore the list alone. No schema or index changes are involved.
- Keep store analysis opt-in at the CLI. Whole-store queries can be slow and must stay outside dashboard requests. Use the existing host Nix installation and local daemon. Revert the report change to remove the option without migrating data.
- Compare system generations with one recursive Nix metadata query and a visited set per root. Memory scales with the graph and reachable paths per generation. Keep this opt-in and separate from dashboard requests. Revert the generation report change to remove the option without touching profiles or indexes.
- Overview uses the existing parent index for roots and immediate children. Work still depends on root count and immediate folder width. Older inventories without this index retain their original query plan. Revert the query change to roll back without modifying an inventory.
- Incremental writes use a dedicated SQLite inventory. A full metadata walk catches edits missed by directory timestamps. A path index and temporary visited IDs trade space for stable unchanged rows. Keep full scans available. Event watchers and automatic migration are outside this version.
- Use one opt-in Home Manager module for both user sessions (#6). Build and validate native units without loading them. Keep the index in persistent user storage. Activation and live login verification are separate from package CI.
- Keep delivery (#12) independent of host activation. Require both native status contexts for trusted main, then try the exact retained local output. Check revision and overview health and restore the prior package on failure. Delivery stays off until explicitly enabled per host.
