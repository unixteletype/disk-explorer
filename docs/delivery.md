# Automatic delivery

**Off by default.** Check the running revision first.

```sh
curl --noproxy '*' -fsS http://127.0.0.1:8766/healthz
```

Compare with `disk-explorer --version` from the selected package. Older viewers lack this endpoint.

## Enable after approval

Start with a healthy [login service](user-services.md) pinned to a verified revision. Inspect any previous selection before re-enabling. Set `services.disk-explorer.autoDeploy = true;` for that user. Build, review and obtain approval before activation.

Every five minutes, the poller checks the local output against both successful native statuses for the same public main commit. GitHub receives no inventory data or credentials. Missing results, network errors, unversioned builds or an unhealthy viewer block promotion.

## Pause and recover

Keep `~/.local/state/disk-explorer/delivery` persistent. Create `paused` inside it to stop new trials. Rename it to resume.

| State | Action |
| --- | --- |
| `pending` | The next poll restores the previous version, even while paused. |
| `failed` | Investigate before renaming the marker to retry. A different build can proceed. |
| Viewer unhealthy | Check port and index. Pause and revert to the previous pin with delivery disabled. Get approval before switching. |

Three Nix roots protect current, previous and trial outputs. The viewer alone restarts. A failed start or wrong revision triggers rollback after about 30 seconds. Later failures need manual investigation.

Inspect the scheduler with `launchctl print gui/$(id -u)/org.nix-community.home.disk-explorer-delivery` or `systemctl --user status disk-explorer-delivery.timer disk-explorer-delivery.service`.
