# Engineering rules

Follow [the PR workflow](CONTRIBUTING.md) through branch cleanup. Keep GitHub authoritative. Leave personal tasks and calendars separate.

- Use Nix, Python, SQLite and Django. Avoid extra runtimes and pip installs.
- Start with a working example. Keep docs, commits and replies short.
- Use accessible controls and reveal details on demand.
- Bind to loopback. Keep private paths, indexes, logs and credentials out of Git and the Nix store.
- Preserve indexes. Ask before deletion, privilege changes, credential changes or activation.
- Keep CI separate from Nix checks. Document limitations and rollback.
