{
  lib,
  stdenvNoCC,
  makeWrapper,
  python3,
  bleachbit,
  ruff,
  git,
  nix,
  path,
  util-linux,
  systemd,
  coreutils,
  quickshell,
  dcommon,
  xvfb-run,
}:

stdenvNoCC.mkDerivation {
  pname = "dux-nix";
  version = "0.1.0";
  src = ./.;
  nativeBuildInputs = [ makeWrapper ];
  nativeCheckInputs = [
    python3
    ruff
    git
    nix
  ];
  doCheck = true;
  checkPhase = ''
    cp ${../../pyproject.toml} pyproject.toml
    ruff check --config pyproject.toml backend.py apply_guard.py storage.py privacy.py tests
    export DUX_NIX_TEST_LIB=${path}/lib
    export DUX_NIX_BLEACHBIT_SHARE=${bleachbit}/share
    python3 -m unittest discover -s tests -v
  '';
  installPhase = ''
    qml="$out/share/dux-nix"
    mkdir -p "$out/bin" "$qml" "$out/share/applications"
    cp *.qml SearchWorker.mjs catalogue.json backend.py apply_guard.py storage.py privacy.py "$qml/"
    substituteInPlace "$qml/privacy.py" \
      --replace-fail '@privacy-helper@' "$out/bin/dux-nix-privacy" \
      --replace-fail '@bleachbit-share@' '${bleachbit}/share' \
      --replace-fail '@journalctl@' '${systemd}/bin/journalctl'
    substituteInPlace "$qml/storage.py" \
      --replace-fail '@privacy-helper@' "$out/bin/dux-nix-privacy"
    makeWrapper ${python3}/bin/python3 "$out/bin/dux-nix-privacy" \
      --add-flags "-I $qml/privacy.py" \
      --prefix PATH : ${
        lib.makeBinPath [
          coreutils
          systemd
        ]
      }
    substituteInPlace "$qml/backend.py" \
      --replace-fail '@apply-helper@' "$out/bin/dux-nix-apply"
    substituteInPlace "$qml/apply_guard.py" \
      --replace-fail '@executor@' "$out/bin/dux-nix-apply" \
      --replace-fail '@nix-env@' '${nix}/bin/nix-env'
    cp ${../dux-images/ThemeBridge.qml} "$qml/ThemeBridge.qml"
    ln -s ${dcommon}/DCommon "$qml/DCommon"
    makeWrapper ${python3}/bin/python3 "$out/bin/dux-nix-helper" \
      --add-flags "$qml/backend.py" \
      --prefix PATH : ${
        lib.makeBinPath [
          git
          nix
          util-linux
          systemd
        ]
      }
    makeWrapper ${python3}/bin/python3 "$out/bin/dux-nix-apply" \
      --add-flags "-I $qml/apply_guard.py" \
      --prefix PATH : ${
        lib.makeBinPath [
          coreutils
          util-linux
          systemd
        ]
      }
    makeWrapper ${python3}/bin/python3 "$out/bin/dux-nix-storage" \
      --add-flags "$qml/storage.py" \
      --prefix PATH : ${
        lib.makeBinPath [
          coreutils
          nix
        ]
      }
    makeWrapper ${quickshell}/bin/quickshell "$out/bin/dnix" \
      --add-flags "-p $qml" \
      --set DUX_NIX_HELPER "$out/bin/dux-nix-helper" \
      --set DUX_NIX_STORAGE_HELPER "$out/bin/dux-nix-storage"
    cat > "$out/share/applications/local.dux.nix.desktop" <<EOF
    [Desktop Entry]
    Type=Application
    Name=NixOS
    Comment=Local NixOS configuration status and build preview
    Exec=$out/bin/dnix
    Icon=preferences-system
    Terminal=false
    Categories=System;Settings;
    StartupWMClass=local.dux.nix
    EOF
    cp tests/shell.qml "$qml/tests.qml"
  '';
  nativeInstallCheckInputs = [ xvfb-run ];
  doInstallCheck = true;
  installCheckPhase = ''
    export DUX_NIX_CONFIG="$PWD/tests/config.json"
    grep -Fq '${coreutils}/bin' "$out/bin/dux-nix-apply"
    export HOME="$TMPDIR/home" XDG_RUNTIME_DIR="$TMPDIR/runtime"
    mkdir -p "$HOME" "$XDG_RUNTIME_DIR"
    chmod 700 "$XDG_RUNTIME_DIR"
    "$out/bin/dux-nix-privacy" scan > privacy.json
    ${python3}/bin/python3 -c 'import json; data = json.load(open("privacy.json")); assert {"journals", "system-logs"} <= {item["id"] for item in data["actions"]}'
    for scale in 1 1.5; do
      if ! QT_QPA_PLATFORM=xcb QT_QUICK_BACKEND=software QT_SCALE_FACTOR=$scale \
        DUX_NIX_HELPER="$out/bin/dux-nix-helper" \
        DUX_NIX_STORAGE_HELPER="$out/bin/dux-nix-storage" \
        timeout 30 xvfb-run ${quickshell}/bin/quickshell --no-color -p "$out/share/dux-nix/tests.qml" > ui.log 2>&1; then
        cat ui.log
        exit 1
      fi
      cat ui.log
      grep -q DUX_NIX_TEST_PASS ui.log
      if grep -E 'TypeError:|ReferenceError:|Binding loop|Cannot assign|Unable to assign' ui.log; then exit 1; fi
    done
    # Installed helpers leave timestamped bytecode when the checks import them.
    rm -rf "$out/share/dux-nix/__pycache__"
  '';
  meta = {
    description = "Dux NixOS status and build preview";
    mainProgram = "dnix";
    platforms = lib.platforms.linux;
  };
}
