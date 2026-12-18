import QtQuick
import Quickshell
import "components"

ShellRoot {
    TailscaleManagerModal {
        id: manager

        property bool hasOpened: false

        Component.onCompleted: {
            open();
            hasOpened = true;
        }
        onShouldBeVisibleChanged: {
            if (hasOpened && !shouldBeVisible)
                Qt.quit();
        }
        onSshRequested: device => {
            if (TailscaleService.openSsh(device))
                manager.close();
        }
    }
}
