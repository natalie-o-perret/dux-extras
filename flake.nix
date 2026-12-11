{
  description = "Dux Secrets and Authenticator plugin";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/9fbb54b33e91ee4ca368e35a78e0613c720600b3";

  outputs =
    { self, nixpkgs }:
    let
      pkgs = nixpkgs.legacyPackages.x86_64-linux;
      python = pkgs.python3.withPackages (ps: [
        ps.secretstorage
        ps.cryptography
        ps.protobuf
      ]);
    in
    {
      packages.x86_64-linux.default = pkgs.stdenvNoCC.mkDerivation {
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
          ruff check backend tests
          python -m unittest discover -s tests -v
        '';
        installPhase = ''
          mkdir -p "$out/bin" "$out/lib/dux-secrets/backend" "$out/share/dms/plugins/duxSecrets"
          cp backend/*.py "$out/lib/dux-secrets/backend/"
          cp plugin/* "$out/share/dms/plugins/duxSecrets/"
          makeWrapper ${python}/bin/python3 "$out/bin/dux-secrets-helper" \
            --add-flags "$out/lib/dux-secrets/backend/bridge.py" \
            --prefix PATH : ${
              pkgs.lib.makeBinPath [
                pkgs.wl-clipboard
                pkgs.coreutils
              ]
            }
          makeWrapper ${python}/bin/python3 "$out/bin/dux-authenticator-helper" \
            --add-flags "-P -m backend.auth_bridge" \
            --set PYTHONPATH "$out/lib/dux-secrets" \
            --prefix PATH : ${
              pkgs.lib.makeBinPath [
                pkgs.zbar
                pkgs.wl-clipboard
                pkgs.coreutils
              ]
            }
          makeWrapper ${python}/bin/python3 "$out/bin/dux-certificates-helper" \
            --add-flags "-P -m backend.certs" \
            --set PYTHONPATH "$out/lib/dux-secrets" \
            --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.nss.tools ]}
          substituteInPlace "$out/share/dms/plugins/duxSecrets/CertificatesStore.qml" \
            --replace-fail '"dux-certificates-helper"' '"'"$out"'/bin/dux-certificates-helper"'
          substituteInPlace "$out/share/dms/plugins/duxSecrets/SecretsStore.qml" \
            --replace-fail '"dux-secrets-helper"' '"'"$out"'/bin/dux-secrets-helper"'
          substituteInPlace "$out/share/dms/plugins/duxSecrets/AuthenticatorStore.qml" \
            --replace-fail '"dux-authenticator-helper"' '"'"$out"'/bin/dux-authenticator-helper"'
        '';
        meta = {
          description = "Dux Shell keyrings and local authenticator";
          platforms = [ "x86_64-linux" ];
        };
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
        ];
      };
      formatter.x86_64-linux = pkgs.nixfmt;
    };
}
