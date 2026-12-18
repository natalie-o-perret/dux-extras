{
  lib,
  stdenvNoCC,
  makeWrapper,
  python3,
  quickshell,
  dbus,
  ruff,
  dcommon,
}:
let
  python = python3.withPackages (ps: [ ps.pygobject3 ]);
in
stdenvNoCC.mkDerivation {
  pname = "dux-disks";
  version = "0.1.0";
  src = ./.;
  nativeBuildInputs = [ makeWrapper ];
  nativeCheckInputs = [
    python
    ruff
  ];
  nativeInstallCheckInputs = [
    python
    dbus
  ];
  dontBuild = true;
  doCheck = true;
  checkPhase = ''
    runHook preCheck
    cp ${../../pyproject.toml} pyproject.toml
    ruff check --config pyproject.toml \
      --config 'lint.isort.known-first-party = ["backend", "test_backend"]' backend.py tests
    python -m unittest discover -s tests -v
    runHook postCheck
  '';
  installPhase = ''
    runHook preInstall
    qml="$out/share/dux-disks"
    mkdir -p "$qml" "$out/bin" "$out/share/applications"
    cp *.qml backend.py "$qml/"
    cp ${../dux-images/ThemeBridge.qml} "$qml/ThemeBridge.qml"
    ln -s ${dcommon}/DCommon "$qml/DCommon"
    makeWrapper ${python}/bin/python3 "$out/bin/dux-disks-helper" \
      --add-flags "-I $qml/backend.py"
    substituteInPlace "$qml/DisksWindow.qml" \
      --replace-fail '@helper@' "$out/bin/dux-disks-helper"
    makeWrapper ${quickshell}/bin/quickshell "$out/bin/ddisks" \
      --add-flags "--no-duplicate -p $qml/shell.qml"
    cp tests/shell.qml "$qml/tests.qml"
    cat > "$out/share/applications/local.dux.disks.desktop" <<EOF
    [Desktop Entry]
    Type=Application
    Name=Disks
    Comment=Partition manager for the Dux desktop
    Exec=$out/bin/ddisks
    Icon=drive-harddisk
    Terminal=false
    Categories=System;Filesystem;
    StartupWMClass=local.dux.disks
    EOF
    runHook postInstall
  '';
  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    ${python}/bin/python3 tests/check.py "$out" ${quickshell}/bin/quickshell
    dbus-run-session --config-file=${dbus}/share/dbus-1/session.conf -- \
      ${python}/bin/python3 tests/dbus_check.py "$out"
    runHook postInstallCheck
  '';
  meta = {
    description = "Native Dux partition manager using UDisks2";
    mainProgram = "ddisks";
    platforms = lib.platforms.linux;
  };
}
