{
  description = "Declarative pub/sub connections between GitHub repositories via repository_dispatch";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      inherit (nixpkgs) lib;
      supportedSystems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAllSystems = lib.genAttrs supportedSystems;

      systemOutputs = system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          python = pkgs.python3;

          # Everything the library, tests, CLI and notebook need. Keep this
          # list in sync with pyproject.toml's dev extra.
          pythonEnv = python.withPackages (ps: with ps; [
            # notebook / VS Code
            ipykernel
            ipywidgets
            jupyterlab
            nbclient
            nbconvert
            nbformat
            notebook
            # VS Code's Jupyter extension probes `python -m pip list`
            pip
            # dev tooling
            pytest
            ruff
            mypy
          ]);

          # Kernel launcher with an absolute interpreter path, plus the repo's
          # `src/` on PYTHONPATH so edits are picked up without reinstalling.
          # Clear cross-compilation leftovers that can break sysconfig in
          # kernels spawned by editors.
          mkKernelPython = pkgs.writeShellScript "repo-connect-kernel-python" ''
            unset _PYTHON_SYSCONFIGDATA_NAME _PYTHON_HOST_PLATFORM
            repo_root="''${REPO_CONNECT_ROOT:-$PWD}"
            export PYTHONPATH="$repo_root/src''${PYTHONPATH:+:$PYTHONPATH}"
            exec ${pythonEnv}/bin/python "$@"
          '';

          kernelsDir = pkgs.writeTextDir "share/jupyter/kernels/repo-connect/kernel.json" (
            builtins.toJSON {
              argv = [
                "${mkKernelPython}"
                "-m"
                "ipykernel_launcher"
                "-f"
                "{connection_file}"
              ];
              display_name = "repo-connect (Python ${lib.versions.majorMinor python.version})";
              language = "python";
            }
          );

          repo-connect = pkgs.callPackage ./nix/default.nix { };

          devShell = pkgs.mkShell {
            name = "repo-connect";

            packages = [ pythonEnv ];

            # Embedding kernelsDir only as a shell string would not keep the
            # kernelspec in the shell closure (and thus not in the direnv GC root).
            nativeBuildInputs = [ kernelsDir ];

            shellHook = ''
              unset _PYTHON_SYSCONFIGDATA_NAME _PYTHON_HOST_PLATFORM
              export PATH="${pythonEnv}/bin:$PATH"
              export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
              export REPO_CONNECT_ROOT="$PWD"

              # Stable interpreter path for .vscode/settings.json; nix-direnv's
              # profile path is hash-named and changes on every flake rebuild.
              mkdir -p .direnv
              ln -sfn "${pythonEnv}/bin/python" .direnv/python

              # Register the kernel where VS Code/Jupyter discover kernels.
              kernelLink="$HOME/.local/share/jupyter/kernels/repo-connect"
              mkdir -p "$(dirname "$kernelLink")"
              if [ ! -e "$kernelLink" ] || [ -L "$kernelLink" ]; then
                ln -sfn "${kernelsDir}/share/jupyter/kernels/repo-connect" "$kernelLink"
              fi

              echo ""
              echo "repo-connect dev shell — Python $(python --version 2>&1 | cut -d' ' -f2)"
              echo "  kernel: repo-connect (Python ${lib.versions.majorMinor python.version})"
              echo "  pytest · ruff check src tests · mypy src"
              echo "  jupyter lab examples/repo_connect_smoke.ipynb"
              echo ""
            '';
          };
        in
        {
          packages = {
            inherit repo-connect;
            default = repo-connect;
          };

          apps = {
            default = {
              type = "app";
              program = "${repo-connect}/bin/repo-connect";
            };
            repo-connect = {
              type = "app";
              program = "${repo-connect}/bin/repo-connect";
            };
          };

          devShells.default = devShell;

          checks = {
            inherit repo-connect;
          };
        };
    in
    {
      packages = forAllSystems (system: (systemOutputs system).packages);
      apps = forAllSystems (system: (systemOutputs system).apps);
      devShells = forAllSystems (system: (systemOutputs system).devShells);
      checks = forAllSystems (system: (systemOutputs system).checks);

      overlays.default = final: _prev: {
        repo-connect = final.callPackage ./nix/default.nix { };
      };
    };
}
