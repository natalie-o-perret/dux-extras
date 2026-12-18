import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.DCommon.Common
import qs.DCommon.Widgets

Item {
    id: storage
    objectName: "storagePanel"
    property bool systemBusy: false
    property bool privacyMode: false
    property bool busy: false // Process.running doesn't notify until startup completes.
    property var helperCommand: [Quickshell.env("DUX_NIX_STORAGE_HELPER")]
    property var report: null
    property var plan: null
    property bool confirmationOpen: false
    property bool stale: false
    property string action: "scan"
    property string target: ""
    property string token: ""
    property string error: ""
    property string notice: ""
    property string output: ""

    function formatBytes(value) {
        if (typeof value !== "number") return "Unknown";
        const units = ["B", "KiB", "MiB", "GiB", "TiB"];
        let index = 0;
        while (value >= 1024 && index < units.length - 1) { value /= 1024; ++index; }
        return value.toFixed(index ? 1 : 0) + " " + units[index];
    }
    function launch(next, id = "", confirmation = "") {
        if (busy || systemBusy) return;
        action = next;
        target = id;
        token = confirmation;
        error = "";
        output = "";
        busy = true;
        helper.running = true;
    }
    function confirmCleanup() {
        if (!confirmationOpen || !plan || busy || systemBusy) return;
        confirmationOpen = false;
        stale = true;
        launch("clean", plan.id, plan.token);
        plan = null;
    }

    Process {
        id: helper
        command: storage.helperCommand.concat([storage.action]).concat(storage.target ? [storage.target] : []).concat(storage.token ? [storage.token] : [])
        property string response: ""
        onStarted: response = ""
        onRunningChanged: {
            if (!running && storage.busy) {
                storage.busy = false;
                storage.error = "Could not start the cleanup helper. Nothing was cleaned.";
            }
        }
        stdout: StdioCollector { onStreamFinished: helper.response = text }
        stderr: StdioCollector { onStreamFinished: storage.output = text.slice(-16000) }
        onExited: (code, exitStatus) => {
            storage.busy = false;
            try {
                const result = JSON.parse(response);
                if (result.error) storage.error = result.error;
                else if (code !== 0) storage.error = "The storage helper exited with code " + code;
                else if (result.storage) {
                    storage.report = result.storage;
                    storage.stale = false;
                    storage.notice = "";
                } else if (result.plan) {
                    storage.plan = result.plan;
                    storage.confirmationOpen = true;
                } else if (result.cleaned) {
                    storage.notice = "Cleanup completed. Scan again to refresh the preview.";
                    storage.output = result.output || "The command completed successfully.";
                }
            } catch (failure) {
                storage.error = "Could not read the storage result. " + failure.message;
            }
        }
    }

    DFlickable {
        anchors.fill: parent
        clip: true
        contentHeight: content.implicitHeight
        enabled: !storage.confirmationOpen
        ColumnLayout {
            id: content
            width: parent.width
            spacing: Style.spacingM
            StyledText {
                Layout.fillWidth: true
                text: storage.privacyMode ? "Privacy" : "Cleanup"
                font.pixelSize: Style.fontSizeXLarge
            }
            StyledText {
                Layout.fillWidth: true
                text: storage.privacyMode
                    ? "Review browser history and caches, system journals, recognised log files and recent files. Browsers must be closed. Passwords, bookmarks and cookies/logins are kept. Log actions require administrator authentication. This is not secure erasure."
                    : "Find the largest folders, then choose what to clean. Scanning is read-only and never requests administrator access. Saved Nix generations and Podman volumes are kept."
                wrapMode: Text.Wrap
            }
            DButton {
                objectName: "scanStorageButton"
                text: storage.busy ? "Working..." : storage.privacyMode ? "Scan privacy traces" : "Scan disk usage"
                enabled: !storage.busy && !storage.systemBusy
                onClicked: storage.launch(storage.privacyMode ? "privacy-scan" : "scan")
            }
            StyledText {
                Layout.fillWidth: true
                visible: storage.busy || storage.systemBusy
                text: storage.systemBusy ? "Finish the current operation or apply the prepared system preview before cleaning."
                    : storage.action === "scan" ? "Large directories can take a few minutes. Other mounted filesystems aren't traversed."
                    : "Waiting for the helper to finish. Closing the window may interrupt cleanup."
                wrapMode: Text.Wrap
            }
            StyledText {
                Layout.fillWidth: true
                visible: !!(storage.error || storage.notice || storage.stale)
                text: storage.error || storage.notice || "The preview is from before cleanup. Scan again to refresh it."
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            StyledText {
                Layout.fillWidth: true
                visible: !!storage.report?.disk
                text: storage.report?.disk ? formatBytes(storage.report.disk.free) + " free of " + formatBytes(storage.report.disk.total) + " on /\nScanned " + Qt.formatDateTime(new Date(storage.report.scannedAt), "d MMM, hh:mm") : ""
                font.pixelSize: Style.fontSizeLarge
                wrapMode: Text.Wrap
            }
            DCollapsibleSection {
                title: storage.privacyMode ? "Coverage and warnings" : "Scan warnings (partial results)"
                visible: (storage.report?.warnings || []).length > 0
                description: storage.privacyMode ? "See which traces aren't covered and any discovery failures."
                    : "Some folders couldn't be fully measured. Sizes may be incomplete. Expand for details."
                StyledText {
                    Layout.fillWidth: true
                    text: (storage.report?.warnings || []).join("\n")
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
            StyledText {
                Layout.fillWidth: true
                visible: storage.report !== null && !storage.privacyMode
                text: "Folder breakdown"
                font.pixelSize: Style.fontSizeLarge
            }
            StyledText {
                Layout.fillWidth: true
                visible: storage.report !== null && !storage.privacyMode
                text: "Expand folders for details. Child sizes are included in their parent, not extra space. The scan lists allocated folder sizes, not a second disk total. Permission errors, hard links and mounted filesystems affect the results. Temporary folders, repositories and AI histories are review-only."
                wrapMode: Text.Wrap
            }
            Repeater {
                model: storage.report?.folders || []
                StorageFolder {
                    required property var modelData
                    Layout.fillWidth: true
                    entry: modelData
                    onOpenFolder: path => Qt.openUrlExternally("file://" + path.split("/").map(encodeURIComponent).join("/"))
                }
            }
            DCollapsibleSection {
                title: "Local Podman storage"
                visible: storage.report !== null && !storage.privacyMode
                description: "These estimates overlap folder sizes above. Shared image layers mean recoverable estimates can be too high. Volumes are never cleaned here."
                StyledText {
                    Layout.fillWidth: true
                    visible: !!storage.report?.podman?.error
                    text: storage.report?.podman?.error || ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
                Repeater {
                    model: storage.report?.podman?.rows || []
                    StyledText {
                        required property var modelData
                        Layout.fillWidth: true
                        text: modelData.label + ": " + storage.formatBytes(modelData.bytes) + " used, " + storage.formatBytes(modelData.reclaimable) + " estimated recoverable"
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                }
                StyledText {
                    Layout.fillWidth: true
                    text: "Earthly cache cleanup is listed separately below for verified running local Podman builders. Earthly settings aren't a cache measurement. No builder is started or reset, and remote builders aren't contacted."
                    wrapMode: Text.Wrap
                }
            }
            StyledText {
                Layout.fillWidth: true
                visible: storage.report !== null
                text: storage.privacyMode ? "Clear local traces" : "Clean up"
                font.pixelSize: Style.fontSizeLarge
            }
            Repeater {
                model: storage.report?.actions || []
                ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    DButton {
                        objectName: "reviewCleanupButton"
                        text: "Review " + modelData.title
                        variant: "tonal"
                        enabled: modelData.available && !storage.busy && !storage.systemBusy
                        onClicked: storage.launch("preview", modelData.id)
                    }
                    StyledText {
                        Layout.fillWidth: true
                        text: modelData.warning + (modelData.available || storage.privacyMode ? "" : " " + (modelData.unavailableReason || "The native tool isn't available on PATH."))
                        objectName: "cleanupWarning"
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                }
            }
            DCollapsibleSection {
                visible: storage.output !== ""
                title: storage.privacyMode ? "Privacy output" : "Cleanup output"
                StyledText {
                    Layout.fillWidth: true
                    text: storage.output
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                    font.family: Style.fontFor("mono")
                }
            }
        }
    }

    DDialog {
        objectName: "cleanupDialog"
        anchors.fill: parent
        embedded: false
        opened: storage.confirmationOpen
        visible: opened
        title: (storage.privacyMode ? "Clear " : "Clean ") + (storage.plan?.title || "this cache") + "?"
        supportingText: storage.plan?.warning || ""
        onRejected: { storage.confirmationOpen = false; storage.plan = null; }
        onAccepted: { storage.confirmationOpen = false; storage.plan = null; }
        StyledText {
            objectName: "cleanupSummary"
            width: parent.width
            text: (storage.plan?.cachePath ? "Target: " + storage.plan.cachePath + "\n\n" : "")
                + (storage.plan?.summary || (storage.privacyMode ? (storage.plan?.entries || 0) + " recent file entries will be cleared. The files themselves are kept."
                    : (typeof storage.plan?.bytes === "number" ? "Measured cache size: " + storage.formatBytes(storage.plan.bytes) + ". Actual recovered space can differ."
                         : "Recoverable space: not estimated.")))
                + ((storage.plan?.files || []).length ? "\n\nTargets (up to 30):\n" + storage.plan.files.slice(0, 30).map(entry => typeof entry === "string" ? entry : entry.path).join("\n") : "")
                + ((storage.plan?.command || []).length ? "\n\nExact command:\n" + storage.plan.command.map(arg => JSON.stringify(arg)).join(" ") : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            font.family: Style.fontFor("mono")
        }
        actions: [
            DButton { objectName: "cancelCleanupButton"; text: "Cancel"; variant: "text"; onClicked: { storage.confirmationOpen = false; storage.plan = null; } },
            DButton { objectName: "confirmCleanupButton"; text: storage.privacyMode ? "Clear now" : "Clean now"; danger: true; enabled: storage.plan !== null && !storage.busy && !storage.systemBusy; onClicked: storage.confirmCleanup() }
        ]
    }
}
