//@ pragma Env QT_WAYLAND_DISABLE_WINDOWDECORATION=1
//@ pragma UseQApplication
//@ pragma AppId local.dux.nix

import QtQuick
import Quickshell

ShellRoot {
    ThemeBridge { id: theme }
    Component.onCompleted: dashboard.applyTheme(theme)
    NixWindow {
        id: dashboard
        onClosed: Qt.quit()
    }
}
