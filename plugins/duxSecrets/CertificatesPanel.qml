pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import qs.Modals.FileBrowser
import qs.DCommon.Common
import qs.DCommon.Widgets

FocusScope {
    id: root

    property bool panelActive: false
    property var store: liveStore
    property string sourceFilter: "all"
    property string openId: ""
    property string exportFormat: "pem"
    readonly property var selected: store.certificates.find(entry => entry.id === openId) ?? null
    readonly property var filtered: store.certificates.filter(entry => {
        const query = search.text.toLocaleLowerCase();
        return (sourceFilter === "all" || entry.source === sourceFilter) && (entry.label + " " + entry.subject + " " + entry.issuer).toLocaleLowerCase().includes(query);
    })
    property var parentPopout: null
    signal closeRequested

    function focusSearch() {
        search.forceActiveFocus();
    }

    function resetForm() {
        password.text = "";
        confirmation.text = "";
        if (saveBrowser.item?.shouldBeVisible)
            saveBrowser.item.close();
    }

    function pickExport(format) {
        exportFormat = format;
        saveBrowser.active = true;
        saveBrowser.item.open();
    }

    function exportAs(format, target) {
        if (store.request("export", {
            source: selected.source,
            sha256: selected.sha256,
            slot: selected.slot,
            format,
            path: target,
            password: format === "p12" ? password.text : undefined
        })) {
            password.text = "";
            confirmation.text = "";
        }
    }

    onOpenIdChanged: resetForm()
    onPanelActiveChanged: {
        resetForm();
        openId = "";
        if (!panelActive) {
            search.text = "";
            sourceFilter = "all";
            openId = "";
        } else {
            Qt.callLater(focusSearch);
        }
    }
    Keys.onEscapePressed: {
        if (openId)
            openId = "";
        else
            closeRequested();
    }
    Keys.onPressed: event => {
        if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_F) {
            openId = "";
            focusSearch();
            event.accepted = true;
        }
    }

    CertificatesStore {
        id: liveStore
        active: root.panelActive && root.store === liveStore
    }
    Connections {
        target: root.store
        function onCompleted(operation) {
            root.resetForm();
        }
        function onSourcesChanged() {
            if (root.sourceFilter !== "all" && !root.store.sources.some(source => source.id === root.sourceFilter))
                root.sourceFilter = "all";
        }
        function onCertificatesChanged() {
            if (root.openId && !root.store.certificates.some(entry => entry.id === root.openId))
                root.openId = "";
        }
    }
    // DMS's own browser sits above the popout, unlike portal dialogs, and borrows its keyboard while open.
    Loader {
        id: saveBrowser
        active: false
        sourceComponent: FileBrowserSurfaceModal {
            browserTitle: "Export certificate"
            bucket: "dux-certificates"
            mode: "save"
            defaultName: (root.selected?.label ?? "certificate").replace(/[^A-Za-z0-9._-]+/g, "-") + "." + root.exportFormat
            filters: ["*." + root.exportFormat, "*"]
            parentPopout: root.parentPopout
            onAccepted: paths => root.exportAs(root.exportFormat, paths[0])
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Style.spacingM

        RowLayout {
            Layout.fillWidth: true
            visible: !root.selected
            DSearchField {
                id: search
                Layout.fillWidth: true
                placeholderText: "Search names, subjects and issuers"
                ignoreUpDownKeys: true
                keyForwardTargets: [entries]
                onTextChanged: entries.currentIndex = root.filtered.length ? 0 : -1
                onAccepted: if (entries.currentItem)
                    entries.currentItem.clicked()
            }
            DIconButton {
                iconName: "refresh"
                tooltipText: "Refresh"
                enabled: !root.store.busy
                onClicked: root.store.refresh()
            }
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            currentIndex: root.selected ? 1 : 0

            DCard {
                title: "Certificates (" + root.filtered.length + ")"
                ColumnLayout {
                    anchors.fill: parent
                    spacing: Style.spacingS
                    DDropdown {
                        Layout.fillWidth: true
                        dropdownWidth: width
                        options: ["All stores"].concat(root.store.sources.map(source => source.label + (source.error ? " (unreadable)" : "")))
                        optionValues: ["all"].concat(root.store.sources.map(source => source.id))
                        currentValue: root.sourceFilter
                        onValueChanged: value => root.sourceFilter = value
                        Accessible.name: "Certificate store"
                    }
                    DListView {
                        id: entries
                        objectName: "certificateList"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: Style.spacingXS
                        model: root.filtered
                        delegate: DListItem {
                            id: row
                            required property var modelData
                            required property int index
                            readonly property bool expired: new Date(modelData.not_after) < new Date()
                            width: ListView.view.width
                            implicitHeight: 56
                            firstInGroup: index === 0
                            lastInGroup: index === root.filtered.length - 1
                            onClicked: root.openId = modelData.id
                            Accessible.name: modelData.label
                            RowLayout {
                                anchors.fill: parent
                                anchors.margins: Style.spacingS
                                DIcon {
                                    name: row.modelData.slot ? "usb" : row.modelData.has_key ? "key" : "verified"
                                    color: row.contentColor
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 0
                                    StyledText {
                                        Layout.fillWidth: true
                                        text: row.modelData.label
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        wrapMode: Text.NoWrap
                                        color: row.contentColor
                                    }
                                    StyledText {
                                        Layout.fillWidth: true
                                        text: root.store.sourceLabel(row.modelData.source) + (row.modelData.slot ? " - slot " + row.modelData.slot : "") + "  -  " + (row.expired ? "expired " : "until ") + new Date(row.modelData.not_after).toLocaleDateString(Qt.locale(), Locale.ShortFormat)
                                        textFormat: Text.PlainText
                                        elide: Text.ElideRight
                                        wrapMode: Text.NoWrap
                                        font.pixelSize: Style.fontSizeSmall
                                        color: row.expired ? Style.error : row.supportingContentColor
                                    }
                                }
                            }
                        }
                        StyledText {
                            anchors.centerIn: parent
                            width: parent.width - Style.spacingM * 2
                            visible: root.filtered.length === 0
                            text: root.store.busy ? "Loading..." : "No matching certificates."
                            wrapMode: Text.Wrap
                            horizontalAlignment: Text.AlignHCenter
                            color: Style.surfaceVariantText
                        }
                    }
                }
            }

            DCard {
                title: "Certificate details"
                DFlickable {
                    anchors.fill: parent
                    contentWidth: width
                    contentHeight: details.implicitHeight
                    clip: true
                    ColumnLayout {
                        id: details
                        width: parent.width
                        spacing: Style.spacingS
                        enabled: !root.store.busy

                        RowLayout {
                            Layout.fillWidth: true
                            DIconButton {
                                iconName: "arrow_back"
                                tooltipText: "Back to certificates"
                                onClicked: root.openId = ""
                            }
                            StyledText {
                                Layout.fillWidth: true
                                text: root.selected?.label ?? ""
                                textFormat: Text.PlainText
                                font.pixelSize: Style.fontSizeLarge
                                font.weight: Font.DemiBold
                                wrapMode: Text.Wrap
                            }
                        }
                        Repeater {
                            model: root.selected ? [["Store", root.store.sourceLabel(root.selected.source)], ...(root.selected.slot ? [["PIV slot", root.selected.slot]] : []), ["Subject", root.selected.subject], ["Issuer", root.selected.issuer], ["Valid", new Date(root.selected.not_before).toLocaleDateString(Qt.locale(), Locale.ShortFormat) + " - " + new Date(root.selected.not_after).toLocaleDateString(Qt.locale(), Locale.ShortFormat)], ["SHA-256", root.selected.sha256], ["Private key", root.selected.key_status]] : []
                            delegate: ColumnLayout {
                                id: field
                                required property var modelData
                                Layout.fillWidth: true
                                spacing: 0
                                StyledText {
                                    text: field.modelData[0]
                                    font.pixelSize: Style.fontSizeSmall
                                    color: Style.surfaceVariantText
                                }
                                StyledText {
                                    Layout.fillWidth: true
                                    text: field.modelData[1]
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WrapAnywhere
                                    font.family: field.modelData[0] === "SHA-256" ? Style.monoFontFamily : Style.fontFamily
                                }
                            }
                        }
                        DButton {
                            Layout.fillWidth: true
                            text: "Export certificate (PEM)..."
                            iconName: "download"
                            onClicked: root.pickExport("pem")
                        }
                        StyledText {
                            Layout.fillWidth: true
                            visible: root.selected?.can_export_key ?? false
                            text: "The private key leaves its store only inside an encrypted .p12 file, protected by your passphrase."
                            wrapMode: Text.Wrap
                            color: Style.surfaceVariantText
                        }
                        DTextField {
                            id: password
                            objectName: "certificatePassword"
                            Layout.fillWidth: true
                            visible: root.selected?.can_export_key ?? false
                            labelText: "Passphrase (at least 12 characters)"
                            echoMode: TextInput.Password
                            maximumLength: 1024
                        }
                        DTextField {
                            id: confirmation
                            objectName: "certificateConfirmation"
                            Layout.fillWidth: true
                            visible: root.selected?.can_export_key ?? false
                            labelText: "Repeat passphrase"
                            echoMode: TextInput.Password
                            maximumLength: 1024
                        }
                        DButton {
                            Layout.fillWidth: true
                            objectName: "certificateKeyExport"
                            visible: root.selected?.can_export_key ?? false
                            text: "Export with private key (.p12)..."
                            iconName: "key"
                            enabled: password.text.length >= 12 && password.text === confirmation.text
                            onClicked: root.pickExport("p12")
                        }
                    }
                }
            }
        }
        StyledText {
            Layout.fillWidth: true
            Layout.minimumHeight: implicitHeight
            text: root.store.error || root.store.discoveryError || root.store.status || "Read-only view of system, browser, file and YubiKey PIV certificates."
            textFormat: Text.PlainText
            color: root.store.error ? Style.error : Style.surfaceVariantText
            wrapMode: Text.Wrap
            font.pixelSize: Style.fontSizeSmall
            Accessible.role: Accessible.AlertMessage
        }
    }
}
