# Release roadmap

**Next: [v1.0 readiness](https://github.com/unixteletype/disk-explorer/issues/7).** Verify upgrades and recovery on macOS and NixOS. Keep automatic delivery disabled until approved.

| Milestone | What shipped | Why |
| --- | --- | --- |
| 0.5 | Viewer, scanner and file review | Local SQLite data and browser decisions keep private metadata off GitHub. |
| 0.6 | Keyboard-accessible folder map | Native links and a list keep small tiles usable. Parent lookups avoid scanning unrelated folders. |
| 0.7 | Nix store and generation reports | Run expensive queries on demand. Count shared dependencies once. |
| 0.8 | Incremental writes | A full metadata walk catches edits missed by directory timestamps. One transaction protects the last inventory. |
| 0.9 | [Login service](docs/user-services.md) and [optional delivery](docs/delivery.md) | Separate application updates from host activation. |

Track changes in [GitHub issues](https://github.com/unixteletype/disk-explorer/issues).
