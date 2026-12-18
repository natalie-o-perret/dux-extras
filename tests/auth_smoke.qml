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

        AuthenticatorPanel {
            id: panel
            anchors.fill: parent
            anchors.margins: 24
            Component.onCompleted: {
                store.helperCommand = ["python3", Qt.resolvedUrl("fake_auth_helper.py").toString().replace("file://", "")];
                panelActive = true;
            }
        }
        Timer {
            interval: 100
            repeat: true
            running: true
            property int step: 0
            property int ticks: 0
            property var popout: null
            property var content: null
            property var pluginAuth: null
            property var keyringsPanel: null
            property bool reordered: false
            property bool renamed: false
            property int copyStage: 0
            property var certificatesPanel: null
            property int certificateStage: 0
            function field(name, parent = panel) {
                if (parent.objectName === name)
                    return parent;
                for (const child of parent.children ?? []) {
                    const match = field(name, child);
                    if (match)
                        return match;
                }
                return null;
            }
            onTriggered: {
                try {
                    if (++ticks > 120)
                        throw new Error("Authenticator smoke timed out at step " + step + ": " + panel.store.error + " " + panel.store.watchError);
                    if (panel.store.accounts.some(entry => entry.code === "999999"))
                        throw new Error("A cancelled watcher replaced newer state");
                    switch (step) {
                    case 0:
                        if (!panel.store.fresh || panel.store.accounts.length !== 2)
                            return;
                        if (panel.store.accounts.some(entry => "secret" in entry))
                            throw new Error("A seed reached the view");
                        panel.begin("import");
                        field("authUri").text = "otpauth://totp/Synthetic?secret=JBSWY3DPEHPK3PXP";
                        panel.submit();
                        if (field("authUri").text !== "" || !panel.store.busy)
                            throw new Error("URI was not cleared after submission");
                        step++;
                        break;
                    case 1:
                        if (panel.store.busy || !panel.store.fresh)
                            return;
                        if (panel.mode !== "")
                            throw new Error("Successful import did not close the form");
                        const hotp = panel.store.accounts.find(entry => entry.type === "hotp");
                        if (hotp.counter !== "9007199254740993")
                            throw new Error("HOTP counter lost precision");
                        panel.store.copy(hotp);
                        panel.store.request("next", {
                            id: hotp.id,
                            expected_counter: hotp.counter
                        });
                        if (panel.store.copyEpoch !== -1)
                            throw new Error("Mutation retained a clipboard owner");
                        step++;
                        break;
                    case 2:
                        if (!panel.store.fresh || panel.store.busy || panel.store.accounts.find(entry => entry.type === "hotp")?.counter !== "9007199254740994")
                            return;
                        panel.store.request("import_uri", {
                            uri: "synthetic"
                        });
                        panel.panelActive = false;
                        if (panel.store.accounts.length || panel.store.pending)
                            throw new Error("Closing retained sensitive state");
                        panel.panelActive = true;
                        step++;
                        break;
                    case 3:
                        if (copyStage === 1) {
                            if (!panel.store.copying)
                                throw new Error("Closing the panel dropped the copied code");
                            copyStage = 2;
                            return;
                        }
                        if (!panel.store.fresh || panel.store.busy || panel.store.copying)
                            return;
                        if (copyStage === 0) {
                            panel.store.copy(panel.store.accounts[0]);
                            panel.panelActive = false;
                            panel.panelActive = true;
                            copyStage = 1;
                            return;
                        }
                        panel.store.lastUpdate = Date.now() - 4000;
                        if (panel.store.fresh)
                            throw new Error("Stalled watcher left codes usable");
                        const row = field("authAccounts").itemAt(0);
                        if (!row || row.current)
                            throw new Error("Stale code remained visible");
                        panel.store.refresh();
                        step++;
                        break;
                    case 4:
                        if (!panel.store.fresh || panel.store.busy)
                            return;
                        if (!reordered) {
                            const before = panel.store.accounts.map(entry => entry.id);
                            field("authAccounts").move(0, 1);
                            if (panel.store.accounts[0].id !== before[1] || JSON.stringify(panel.store.pending?.ids) !== JSON.stringify([before[1], before[0]]))
                                throw new Error("Moving an account did not reorder and save the list");
                            reordered = true;
                            return;
                        }
                        if (!renamed) {
                            const entry = panel.store.accounts[0];
                            panel.begin("edit", entry);
                            if (field("authIssuer").text !== entry.issuer || field("authName").text !== entry.name)
                                throw new Error("The edit form did not load the account labels");
                            if (field("authPeriod").text !== String(entry.period) || field("authCounter").text !== entry.counter || field("authSecret").text !== "")
                                throw new Error("The edit form did not load the OTP settings, or showed a seed");
                            field("authName").text = "  renamed  ";
                            field("authPeriod").text = "60";
                            panel.submit();
                            const sent = panel.store.pending;
                            if (sent?.action !== "edit" || sent.id !== entry.id || sent.issuer !== entry.issuer || sent.name !== "renamed" || sent.period !== 60 || sent.digits !== entry.digits || sent.algorithm !== entry.algorithm || sent.secret !== "")
                                throw new Error("Saving the edit form did not send the edited settings");
                            renamed = true;
                            return;
                        }
                        panel.begin("export");
                        field("authPassword").text = "synthetic passphrase";
                        field("authConfirmation").text = "synthetic passphrase";
                        panel.panelActive = false;
                        if (field("authPassword").text || field("authConfirmation").text || panel.mode)
                            throw new Error("Closing retained backup passwords");
                        panel.panelActive = true;
                        step++;
                        break;
                    case 5:
                        if (!panel.store.fresh)
                            return;
                        if (Quickshell.env("QT_QPA_PLATFORM") === "wayland") {
                            const component = Qt.createComponent(Qt.resolvedUrl("plugin/Secrets.qml"));
                            if (component.status === Component.Error)
                                throw new Error(component.errorString());
                            const instance = component.createObject(window.contentItem);
                            if (!instance)
                                throw new Error("Could not instantiate the real plugin");
                            popout = Qt.createQmlObject("import QtQuick; QtObject { property bool shouldBeVisible: false; property var customKeyboardFocus: null; property bool backgroundInteractive: true; signal opened }", window);
                            content = instance.popoutContent.createObject(window.contentItem, {
                                parentPopout: popout,
                                closePopout: () => popout.shouldBeVisible = false,
                                x: 24,
                                y: 24,
                                width: 480,
                                height: 620
                            });
                            pluginAuth = field("authenticatorPanel", content);
                            keyringsPanel = field("keyringsPanel", content);
                            pluginAuth.store.helperCommand = panel.store.helperCommand;
                            keyringsPanel.store.helperCommand = ["python3", Qt.resolvedUrl("fake_helper.py").toString().replace("file://", "")];
                            certificatesPanel = field("certificatesPanel", content);
                            certificatesPanel.store.helperCommand = ["python3", Qt.resolvedUrl("fake_certs_helper.py").toString().replace("file://", "")];
                            if (!Qt.createQmlObject("import qs.Modals.FileBrowser; FileBrowserSurfaceModal {}", window))
                                throw new Error("The DMS file browser is unavailable");
                            panel.panelActive = false;
                            panel.visible = false;
                            popout.shouldBeVisible = true;
                            step++;
                            return;
                        }
                        step = 9;
                        break;
                    case 6:
                        if (!pluginAuth.store.fresh)
                            return;
                        if (content.tab !== 0 || !pluginAuth.panelActive || keyringsPanel.panelActive)
                            throw new Error("The popout did not open on Authenticator alone");
                        content.tab = 1;
                        step++;
                        break;
                    case 7:
                        if (content.tab === 1) {
                            if (!keyringsPanel.store.item)
                                return;
                            if (pluginAuth.panelActive || pluginAuth.store.accounts.length)
                                throw new Error("Switching to Secrets retained codes");
                            content.tab = 2;
                            return;
                        }
                        if (keyringsPanel.panelActive || keyringsPanel.store.item)
                            throw new Error("Switching to Certificates retained Vault state");
                        if (certificateStage === 0) {
                            if (certificatesPanel.store.certificates.length !== 2)
                                return;
                            certificatesPanel.openId = certificatesPanel.store.certificates[0].id;
                            if (!certificatesPanel.selected?.has_key || !field("certificateKeyExport", certificatesPanel).visible)
                                throw new Error("Exportable certificates were not listed first or lost key export");
                            field("certificatePassword", certificatesPanel).text = "synthetic passphrase";
                            certificateStage++;
                            return;
                        }
                        if (certificateStage === 1) {
                            const hardware = certificatesPanel.store.certificates.find(entry => entry.slot === "9a");
                            if (!hardware)
                                return;
                            certificatesPanel.openId = hardware.id;
                            certificatesPanel.sourceFilter = hardware.source;
                            if (field("certificateKeyExport", certificatesPanel).visible || field("certificatePassword", certificatesPanel).text)
                                throw new Error("Hardware certificate exposed key export or retained a passphrase");
                            certificateStage++;
                            return;
                        }
                        if (certificatesPanel.store.certificates.length !== 2)
                            return;
                        if (certificatesPanel.openId || certificatesPanel.selected || certificatesPanel.sourceFilter !== "all")
                            throw new Error("Unplugging retained a hardware certificate or its store filter");
                        popout.shouldBeVisible = false;
                        if (certificatesPanel.panelActive || certificatesPanel.store.certificates.length || certificatesPanel.openId || content.tab !== 0)
                            throw new Error("Closing the popout retained Certificates state or tab");
                        if (pluginAuth.panelActive)
                            throw new Error("Closing the popout started Authenticator");
                        popout.shouldBeVisible = true;
                        step++;
                        break;
                    case 8:
                        if (!pluginAuth.store.fresh)
                            return;
                        if (keyringsPanel.panelActive)
                            throw new Error("Reopening started Secrets");
                        pluginAuth.store.request("unlock");
                        if (popout.customKeyboardFocus === null || popout.backgroundInteractive)
                            throw new Error("A provider prompt could not take the keyboard");
                        step++;
                        break;
                    case 9:
                        if (pluginAuth && (pluginAuth.store.busy || !pluginAuth.store.fresh))
                            return;
                        if (popout && (popout.customKeyboardFocus !== null || !popout.backgroundInteractive))
                            throw new Error("The popout did not take the keyboard back");
                        running = false;
                        (content ?? panel).grabToImage(result => {
                            result.saveToFile(Qt.resolvedUrl("preview.png").toString().replace("file://", ""));
                            console.info("PASS: QML tabbed popout, OTP codes, forms, counters and close/reopen");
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
