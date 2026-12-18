{
  lib,
  stdenvNoCC,
  nodejs,
  python3,
  quickshell,
  ruff,
  openssh,
  xdg-terminal-exec,
}:

stdenvNoCC.mkDerivation {
  pname = "dux-tailscale";
  version = "0.1.0";
  src = lib.cleanSource ./.;
  nativeCheckInputs = [
    nodejs
    python3
    quickshell
    ruff
  ];
  doCheck = true;
  checkPhase = ''
    cp ${../../pyproject.toml} pyproject.toml
    ruff check preview.py tests
    node tests/test_model.cjs
    python3 tests/test_operator_grant.py
  '';
  installPhase = ''
    plugin="$out/share/dms/plugins/duxTailscale"
    mkdir -p "$plugin"
    cp Tailscale.qml TailscaleSettings.qml qmldir plugin.json LICENSE "$plugin/"
    cp -r components services "$plugin/"
    substituteInPlace "$plugin/services/TailscaleService.qml" \
      --replace-fail '"xdg-terminal-exec", "--", "ssh"' \
        '"${xdg-terminal-exec}/bin/xdg-terminal-exec", "--", "${openssh}/bin/ssh"'
  '';
  meta = {
    description = "Dux Shell Tailscale status, searchable devices and SSH actions";
    license = lib.licenses.mit;
    platforms = lib.platforms.linux;
  };
}
