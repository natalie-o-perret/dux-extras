pragma ComponentBehavior: Bound

import QtQuick
import Quickshell
import qs.DCommon.Common
import "plugin"

ShellRoot {
    FloatingWindow {
        id: window
        visible: true
        // The real popout content size plus the margins below.
        implicitWidth: 528
        implicitHeight: 668
        color: Style.surface

        SecretsPanel {
            id: panel
            anchors.fill: parent
            anchors.margins: 24
            Component.onCompleted: {
                store.helperCommand = ["python3", Qt.resolvedUrl("fake_helper.py").toString().replace("file://", "")];
                panelActive = true;
            }
        }
        Timer {
            interval: 100
            repeat: true
            running: true
            property int step: 0
            property int ticks: 0
            property int copyStage: 0
            onTriggered: {
                try {
                    if (++ticks > 80)
                        throw new Error("UI smoke test timed out at step " + step + " (" + panel.store.action + "): " + panel.store.error);
                    switch (step) {
                    case 0:
                        if (!panel.store.item)
                            return;
                        if (panel.store.previewVisible || panel.store.preview !== "")
                            throw new Error("Browsing fetched a preview");
                        if (!panel.store.everywhere || panel.store.item.collection !== "/test/keyring")
                            throw new Error("Vault did not open on All keyrings");
                        if (panel.detailsShown)
                            throw new Error("Auto-selection opened the details instead of the list");
                        panel.openPath = panel.store.item.path;
                        if (!panel.detailsShown)
                            throw new Error("Opening an entry did not show its details");
                        panel.begin("delete-item");
                        if (!panel.deleting)
                            throw new Error("Delete confirmation did not open");
                        panel.resetForm();
                        if (!panel.store.request("reveal", {
                            encoding: "auto"
                        }))
                            throw new Error("Reveal did not start");
                        step++;
                        break;
                    case 1:
                        if (!panel.store.previewVisible)
                            return;
                        if (panel.store.preview !== "synthetic-preview-only")
                            throw new Error("Incorrect reveal response");
                        panel.panelActive = false;
                        if (panel.store.item || panel.store.previewVisible || panel.store.preview !== "" || panel.openPath)
                            throw new Error("Closing retained sensitive state");
                        panel.panelActive = true;
                        if (!panel.store.busy || panel.store.items.length !== 1)
                            throw new Error("Reopening did not show the cached list while refreshing");
                        if (!panel.keyringPicker.enabled)
                            throw new Error("A quick refresh greyed out the keyring picker");
                        step++;
                        break;
                    case 2:
                        if (!panel.store.item)
                            return;
                        panel.store.request("reveal", {
                            encoding: "auto"
                        });
                        panel.panelActive = false;
                        panel.panelActive = true;
                        step++;
                        break;
                    case 3:
                        if (!panel.store.item || panel.store.busy)
                            return;
                        if (panel.store.previewVisible || panel.store.preview !== "")
                            throw new Error("An old reveal survived close/reopen");
                        panel.store.copy("auto");
                        panel.store.request("lock");
                        if (panel.store.copyEpoch !== -1)
                            throw new Error("Lock did not stop the copy helper");
                        step++;
                        break;
                    case 4:
                        if (copyStage === 1) {
                            if (!panel.store.copying)
                                throw new Error("Closing the panel dropped the copied secret");
                            copyStage = 2;
                            return;
                        }
                        if (!panel.store.item || panel.store.busy || panel.store.copying)
                            return;
                        if (copyStage === 0) {
                            panel.store.copy("auto");
                            panel.panelActive = false;
                            panel.panelActive = true;
                            copyStage = 1;
                            return;
                        }
                        // Same as DDropdown's own pick: assign currentValue, then emit.
                        panel.keyringPicker.currentValue = "/test/keyring";
                        panel.keyringPicker.valueChanged("/test/keyring");
                        if (panel.store.everywhere)
                            throw new Error("Picking a keyring did not select it");
                        step++;
                        break;
                    case 5:
                        if (!panel.store.item || panel.store.busy)
                            return;
                        panel.panelActive = false;
                        panel.panelActive = true;
                        step++;
                        break;
                    case 6:
                        if (!panel.store.item || panel.store.busy)
                            return;
                        if (!panel.store.everywhere || panel.keyringPicker.currentValue !== "all")
                            throw new Error("Reopened on All keyrings but the picker shows " + panel.keyringPicker.currentValue);
                        if (Quickshell.env("QT_QPA_PLATFORM") === "wayland") {
                            const component = Qt.createComponent(Qt.resolvedUrl("plugin/Secrets.qml"));
                            if (component.status === Component.Error)
                                throw new Error(component.errorString());
                        }
                        running = false;
                        console.info("PASS: QML state checks");
                        panel.grabToImage(result => {
                            result.saveToFile(Qt.resolvedUrl("preview.png").toString().replace("file://", ""));
                            console.info("PASS: QML loads, browses, confirms, reveals, clears and reopens");
                            Qt.exit(0);
                        });
                    }
                } catch (error) {
                    console.error(error.message);
                    Qt.exit(1);
                }
            }
        }
    }
}
