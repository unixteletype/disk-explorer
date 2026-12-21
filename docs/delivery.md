# Verified local delivery

Delivery is disabled by default. It is separate from CI and never switches a host configuration. Keep the previous pinned service until both native workers have verified a release that implements the revision endpoint.

## Opt in after approval

Pin a reviewed commit that includes this module and its viewer. Retain a working database outside the store. Set both `services.disk-explorer.enable` and `services.disk-explorer.autoDeploy` to true for the intended Home Manager user only. Build and review the change before an approved activation. Check the pinned viewer first. A previous delivery selection persists across re-enabling. Inspect it before opting back in.

A launchd agent or systemd user timer polls every five minutes. The local worker must supply a successful status and matching store result. When a change is available, the poller checks the fixed public repository's main status on api.github.com over HTTPS without credentials. No inventory data is sent. Both native contexts must be successful for the same revision. An offline host, rate limit, unmatched build or unhealthy baseline prevents promotion. Build from a clean Git revision. Unversioned archives cannot be promoted.

## Inspect and pause

- Query `curl --noproxy '*' -fsS http://127.0.0.1:8766/healthz` with the configured port. It reads the overview and returns only the build revision. Compare with the selected package's `bin/disk-explorer --version`. The older pre-delivery viewer lacks this endpoint.
- Delivery state lives in `~/.local/state/disk-explorer/delivery`. Create this directory and touch `paused` inside it to defer new trials. Rename that marker to resume. Recovery of an interrupted trial takes precedence over pause.
- On Darwin inspect `launchctl print gui/$(id -u)/org.nix-community.home.disk-explorer-delivery`. On Linux inspect `systemctl --user status disk-explorer-delivery.timer disk-explorer-delivery.service`.

## Rollback and recovery

The poller registers the tested local output as a Nix root before switching the current link. Up to three slots protect the current, previous and trial builds. The original service pin is retained by Home Manager. The poller restarts only the viewer and waits up to about 30 seconds after restart for the expected healthy revision. Failed trials restore the prior link and restart the old build. A failed revision is held until a different build arrives or the operator renames the failed marker after investigation. No scan, schema migration or browser change is part of delivery.

An interrupted trial leaves a pending link. The next poll restores that link and checks recovery, retrying if recovery fails. If the service remains unhealthy, check the port and index first. Pause trials and revert to the known working host pin with automatic delivery disabled through a separately approved switch. Verify health before resuming. Keep the state directory and its Nix roots persistent. The health gate covers startup only. It cannot detect every later failure.
