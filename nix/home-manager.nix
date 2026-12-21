self:
{ config, lib, pkgs, ... }:
let
  cfg = config.services.disk-explorer;
  platform = pkgs.stdenv.hostPlatform;
  package = self.packages.${platform.system}.default;
  # Resolve HOME at runtime and quote the filename once for both service managers.
  start = pkgs.writeShellScript "disk-explorer-start" ''
    exec ${package}/bin/disk-explorer \
      --db "$HOME"/${lib.escapeShellArg cfg.database} --port ${toString cfg.port}
  '';
in
{
  options.services.disk-explorer = {
    enable = lib.mkEnableOption "the local Disk Explorer viewer at login";
    database = lib.mkOption {
      type = lib.types.str;
      default = "disk-index-v2.sqlite3";
      description = "Existing inventory filename relative to the user's home directory.";
    };
    port = lib.mkOption {
      type = lib.types.ints.between 1024 65535;
      default = 8766;
      description = "Local TCP port on 127.0.0.1.";
    };
  };

  config = lib.mkIf cfg.enable {
    assertions = [{
      assertion = cfg.database != "" && !lib.hasPrefix "/" cfg.database
        && !builtins.elem ".." (lib.splitString "/" cfg.database);
      message = "services.disk-explorer.database must be a home-relative filename without '..'.";
    }];

    launchd.agents.disk-explorer = lib.mkIf platform.isDarwin {
      enable = true;
      config = {
        ProgramArguments = [ (toString start) ];
        RunAtLoad = true;
        ProcessType = "Background";
      };
    };

    systemd.user.services.disk-explorer = lib.mkIf platform.isLinux {
      Unit.Description = "Disk Explorer local viewer";
      Service = {
        ExecStart = toString start;
        UMask = "0077";
        StandardOutput = "null";
        StandardError = "null";
      };
      Install.WantedBy = [ "default.target" ];
    };
  };
}
