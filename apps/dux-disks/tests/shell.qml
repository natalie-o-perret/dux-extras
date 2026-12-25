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
    ThemeBridge { id: theme }
    DisksWindow {
        id: window
        helperCommand: [Quickshell.env("TEST_PYTHON"), Quickshell.env("TEST_HELPER")]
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
                    window.contentItem.Window.window.width = 760;
                    window.contentItem.Window.window.height = 580;
                    test.phase++;
                } else if (test.phase === 6) {
                    test.check(window.contentItem.width === 760, "Actual minimum window width");
                    const list = test.find(window.contentItem, "partitionList");
                    list.forceLayout();
                    test.check(list.width <= 760 && list.height > 100, "Minimum-size list layout");
                    const heading = test.find(window.contentItem, "filesystemHeading");
                    const cell = test.find(list.itemAtIndex(0), "filesystemCell");
                    test.check(Math.abs(heading.mapToItem(window.contentItem, 0, 0).x - cell.mapToItem(window.contentItem, 0, 0).x) < 1, "Table columns align at minimum width");
                    window.rowId = window.disk.rows[0].id;
                    window.ask("format");
                    test.phase++;
                } else if (test.phase === 7) {
                    const confirmation = test.find(window.contentItem, "confirmation");
                    test.check(confirmation.width > 200 && confirmation.width < 760, "Confirmation fits minimum window");
                    window.operation = "";
                    window.rowId = "";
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
                    test.check(pointer.mouseMove(free, free.width / 2, free.height / 2, 0, Qt.NoButton, Qt.NoModifier), "Move pointer over map");
                    test.phase++;
                } else if (test.phase === 11) {
                    const free = test.find(window.contentItem, "segmentState-" + window.disk.rows[1].id);
                    test.check(free.containsMouse && free.stateOpacity > 0, "Map hover feedback");
                    test.check(pointer.mouseClick(free, free.width / 2, free.height / 2, Qt.LeftButton, Qt.NoModifier, 0), "Click map segment");
                    const list = test.find(window.contentItem, "partitionList");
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
                    window.launch({action: "scan", testUnplug: true});
                    test.phase++;
                } else if (test.phase === 14) {
                    test.check(window.state.disks.length === 1 && window.diskId === window.state.disks[0].id, "Unplugged disk falls back to remaining disk");
                    test.check(test.find(window.contentItem, "diskSelector").currentValue === window.diskId, "Selector follows disk fallback after manual selection");
                    const row = test.find(window.contentItem, "partitionList").itemAtIndex(0);
                    row.forceActiveFocus(Qt.MouseFocusReason);
                    pointer.mouseMove(window.contentItem, 10, 10, 0, Qt.NoButton, Qt.NoModifier);
                    test.phase++;
                } else if (test.phase === 15) {
                    const screenshot = Quickshell.env("TEST_SCREENSHOT");
                    if (screenshot) {
                        test.phase = 100;
                        test.find(window.contentItem, "mainContent").grabToImage(result => {
                            const saved = result.saveToFile(screenshot + "-" + Quickshell.env("QT_SCALE_FACTOR") + ".png");
                            console.log(saved ? "DUX_DISKS_TEST_PASS" : "DUX_DISKS_TEST_FAIL screenshot");
                            Qt.quit();
                        });
                    } else test.phase++;
                } else if (test.phase === 16) {
                    console.log("DUX_DISKS_TEST_PASS");
                    Qt.quit();
                }
            } catch (error) {
                console.error("DUX_DISKS_TEST_FAIL", error.message);
                Qt.quit();
            }
        }
    }
    Timer { interval: 15000; running: true; onTriggered: { console.error("DUX_DISKS_TEST_FAIL timeout", test.phase, window.error); Qt.quit(); } }
}
