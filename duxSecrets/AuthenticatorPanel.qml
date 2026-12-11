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
    property string mode: ""
    property var selected: null
    property int pick: 0
    readonly property var filteredAccounts: store.accounts.filter(entry => (entry.issuer + " " + entry.name).toLocaleLowerCase().includes(search.text.toLocaleLowerCase()))
    property var parentPopout: null
    signal closeRequested

    // DMS row tooltips render AutoText, and names come from imported QR codes, so escape them as rich text.
    function plainTooltip(text) {
        return "<span>" + text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;") + "</span>";
    }

    function focusSearch() {
        search.forceActiveFocus();
    }

    function resetForm() {
        mode = "";
        selected = null;
        uri.text = "";
        uri.passwordVisible = false;
        password.text = "";
        password.passwordVisible = false;
        confirmation.text = "";
        issuerField.text = "";
        nameField.text = "";
        secretField.text = "";
        secretField.passwordVisible = false;
        for (const browser of [images.item, backup.item])
            if (browser?.shouldBeVisible)
                browser.close();
    }

    function browse(loader) {
        loader.active = true;
        loader.item.open();
    }

    function begin(value, entry = null) {
        resetForm();
        selected = entry;
        mode = value;
        if (value === "edit") {
            issuerField.text = entry.issuer;
            nameField.text = entry.name;
            typeField.currentValue = entry.type;
            algorithmField.currentValue = entry.algorithm;
            digitsField.currentValue = String(entry.digits);
            periodField.text = String(entry.period);
            counterField.text = entry.counter;
        }
    }

    // Backups pick their file last: without one, open the browser, which calls back with the path.
    function submit(target = "") {
        let values = {};
        let operation = "";
        if (mode === "delete") {
            operation = "delete";
            values = {
                id: selected.id,
                expected_counter: selected.counter
            };
        } else if (mode === "edit") {
            operation = "edit";
            values = {
                id: selected.id,
                expected_counter: selected.counter,
                issuer: issuerField.text.trim(),
                name: nameField.text.trim(),
                type: typeField.currentValue,
                algorithm: algorithmField.currentValue,
                digits: Number(digitsField.currentValue),
                period: Number(periodField.text),
                counter: counterField.text.trim(),
                secret: secretField.text
            };
        } else if (mode === "import") {
            operation = "import_uri";
            values = {
                uri: uri.text
            };
        } else {
            if (!target) {
                browse(backup);
                return;
            }
            operation = mode === "export" ? "export" : "import_backup";
            values = {
                path: target,
                password: password.text
            };
        }
        if (store.request(operation, values)) {
            secretField.text = "";
            uri.text = "";
            password.text = "";
            confirmation.text = "";
        }
    }

    onPanelActiveChanged: {
        if (!panelActive) {
            resetForm();
            search.text = "";
        } else {
            Qt.callLater(focusSearch);
        }
    }
    Keys.onEscapePressed: {
        if (store.busy)
            store.cancel();
        else if (mode)
            resetForm();
        else
            closeRequested();
    }
    Keys.onPressed: event => {
        if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_F) {
            search.forceActiveFocus();
            event.accepted = true;
        }
    }

    AuthenticatorStore {
        id: liveStore
        active: root.panelActive && root.store === liveStore
    }
    Connections {
        target: root.store
        function onCompleted(operation) {
            root.resetForm();
        }
    }
    // DMS's own browser sits above the popout, unlike portal dialogs, and borrows its keyboard while open.
    Loader {
        id: images
        active: false
        sourceComponent: FileBrowserSurfaceModal {
            browserTitle: "Select QR images or a text file of otpauth:// URIs"
            bucket: "dux-authenticator"
            multiple: true
            filters: ["*.png", "*.jpg", "*.jpeg", "*.webp", "*.txt"]
            parentPopout: root.parentPopout
            onAccepted: paths => {
                if (root.panelActive)
                    root.store.request("import_images", {
                        paths
                    });
            }
        }
    }
    Loader {
        id: backup
        active: false
        sourceComponent: FileBrowserSurfaceModal {
            browserTitle: root.mode === "export" ? "Save encrypted Aegis backup" : "Open encrypted Aegis backup"
            bucket: "dux-authenticator"
            mode: root.mode === "export" ? "save" : "open"
            defaultName: "aegis-backup.json"
            filters: ["*.json", "*"]
            parentPopout: root.parentPopout
            onAccepted: paths => root.submit(paths[0])
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Style.spacingM
        RowLayout {
            Layout.fillWidth: true
            DSearchField {
                id: search
                Layout.fillWidth: true
                placeholderText: "Search accounts"
                ignoreUpDownKeys: true
                keyForwardTargets: [picker]
                onTextChanged: root.pick = 0
                onAccepted: if (root.filteredAccounts[root.pick])
                    root.store.copy(root.filteredAccounts[root.pick])
            }
            Item {
                id: picker
                Keys.onUpPressed: root.pick = Math.max(0, root.pick - 1)
                Keys.onDownPressed: root.pick = Math.min(root.filteredAccounts.length - 1, root.pick + 1)
            }
            DIconButton {
                iconName: "qr_code_scanner"
                tooltipText: "Import / Add"
                enabled: !root.store.busy
                onClicked: root.begin("import")
            }
            DIconButton {
                iconName: "download"
                tooltipText: "Encrypted backup"
                enabled: !root.store.busy && root.store.accounts.length > 0
                onClicked: root.begin("export")
            }
            DIconButton {
                iconName: "refresh"
                tooltipText: "Refresh codes and cameras"
                enabled: !root.store.busy
                onClicked: root.store.refresh()
            }
        }
        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.minimumHeight: 0
            spacing: Style.spacingM
            DCard {
                Layout.fillWidth: true
                Layout.fillHeight: true
                visible: root.mode === "" || root.width >= 900
                title: "Accounts"
                DFlickable {
                    id: accountsView
                    anchors.fill: parent
                    contentWidth: width
                    contentHeight: accounts.implicitHeight
                    clip: true
                    DReorderList {
                        id: accounts
                        objectName: "authAccounts"
                        flickable: accountsView
                        spacing: Style.spacingXS
                        model: root.filteredAccounts
                        enabled: !root.store.busy
                        onReordered: indices => root.store.reorder(indices.map(index => root.filteredAccounts[index].id))
                        delegate: DListItem {
                            id: accountRow
                            required property var modelData
                            required property int index
                            readonly property bool timed: modelData.type === "totp"
                            readonly property real remaining: Math.max(0, (modelData.expires - root.store.now) / 1000)
                            readonly property bool current: root.store.fresh && (!timed || remaining > 0 && remaining <= modelData.period)
                            readonly property bool dragging: accounts.draggingIndex === index
                            implicitHeight: rowContent.implicitHeight + Style.spacingS * 2
                            z: dragging ? 100 : 0
                            isSelected: dragging || search.activeFocus && index === root.pick
                            firstInGroup: index === 0
                            lastInGroup: index === root.filteredAccounts.length - 1
                            onClicked: if (current)
                                root.store.copy(modelData)
                            Accessible.name: modelData.issuer + " " + modelData.name + ", copy code"
                            // Full names only when the row had to cut them.
                            tooltipText: issuerText.truncated || nameText.truncated ? root.plainTooltip(modelData.issuer ? modelData.issuer + " (" + modelData.name + ")" : modelData.name) : ""
                            function focusHandle(reason) {
                                handle.forceActiveFocus(reason);
                            }
                            RowLayout {
                                id: rowContent
                                anchors.fill: parent
                                anchors.margins: Style.spacingS
                                spacing: Style.spacingS
                                // Reordering a filtered list would be ambiguous, so the handle only shows for the full list.
                                DDragHandle {
                                    id: handle
                                    visible: !search.text
                                    coordinateItem: accounts
                                    label: accountRow.modelData.issuer || accountRow.modelData.name
                                    enabled: accounts.count > 1
                                    dragging: accountRow.dragging
                                    canMoveUp: accountRow.index > 0
                                    canMoveDown: accountRow.index < accounts.count - 1
                                    onStarted: position => accounts.begin(accountRow.index, position)
                                    onMoved: position => accounts.dragTo(position)
                                    onFinished: accounts.finish()
                                    onDragCanceled: accounts.cancel()
                                    onMoveRequested: delta => accounts.move(accountRow.index, delta)
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 0
                                    RowLayout {
                                        Layout.fillWidth: true
                                        StyledText {
                                            id: issuerText
                                            Layout.maximumWidth: parent.width * 0.6
                                            text: accountRow.modelData.issuer || accountRow.modelData.name
                                            textFormat: Text.PlainText
                                            elide: Text.ElideRight
                                            wrapMode: Text.NoWrap
                                            font.weight: Font.DemiBold
                                        }
                                        StyledText {
                                            id: nameText
                                            Layout.fillWidth: true
                                            visible: !!accountRow.modelData.issuer
                                            text: accountRow.modelData.name
                                            textFormat: Text.PlainText
                                            elide: Text.ElideRight
                                            wrapMode: Text.NoWrap
                                            font.pixelSize: Style.fontSizeSmall
                                            color: Style.surfaceVariantText
                                        }
                                    }
                                    StyledText {
                                        text: accountRow.current ? accountRow.modelData.code.slice(0, accountRow.modelData.digits / 2) + " " + accountRow.modelData.code.slice(accountRow.modelData.digits / 2) : "..."
                                        font.family: Style.monoFontFamily
                                        font.pixelSize: 22
                                        color: Style.primary
                                    }
                                }
                                DRingGauge {
                                    Layout.preferredWidth: 36
                                    Layout.preferredHeight: 36
                                    value: accountRow.timed && accountRow.current ? accountRow.remaining / accountRow.modelData.period : -1
                                    animated: false
                                    ringColor: accountRow.remaining <= 5 ? Style.error : Style.primary
                                    StyledText {
                                        anchors.centerIn: parent
                                        text: accountRow.timed ? (accountRow.current ? Math.ceil(accountRow.remaining) + "s" : "...") : "HOTP"
                                        font.pixelSize: Style.fontSizeSmall
                                    }
                                }
                                DIconButton {
                                    visible: !accountRow.timed
                                    iconName: "skip_next"
                                    tooltipText: "Advance HOTP counter (currently " + accountRow.modelData.counter + ")"
                                    onClicked: root.store.request("next", {
                                        id: accountRow.modelData.id,
                                        expected_counter: accountRow.modelData.counter
                                    })
                                }
                                DIconButton {
                                    iconName: "edit"
                                    tooltipText: "Edit or remove account"
                                    onClicked: root.begin("edit", accountRow.modelData)
                                }
                            }
                        }
                    }
                }
                ColumnLayout {
                    anchors.centerIn: parent
                    width: parent.width - Style.spacingL * 2
                    visible: root.filteredAccounts.length === 0
                    StyledText {
                        Layout.fillWidth: true
                        text: root.store.locked ? "Unlock your keyring to see the codes." : root.store.watchError ? "Codes unavailable." : search.text ? "No matching accounts." : "Bring your codes home"
                        font.pixelSize: Style.fontSizeLarge
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                    }
                    StyledText {
                        Layout.fillWidth: true
                        text: "Import Google Authenticator QR codes or an encrypted Aegis backup. Seeds stay in your system keyring."
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.Wrap
                        color: Style.surfaceVariantText
                    }
                    DButton {
                        Layout.alignment: Qt.AlignHCenter
                        visible: root.store.locked
                        text: "Unlock keyring"
                        enabled: !root.store.busy
                        onClicked: root.store.request("unlock")
                    }
                }
            }
            DCard {
                Layout.preferredWidth: Math.min(360, root.width * 0.46)
                Layout.fillWidth: root.width < 900
                Layout.fillHeight: true
                visible: root.mode !== ""
                title: root.mode === "import" ? "Add accounts" : root.mode === "edit" ? "Edit account" : root.mode === "delete" ? "Remove account" : root.mode === "export" ? "Encrypted backup" : "Restore backup"
                DFlickable {
                    anchors.fill: parent
                    contentWidth: width
                    contentHeight: form.implicitHeight
                    clip: true
                    ColumnLayout {
                        id: form
                        width: parent.width
                        spacing: Style.spacingM
                        StyledText {
                            Layout.fillWidth: true
                            text: root.mode === "import" ? "In Google Authenticator, choose Transfer accounts > Export accounts. Scan every QR, or select all QR images together. A text file with one otpauth:// URI per line works too. Nothing is imported until the batch is complete." : root.mode === "delete" ? "Remove " + (root.selected?.issuer ?? "") + " " + (root.selected?.name ?? "") + "? Keep a working copy or encrypted backup first. There is no undo." : "Aegis-compatible, encrypted with your passphrase. Keep it somewhere safe. Existing accounts are kept on restore."
                            textFormat: Text.PlainText
                            wrapMode: Text.Wrap
                            visible: root.mode !== "edit"
                            color: root.mode === "delete" ? Style.error : Style.surfaceVariantText
                        }
                        DTextField {
                            id: issuerField
                            objectName: "authIssuer"
                            Layout.fillWidth: true
                            visible: root.mode === "edit"
                            labelText: "Issuer"
                            maximumLength: 1024
                            enabled: !root.store.busy
                        }
                        DTextField {
                            id: nameField
                            objectName: "authName"
                            Layout.fillWidth: true
                            visible: root.mode === "edit"
                            labelText: "Account name"
                            maximumLength: 1024
                            enabled: !root.store.busy
                        }
                        DDropdown {
                            id: typeField
                            Layout.fillWidth: true
                            dropdownWidth: width
                            visible: root.mode === "edit"
                            text: "Type"
                            options: ["Time-based (TOTP)", "Counter-based (HOTP)"]
                            optionValues: ["totp", "hotp"]
                            onValueChanged: value => currentValue = value
                        }
                        DDropdown {
                            id: algorithmField
                            Layout.fillWidth: true
                            dropdownWidth: width
                            visible: root.mode === "edit"
                            text: "Algorithm"
                            options: ["SHA-1", "SHA-256", "SHA-512"]
                            optionValues: ["SHA1", "SHA256", "SHA512"]
                            onValueChanged: value => currentValue = value
                        }
                        DDropdown {
                            id: digitsField
                            Layout.fillWidth: true
                            dropdownWidth: width
                            visible: root.mode === "edit"
                            text: "Digits"
                            options: ["6", "8"]
                            optionValues: ["6", "8"]
                            onValueChanged: value => currentValue = value
                        }
                        DTextField {
                            id: periodField
                            objectName: "authPeriod"
                            Layout.fillWidth: true
                            visible: root.mode === "edit" && typeField.currentValue === "totp"
                            labelText: "Period (seconds)"
                            maximumLength: 5
                            enabled: !root.store.busy
                        }
                        DTextField {
                            id: counterField
                            objectName: "authCounter"
                            Layout.fillWidth: true
                            visible: root.mode === "edit" && typeField.currentValue === "hotp"
                            labelText: "Counter"
                            maximumLength: 20
                            enabled: !root.store.busy
                        }
                        DTextField {
                            id: secretField
                            objectName: "authSecret"
                            Layout.fillWidth: true
                            visible: root.mode === "edit"
                            labelText: "New secret (Base32, empty keeps the current one)"
                            echoMode: TextInput.Password
                            showPasswordToggle: true
                            maximumLength: 2048
                            enabled: !root.store.busy
                        }
                        DButton {
                            text: "Remove account"
                            variant: "text"
                            danger: true
                            visible: root.mode === "edit"
                            enabled: !root.store.busy
                            onClicked: root.begin("delete", root.selected)
                        }
                        DButton {
                            text: "Choose QR images or text file"
                            visible: root.mode === "import"
                            enabled: !root.store.busy
                            onClicked: root.browse(images)
                        }
                        DDropdown {
                            id: camera
                            Layout.fillWidth: true
                            dropdownWidth: width
                            visible: root.mode === "import"
                            options: root.store.devices.map(device => device.label)
                            optionValues: root.store.devices.map(device => device.path)
                            currentValue: root.store.devices[0]?.path ?? ""
                            emptyText: "No camera detected"
                            enabled: !root.store.busy
                            onValueChanged: value => currentValue = value
                            Accessible.name: "Camera"
                        }
                        DButton {
                            text: "Scan with camera"
                            iconName: "videocam"
                            visible: root.mode === "import"
                            enabled: !root.store.busy && camera.currentValue !== ""
                            onClicked: root.store.request("scan_camera", {
                                device: camera.currentValue
                            })
                        }
                        DTextField {
                            id: uri
                            objectName: "authUri"
                            Layout.fillWidth: true
                            visible: root.mode === "import"
                            labelText: "Or paste an otpauth:// URI"
                            echoMode: TextInput.Password
                            maximumLength: 65536
                            enabled: !root.store.busy
                            onAccepted: if (text)
                                root.submit()
                        }
                        DButton {
                            text: "Restore encrypted backup"
                            variant: "tonal"
                            visible: root.mode === "import"
                            enabled: !root.store.busy
                            onClicked: root.begin("restore")
                        }
                        DTextField {
                            id: password
                            objectName: "authPassword"
                            Layout.fillWidth: true
                            visible: root.mode === "export" || root.mode === "restore"
                            labelText: root.mode === "export" ? "Passphrase (at least 12 characters)" : "Backup passphrase"
                            echoMode: TextInput.Password
                            maximumLength: 1024
                            enabled: !root.store.busy
                        }
                        DTextField {
                            id: confirmation
                            objectName: "authConfirmation"
                            Layout.fillWidth: true
                            visible: root.mode === "export"
                            labelText: "Repeat passphrase"
                            echoMode: TextInput.Password
                            maximumLength: 1024
                            enabled: !root.store.busy
                        }
                        DButton {
                            Layout.fillWidth: true
                            text: root.store.busy ? "Cancel operation" : "Cancel"
                            variant: "tonal"
                            onClicked: root.store.busy ? root.store.cancel() : root.resetForm()
                        }
                        DButton {
                            Layout.fillWidth: true
                            text: root.mode === "delete" ? "Remove permanently" : root.mode === "edit" ? "Save" : root.mode === "export" ? "Save encrypted backup..." : "Choose backup and import"
                            danger: root.mode === "delete"
                            enabled: !root.store.busy && (root.mode === "delete" || root.mode === "edit" && (issuerField.text.trim() || nameField.text.trim()) !== "" && /^[0-9]+$/.test(periodField.text) && /^[0-9]+$/.test(counterField.text.trim()) || root.mode === "import" && uri.text.length > 0 || root.mode === "restore" && password.text.length > 0 || root.mode === "export" && password.text.length >= 12 && password.text === confirmation.text)
                            onClicked: root.submit()
                        }
                    }
                }
            }
        }
        StyledText {
            Layout.fillWidth: true
            text: root.store.error || root.store.watchError || root.store.status || "Codes follow your system clock. Keep it synchronised. Click a code to copy."
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: root.store.error || root.store.watchError ? Style.error : Style.surfaceVariantText
            font.pixelSize: Style.fontSizeSmall
            Accessible.role: Accessible.AlertMessage
        }
    }
}
