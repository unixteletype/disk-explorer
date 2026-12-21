{
  description = "Disk Explorer: local-first storage observability";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    home-manager.url = "github:nix-community/home-manager/master";
    home-manager.inputs.nixpkgs.follows = "nixpkgs";
    flake-parts.url = "github:hercules-ci/flake-parts";
    flake-parts.inputs.nixpkgs-lib.follows = "nixpkgs";
  };
  outputs = inputs:
    inputs.flake-parts.lib.mkFlake { inherit inputs; } {
      flake.homeManagerModules.default = import ./nix/home-manager.nix inputs.self;
      systems = [ "aarch64-darwin" "x86_64-linux" ];
      imports = [ ./nix/project.nix ];
    };
}
