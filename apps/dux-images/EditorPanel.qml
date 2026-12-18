import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import qs.DCommon.Common
import qs.DCommon.Widgets

Rectangle {
    id: panel
    required property var viewer
    color: Style.surfaceContainerLow
    radius: Style.cornerRadiusL
    readonly property Item focusedControl: panel.Window.window?.activeFocusItem ?? null
    onFocusedControlChanged: {
        if (!focusedControl || !visible) return;
        let ancestor = focusedControl;
        while (ancestor && ancestor !== controls) ancestor = ancestor.parent;
        if (!ancestor) return;
        const point = focusedControl.mapToItem(scroll.contentItem, 0, 0);
        scroll.revealRange(point.y, point.y + focusedControl.height);
    }
    DFlickable {
        id: scroll
        objectName: "editorScroll"
        anchors.fill: parent
        anchors.margins: Style.spacingM
        contentHeight: controls.implicitHeight
        clip: true
        ColumnLayout {
            id: controls
            width: parent.width
            spacing: Style.spacingS
            StyledText { text: "Adjustments"; font.pixelSize: Style.fontSizeLarge }
            Repeater {
                model: ["brightness", "contrast", "saturation", "temperature", "tint"]
                ColumnLayout {
                    required property string modelData
                    Layout.fillWidth: true
                    StyledText { text: modelData[0].toUpperCase() + modelData.slice(1) }
                    DSlider {
                        objectName: modelData + "Slider"
                        Layout.fillWidth: true
                        minimum: -100
                        maximum: 100
                        Accessible.name: modelData[0].toUpperCase() + modelData.slice(1)
                        Accessible.description: modelData === "temperature" ? "Cool to warm" : modelData === "tint" ? "Green to magenta" : ""
                        Binding on value { value: Math.round(panel.viewer[modelData] * 100) }
                        onSliderValueChanged: newValue => panel.viewer[modelData] = newValue / 100
                    }
                }
            }
            DButton {
                text: "Reset adjustments"
                variant: "tonal"
                onClicked: panel.viewer.resetAdjustments()
            }
            StyledText { text: "Crop"; font.pixelSize: Style.fontSizeLarge }
            DDropdown {
                Layout.fillWidth: true
                text: "Ratio"
                options: ["Free", "Original", "1:1", "4:3", "16:9"]
                currentValue: panel.viewer.cropRatio
                Accessible.name: "Crop aspect ratio"
                onValueChanged: value => {
                    if (!panel.viewer.cropping) panel.viewer.toggleCrop();
                    panel.viewer.chooseCropRatio(value);
                }
            }
            DButton {
                text: panel.viewer.cropping ? "Apply crop" : "Adjust crop"
                onClicked: panel.viewer.toggleCrop()
            }
            DButton {
                objectName: "resetCropButton"
                text: "Reset crop"
                variant: "text"
                onClicked: {
                    panel.viewer.crop = Qt.rect(0, 0, 1, 1);
                    panel.viewer.cropRatio = "Free";
                }
            }
        }
    }
}
