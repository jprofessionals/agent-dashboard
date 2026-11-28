{
  description = "agent-dashboard: live local dashboards for long agent sessions";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.05";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: {
        default = pkgs.python3Packages.callPackage ./nix/package.nix {
          inherit (pkgs) caddy systemd nodejs;
          # Absent for a dirty tree, so such a build reports no source commit.
          sourceRevision = self.rev or null;
        };
      });

      # Building the package runs the unit tests.
      checks = forAll (pkgs: {
        default = self.packages.${pkgs.stdenv.hostPlatform.system}.default;
        hm-module = import ./nix/check-hm-module.nix { inherit self pkgs; };
      });

      homeManagerModules.default = import ./nix/hm-module.nix self;
    };
}
