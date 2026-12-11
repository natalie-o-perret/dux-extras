pragma ComponentBehavior: Bound

import QtQuick
import Quickshell.Io

Item {
    id: root

    property bool active: false
    // Runs the helper from the plugin folder. The Nix package swaps in a wrapper with its dependencies.
    property var helperCommand: ["python3", "-m", "backend.certs"]
    readonly property string pluginDir: decodeURIComponent(Qt.resolvedUrl(".").toString().replace(/^file:\/\//, ""))
    property var sources: []
    property var certificates: []
    property string error: ""
    property string status: ""
    property bool inFlight: false
    readonly property bool busy: inFlight
    property string action: ""
    property var pending: null
    property var response: null
    property int epoch: 0
    property int workerEpoch: -1
    signal completed(string operation)

    function refresh() {
        request("list");
    }

    function sourceLabel(id) {
        return sources.find(source => source.id === id)?.label ?? "";
    }

    function request(operation, values = {}) {
        if (!active || busy)
            return false;
        error = "";
        status = "";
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
        if (action === "list") {
            sources = reply.result.sources;
            // Certificates with a private key first, then personal stores before the system roots.
            certificates = reply.result.certificates.sort((a, b) => (b.has_key - a.has_key) || ((a.source === "system") - (b.source === "system")) || a.label.localeCompare(b.label));
            const unreadable = sources.filter(source => source.error).map(source => source.label);
            status = unreadable.length ? "Could not read: " + unreadable.join(", ") : "";
            return;
        }
        status = reply.result.message;
        completed(action);
    }

    onActiveChanged: {
        epoch++;
        if (active) {
            refresh();
        } else {
            worker.running = false;
            pending = null;
            response = null;
            sources = [];
            certificates = [];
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
    Timer {
        interval: 90000
        running: root.busy
        onTriggered: {
            worker.running = false;
            root.error = "Operation timed out. Refresh and retry.";
        }
    }
}
