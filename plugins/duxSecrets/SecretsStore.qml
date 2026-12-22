pragma ComponentBehavior: Bound

import QtQuick
import Quickshell.Io

Item {
    id: root

    property bool active: false
    // Runs the helper from the plugin folder. The Nix package swaps in a wrapper with its dependencies.
    property var helperCommand: ["python3", "-m", "backend.bridge"]
    readonly property string pluginDir: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""))
    property var collections: []
    property var items: []
    property var collection: null
    // All unlocked keyrings at once. Entries then carry their own keyring path.
    property bool everywhere: true
    // Entry metadata per keyring ("all" or a path), never secrets. Kept across close so lists show at once, then refresh.
    property var cache: ({})
    readonly property string cacheKey: everywhere ? "all" : collection?.path ?? ""
    property var item: null
    property string error: ""
    property string status: ""
    property string preview: ""
    property string previewEncoding: ""
    property bool previewVisible: false
    property bool previewTruncated: false
    property bool inFlight: false
    property bool copyInFlight: false
    readonly property bool busy: inFlight
    readonly property bool copying: copyInFlight
    property var pending: null
    property var response: null
    property string action: ""
    property string keepItem: ""
    property var copyRequest: null
    property var copyResponse: null
    property int epoch: 0
    property int workerEpoch: -1
    property int copyEpoch: -1

    function hideSecret() {
        expiry.stop();
        preview = "";
        previewEncoding = "";
        previewVisible = false;
        previewTruncated = false;
    }

    function request(operation, values = {}) {
        if (!active || busy)
            return false;
        hideSecret();
        if (operation === "lock") {
            cache = {};
            copyEpoch = -1;
            clipboard.running = false;
            copyRequest = null;
            copyResponse = null;
        }
        error = "";
        status = "";
        action = operation;
        workerEpoch = epoch;
        pending = Object.assign({
            action: operation,
            collection: item?.collection ?? collection?.path,
            item: item?.path
        }, values);
        response = null;
        inFlight = true;
        worker.running = true;
        return true;
    }

    function refresh() {
        keepItem = item?.path ?? keepItem;
        request("collections");
    }

    function selectCollection(value) {
        if (busy)
            return;
        hideSecret();
        collection = value;
        everywhere = !value;
        item = null;
        items = collection?.locked ? [] : cache[cacheKey] ?? [];
        keepItem = "";
        if (everywhere)
            request("all_items");
        else if (!value.locked)
            request("items");
    }

    function selectItem(value) {
        if (busy)
            return;
        hideSecret();
        item = value;
        keepItem = value?.path ?? "";
    }

    function copy(encoding) {
        if (!active || busy || copying || !item)
            return;
        error = "";
        status = "Copied for up to 30 seconds. History hint enabled.";
        copyResponse = null;
        copyEpoch = epoch;
        copyRequest = {
            action: "copy",
            collection: item.collection ?? collection.path,
            item: item.path,
            encoding
        };
        copyInFlight = true;
        clipboard.running = true;
    }

    function finish() {
        const reply = response;
        response = null;
        pending = null;
        inFlight = false;
        if (!active)
            return;
        if (workerEpoch !== epoch) {
            Qt.callLater(refresh);
            return;
        }
        if (!reply?.ok) {
            error = reply?.error ?? "The helper stopped unexpectedly. Refresh and retry.";
            return;
        }
        const value = reply.result;
        switch (action) {
        case "collections":
            collections = value.sort((a, b) => a.label.localeCompare(b.label));
            collection = everywhere ? null : collections.find(c => c.path === collection?.path) ?? collections[0] ?? null;
            items = collection?.locked ? [] : cache[cacheKey] ?? [];
            item = items.find(i => i.path === keepItem) ?? null;
            if (everywhere)
                Qt.callLater(() => request("all_items"));
            else if (collection && !collection.locked)
                Qt.callLater(() => request("items"));
            break;
        case "items":
        case "all_items":
            items = value.sort((a, b) => a.label.localeCompare(b.label));
            cache[cacheKey] = items;
            item = items.find(i => i.path === keepItem) ?? items[0] ?? null;
            keepItem = item?.path ?? "";
            break;
        case "reveal":
            preview = value.value;
            previewEncoding = value.encoding;
            previewTruncated = value.truncated;
            previewVisible = true;
            expiry.restart();
            break;
        default:
            if (action === "create_item") {
                keepItem = value.path;
                item = null;
            }
            if (action === "create_collection") {
                collection = value;
                everywhere = false;
            }
            if (action === "delete_item") {
                keepItem = "";
                item = null;
            }
            if (action === "delete_collection") {
                collection = null;
                everywhere = true;
            }
            status = "Saved.";
            Qt.callLater(refresh);
        }
    }

    onActiveChanged: {
        epoch++;
        if (active) {
            refresh();
        } else {
            worker.running = false;
            // Pasting elsewhere closes the popout, so a copied secret outlives it. wl-copy still ends within 30 seconds.
            pending = null;
            response = null;
            hideSecret();
            items = cache.all ?? [];
            item = null;
            collection = null;
            everywhere = true;
            keepItem = "";
            error = "";
            status = "";
        }
    }

    Process {
        workingDirectory: root.pluginDir
        id: worker
        command: root.helperCommand
        stdinEnabled: true
        onStarted: {
            if (!root.active || root.workerEpoch !== root.epoch)
                return;
            write(JSON.stringify(root.pending) + "\n");
            root.pending = null;
        }
        stdout: SplitParser {
            onRead: data => {
                if (!root.active || root.workerEpoch !== root.epoch)
                    return;
                try {
                    root.response = JSON.parse(data);
                } catch (_) {
                    root.response = null;
                }
            }
        }
        stderr: SplitParser {
            onRead: _ => {}
        }
        onExited: root.finish()
    }
    Process {
        workingDirectory: root.pluginDir
        id: clipboard
        command: root.helperCommand
        stdinEnabled: true
        onStarted: {
            // Still send a copy started just before the popout closed. Explicit cancels clear copyRequest.
            if (!root.copyRequest)
                return;
            write(JSON.stringify(root.copyRequest) + "\n");
            root.copyRequest = null;
        }
        stdout: SplitParser {
            onRead: data => {
                if (!root.active || root.copyEpoch !== root.epoch)
                    return;
                try {
                    root.copyResponse = JSON.parse(data);
                } catch (_) {
                    root.copyResponse = null;
                }
            }
        }
        stderr: SplitParser {
            onRead: _ => {}
        }
        onExited: {
            root.copyInFlight = false;
            if (root.active && root.copyEpoch === root.epoch) {
                if (root.copyResponse?.ok)
                    root.status = "Copied for up to 30 seconds (" + root.copyResponse.result.encoding + ").";
                else {
                    root.status = "";
                    root.error = root.copyResponse?.error ?? "Clipboard helper stopped unexpectedly.";
                }
            }
            root.copyResponse = null;
        }
    }
    Timer {
        id: expiry
        interval: 30000
        onTriggered: root.hideSecret()
    }
    Timer {
        interval: 90000
        running: root.busy
        onTriggered: {
            worker.running = false;
            root.error = "Operation timed out. Refresh to check the provider's current state.";
        }
    }
}
