{
  lib,
  stdenvNoCC,
  makeWrapper,
  bash,
  coreutils,
  gnugrep,
  wl-clipboard,
  python3,
  quickshell,
  qt6,
  dcommon,
}:

stdenvNoCC.mkDerivation {
  pname = "dux-images";
  version = "0.1.0";
  src = ./.;
  nativeBuildInputs = [ makeWrapper ];
  nativeInstallCheckInputs = [ python3 ];
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    qml="$out/share/dux-images"
    mkdir -p "$qml" "$out/bin" "$out/share/applications"
    cp *.qml "$qml/"
    ln -s ${dcommon}/DCommon "$qml/DCommon"
    cp tests/shell.qml "$qml/tests.qml"
    install -m755 dimages "$out/bin/dimages"
    install -m755 paste-clipboard "$qml/paste-clipboard"
    substituteInPlace "$qml/paste-clipboard" \
      --replace-fail '#!/usr/bin/env bash' '#!${bash}/bin/bash'
    substituteInPlace "$out/bin/dimages" \
      --replace-fail '@bash@' '${bash}/bin/bash' \
      --replace-fail '@realpath@' '${coreutils}/bin/realpath' \
      --replace-fail '@quickshell@' '${quickshell}/bin/quickshell' \
      --replace-fail '@qml@' "$qml" \
      --replace-fail '@paste@' "$qml/paste-clipboard"
    # Suffix, not prefix: a wl-paste already on PATH wins, which also lets the checks use a fake one.
    wrapProgram "$out/bin/dimages" \
      --suffix PATH : ${
        lib.makeBinPath [
          wl-clipboard
          coreutils
          gnugrep
        ]
      } \
      --prefix QT_PLUGIN_PATH : '${
        lib.makeSearchPath qt6.qtbase.qtPluginPrefix [
          qt6.qtimageformats
          qt6.qtsvg
        ]
      }'
    cat > "$out/share/applications/local.dux.images.desktop" <<EOF
    [Desktop Entry]
    Type=Application
    Name=Images
    Comment=Image viewer for the dux desktop
    Exec=$out/bin/dimages %f
    Icon=image-x-generic
    Terminal=false
    Categories=Graphics;Viewer;
    MimeType=image/bmp;image/gif;image/jpeg;image/png;image/svg+xml;image/svg+xml-compressed;image/tiff;image/vnd.microsoft.icon;image/webp;image/x-icon;image/x-pixmap;image/x-xbitmap;image/x-xpixmap;
    StartupWMClass=local.dux.images
    EOF
    runHook postInstall
  '';

  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    ${python3}/bin/python3 tests/check.py "$out" ${quickshell}/bin/quickshell
    runHook postInstallCheck
  '';

  meta = {
    description = "A small image viewer using the shared Dux components";
    mainProgram = "dimages";
    platforms = lib.platforms.linux;
  };
}
