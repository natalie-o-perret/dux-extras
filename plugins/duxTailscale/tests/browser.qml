import QtQuick
import QtTest
import Quickshell
import "components"

ShellRoot {
    TestCase {
        id: input

        when: false
    }
    FloatingWindow {
        id: window

        function check(condition, message) {
            if (!condition)
                throw new Error(message);
        }
        function find(item, name) {
            if (item.objectName === name)
                return item;
            for (const child of item.children || []) {
                const found = find(child, name);
                if (found)
                    return found;
            }
            return null;
        }

        implicitHeight: 420
        implicitWidth: 420
        visible: true

        Component.onCompleted: TailscaleService.acquireDetails()

        DeviceBrowser {
            id: browser

            anchors.fill: parent
            anchors.margins: 12
            compact: true

            onSshRequested: device => TailscaleService.openSsh(device)
        }
        Timer {
            property double started: Date.now()
            property int step: 0
            property int ticks: 0

            interval: 50
            repeat: true
            running: true

            onTriggered: {
                try {
                    window.check(++ticks < 300, "Browser test timed out at step " + step);
                    const list = window.find(browser, "deviceList");
                    const search = window.find(browser, "search");
                    if (!list || !search || !TailscaleService.peersReady)
                        return;
                    switch (step) {
                    case 0:
                        if (list.count !== 2101 || !list.itemAtIndex(0)?.item)
                            return;
                        window.check(TailscaleService.stateLabel === "Connected", "Connected state not shown");
                        const live = list.contentItem.children.filter(child => child.item !== undefined).length;
                        window.check(live < 100, "List created too many delegates: " + live);
                        console.info("Initial 2100-peer render: " + (Date.now() - started) + " ms, " + live + " live delegates");
                        window.check(!window.find(list.itemAtIndex(0), "sshButton").visible, "Self has SSH action");
                        list.positionViewAtIndex(list.count - 2, ListView.Beginning);
                        step++;
                        break;
                    case 1:
                        if (!list.itemAtIndex(2099)?.item) {
                            list.positionViewAtIndex(2099, ListView.Beginning);
                            return;
                        }
                        window.check(list.itemAtIndex(2099).modelData.id === "2099", "Recycled row has stale device");
                        const bottomLive = list.contentItem.children.filter(child => child.item !== undefined).length;
                        window.check(bottomLive < 100, "Scrolling created too many delegates: " + bottomLive);
                        window.check(!TailscaleService.canSshToDevice(TailscaleService.peers.find(peer => peer.id === "0")), "Offline SSH allowed");
                        window.check(!TailscaleService.openSsh({
                            id: "removed"
                        }), "Removed peer launched SSH");
                        search.text = "host-2099";
                        started = Date.now();
                        step++;
                        break;
                    case 2:
                        if (list.count !== 1 || !list.itemAtIndex(0)?.item)
                            return;
                        console.info("Search 2100 peers: " + (Date.now() - started) + " ms");
                        const button = window.find(list.itemAtIndex(0), "sshButton");
                        window.check(button?.enabled, "Online peer SSH button disabled");
                        input.mouseClick(button, button.width / 2, button.height / 2);
                        browser.focusSearch();
                        input.keyClick(Qt.Key_Return, Qt.ControlModifier);
                        const stale = browser.rows[0];
                        const current = TailscaleService.peers;
                        TailscaleService.peers = current.map(peer => peer.id === stale.id ? Object.assign({}, peer, {
                                online: false
                            }) : peer);
                        window.check(!TailscaleService.openSsh(stale), "Stale online snapshot launched SSH");
                        window.check(!TailscaleService.canSshToDevice(TailscaleService.peers.find(peer => peer.id === stale.id)), "New offline snapshot allows SSH");
                        TailscaleService.peers = current;
                        search.text = "no-match";
                        step++;
                        break;
                    case 3:
                        if (list.count !== 0)
                            return;
                        browser.handleKeys({
                            key: Qt.Key_Return,
                            modifiers: Qt.ControlModifier,
                            accepted: false
                        });
                        search.text = "host-2099";
                        step++;
                        break;
                    case 4:
                        if (list.count !== 1)
                            return;
                        TailscaleService.backendState = "Stopped";
                        window.check(TailscaleService.stateLabel === "Disconnected", "Disconnected state not shown");
                        window.check(!TailscaleService.canSshToDevice(browser.rows[0]), "Disconnected SSH allowed");
                        window.check(!TailscaleService.openSsh(browser.rows[0]), "Disconnected SSH launched");
                        browser.resetSearch();
                        window.check(browser.query === "", "Reopen retained search");
                        step++;
                        break;
                    case 5:
                        const widget = Qt.createComponent(Qt.resolvedUrl("Tailscale.qml"));
                        window.check(widget.status === Component.Ready, widget.errorString());
                        const settings = Qt.createComponent(Qt.resolvedUrl("TailscaleSettings.qml"));
                        window.check(settings.status === Component.Ready, settings.errorString());
                        const preview = Qt.createComponent(Qt.resolvedUrl("preview.qml"));
                        window.check(preview.status === Component.Ready, preview.errorString());
                        const instance = widget.createObject(window.contentItem, {
                            visible: false
                        });
                        window.check(!!instance, "Full plugin did not instantiate");
                        running = false;
                        console.info("PASS: browser virtualisation, recycling, search, SSH actions and stale/offline/disconnected guards");
                        Qt.quit();
                    }
                } catch (error) {
                    console.error(error.message);
                    Qt.exit(1);
                }
            }
        }
    }
}
