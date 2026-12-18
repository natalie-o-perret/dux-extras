pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import Quickshell.Io
import Quickshell.Wayland
import qs.Modules.Plugins
import qs.Services
import qs.DCommon.Common
import qs.DCommon.Widgets

PluginComponent {
    id: root

    popoutWidth: 480

    horizontalBarPill: Component {
        DIcon {
            name: "key"
            size: root.iconSize
        }
    }
    verticalBarPill: Component {
        DIcon {
            name: "key"
            size: root.iconSize
        }
    }

    popoutContent: Component {
        FocusScope {
            id: popout
            property var parentPopout: null
            property var closePopout: null
            property int tab: 0
            readonly property bool open: parentPopout?.shouldBeVisible ?? false
            // Provider prompts are other windows, so hand them keyboard and clicks like DMS's Control Center modals.
            readonly property bool yielding: [authenticator.store, keyrings.store].some(store => store.busy && ["unlock", "create_collection"].includes(store.action))

            implicitHeight: 620
            Binding {
                target: popout.parentPopout
                property: "customKeyboardFocus"
                value: WlrKeyboardFocus.None
                when: popout.yielding
            }
            Binding {
                target: popout.parentPopout
                property: "backgroundInteractive"
                value: false
                when: popout.yielding
            }
            // Reset on close, not open, so Secrets never starts its helper on the way back to Authenticator.
            onOpenChanged: if (!open)
                tab = 0
            Connections {
                target: popout.parentPopout
                function onOpened() {
                    Qt.callLater(() => [authenticator, keyrings, certificates][popout.tab].focusSearch());
                }
            }

            ColumnLayout {
                anchors.fill: parent
                spacing: Style.spacingM
                DTabBar {
                    Layout.fillWidth: true
                    model: [
                        {
                            text: "Authenticator",
                            icon: "shield_lock"
                        },
                        {
                            text: "Vault",
                            icon: "lock"
                        },
                        {
                            text: "Certificates",
                            icon: "workspace_premium"
                        }
                    ]
                    currentIndex: popout.tab
                    onTabClicked: index => popout.tab = index
                }
                AuthenticatorPanel {
                    id: authenticator
                    parentPopout: popout.parentPopout
                    objectName: "authenticatorPanel"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    visible: popout.tab === 0
                    panelActive: popout.open && popout.tab === 0
                    onCloseRequested: popout.closePopout()
                }
                SecretsPanel {
                    id: keyrings
                    objectName: "keyringsPanel"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    visible: popout.tab === 1
                    panelActive: popout.open && popout.tab === 1
                    onCloseRequested: popout.closePopout()
                }
                CertificatesPanel {
                    id: certificates
                    parentPopout: popout.parentPopout
                    objectName: "certificatesPanel"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    visible: popout.tab === 2
                    panelActive: popout.open && popout.tab === 2
                    onCloseRequested: popout.closePopout()
                }
            }
        }
    }

    // shortcut: one widget per output, use a daemon IPC owner if duplicate widgets are needed
    Loader {
        active: root.parentScreen !== null && root.parentScreen.name === NiriService.currentOutput
        sourceComponent: IpcHandler {
            target: "dux-secrets"
            function toggle(): void {
                root.triggerPopout();
            }
        }
    }
}
