//@ pragma UseQApplication

import QtQuick
import QtQuick.Window
import QtTest
import Quickshell
import qs.DCommon.Common

ShellRoot {
    id: test
    property int phase: 0
    property var preservedRow: null
    property string usageToken: ""
    readonly property int testWidth: Number(Quickshell.env("TEST_WIDTH") || "760")
    readonly property int testHeight: Number(Quickshell.env("TEST_HEIGHT") || "580")
    ThemeBridge { id: theme }
    DisksWindow {
        id: window
        helperCommand: [Quickshell.env("TEST_PYTHON"), Quickshell.env("TEST_HELPER")]
        implicitWidth: test.testWidth
        implicitHeight: test.testHeight
    }
    Item {
        parent: window.contentItem
        TestEvent { id: pointer }
        TestResult { }
    }
    Component.onCompleted: {
        Style.theme = Qt.binding(() => theme.tokens);
        Style.settings = Qt.binding(() => theme.settings);
    }
    function check(condition, message) { if (!condition) throw new Error(message); }
    function checkInside(item, bounds, message) {
        const point = item.mapToItem(bounds, 0, 0);
        test.check(item.width > 0 && item.height > 0 && point.x >= -1 && point.y >= -1
            && point.x + item.width <= bounds.width + 1 && point.y + item.height <= bounds.height + 1,
            message + ": " + JSON.stringify({x: point.x, y: point.y, width: item.width, height: item.height, bounds: [bounds.width, bounds.height]}));
    }
    function find(item, name) {
        if (item.objectName === name) return item;
        for (const child of item.children || []) {
            const result = find(child, name);
            if (result) return result;
        }
        return null;
    }
    Timer {
        interval: 50
        running: true
        repeat: true
        onTriggered: {
            try {
                if (window.busy || !window.ready) return;
                if (test.phase === 0) {
                    test.check(window.disk.device === "/dev/sdz", "Disk selection from async scan");
                    test.check(window.disk.rows.length === 2, "Partition and unallocated region");
                    test.check(!test.find(window.contentItem, "deleteButton").enabled, "No deletion without selection");
                    window.rowId = window.disk.rows[0].id;
                    test.check(test.find(window.contentItem, "deleteButton").enabled, "Partition actions");
                    window.ask("delete");
                    test.check(window.confirming && !window.canConfirm, "Explicit confirmation required");
                    test.find(window.contentItem, "confirmation").text = "/dev/sdz";
                    test.check(!window.canConfirm, "Wrong path rejected");
                    test.find(window.contentItem, "confirmation").text = "/dev/sdz1";
                    test.check(window.canConfirm, "Exact path accepted");
                    window.operation = "";
                    window.rowId = window.disk.rows[1].id;
                    window.ask("create");
                    test.find(window.contentItem, "confirmation").text = "/dev/sdz";
                    const size = test.find(window.contentItem, "sizeInput");
                    size.text = "79";
                    test.check(!window.canConfirm, "Oversize partition rejected");
                    size.text = "8";
                    test.check(window.canConfirm, "Valid create request");
                    window.acceptOperation();
                    test.check(!window.confirming && !window.ready, "Applying invalidates displayed snapshot");
                    test.phase++;
                } else if (test.phase === 1) {
                    test.check(window.notice === "Fake operation completed", "Operation and automatic rescan");
                    window.rowId = window.disk.rows[0].id;
                    window.ask("format");
                    test.check(!window.canConfirm, "Confirmation resets for every operation");
                    test.find(window.contentItem, "labelInput").text = "Data";
                    test.find(window.contentItem, "confirmation").text = "/dev/sdz1";
                    window.acceptOperation();
                    test.phase++;
                } else if (test.phase === 2) {
                    window.rowId = window.disk.rows[0].id;
                    window.mountAction();
                    test.phase++;
                } else if (test.phase === 3) {
                    test.check(window.row.mounts.length === 1, "Mounted state refresh");
                    test.check(!window.editable, "Mounted disk cannot be edited");
                    if (window.compact) {
                        const list = test.find(window.contentItem, "partitionList");
                        list.revealIndex(0);
                        const row = list.itemAtIndex(0);
                        const details = test.find(row, "compactDetails");
                        test.check(details.text.includes(window.row.mounts[0]), "Compact rows retain the complete mount path");
                        test.checkInside(details, row, "Long mount paths fit the compact row");
                    }
                    window.ask("delete");
                    test.check(!window.confirming, "Cannot bypass mounted guard");
                    window.mountAction();
                    test.phase++;
                } else if (test.phase === 4) {
                    test.check(window.row.mounts.length === 0, "Unmount refresh");
                    window.rowId = window.disk.rows[0].id;
                    window.ask("delete");
                    test.find(window.contentItem, "confirmation").text = "/dev/sdz1";
                    window.acceptOperation();
                    test.phase++;
                } else if (test.phase === 5) {
                    test.check(window.error.includes("Test authentication cancelled"), "Failed operation remains visible after refresh");
                    test.check(window.editable, "Can retry after failed operation and rescan");
                    window.chooseDisk("/missing");
                    test.check(!window.editable && !window.row, "Missing device disables actions");
                    test.check(test.find(window.contentItem, "diskMap").width > 0, "Disk map laid out");
                    window.chooseDisk(window.state.disks[0].id);
                    window.error = "";
                    window.notice = "";
                    test.phase++;
                } else if (test.phase === 6) {
                    test.check(window.contentItem.width === test.testWidth && window.contentItem.height === test.testHeight, "Requested window size is not clamped");
                    const list = test.find(window.contentItem, "partitionList");
                    list.forceLayout();
                    list.revealIndex(0);
                    test.checkInside(list, window.contentItem, "Partition list stays in the window");
                    test.checkInside(test.find(window.contentItem, "statusText"), window.contentItem, "Safety status stays visible");
                    const row = list.itemAtIndex(0);
                    const heading = test.find(window.contentItem, "filesystemHeading");
                    const cell = test.find(row, "filesystemCell");
                    if (heading.visible)
                        test.check(Math.abs(heading.mapToItem(window.contentItem, 0, 0).x - cell.mapToItem(window.contentItem, 0, 0).x) < 1, "Wide table columns align");
                    for (const name of window.compact ? ["deviceCell", "compactDetails"] : ["deviceCell", "filesystemCell", "sizeCell"])
                        test.checkInside(test.find(row, name), row, "Partition data fits: " + name);
                    window.rowId = window.disk.rows[0].id;
                    window.ask("format");
                    test.phase++;
                } else if (test.phase === 7) {
                    const confirmation = test.find(window.contentItem, "confirmation");
                    test.checkInside(confirmation, window.contentItem, "Focused confirmation field fits the window");
                    test.checkInside(test.find(window.contentItem, "confirmButton"), window.contentItem, "Format confirmation button fits the window");
                    window.operation = "";
                    window.rowId = "";
                    test.find(window.contentItem, "partitionList").revealIndex(0);
                    test.preservedRow = test.find(window.contentItem, "partitionList").itemAtIndex(0);
                    window.refresh();
                    test.phase++;
                } else if (test.phase === 8) {
                    const row = test.find(window.contentItem, "partitionList").itemAtIndex(0);
                    test.check(row === test.preservedRow, "Unchanged refresh preserves delegates and interaction state");
                    if (!Qt.colorEqual(row.color, row.surfaceColor)) return;
                    test.check(window.motionEnabled, "Motion enabled by default");
                    test.check(pointer.mouseMove(row, row.width / 2, row.height / 2, 0, Qt.NoButton, Qt.NoModifier), "Move pointer over partition row");
                    test.phase++;
                } else if (test.phase === 9) {
                    const row = test.find(window.contentItem, "partitionList").itemAtIndex(0);
                    const layer = row.children.find(c => c.stateOpacity !== undefined);
                    test.check(row.hovered && layer.stateOpacity > 0, "Native row hover feedback");
                    test.check(pointer.mousePress(row, row.width / 2, row.height / 2, Qt.LeftButton, Qt.NoModifier, 0), "Press partition row");
                    test.check(layer.isPressed && layer.children.some(c => c.animating === true), "Native press ripple starts");
                    test.check(pointer.mouseRelease(row, row.width / 2, row.height / 2, Qt.LeftButton, Qt.NoModifier, 0), "Release partition row");
                    test.check(window.rowId === row.modelData.id && row.isSelected, "Pointer selection is immediate");
                    test.check(!Qt.colorEqual(row.color, Style.selectedContainer), "Selection colour animates rather than snapping");
                    test.phase++;
                } else if (test.phase === 10) {
                    const row = test.find(window.contentItem, "partitionList").itemAtIndex(0);
                    if (!Qt.colorEqual(row.color, Style.selectedContainer)) return;
                    const segment = test.find(window.contentItem, "segment-" + row.modelData.id);
                    test.check(segment.selected && segment.border.width === 3, "Map selection follows the row and settles");
                    const free = test.find(window.contentItem, "segmentState-" + window.disk.rows[1].id);
                    const list = test.find(window.contentItem, "partitionList");
                    const point = free.mapToItem(list.contentItem, 0, 0);
                    list.revealRange(point.y, point.y + free.height);
                    test.check(pointer.mouseMove(free, free.width / 2, free.height / 2, 0, Qt.NoButton, Qt.NoModifier), "Move pointer over map");
                    test.phase++;
                } else if (test.phase === 11) {
                    const free = test.find(window.contentItem, "segmentState-" + window.disk.rows[1].id);
                    test.check(free.containsMouse && free.stateOpacity > 0, "Map hover feedback");
                    test.check(pointer.mouseClick(free, free.width / 2, free.height / 2, Qt.LeftButton, Qt.NoModifier, 0), "Click map segment");
                    const list = test.find(window.contentItem, "partitionList");
                    list.revealIndex(1);
                    test.check(list.itemAtIndex(1).isSelected && window.rowId === window.disk.rows[1].id, "Map selection synchronises with the list");
                    theme.settings = {reduceMotion: true};
                    window.rowId = window.disk.rows[0].id;
                    test.check(!window.motionEnabled && Qt.colorEqual(list.itemAtIndex(0).color, Style.selectedContainer), "Reduced motion selects instantly");
                    test.check(test.find(window.contentItem, "segment-" + window.rowId).border.width === 3, "Reduced motion disables map tweening");
                    test.phase++;
                } else if (test.phase === 12) {
                    const row = test.find(window.contentItem, "partitionList").itemAtIndex(1);
                    row.forceActiveFocus(Qt.TabFocusReason);
                    test.check(row.visualFocus && pointer.keyClick(Qt.Key_Space, Qt.NoModifier, 0), "Keyboard focus and Space activation");
                    test.check(window.rowId === row.modelData.id && Qt.colorEqual(row.color, Style.selectedContainer), "Keyboard selection remains immediate with reduced motion");
                    Style.theme = Object.assign({}, theme.tokens, {currentAnimationSpeed: Style.AnimationSpeed.None});
                    theme.settings = {reduceMotion: false};
                    window.rowId = window.disk.rows[0].id;
                    test.check(!window.motionEnabled && Qt.colorEqual(test.find(window.contentItem, "partitionList").itemAtIndex(0).color, Style.selectedContainer), "Animations-off setting disables selection tweening");
                    Style.theme = Qt.binding(() => theme.tokens);
                    test.phase++;
                } else if (test.phase === 13) {
                    const selector = test.find(window.contentItem, "diskSelector");
                    selector.selectedIndex = 1;
                    selector.selectCurrent();
                    test.check(window.diskId === window.state.disks[1].id, "Manual disk selection");
                    window.ask("initialise");
                    test.phase++;
                } else if (test.phase === 14) {
                    const actions = test.find(window.contentItem, "partitionActions");
                    for (const button of actions.children.filter(child => child.visible && child.text !== undefined))
                        test.checkInside(button, actions, "Partition action fits its toolbar");
                    test.checkInside(test.find(window.contentItem, "confirmButton"), window.contentItem, "Long GPT confirmation button fits the window");
                    const confirmation = test.find(window.contentItem, "confirmation");
                    test.checkInside(confirmation, window.contentItem, "GPT device confirmation remains reachable");
                    test.check(!window.canConfirm, "GPT still requires explicit confirmation");
                    confirmation.text = "/dev/sdy";
                    test.check(window.canConfirm, "GPT exact-device confirmation works at every size");
                    window.contentItem.Window.window.width = test.testWidth < 700 ? 760 : 360;
                    window.contentItem.Window.window.height = test.testWidth < 700 ? 580 : 320;
                    test.phase++;
                } else if (test.phase === 15) {
                    test.checkInside(test.find(window.contentItem, "confirmation"), window.contentItem, "Focused field follows live dialog resize");
                    test.checkInside(test.find(window.contentItem, "confirmButton"), window.contentItem, "Confirmation action follows live dialog resize");
                    test.check(window.canConfirm, "Resizing preserves the typed device confirmation");
                    window.operation = "";
                    window.contentItem.Window.window.width = test.testWidth;
                    window.contentItem.Window.window.height = test.testHeight;
                    window.launch({action: "scan", testUnplug: true});
                    test.phase++;
                } else if (test.phase === 16) {
                    test.check(window.state.disks.length === 2 && window.diskId === window.state.disks[0].id, "Unplugged disk falls back to remaining disk");
                    test.check(test.find(window.contentItem, "diskSelector").currentValue === window.diskId, "Selector follows disk fallback after manual selection");
                    const list = test.find(window.contentItem, "partitionList");
                    list.revealIndex(0);
                    list.forceLayout();
                    const row = list.itemAtIndex(0);
                    row.forceActiveFocus(Qt.MouseFocusReason);
                    pointer.mouseMove(window.contentItem, 10, 10, 0, Qt.NoButton, Qt.NoModifier);
                    test.phase++;
                } else if (test.phase === 17) {
                    window.chooseDisk(window.state.disks[1].id);
                    test.phase++;
                } else if (test.phase === 18) {
                    const map = test.find(window.contentItem, "diskMap");
                    const boot = test.find(window.contentItem, "segment-/test/boot");
                    const free = test.find(window.contentItem, "segment-/test/tiny-free");
                    const crypt = test.find(window.contentItem, "segment-/test/crypt");
                    test.check(boot.width >= 8 && free.width >= 8, "Tiny boot and free regions stay visible");
                    test.check(free.x >= boot.x + boot.width - 0.1 && crypt.x >= free.x + free.width - 0.1, "Tiny map segments do not overlap");
                    test.check(crypt.x + crypt.width <= map.width + 0.1, "Enlarged map still fits its viewport");
                    test.check(test.find(window.contentItem, "mapLegend").text.includes("enlarged"), "Adjusted scale is disclosed");
                    const dense = window.mapLayout(Array.from({length: 128}, (value, i) => ({offset: i, size: i === 127 ? 1000000 : 1})), 1000127, 320, true);
                    test.check(dense.spans.every(span => span.width > 0) && Math.abs(dense.spans[127].x + dense.spans[127].width - 320) < 0.1, "Dense partition maps remain bounded");
                    const original = window.mapLayout([{offset: 10, size: 1}], 1000, 320, false);
                    test.check(!original.enlarged && original.spans[0].x === 3.2, "Unsupported layouts preserve their disk offsets");
                    const list = test.find(window.contentItem, "partitionList");
                    const point = map.mapToItem(list.contentItem, 0, 0);
                    list.revealRange(point.y, point.y + map.height);
                    for (const id of ["/test/boot", "/test/tiny-free"]) {
                        const target = test.find(window.contentItem, "segmentState-" + id);
                        test.check(pointer.mouseClick(target, target.width / 2, target.height / 2, Qt.LeftButton, Qt.NoModifier, 0), "Click tiny map segment");
                        test.check(window.rowId === id, "Tiny segment selects the exact partition");
                    }
                    const used = test.find(window.contentItem, "used-/test/crypt");
                    test.check(used.visible && Math.abs(used.width / (crypt.width - crypt.border.width * 2) - 0.6) < 0.001, "Unlocked filesystem usage is shaded");
                    test.check(window.filesystemName(window.disk.rows[2]) === "ext4 (encrypted)", "Unlocked filesystem keeps its encryption label");
                    window.rowId = "/test/crypt";
                    window.ask("format");
                    test.check(!window.editable && !window.confirming, "Usage display cannot enable encrypted mutations");
                    list.revealIndex(2);
                    list.forceLayout();
                    test.preservedRow = list.itemAtIndex(2);
                    test.check(test.preservedRow !== null, "Usage row is instantiated");
                    test.usageToken = window.state.token;
                    window.launch({action: "scan", testUsage: true});
                    test.phase++;
                } else if (test.phase === 19) {
                    const list = test.find(window.contentItem, "partitionList");
                    test.check(window.state.token === test.usageToken && list.itemAtIndex(2) === test.preservedRow, "Usage refresh preserves confirmation token and delegates");
                    const crypt = test.find(window.contentItem, "segment-/test/crypt");
                    const used = test.find(window.contentItem, "used-/test/crypt");
                    test.check(Math.abs(used.width / (crypt.width - crypt.border.width * 2) - 613 / 1020) < 0.001, "Usage shading refreshes without an inventory change");
                    const info = window.filesystemInfo;
                    window.filesystemInfo = Object.assign({}, info, {"/test/crypt": {filesystem: "", usage: null, status: "locked"}});
                    test.check(!used.visible && window.filesystemName(window.disk.rows[2]).includes("locked"), "Locked usage stays unknown, not empty");
                    window.filesystemInfo = info;
                    pointer.mouseMove(window.contentItem, 10, 10, 0, Qt.NoButton, Qt.NoModifier);
                    const map = test.find(window.contentItem, "diskMap");
                    const point = map.mapToItem(list.contentItem, 0, 0);
                    if (test.testHeight >= 580) list.resetScroll();
                    else list.revealRange(point.y, point.y + map.height);
                    test.phase++;
                } else if (test.phase === 20) {
                    const screenshot = Quickshell.env("TEST_SCREENSHOT");
                    if (screenshot) {
                        test.phase = 100;
                        test.find(window.contentItem, "mainContent").grabToImage(result => {
                            const saved = result.saveToFile(screenshot + "-" + test.testWidth + "x" + test.testHeight + "-" + Quickshell.env("QT_SCALE_FACTOR") + ".png");
                            console.log(saved ? "DUX_DISKS_TEST_PASS" : "DUX_DISKS_TEST_FAIL screenshot");
                            Qt.quit();
                        });
                    } else test.phase++;
                } else if (test.phase === 21) {
                    console.log("DUX_DISKS_TEST_PASS");
                    Qt.quit();
                }
            } catch (error) {
                console.error("DUX_DISKS_TEST_FAIL", "phase", test.phase, error.message);
                Qt.quit();
            }
        }
    }
    Timer { interval: 15000; running: true; onTriggered: { console.error("DUX_DISKS_TEST_FAIL timeout", test.phase, window.error); Qt.quit(); } }
}
