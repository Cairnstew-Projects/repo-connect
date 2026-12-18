{
  description = "Declarative pub/sub connections between GitHub repositories via repository_dispatch";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      supportedSystems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAllSystems = nixpkgs.lib.genAttrs supportedSystems;
    in
    {
      packages = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          repo-connect = pkgs.callPackage ./nix/default.nix { };
        in
        {
          inherit repo-connect;
          default = repo-connect;
        });

      apps = forAllSystems (system: {
        default = {
          type = "app";
          program = "${self.packages.${system}.repo-connect}/bin/repo-connect";
        };
        repo-connect = {
          type = "app";
          program = "${self.packages.${system}.repo-connect}/bin/repo-connect";
        };
      });

      overlays.default = final: _prev: {
        repo-connect = final.callPackage ./nix/default.nix { };
      };

      devShells = forAllSystems (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          python = pkgs.python3.withPackages (ps: with ps; [
            pytest
            ruff
            mypy
          ]);
        in
        {
          default = pkgs.mkShell {
            packages = [ python ];
            shellHook = ''
              export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
            '';
          };
        });

      checks = forAllSystems (system: {
        inherit (self.packages.${system}) repo-connect;
      });
    };
}
