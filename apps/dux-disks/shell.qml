//@ pragma Env QT_WAYLAND_DISABLE_WINDOWDECORATION=1
//@ pragma UseQApplication
//@ pragma AppId local.dux.disks

import QtQuick
import Quickshell
import qs.DCommon.Common

ShellRoot {
    ThemeBridge { id: theme }
    Component.onCompleted: {
        Style.theme = Qt.binding(() => theme.tokens);
        Style.settings = Qt.binding(() => theme.settings);
    }
    DisksWindow { }
}
