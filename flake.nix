{
  description = "Home Assistant Matrix: server, client library and dev shell";

  inputs = {
    # Stable channel tarball: served from the NixOS CDN, no GitHub rate limits
    nixpkgs.url = "https://channels.nixos.org/nixos-26.11/nixexprs.tar.zst";
    # Builds the Cargo workspace with cached dependency artifacts
    crane.url = "git+https://github.com/ipetkov/crane?shallow=1";
  };

  outputs =
    {
      self,
      nixpkgs,
      crane,
      ...
    }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});

      project =
        pkgs:
        let
          inherit (pkgs) lib;
          python = pkgs.python314;
          baseCraneLib = crane.mkLib pkgs;
          craneLib = baseCraneLib.appendCrateRegistries [
            # matrix-bot (see server/.cargo/config.toml)
            (baseCraneLib.registryFromSparse {
              indexUrl = "https://code.obermui.de/api/packages/6543/cargo/";
              configSha256 = "1bbxwzjx06wyxas0vamwxrm070bangf3xggyzm7h4yivrhkhq69y";
            })
          ];

          src = craneLib.cleanCargoSource ./server;

          commonArgs = {
            inherit src;
            strictDeps = true;
            cargoExtraArgs = "--locked";
            nativeBuildInputs = with pkgs; [
              cmake # aws-lc-rs
              pkg-config
            ];
          };

          cargoArtifacts = craneLib.buildDepsOnly commonArgs;

          server = craneLib.buildPackage (
            commonArgs
            // {
              inherit cargoArtifacts;
              doCheck = false; # tests run in checks.server-tests
              meta = {
                description = "Matrix server for the Home Assistant Matrix integration";
                license = lib.licenses.mit;
                mainProgram = "matrix-ha-server";
              };
            }
          );

          client = python.pkgs.buildPythonPackage {
            pname = "matrix-ha-client";
            version = (lib.importTOML ./client/pyproject.toml).project.version;
            pyproject = true;
            src = ./client;
            build-system = [ python.pkgs.hatchling ];
            dependencies = [ python.pkgs.aiohttp ];
            nativeCheckInputs = with python.pkgs; [
              pytestCheckHook
              pytest-asyncio
            ];
            pythonImportsCheck = [ "matrix_ha_client" ];
            meta.license = lib.licenses.mit;
          };
        in
        {
          packages = {
            inherit server client;
            default = server;
          };

          checks = {
            inherit client;
            server-fmt = craneLib.cargoFmt { inherit src; };
            server-clippy = craneLib.cargoClippy (
              commonArgs
              // {
                inherit cargoArtifacts;
                cargoClippyExtraArgs = "--all-targets -- --deny warnings";
              }
            );
            server-tests = craneLib.cargoNextest (
              commonArgs
              // {
                inherit cargoArtifacts;
                cargoNextestExtraArgs = "--no-tests=pass";
              }
            );
            ruff =
              pkgs.runCommand "ruff"
                {
                  nativeBuildInputs = [ pkgs.ruff ];
                }
                ''
                  cd ${./.}
                  ruff check --no-cache client custom_components tests
                  ruff format --no-cache --check client custom_components tests
                  touch $out
                '';
          };

          devShell = craneLib.devShell {
            # toolchain + all native build inputs of the checks
            checks = self.checks.${pkgs.stdenv.hostPlatform.system};
            packages = with pkgs; [
              cargo-nextest
              python
              uv
              ruff
              # local test homeserver
              matrix-synapse
              curl
              # voice messages in the integration tests
              ffmpeg-headless
            ];
            # pip wheels of Home Assistant dependencies link libstdc++
            LD_LIBRARY_PATH = lib.makeLibraryPath [ pkgs.stdenv.cc.cc.lib ];
          };
        };
    in
    {
      packages = forAllSystems (pkgs: (project pkgs).packages);
      checks = forAllSystems (pkgs: (project pkgs).checks);
      devShells = forAllSystems (pkgs: {
        default = (project pkgs).devShell;
      });

      # `nix run .` starts the server (needs MATRIX_HA_TOKEN)
      apps = forAllSystems (pkgs: {
        default = {
          type = "app";
          meta.description = "Matrix server for the Home Assistant Matrix integration";
          program = nixpkgs.lib.getExe self.packages.${pkgs.stdenv.hostPlatform.system}.server;
        };
      });

      # `nix fmt flake.nix`
      formatter = forAllSystems (pkgs: pkgs.nixfmt);
    };
}
