# Run Disk Explorer at login

The optional Home Manager module installs a launchd agent on macOS or a systemd user service on Linux. It runs only the viewer, on IPv4 loopback. It never scans, updates the database, installs a system daemon or opens a browser. Use it on a trusted single-user machine. Other local users can access the same loopback port.

## Configure

Add `disk-explorer.url = "github:unixteletype/disk-explorer";` to your flake inputs and lock a reviewed revision. In the Home Manager configuration, import the module once. Skip the import if the host already provides it through `home-manager.sharedModules`.

```nix
{
  imports = [ inputs.disk-explorer.homeManagerModules.default ];
  services.disk-explorer = {
    enable = true;
    database = "disk-index-v2.sqlite3";
    port = 8766;
  };
}
```

The example assumes `inputs` is in scope. The service is disabled unless explicitly enabled. The database is a string relative to the runtime home directory. Use a generic filename because that setting is visible in the Nix store. Never supply a Nix path literal, personal inventory or secrets. Use a persistent location on impermanent hosts. Ports range from 1024 through 65535.

## Before switching

1. Check the existing index is readable and the chosen port is free. Stop the manual viewer before taking over its port. Keep the same browser, hostname, port and index location to retain browser decisions.
2. No data migration is required. To move an index, stop its writer, make a consistent SQLite backup outside the repository and Nix store, check integrity and retain the original. A different location can reset visible review choices. Never copy a live main database without its journal state.
3. Build the host configuration and review it. Activation requires explicit approval. Do not run the Home Manager activation script as a test.

## Verify after approved activation

Open http://127.0.0.1:8766/ with the configured port. Check the service in the signed-in user's session.

- macOS: `launchctl print gui/$(id -u)/org.nix-community.home.disk-explorer`
- Linux: `systemctl --user status disk-explorer.service`

Missing indexes or occupied ports cause an exit without a restart loop. Resolve the conflict first. After approval, retry using `launchctl kickstart gui/$(id -u)/org.nix-community.home.disk-explorer` or `systemctl --user start disk-explorer.service`. If automatic service changes are disabled in Home Manager, a new login may be needed.

## Rollback

Disable the option or revert the reviewed host pin and configuration. Build the previous configuration and obtain approval before switching. Verify the old listener has stopped before restarting the manual viewer. Keep the inventory and browser data. Deployment promotion and automated rollback are separate work in #12.
