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

v0.5 package and native checks verified in #1 and #2. File review shipped in #11. Current work: v0.6 (#3). Application delivery (#12) follows system integration (#6) and requires tested rollback before v1.0. No deadline is assumed. GitHub issues track individual changes; this file tracks milestone acceptance only.

## Decisions

- Keep trusted-main native workers. Reconsider scheduling and caching after measuring demand in unixteletype/nixos#5.
- Render the overview treemap with server-computed rectangles and native links. Reuse the bounded query and list so small areas have an accessible alternative. This limits the comparison to one level. Revert the UI change to restore the list alone. No schema or index changes are involved.
