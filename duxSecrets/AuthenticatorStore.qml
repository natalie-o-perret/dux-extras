pragma ComponentBehavior: Bound

import QtQuick
import Quickshell.Io

Item {
    id: root

    property bool active: false
    // Runs the helper from the plugin folder. The Nix package swaps in a wrapper with its dependencies.
    property var helperCommand: ["python3", "-m", "backend.auth_bridge"]
    readonly property string pluginDir: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""))
    property var accounts: []
    property var devices: []
    property bool locked: false
    property string error: ""
    property string watchError: ""
    property string status: ""
    property string action: ""
    property bool inFlight: false
    property bool watchInFlight: false
    property bool copyInFlight: false
    readonly property bool busy: inFlight
    readonly property bool copying: copyInFlight
    property double now: Date.now()
    property double lastUpdate: 0
    readonly property bool fresh: active && lastUpdate > 0 && now >= lastUpdate - 1000 && now - lastUpdate < 2500
    property int epoch: 0
    property int workerEpoch: -1
    property int watchEpoch: -1
    property int copyEpoch: -1
    property var pending: null
    property var response: null
    property var copyRequest: null
    property var copyResponse: null
    signal completed(string operation)

    function stopWatch() {
        retry.stop();
        watchEpoch = -1;
        watcher.running = false;
    }

    function stopCopy() {
        copyEpoch = -1;
        clipboard.running = false;
        copyRequest = null;
        copyResponse = null;
    }

    function startWatch() {
        if (!active || busy || watchInFlight)
            return;
        watchEpoch = epoch;
        watchInFlight = true;
        watcher.running = true;
    }

    function refresh() {
        if (busy)
            return;
        error = "";
        stopWatch();
        Qt.callLater(startWatch);
    }

    function update(reply) {
        if (!reply?.ok) {
            accounts = [];
            lastUpdate = 0;
            locked = reply?.locked ?? false;
            watchError = reply?.error ?? "The code watcher failed. Refresh to retry.";
            stopCopy();
            return;
        }
        locked = false;
        watchError = "";
        lastUpdate = Date.now();
        const values = reply.result.accounts;
        if (JSON.stringify(accounts) !== JSON.stringify(values))
            accounts = values;
        if (JSON.stringify(devices) !== JSON.stringify(reply.result.devices))
            devices = reply.result.devices;
    }

    function request(operation, values = {}) {
        if (!active || busy)
            return false;
        stopWatch();
        stopCopy();
        error = "";
        status = operation === "scan_camera" ? "Camera active. Show each QR from the same Google export." : "";
        action = operation;
        workerEpoch = epoch;
        pending = Object.assign({
            action: operation
        }, values);
        response = null;
        inFlight = true;
        worker.running = true;
        return true;
    }

    function reorder(ids) {
        const previous = accounts;
        // Show the new order right away. The watcher brings back the saved order, or the old one on failure.
        accounts = ids.map(id => previous.find(entry => entry.id === id));
        if (!request("reorder", {
            ids
        }))
            accounts = previous;
    }

    function copy(entry) {
        if (!active || busy || copying || !fresh || locked)
            return;
        error = "";
        status = "Code copied until it expires. History hint enabled.";
        copyEpoch = epoch;
        copyRequest = {
            action: "copy",
            id: entry.id
        };
        copyResponse = null;
        copyInFlight = true;
        clipboard.running = true;
    }

    function cancel(keepClipboard = false) {
        epoch++;
        stopWatch();
        if (!keepClipboard)
            stopCopy();
        worker.running = false;
        pending = null;
        response = null;
        accounts = [];
        lastUpdate = 0;
        status = "Cancelled. Refreshing to check the vault's current state.";
        Qt.callLater(startWatch);
    }

    onActiveChanged: {
        if (active) {
            epoch++;
            now = Date.now();
            startWatch();
        } else {
            // Pasting elsewhere closes the popout, so a copied code outlives it. wl-copy still ends within 30 seconds.
            cancel(true);
            devices = [];
            locked = false;
            error = "";
            watchError = "";
            status = "";
        }
    }

    Process {
        workingDirectory: root.pluginDir
        id: watcher
        command: root.helperCommand
        stdinEnabled: true
        onStarted: {
            if (root.active && root.watchEpoch === root.epoch)
                write('{"action":"watch"}\n');
        }
        stdout: SplitParser {
            onRead: data => {
                if (!root.active || root.watchEpoch !== root.epoch)
                    return;
                try {
                    root.update(JSON.parse(data));
                } catch (_) {
                    root.update(null);
                }
            }
        }
        stderr: SplitParser {
            onRead: _ => {}
        }
        onExited: {
            root.watchInFlight = false;
            if (!root.active || root.busy)
                return;
            if (root.watchEpoch === root.epoch) {
                root.update(null);
                retry.restart();
            } else {
                Qt.callLater(root.startWatch);
            }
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
                    const reply = JSON.parse(data);
                    if (reply.event === "scan")
                        root.status = "Google export: " + reply.parts + "/" + reply.total + " QR parts scanned.";
                    else
                        root.response = reply;
                } catch (_) {
                    root.response = null;
                }
            }
        }
        stderr: SplitParser {
            onRead: _ => {}
        }
        onExited: {
            const reply = root.response;
            root.response = null;
            root.pending = null;
            root.inFlight = false;
            if (root.active && root.workerEpoch === root.epoch) {
                root.status = "";
                if (reply?.ok) {
                    root.status = reply.result.message;
                    root.completed(root.action);
                } else {
                    root.error = reply?.error ?? "The helper stopped. Refresh to check the vault before retrying.";
                    root.locked = reply?.locked ?? false;
                }
                root.accounts = [];
                root.lastUpdate = 0;
            }
            Qt.callLater(root.startWatch);
        }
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
                root.status = "";
                if (root.copyResponse?.ok)
                    root.status = root.copyResponse.result.message;
                else
                    root.error = root.copyResponse?.error ?? "The clipboard helper stopped unexpectedly.";
            }
            root.copyResponse = null;
        }
    }
    Timer {
        interval: 100
        running: root.active
        repeat: true
        onTriggered: root.now = Date.now()
    }
    Timer {
        id: retry
        interval: 2000
        onTriggered: root.startWatch()
    }
    Timer {
        interval: 150000
        running: root.busy
        onTriggered: {
            root.cancel();
            root.error = "Operation timed out. Check the refreshed vault before retrying.";
        }
    }
}
