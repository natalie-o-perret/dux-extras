import QtQuick
import QtQuick.Layouts
import qs.DCommon.Common
import qs.DCommon.Widgets

DCollapsibleSection {
    id: folder
    objectName: "storageFolder"
    required property var entry
    signal openFolder(string path)
    title: entry.label + " - " + formatBytes(entry.bytes)
    description: entry.path

    function formatBytes(value) {
        const units = ["B", "KiB", "MiB", "GiB", "TiB"];
        let index = 0;
        while (value >= 1024 && index < units.length - 1) { value /= 1024; ++index; }
        return value.toFixed(index ? 1 : 0) + " " + units[index];
    }

    DButton {
        text: "Open folder"
        variant: "text"
        onClicked: folder.openFolder(folder.entry.path)
    }
    Repeater {
        model: folder.entry.children || []
        Loader {
            required property var modelData
            Layout.fillWidth: true
            active: folder.expanded
            Component.onCompleted: setSource("StorageFolder.qml", {entry: modelData})
            onLoaded: item.openFolder.connect(path => folder.openFolder(path))
        }
    }
    StyledText {
        Layout.fillWidth: true
        text: folder.entry.hiddenChildren ? "Showing the 20 largest subfolders. Open the folder to inspect the remaining " + folder.entry.hiddenChildren + "." : "No further subfolder breakdown in this scan."
        wrapMode: Text.Wrap
        color: Style.surfaceVariantText
    }
}
