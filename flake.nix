{
  description = "Dux Shell extras: plugins and apps";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/9fbb54b33e91ee4ca368e35a78e0613c720600b3";
    dux-qml-common = {
      url = "github:duxlabs-dev/dux-qml-common/0877466a25b8e191a865bf75d0e500de6351ae04";
      flake = false;
    };
  };

  outputs =
    {
      self,
      nixpkgs,
      dux-qml-common,
    }:
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
      python = pkgs.python3.withPackages (ps: [
        ps.secretstorage
        ps.cryptography
        ps.protobuf
        pkgs.yubikey-manager
      ]);
      # Swaps the plugin's `python3 -m <module>` default for a wrapper with Nix's Python and tools.
      helper = name: module: tools: ''
        makeWrapper ${python}/bin/python3 "$out/bin/${name}" \
          --add-flags "-P -m ${module}" \
          --set PYTHONPATH "$out/share/dms/plugins/duxSecrets" \
          --prefix PATH : ${pkgs.lib.makeBinPath tools}
        substituteInPlace "$out/share/dms/plugins/duxSecrets/"*Store.qml \
          --replace-quiet '["python3", "-m", "${module}"]' '["'"$out"'/bin/${name}"]'
      '';
    in
    {
      packages.x86_64-linux = rec {
        default = dux-secrets;

        dux-secrets = pkgs.stdenvNoCC.mkDerivation {
          pname = "dux-secrets";
          version = "0.3.0";
          src = self;
          nativeBuildInputs = [ pkgs.makeWrapper ];
          nativeCheckInputs = [
            python
            pkgs.ruff
          ];
          doCheck = true;
          checkPhase = ''
            ruff check plugins/duxSecrets tests
            PYTHONPATH=plugins/duxSecrets python -m unittest discover -s tests -v
          '';
          installPhase = ''
            mkdir -p "$out/bin" "$out/share/dms/plugins"
            cp -r plugins/duxSecrets "$out/share/dms/plugins/duxSecrets"
            ${helper "dux-secrets-helper" "backend.bridge" [
              pkgs.wl-clipboard
              pkgs.coreutils
            ]}
            ${helper "dux-authenticator-helper" "backend.auth_bridge" [
              pkgs.zbar
              pkgs.wl-clipboard
              pkgs.coreutils
            ]}
            ${helper "dux-certificates-helper" "backend.certs" [ pkgs.nss.tools ]}
            if grep -q '"python3", "-m"' "$out/share/dms/plugins/duxSecrets/"*Store.qml; then
              echo "A store still points at the system python3" >&2
              exit 1
            fi
          '';
          meta = {
            description = "Dux Shell authenticator, keyrings and certificates";
            platforms = [ "x86_64-linux" ];
          };
        };

        dux-animations = pkgs.runCommand "dux-animations" { } ''
          mkdir -p "$out/share/dms/plugins"
          cp -r ${./plugins/duxAnimations} "$out/share/dms/plugins/duxAnimations"
        '';

        dux-tailscale = pkgs.callPackage ./plugins/duxTailscale { };

        dux-images = pkgs.callPackage ./apps/dux-images { dcommon = dux-qml-common; };
        dux-disks = pkgs.callPackage ./apps/dux-disks { dcommon = dux-qml-common; };
        dux-nix = pkgs.callPackage ./apps/dux-nix { dcommon = dux-qml-common; };
      };

      devShells.x86_64-linux.default = pkgs.mkShell {
        packages = [
          python
          pkgs.ruff
          pkgs.qt6.qtdeclarative
          pkgs.dbus
          pkgs.gnome-keyring
          pkgs.sway-unwrapped
          pkgs.wl-clipboard
          pkgs.zbar
          pkgs.qrencode
          pkgs.nodejs
          pkgs.quickshell
        ];
      };
      formatter.x86_64-linux = pkgs.nixfmt;
    };
}
