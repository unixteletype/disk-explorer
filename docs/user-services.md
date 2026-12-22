# Run at login

In Home Manager, enable the viewer for one user.

```nix
services.disk-explorer.enable = true;
```

Both [host configurations](https://github.com/unixteletype/nixos) already import the module. Elsewhere, lock `disk-explorer.url = "github:unixteletype/disk-explorer";` and import `inputs.disk-explorer.homeManagerModules.default` once.

## Before activation

- Check the inventory is readable and the port is free. Stop a manual viewer before taking over its port. Local users can reach loopback.
- Keep `database` relative to home (default `disk-index-v2.sqlite3`). Use a persistent location and a generic filename visible in the Nix store. Never include secrets or inventory contents.
- Set `port` to 1024–65535 (default 8766). Build, review and **get approval before switching**.

## Check the service

Open [Overview](http://127.0.0.1:8766/). If offline, check the index and port. The viewer exits on startup errors.

| Host | Inspect | Retry after approval |
| --- | --- | --- |
| Mac | `launchctl print gui/$(id -u)/org.nix-community.home.disk-explorer` | `launchctl kickstart gui/$(id -u)/org.nix-community.home.disk-explorer` |
| Linux | `systemctl --user status disk-explorer` | `systemctl --user start disk-explorer` |

## Move or roll back

Keep the original database. To move it, stop the writer, make a consistent SQLite backup and verify integrity. A new location can hide previous browser choices.

To roll back, disable the option or restore the previous pin. Get approval before switching. Confirm the listener stopped before starting a manual viewer.
