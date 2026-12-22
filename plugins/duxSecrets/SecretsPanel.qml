pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import qs.DCommon.Common
import qs.DCommon.Widgets

FocusScope {
    id: root

    property bool panelActive: false
    property var store: liveStore
    property string mode: ""
    // A path, not a flag: reloads re-select the same entry, but deletes and keyring switches fall back to the list.
    property string openPath: ""
    property alias keyringPicker: keyringPicker
    readonly property bool detailsShown: !!mode || !!store.item && store.item.path === openPath
    readonly property bool creating: mode === "new-item"
    readonly property bool collectionForm: ["new-collection", "rename-collection", "delete-collection"].includes(mode)
    readonly property bool deleting: mode === "delete-item" || mode === "delete-collection"
    // Entries from "All keyrings" carry their own keyring, which is unlocked since it was listed.
    // Grey out only for slow requests. Quick ones just flicker, and the store ignores input while busy anyway.
    readonly property bool uiBusy: store.busy && busyDelay.elapsed
    readonly property bool editable: !uiBusy && (!!store.item?.collection || !!store.collection && !store.collection.locked)
    readonly property bool keyringEditable: !!store.collection && !store.collection.locked && !uiBusy
    readonly property var filteredItems: store.items.filter(item => {
        const query = search.text.toLocaleLowerCase();
        return (item.label + " " + JSON.stringify(item.attributes)).toLocaleLowerCase().includes(query);
    })
    signal closeRequested

    function focusSearch() {
        search.forceActiveFocus();
    }

    function resetForm() {
        labelField.text = store.item?.label ?? "";
        attributesField.text = JSON.stringify(store.item?.attributes ?? {}, null, 2);
        secretField.text = "";
        secretField.passwordVisible = false;
        confirmation.text = "";
        mode = "";
    }

    function begin(value) {
        store.hideSecret();
        resetForm();
        mode = value;
        if (value === "new-item") {
            labelField.text = "";
            attributesField.text = "{}";
        }
        if (value === "rename-collection")
            labelField.text = store.collection.label;
        if (value === "new-collection")
            labelField.text = "";
        Qt.callLater(() => deleting ? cancelButton.forceActiveFocus() : labelField.forceActiveFocus());
    }

    function submit() {
        let action = "";
        let values = {};
        switch (mode) {
        case "new-collection":
            action = "create_collection";
            values = {
                label: labelField.text
            };
            break;
        case "rename-collection":
            action = "rename_collection";
            values = {
                label: labelField.text,
                expected: store.collection.label
            };
            break;
        case "delete-collection":
            action = "delete_collection";
            values = {
                confirmation: confirmation.text,
                expected_items: store.items.map(i => i.path).sort()
            };
            break;
        case "new-item":
            action = "create_item";
            values = {
                label: labelField.text,
                attributes: attributesField.text,
                secret: secretField.text,
                encoding: inputEncoding.currentValue
            };
            break;
        case "replace":
            action = "replace_secret";
            values = {
                secret: secretField.text,
                encoding: inputEncoding.currentValue,
                expected: store.item
            };
            break;
        case "delete-item":
            action = "delete_item";
            values = {
                expected: store.item
            };
            break;
        }
        if (store.request(action, values)) {
            secretField.text = "";
            secretField.passwordVisible = false;
        }
    }

    onPanelActiveChanged: {
        if (!panelActive) {
            resetForm();
            openPath = "";
            search.text = "";
        } else {
            Qt.callLater(focusSearch);
        }
    }
    Keys.onEscapePressed: event => {
        if (mode)
            resetForm();
        else if (detailsShown)
            openPath = "";
        else
            closeRequested();
    }
    Keys.onPressed: event => {
        if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_F && !mode) {
            openPath = "";
            focusSearch();
            event.accepted = true;
        }
    }

    SecretsStore {
        id: liveStore
        active: root.panelActive && root.store === liveStore
    }
    Timer {
        id: busyDelay
        property bool elapsed: false
        interval: 300
        running: root.store.busy
        onRunningChanged: elapsed = false
        onTriggered: elapsed = true
    }
    Connections {
        target: root.store
        function onItemChanged() {
            root.resetForm();
        }
        function onCollectionChanged() {
            root.resetForm();
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Style.spacingM

        RowLayout {
            Layout.fillWidth: true
            visible: !root.detailsShown
            DSearchField {
                id: search
                Layout.fillWidth: true
                placeholderText: "Search labels and attributes"
                ignoreUpDownKeys: true
                keyForwardTargets: [entries]
                onTextChanged: entries.currentIndex = root.filteredItems.length ? 0 : -1
                onAccepted: if (entries.currentItem)
                    entries.currentItem.clicked()
            }
            DIconButton {
                iconName: "refresh"
                tooltipText: "Refresh"
                enabled: !root.uiBusy
                onClicked: root.store.refresh()
            }
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            currentIndex: root.detailsShown ? 1 : 0

            DCard {
                title: "Keyrings and entries"
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Style.spacingS
                    DDropdown {
                        id: keyringPicker
                        Layout.fillWidth: true
                        dropdownWidth: width
                        options: ["All keyrings"].concat(root.store.collections.map(c => c.label + (c.locked ? " (locked)" : "")))
                        optionValues: ["all"].concat(root.store.collections.map(c => c.path))
                        currentValue: root.store.everywhere ? "all" : root.store.collection?.path ?? ""
                        enabled: !root.uiBusy
                        onValueChanged: value => {
                            root.store.selectCollection(root.store.collections.find(c => c.path === value) ?? null);
                            // DDropdown assigns currentValue on pick, dropping the binding. Closing resets the store, so re-bind.
                            currentValue = Qt.binding(() => root.store.everywhere ? "all" : root.store.collection?.path ?? "");
                        }
                        Accessible.name: "Keyring"
                    }
                    RowLayout {
                        DIconButton {
                            iconName: root.store.collection?.locked ? "lock_open" : "lock"
                            tooltipText: root.store.collection?.locked ? "Unlock keyring" : "Lock keyring for all applications"
                            enabled: !!root.store.collection && !root.uiBusy
                            onClicked: root.store.request(root.store.collection.locked ? "unlock" : "lock")
                        }
                        DIconButton {
                            iconName: "add"
                            tooltipText: "New keyring"
                            enabled: !root.uiBusy
                            onClicked: root.begin("new-collection")
                        }
                        DIconButton {
                            iconName: "edit"
                            tooltipText: "Rename keyring"
                            enabled: !!root.store.collection && !root.uiBusy
                            onClicked: root.begin("rename-collection")
                        }
                        Item {
                            Layout.fillWidth: true
                        }
                        DIconButton {
                            iconName: "delete"
                            tooltipText: "Delete keyring and its entries"
                            enabled: root.keyringEditable
                            onClicked: root.begin("delete-collection")
                        }
                    }
                    DListView {
                        id: entries
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: Style.spacingXS
                        model: root.filteredItems
                        delegate: DListItem {
                            id: entry
                            required property var modelData
                            required property int index
                            width: ListView.view.width
                            implicitHeight: 64
                            isSelected: root.store.item?.path === modelData.path
                            firstInGroup: index === 0
                            lastInGroup: index === root.filteredItems.length - 1
                            onClicked: {
                                entries.currentIndex = index;
                                root.store.selectItem(modelData);
                                root.openPath = modelData.path;
                            }
                            Accessible.name: modelData.label
                            RowLayout {
                                anchors.fill: parent
                                anchors.margins: Style.spacingM
                                DIcon {
                                    name: entry.modelData.locked ? "lock" : "key"
                                    color: entry.contentColor
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    StyledText {
                                        Layout.fillWidth: true
                                        text: entry.modelData.label
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        color: entry.contentColor
                                    }
                                    StyledText {
                                        text: (entry.modelData.collection ? (root.store.collections.find(c => c.path === entry.modelData.collection)?.label ?? "") + "  -  " : "") + Object.keys(entry.modelData.attributes).length + " attributes"
                                        color: entry.supportingContentColor
                                        font.pixelSize: Style.fontSizeSmall
                                    }
                                }
                            }
                        }
                        StyledText {
                            anchors.centerIn: parent
                            width: parent.width - Style.spacingM * 2
                            visible: root.filteredItems.length === 0
                            text: root.store.busy ? "Loading..." : root.store.collection?.locked ? "Unlock this keyring to browse its entries." : root.store.everywhere ? "No matching entries in unlocked keyrings." : "No matching entries."
                            wrapMode: Text.Wrap
                            horizontalAlignment: Text.AlignHCenter
                            color: Style.surfaceVariantText
                        }
                    }
                    DButton {
                        text: root.store.everywhere ? "Pick a keyring to add an entry" : "New entry"
                        iconName: "add"
                        Layout.fillWidth: true
                        enabled: root.keyringEditable
                        onClicked: root.begin("new-item")
                    }
                }
            }

            DCard {
                title: "Entry details"
                DFlickable {
                    anchors.fill: parent
                    contentWidth: width
                    contentHeight: details.implicitHeight
                    clip: true
                    ColumnLayout {
                        id: details
                        width: parent.width
                        spacing: Style.spacingM
                        enabled: !root.uiBusy

                        RowLayout {
                            Layout.fillWidth: true
                            DIconButton {
                                iconName: "arrow_back"
                                tooltipText: root.mode ? "Cancel" : "Back to entries"
                                onClicked: root.mode ? root.resetForm() : root.openPath = ""
                            }
                            StyledText {
                                Layout.fillWidth: true
                                text: ({
                                        "new-item": "New entry",
                                        "new-collection": "New keyring",
                                        "rename-collection": "Rename keyring",
                                        "delete-collection": "Delete keyring",
                                        "delete-item": "Delete entry",
                                        "replace": "Replace secret"
                                    })[root.mode] ?? root.store.item?.label ?? ""
                                textFormat: Text.PlainText
                                font.pixelSize: Style.fontSizeLarge
                                font.weight: Font.DemiBold
                                wrapMode: Text.Wrap
                            }
                        }
                        StyledText {
                            Layout.fillWidth: true
                            visible: !root.mode && !!root.store.item
                            text: root.store.item?.path ?? ""
                            textFormat: Text.PlainText
                            font.pixelSize: Style.fontSizeSmall
                            color: Style.surfaceVariantText
                            wrapMode: Text.WrapAnywhere
                        }
                        DTextField {
                            id: labelField
                            Layout.fillWidth: true
                            visible: !root.deleting && root.mode !== "replace"
                            labelText: "Label"
                            maximumLength: 4096
                        }
                        DButton {
                            visible: !root.mode && !!root.store.item
                            text: "Save label"
                            variant: "tonal"
                            enabled: root.editable && labelField.text.trim() !== "" && labelField.text !== root.store.item?.label
                            onClicked: root.store.request("rename_item", {
                                label: labelField.text,
                                expected: root.store.item.label
                            })
                        }
                        StyledText {
                            text: "Attributes (JSON)"
                            visible: !root.collectionForm && !root.deleting && root.mode !== "replace"
                            color: Style.surfaceVariantText
                        }
                        DTextEdit {
                            id: attributesField
                            Layout.fillWidth: true
                            Layout.preferredHeight: 150
                            visible: !root.collectionForm && !root.deleting && root.mode !== "replace"
                            Accessible.name: "Attributes as a JSON object with string values"
                            font.family: Style.monoFontFamily
                        }
                        DButton {
                            visible: !root.mode && !!root.store.item
                            text: "Save attributes"
                            variant: "tonal"
                            enabled: root.editable && attributesField.text !== JSON.stringify(root.store.item?.attributes ?? {}, null, 2)
                            onClicked: root.store.request("set_attributes", {
                                attributes: attributesField.text,
                                expected: root.store.item.attributes
                            })
                        }
                        StyledText {
                            Layout.fillWidth: true
                            visible: !root.mode
                            text: root.store.previewVisible ? root.store.previewEncoding + " preview (hidden after 30 seconds)" + (root.store.previewTruncated ? " - truncated" : "") : "Secret stays in the keyring until you reveal or copy it."
                            wrapMode: Text.Wrap
                            color: Style.surfaceVariantText
                        }
                        StyledText {
                            Layout.fillWidth: true
                            visible: root.store.previewVisible
                            text: root.store.preview
                            textFormat: Text.PlainText
                            font.family: Style.monoFontFamily
                            wrapMode: Text.WrapAnywhere
                        }
                        RowLayout {
                            visible: !root.mode && !!root.store.item
                            DButton {
                                text: root.store.previewVisible ? "Hide" : "Reveal"
                                iconName: root.store.previewVisible ? "visibility_off" : "visibility"
                                variant: "tonal"
                                enabled: root.editable
                                onClicked: root.store.previewVisible ? root.store.hideSecret() : root.store.request("reveal", {
                                    encoding: outputEncoding.currentValue
                                })
                            }
                            DButton {
                                text: root.store.copying ? "Copy active" : "Copy"
                                iconName: "content_copy"
                                enabled: root.editable && !root.store.copying
                                onClicked: root.store.copy(outputEncoding.currentValue)
                            }
                            DDropdown {
                                id: outputEncoding
                                Layout.fillWidth: true
                                dropdownWidth: width
                                currentValue: "auto"
                                options: ["Auto (text or Base64)", "Base64", "Hex"]
                                optionValues: ["auto", "base64", "hex"]
                                onValueChanged: value => {
                                    currentValue = value;
                                    root.store.hideSecret();
                                }
                                Accessible.name: "Reveal and copy encoding"
                            }
                        }
                        RowLayout {
                            visible: !root.mode && !!root.store.item
                            DButton {
                                text: "Replace secret"
                                variant: "text"
                                enabled: root.editable
                                onClicked: root.begin("replace")
                            }
                            Item {
                                Layout.fillWidth: true
                            }
                            DButton {
                                text: "Delete entry"
                                variant: "text"
                                danger: true
                                enabled: root.editable
                                onClicked: root.begin("delete-item")
                            }
                        }
                        DDropdown {
                            id: inputEncoding
                            Layout.fillWidth: true
                            dropdownWidth: width
                            visible: root.creating || root.mode === "replace"
                            text: "Secret encoding"
                            currentValue: "text"
                            options: ["UTF-8 (single line)", "Base64 (any bytes)"]
                            optionValues: ["text", "base64"]
                            onValueChanged: value => {
                                currentValue = value;
                                secretField.text = "";
                            }
                        }
                        DTextField {
                            id: secretField
                            Layout.fillWidth: true
                            visible: root.creating || root.mode === "replace"
                            labelText: "New secret"
                            echoMode: TextInput.Password
                            showPasswordToggle: true
                            maximumLength: 524288
                        }
                        StyledText {
                            Layout.fillWidth: true
                            visible: root.deleting || root.mode === "replace"
                            text: root.mode === "delete-collection" ? "This permanently deletes the keyring and all " + root.store.items.length + " entries. Type its label to confirm:\n" + root.store.collection?.label : root.mode === "replace" ? "This replaces the secret bytes. Label, attributes and content type are kept." : "This permanently deletes the selected entry. There is no undo."
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            color: Style.error
                        }
                        DTextField {
                            id: confirmation
                            Layout.fillWidth: true
                            visible: root.mode === "delete-collection"
                            placeholderText: "Type the keyring label"
                        }
                        RowLayout {
                            visible: !!root.mode
                            DButton {
                                id: cancelButton
                                text: "Cancel"
                                variant: "tonal"
                                onClicked: root.resetForm()
                            }
                            Item {
                                Layout.fillWidth: true
                            }
                            DButton {
                                text: root.deleting ? "Delete permanently" : root.mode === "replace" ? "Replace secret" : "Save"
                                danger: root.deleting || root.mode === "replace"
                                enabled: root.mode === "delete-collection" ? confirmation.text === root.store.collection?.label : root.deleting || root.mode === "replace" || labelField.text.trim() !== ""
                                onClicked: root.submit()
                            }
                        }
                    }
                }
            }
        }
        StyledText {
            Layout.fillWidth: true
            Layout.minimumHeight: implicitHeight
            text: root.store.error || root.store.status || "Ctrl+F to search  /  Esc to go back  /  No secrets stored in plugin settings"
            textFormat: Text.PlainText
            color: root.store.error ? Style.error : Style.surfaceVariantText
            wrapMode: Text.Wrap
            font.pixelSize: Style.fontSizeSmall
            Accessible.role: Accessible.AlertMessage
        }
    }
}
