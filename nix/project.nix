{ inputs, ... }:
{
  perSystem = { pkgs, config, ... }:
    let
      revision = inputs.self.rev or "unversioned";
      python = pkgs.python3.withPackages (ps: [ ps.django ] ++ pkgs.lib.optional pkgs.stdenv.hostPlatform.isLinux ps.tkinter);
      scanner = pkgs.writeShellApplication {
        name = "disk-index";
        runtimeInputs = [ pkgs.coreutils ];
        text = ''exec ${python}/bin/python3 ${../src}/scanner.py "$@"'';
      };
      rescan = pkgs.writeShellApplication {
        name = "disk-rescan";
        runtimeInputs = [ pkgs.coreutils ];
        text = ''exec ${python}/bin/python3 ${../src}/rescan.py "$@"'';
      };
      web = pkgs.writeShellApplication {
        name = "disk-explorer";
        runtimeInputs = pkgs.lib.optional pkgs.stdenv.hostPlatform.isLinux pkgs.glib.bin;
        text = ''export DISK_EXPLORER_REVISION=${revision}; exec ${python}/bin/python3 ${../src}/web.py "$@"'';
      };
    in {
      packages.default = pkgs.symlinkJoin {
        name = "disk-explorer-1.1.1";
        paths = [ scanner rescan web ];
        postBuild = ''echo "${revision}" > "$out/revision"'';
        meta.mainProgram = "disk-explorer";
      };
      apps.default.program = "${config.packages.default}/bin/disk-explorer";
      apps.scan.program = "${config.packages.default}/bin/disk-index";
      apps.rescan.program = "${config.packages.default}/bin/disk-rescan";
      devShells.default = pkgs.mkShellNoCC {
        packages = [ python pkgs.sqlite pkgs.git pkgs.gh pkgs.taskwarrior3 pkgs.jq ];
      };
      checks.integration = pkgs.runCommand "disk-explorer-tests" {
        nativeBuildInputs = [ python pkgs.coreutils ];
      } ''
        export HOME="$TMPDIR"
        export PYTHONDONTWRITEBYTECODE=1
        cd ${../.}
        python3 -c 'import django'
        python3 -m unittest discover -s tests -v
        touch "$out"
      '';
      checks.user-service = import ./check-service.nix { inherit pkgs inputs; };
      checks.package = config.packages.default;
    };
}
