{ inputs, pkgs }:
let
  darwin = pkgs.stdenv.hostPlatform.isDarwin;
  evaluate = settings: inputs.home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [
      inputs.self.homeManagerModules.default
      {
        home.username = "fixture";
        home.homeDirectory = if darwin then "/Users/fixture" else "/home/fixture";
        home.stateVersion = "26.05";
        services.disk-explorer = settings;
      }
    ];
  };
  off = (evaluate {}).config;
  on = evaluate {
    enable = true;
    database = "Example Folder/index.sqlite3";
    port = 18766;
  };
  cfg = on.config;
  agent = cfg.launchd.agents.disk-explorer.config;
  unit = cfg.systemd.user.services.disk-explorer;
  start = if darwin then builtins.head agent.ProgramArguments else builtins.head unit.Service.ExecStart;
in
assert !(off.launchd.agents ? disk-explorer || off.systemd.user.services ? disk-explorer);
assert if darwin then agent.RunAtLoad && !(cfg.systemd.user.services ? disk-explorer)
       else unit.Install.WantedBy == [ "default.target" ] && !(cfg.launchd.agents ? disk-explorer);
pkgs.runCommand "disk-explorer-user-service" {} ''
  mkdir -p "$out"
  ln -s ${start} "$out/start"
  export HOME="$TMPDIR"
  mkdir -p "$HOME/Example Folder"
  rc=0
  ${start} 2>diagnostic || rc=$?
  test "$rc" = 2
  grep -q 'SQLite index not found' diagnostic
  test ! -e "$HOME/Example Folder/index.sqlite3"
  grep -Fq -- '--port 18766' ${start}
  ${if darwin then ''
    cp ${on.activationPackage}/LaunchAgents/${agent.Label}.plist "$out/viewer.plist"
    grep -q RunAtLoad "$out/viewer.plist"
  '' else ''
    cp ${on.activationPackage}/home-files/.config/systemd/user/disk-explorer.service "$out/viewer.service"
    grep -Fq 'ExecStart=${start}' "$out/viewer.service"
  ''}
''
