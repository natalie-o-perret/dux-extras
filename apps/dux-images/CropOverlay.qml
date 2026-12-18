import QtQuick
import qs.DCommon.Common
import qs.DCommon.Widgets

Item {
    id: overlay
    required property rect selection
    required property real imageWidth
    required property real imageHeight
    property real ratio: 0
    signal edited(rect selection)

    function move(rect, dx, dy) {
        edited(Qt.rect(Math.round(Math.max(0, Math.min(imageWidth - rect.width, rect.x + dx))), Math.round(Math.max(0, Math.min(imageHeight - rect.height, rect.y + dy))), rect.width, rect.height));
    }

    function resize(rect, corner, dx, dy) {
        const left = corner % 2 === 0;
        const top = corner < 2;
        const ax = left ? rect.x + rect.width : rect.x;
        const ay = top ? rect.y + rect.height : rect.y;
        const maxW = left ? ax : imageWidth - ax;
        const maxH = top ? ay : imageHeight - ay;
        let w = Math.max(1, Math.min(maxW, rect.width + (left ? -dx : dx)));
        let h = Math.max(1, Math.min(maxH, rect.height + (top ? -dy : dy)));
        if (ratio > 0) {
            w = Math.min(Math.abs(dx) >= Math.abs(dy * ratio) ? w : h * ratio, maxW, maxH * ratio);
            h = w / ratio;
        }
        w = Math.max(1, Math.round(w));
        h = Math.max(1, Math.round(h));
        edited(Qt.rect(left ? ax - w : ax, top ? ay - h : ay, w, h));
    }

    readonly property real sx: width / Math.max(1, imageWidth)
    readonly property real sy: height / Math.max(1, imageHeight)

    Rectangle { width: parent.width; height: box.y; color: "#88000000" }
    Rectangle { y: box.y + box.height; width: parent.width; height: parent.height - y; color: "#88000000" }
    Rectangle { y: box.y; width: box.x; height: box.height; color: "#88000000" }
    Rectangle { x: box.x + box.width; y: box.y; width: parent.width - x; height: box.height; color: "#88000000" }
    DActionButton {
        id: box
        x: overlay.selection.x * overlay.sx
        y: overlay.selection.y * overlay.sy
        width: overlay.selection.width * overlay.sx
        height: overlay.selection.height * overlay.sy
        circular: false
        backgroundColor: "transparent"
        border.width: 1
        border.color: Style.primary
        Accessible.name: "Move crop selection"
        tooltipText: "Drag to move crop, or use arrow keys"
        Keys.onPressed: event => {
            const step = event.modifiers & Qt.ShiftModifier ? 10 : 1;
            if ([Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down].includes(event.key)) {
                overlay.move(overlay.selection, event.key === Qt.Key_Left ? -step : event.key === Qt.Key_Right ? step : 0, event.key === Qt.Key_Up ? -step : event.key === Qt.Key_Down ? step : 0);
                event.accepted = true;
            }
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.SizeAllCursor
            property point start
            property rect before
            onPressed: mouse => {
                start = mapToItem(overlay, mouse.x, mouse.y);
                before = overlay.selection;
                box.forceActiveFocus();
            }
            onPositionChanged: mouse => {
                if (!pressed) return;
                const p = mapToItem(overlay, mouse.x, mouse.y);
                overlay.move(before, (p.x - start.x) / overlay.sx, (p.y - start.y) / overlay.sy);
            }
        }
    }
    Repeater {
        model: 4
        DActionButton {
            id: handle
            required property int index
            width: 24
            height: 24
            x: box.x + (index % 2 ? box.width : 0) - width / 2
            y: box.y + (index < 2 ? 0 : box.height) - height / 2
            backgroundColor: Style.primary
            Accessible.name: ["Resize crop top left", "Resize crop top right", "Resize crop bottom left", "Resize crop bottom right"][index]
            tooltipText: Accessible.name + " (arrow keys, Shift for 10 pixels)"
            Keys.onPressed: event => {
                const step = event.modifiers & Qt.ShiftModifier ? 10 : 1;
                if ([Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down].includes(event.key)) {
                    overlay.resize(overlay.selection, index, event.key === Qt.Key_Left ? -step : event.key === Qt.Key_Right ? step : 0, event.key === Qt.Key_Up ? -step : event.key === Qt.Key_Down ? step : 0);
                    event.accepted = true;
                }
            }
            MouseArea {
                anchors.fill: parent
                cursorShape: handle.index === 0 || handle.index === 3 ? Qt.SizeFDiagCursor : Qt.SizeBDiagCursor
                property point start
                property rect before
                onPressed: mouse => {
                    start = mapToItem(overlay, mouse.x, mouse.y);
                    before = overlay.selection;
                    handle.forceActiveFocus();
                }
                onPositionChanged: mouse => {
                    if (!pressed) return;
                    const p = mapToItem(overlay, mouse.x, mouse.y);
                    overlay.resize(before, handle.index, (p.x - start.x) / overlay.sx, (p.y - start.y) / overlay.sy);
                }
            }
        }
    }
}
