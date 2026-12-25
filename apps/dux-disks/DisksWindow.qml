import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.DCommon.Common
import qs.DCommon.Widgets

FloatingWindow {
    id: root
    property var helperCommand: ["@helper@"]
    property bool autoScan: true
    property var state: ({disks: [], token: ""})
    property var filesystemInfo: ({})
    property bool ready: false
    property string diskId: ""
    property string rowId: ""
    property string error: ""
    property string notice: ""
    property var request: ({action: "scan"})
    property string operation: ""
    readonly property bool busy: helper.running
    readonly property bool motionEnabled: !Style.reduceMotion && Style.currentAnimationSpeed !== Style.AnimationSpeed.None
    readonly property var disk: state.disks.find(d => d.id === diskId) || null
    readonly property var row: disk?.rows.find(r => r.id === rowId) || null
    readonly property bool editable: ready && !busy && !!disk && !disk.reason
    readonly property bool confirming: operation !== ""
    readonly property string confirmDevice: ["create", "initialise"].includes(operation) ? (disk?.device || "") : (row?.device || "")
    readonly property var operationNames: ({create: "Create partition", delete: "Delete partition", format: "Format filesystem", initialise: "Create GPT partition table"})
    readonly property bool validSize: /^[1-9][0-9]*$/.test(sizeInput.text) && Number(sizeInput.text) <= Math.floor((row?.size || 0) / 1048576)
    readonly property bool canConfirm: editable && !!confirmDevice && confirmation.text === confirmDevice && (operation !== "create" || validSize)
    readonly property bool compact: contentItem.width < 700

    title: "Disks"
    implicitWidth: 1040
    implicitHeight: 740
    minimumSize: Qt.size(360, 320)
    color: Style.surface
    visible: true
    onClosed: { if (busy) visible = true; else Qt.quit(); }
    Component.onCompleted: { if (autoScan) launch({action: "scan"}); }

    function bytes(value) {
        const units = ["B", "KiB", "MiB", "GiB", "TiB"];
        let index = 0;
        while (value >= 1024 && index < units.length - 1) { value /= 1024; index++; }
        return value.toFixed(index ? 1 : 0) + " " + units[index];
    }
    function colour(partition) {
        if (partition.free) return Style.surfaceContainerHigh;
        const filesystem = root.filesystemInfo[partition.id]?.filesystem || partition.filesystem;
        return ({ext4: "#70b5d8", btrfs: "#b59be0", vfat: "#91bd79", exfat: "#e4b66b", ntfs: "#e4b66b"})[filesystem] || "#b4adb5";
    }
    function filesystemName(partition) {
        if (partition.free) return "Unallocated";
        const info = root.filesystemInfo[partition.id];
        if (info?.status === "locked") return partition.filesystem + " (locked)";
        if (info?.filesystem && info.filesystem !== partition.filesystem) return info.filesystem + " (encrypted)";
        return partition.filesystem || "Unformatted";
    }
    function usageText(partition) {
        const info = root.filesystemInfo[partition.id];
        if (info?.usage) return root.bytes(info.usage.used) + " used, " + root.bytes(info.usage.free) + " free";
        return ({locked: "Unlock to read usage", unmounted: "Mount to read usage", unavailable: "Usage unavailable"})[info?.status] || "";
    }
    function mapLayout(rows, diskSize, width, allowEnlarge) {
        if (!rows.length || diskSize <= 0 || width <= 0) return {enlarged: false, spans: []};
        const minimum = Math.min(8, width / rows.length);
        if (!allowEnlarge || !rows.some(row => width * row.size / diskSize < minimum))
            return {enlarged: false, spans: rows.map(row => ({x: width * row.offset / diskSize, width: Math.max(1, width * row.size / diskSize)}))};
        let pixels = width;
        let bytes = rows.reduce((total, row) => total + row.size, 0);
        const spans = new Array(rows.length);
        for (const index of rows.map((row, i) => i).sort((a, b) => rows[a].size - rows[b].size)) {
            const size = Math.min(pixels, Math.max(minimum, pixels * rows[index].size / bytes));
            spans[index] = {x: 0, width: size};
            pixels -= size;
            bytes -= rows[index].size;
        }
        let cursor = 0;
        for (const span of spans) { span.x = cursor; cursor += span.width; }
        return {enlarged: true, spans: spans};
    }
    function launch(next) {
        if (busy) return;
        request = next;
        ready = false;
        helper.running = true;
    }
    function refresh() {
        if (!busy && !confirming) launch({action: "scan"});
    }
    function chooseDisk(id) {
        diskId = id;
        rowId = "";
    }
    function ask(action) {
        if (!editable || !operationNames[action]) return;
        if (action === "create" && !row?.free) return;
        if (["delete", "format"].includes(action) && (!row || row.free)) return;
        if (action === "initialise" && !disk.blank) return;
        operation = action;
        confirmation.text = "";
        labelInput.text = "";
        sizeInput.text = String(Math.floor((row?.size || 0) / 1048576));
        filesystem.currentValue = "ext4";
        Qt.callLater(() => confirmation.forceActiveFocus());
    }
    function acceptOperation() {
        if (!canConfirm) return;
        const next = {action: operation, token: state.token, disk: diskId, target: rowId,
            confirm: confirmation.text, sizeMiB: Number(sizeInput.text),
            filesystem: filesystem.currentValue, label: labelInput.text};
        operation = "";
        error = "";
        notice = "";
        launch(next);
    }
    function mountAction() {
        if (!ready || busy || !row?.mountable) return;
        error = "";
        launch({action: row.mounts.length ? "unmount" : "mount", token: state.token, disk: diskId, target: rowId});
    }

    Process {
        id: helper
        command: root.helperCommand
        stdinEnabled: true
        property string response: ""
        property string diagnostics: ""
        onStarted: {
            response = "";
            diagnostics = "";
            write(JSON.stringify(root.request) + "\n");
        }
        stdout: StdioCollector { onStreamFinished: helper.response = text }
        stderr: StdioCollector { onStreamFinished: helper.diagnostics = text }
        onExited: (code, status) => {
            const scanning = root.request.action === "scan";
            try {
                const result = JSON.parse(response);
                if (code !== 0 || !result.ok) throw new Error(result.error || "UDisks operation failed.");
                if (scanning) {
                    // Usage refreshes must not invalidate confirmations or reset partition delegates.
                    const info = {};
                    result.disks.forEach(d => d.rows.forEach(r => info[r.id] = {filesystem: r.contentFilesystem, usage: r.usage, status: r.usageStatus}));
                    if (JSON.stringify(root.filesystemInfo) !== JSON.stringify(info)) root.filesystemInfo = info;
                    if (root.state.token !== result.token) root.state = result;
                    if (!result.disks.some(d => d.id === root.diskId)) root.chooseDisk(result.disks[0]?.id || "");
                    if (!root.disk?.rows.some(r => r.id === root.rowId)) root.rowId = "";
                    root.ready = true;
                } else root.notice = result.message;
            } catch (failure) {
                root.error = failure.message + (response ? "" : " " + diagnostics);
                if (scanning) { root.state = {disks: [], token: ""}; root.filesystemInfo = {}; }
            }
            if (!scanning) Qt.callLater(() => root.refresh());
        }
    }
    Timer { interval: 10000; repeat: true; running: root.autoScan; onTriggered: root.refresh() }

    ColumnLayout {
        objectName: "mainContent"
        anchors.fill: parent
        spacing: Style.spacingM
        enabled: !root.confirming
        DWindowHeader {
            Layout.fillWidth: true
            title: "Disks"
            subtitle: "Partition manager"
            controls: windowControls
            closeEnabled: !root.busy
            onCloseRequested: { if (!root.busy) Qt.quit(); }
        }
        DListView {
            id: partitionList
            objectName: "partitionList"
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: Style.spacingL
            Layout.rightMargin: Style.spacingL
            clip: true
            model: root.disk?.rows || []
            spacing: Style.spacingXS
            header: ColumnLayout {
                width: partitionList.width
                spacing: Style.spacingM
                RowLayout {
                    Layout.fillWidth: true
                    DDropdown {
                        objectName: "diskSelector"
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        dropdownWidth: width
                        options: root.state.disks.map(d => d.device + "   " + d.model + "   " + root.bytes(d.size))
                        optionValues: root.state.disks.map(d => d.id)
                        currentValue: root.diskId
                        emptyText: "No disks found"
                        enabled: !root.busy
                        onValueChanged: value => { root.chooseDisk(value); currentValue = Qt.binding(() => root.diskId); }
                    }
                    DIconButton {
                        iconName: "refresh"
                        tooltipText: "Refresh disks (F5)"
                        enabled: !root.busy
                        onClicked: { root.error = ""; root.refresh(); }
                    }
                }
                StyledText {
                    Layout.fillWidth: true
                    text: root.disk ? root.disk.model + "  |  " + root.disk.device + "  |  " + root.bytes(root.disk.size) + "  |  " + root.disk.table.toUpperCase() : root.busy ? "Reading disks..." : "No disks available. Check that the UDisks2 service is running."
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
                Item {
                    id: diskMap
                    objectName: "diskMap"
                    Layout.fillWidth: true
                    Layout.preferredHeight: root.compact ? 64 : 100
                    readonly property var displayMap: root.disk ? root.mapLayout(root.disk.rows, root.disk.size, width, root.disk.table === "gpt" && root.disk.layoutValid) : ({enlarged: false, spans: []})
                    clip: true
                    Rectangle { anchors.fill: parent; radius: Style.cornerRadiusS; color: Style.surfaceContainerHigh }
                    Repeater {
                        model: root.disk?.rows || []
                        delegate: Rectangle {
                            id: segment
                            required property var modelData
                            required property int index
                            readonly property var usage: root.filesystemInfo[modelData.id]?.usage || null
                            readonly property bool selected: root.rowId === modelData.id
                            objectName: "segment-" + modelData.id
                            x: diskMap.displayMap.spans[index]?.x || 0
                            width: diskMap.displayMap.spans[index]?.width || 0
                            height: diskMap.height
                            color: root.colour(modelData)
                            border.width: selected ? 3 : 1
                            border.color: selected ? Style.primary : Style.surface
                            clip: true
                            Behavior on border.width {
                                enabled: root.motionEnabled
                                NumberAnimation { duration: Style.shortDuration; easing.type: Easing.OutCubic }
                            }
                            Behavior on border.color {
                                enabled: root.motionEnabled
                                ColorAnimation { duration: Style.mediumDuration; easing.type: Easing.OutCubic }
                            }
                            Rectangle {
                                objectName: "used-" + segment.modelData.id
                                x: segment.border.width
                                y: segment.border.width
                                height: Math.max(0, segment.height - segment.border.width * 2)
                                width: Math.max(0, segment.width - segment.border.width * 2) * (segment.usage ? Math.max(0, Math.min(1, segment.usage.used / segment.usage.total)) : 0)
                                visible: segment.usage !== null
                                color: Qt.darker(segment.color, 1.2)
                            }
                            StyledText {
                                anchors.fill: parent
                                anchors.margins: Style.spacingS
                                visible: segment.width > 90
                                text: root.filesystemName(segment.modelData) + "\n" + (segment.usage ? root.usageText(segment.modelData) : root.bytes(segment.modelData.size))
                                textFormat: Text.PlainText
                                color: segment.modelData.free ? Style.surfaceText : "#172028"
                                verticalAlignment: Text.AlignVCenter
                                horizontalAlignment: Text.AlignHCenter
                                elide: Text.ElideRight
                            }
                            StateLayer {
                                objectName: "segmentState-" + segment.modelData.id
                                stateColor: segment.modelData.free ? Style.surfaceText : "#172028"
                                tooltipText: (segment.modelData.free ? "Unallocated" : segment.modelData.device) + " - " + root.filesystemName(segment.modelData) + " - " + root.bytes(segment.modelData.size) + (root.usageText(segment.modelData) ? "\n" + root.usageText(segment.modelData) : "")
                                onClicked: root.rowId = segment.modelData.id
                            }
                        }
                    }
                }
                StyledText {
                    objectName: "mapLegend"
                    Layout.fillWidth: true
                    visible: text.length > 0
                    text: [diskMap.displayMap.enlarged ? "Small partitions enlarged." : "", root.disk?.rows.some(r => root.filesystemInfo[r.id]?.usage) ? "Darker fill is used space." : ""].filter(Boolean).join(" ")
                    textFormat: Text.PlainText
                    font.pixelSize: Style.fontSizeSmall
                    color: Style.onSurfaceVariant
                    wrapMode: Text.Wrap
                }
                Flow {
                    objectName: "partitionActions"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    spacing: Style.spacingXS
                    DButton { objectName: "createButton"; text: "New"; enabled: root.editable && !!root.row?.free; onClicked: root.ask("create") }
                    DButton { objectName: "deleteButton"; text: "Delete"; enabled: root.editable && !!root.row && !root.row.free && root.disk.table === "gpt"; onClicked: root.ask("delete") }
                    DButton { objectName: "formatButton"; text: "Format"; enabled: root.editable && !!root.row && !root.row.free; onClicked: root.ask("format") }
                    DButton {
                        objectName: "mountButton"
                        text: root.row?.mounts.length ? "Unmount" : "Mount"
                        enabled: root.ready && !root.busy && !!root.row?.mountable && (!root.row.mounts.length || root.row.canUnmount)
                        onClicked: root.mountAction()
                    }
                    DButton { text: "Create GPT"; visible: !!root.disk?.blank; enabled: root.editable; onClicked: root.ask("initialise") }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: Style.spacingM
                    Layout.rightMargin: Style.spacingM
                    visible: !root.compact
                    Item { Layout.minimumWidth: 5; Layout.maximumWidth: 5 }
                    StyledText { Layout.fillWidth: true; Layout.minimumWidth: 0; text: "Partition / label"; font.pixelSize: Style.fontSizeSmall }
                    StyledText { objectName: "filesystemHeading"; Layout.minimumWidth: 110; Layout.maximumWidth: 110; text: "Filesystem"; font.pixelSize: Style.fontSizeSmall }
                    StyledText { Layout.minimumWidth: 100; Layout.maximumWidth: 100; text: "Size"; font.pixelSize: Style.fontSizeSmall }
                    StyledText { Layout.minimumWidth: 180; Layout.maximumWidth: 180; text: "Mount point"; font.pixelSize: Style.fontSizeSmall }
                }
                Item { Layout.preferredHeight: Style.spacingXS }
            }
            delegate: DListItem {
                id: partitionRow
                required property var modelData
                required property int index
                width: partitionList.width
                height: Math.max(66, rowContent.implicitHeight + Style.spacingM * 2)
                radius: Style.cornerRadiusS
                firstInGroup: index === 0
                lastInGroup: index === partitionList.count - 1
                isSelected: root.rowId === modelData.id
                surfaceColor: index % 2 ? Style.surfaceContainerHigh : Style.surface
                Accessible.name: modelData.free ? "Unallocated " + root.bytes(modelData.size) : modelData.device + " " + modelData.label + " " + root.filesystemName(modelData) + " " + root.usageText(modelData)
                tooltipText: modelData.device + " - " + root.filesystemName(modelData) + " - " + root.bytes(modelData.size) + (root.usageText(modelData) ? "\n" + root.usageText(modelData) : "")
                focusPolicy: Qt.StrongFocus
                onActiveFocusChanged: { if (activeFocus) partitionList.positionViewAtIndex(index, ListView.Contain); }
                onClicked: root.rowId = modelData.id
                Behavior on color {
                    enabled: root.motionEnabled
                    ColorAnimation { duration: Style.mediumDuration; easing.type: Easing.OutCubic }
                }
                FocusRing { visible: partitionRow.visualFocus; anchors.margins: Style.focusRingWidth }
                RowLayout {
                    id: rowContent
                    anchors.fill: parent
                    anchors.margins: Style.spacingM
                    Rectangle { Layout.minimumWidth: 5; Layout.maximumWidth: 5; Layout.fillHeight: true; radius: 2; color: root.colour(partitionRow.modelData) }
                    ColumnLayout {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        spacing: 2
                        StyledText { objectName: "deviceCell"; Layout.fillWidth: true; text: partitionRow.modelData.free ? "Unallocated" : partitionRow.modelData.device; textFormat: Text.PlainText; color: partitionRow.contentColor; elide: Text.ElideRight }
                        StyledText { Layout.fillWidth: true; text: partitionRow.modelData.label; visible: text.length > 0; textFormat: Text.PlainText; font.pixelSize: Style.fontSizeSmall; color: partitionRow.supportingContentColor; elide: Text.ElideRight }
                        StyledText {
                            objectName: "compactDetails"
                            Layout.fillWidth: true
                            visible: root.compact
                            text: (partitionRow.modelData.free ? "" : root.filesystemName(partitionRow.modelData) + "  |  ") + root.bytes(partitionRow.modelData.size) + (root.usageText(partitionRow.modelData) ? "\n" + root.usageText(partitionRow.modelData) : "") + (partitionRow.modelData.mounts.length ? "\n" + partitionRow.modelData.mounts.join(", ") : "")
                            textFormat: Text.PlainText
                            font.pixelSize: Style.fontSizeSmall
                            color: partitionRow.supportingContentColor
                            wrapMode: Text.Wrap
                        }
                    }
                    StyledText { objectName: "filesystemCell"; visible: !root.compact; Layout.minimumWidth: 110; Layout.maximumWidth: 110; text: partitionRow.modelData.free ? "" : root.filesystemName(partitionRow.modelData); textFormat: Text.PlainText; color: partitionRow.contentColor; elide: Text.ElideRight }
                    StyledText { objectName: "sizeCell"; visible: !root.compact; Layout.minimumWidth: 100; Layout.maximumWidth: 100; text: root.bytes(partitionRow.modelData.size); color: partitionRow.contentColor }
                    StyledText { visible: !root.compact; Layout.minimumWidth: 180; Layout.maximumWidth: 180; text: partitionRow.modelData.mounts.join(", ") || "-"; textFormat: Text.PlainText; color: partitionRow.contentColor; elide: Text.ElideMiddle }
                }
            }
        }
        StyledText {
            objectName: "statusText"
            Layout.fillWidth: true
            Layout.leftMargin: Style.spacingL
            Layout.rightMargin: Style.spacingL
            Layout.bottomMargin: Style.spacingM
            text: root.busy ? (root.request.action === "scan" ? "Reading disks..." : "Working. Finish authentication if prompted. Do not disconnect the disk.") : root.error || root.disk?.reason || root.notice || "Changes apply immediately after confirmation. Back up your data first."
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: root.error ? Style.error : Style.onSurfaceVariant
            Accessible.name: text
        }
    }

    DDialog {
        id: dialog
        objectName: "operationDialog"
        anchors.fill: parent
        embedded: false
        padding: Style.spacingL
        contentSpacing: Style.spacingM
        actionSpacing: Style.spacingM
        opened: root.confirming
        visible: opened
        title: root.operationNames[root.operation] || "Confirm operation"
        acceptEnabled: root.canConfirm
        onAccepted: root.acceptOperation()
        onRejected: root.operation = ""
        // Reflow can finish after focus moves to a field.
        onContentHeightChanged: Qt.callLater(() => dialog.revealFocus())
        onAvailableContentHeightChanged: Qt.callLater(() => dialog.revealFocus())
        StyledText {
            width: parent.width
            text: root.operation === "create" ? "Create an unformatted partition in the selected free space. You can format it afterwards." : root.operation === "initialise" ? "Write a new GPT partition table to " + root.confirmDevice + ". Any unrecognised data may be lost. This cannot be undone." : "This destroys all data on " + root.confirmDevice + ". This cannot be undone."
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        DTextField {
            id: sizeInput
            objectName: "sizeInput"
            width: parent.width
            visible: root.operation === "create"
            labelText: "Size (MiB)"
            supportingText: "Maximum: " + Math.floor((root.row?.size || 0) / 1048576) + " MiB"
            validator: IntValidator { bottom: 1; top: 2147483647 }
        }
        DDropdown {
            id: filesystem
            width: parent.width
            visible: root.operation === "format"
            text: "Filesystem"
            options: ["ext4", "btrfs", "vfat", "exfat", "ntfs"]
            currentValue: "ext4"
            onValueChanged: value => currentValue = value
        }
        DTextField { id: labelInput; objectName: "labelInput"; width: parent.width; visible: root.operation === "format"; labelText: "Filesystem label (optional)"; maximumLength: 255 }
        DTextField {
            id: confirmation
            objectName: "confirmation"
            width: parent.width
            labelText: "Type " + root.confirmDevice + " to confirm"
            placeholderText: root.confirmDevice
            maximumLength: 256
        }
        actions: [
            DButton { text: "Cancel"; variant: "text"; onClicked: root.operation = "" },
            DButton { objectName: "confirmButton"; text: root.operationNames[root.operation] || "Confirm"; maximumWidth: dialog.actionWidth; wrapText: true; enabled: root.canConfirm; onClicked: root.acceptOperation() }
        ]
    }
    FloatingWindowControls { id: windowControls; targetWindow: root }
    Shortcut { sequence: "F5"; enabled: !root.confirming; onActivated: root.refresh() }
    Shortcut { sequence: "Ctrl+Q"; enabled: !root.busy && !root.confirming; onActivated: Qt.quit() }
}
