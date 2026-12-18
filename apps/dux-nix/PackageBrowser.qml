import QtQuick
import QtQuick.Layouts
import qs.DCommon.Common
import qs.DCommon.Widgets

ColumnLayout {
    id: browser
    required property var dashboard
    objectName: "packagesSection"
    property int mode: 0
    property string category: "Featured"
    property int limit: 40
    property var results: []
    property int matchCount: 0
    property int requestId: 0
    property bool searching: false
    property real returnY: 0
    function rememberPosition() { returnY = appScroll.contentY; }
    function restorePosition() {
        Qt.callLater(() => {
            appScroll.contentY = Math.max(0, Math.min(returnY, appScroll.contentHeight - appScroll.height));
            packageSearch.forceActiveFocus();
        });
    }
    onModeChanged: requestSearch(true, false)
    onCategoryChanged: requestSearch(true, false)
    spacing: Style.spacingS

    function requestSearch(resetLimit, newIndex) {
        if (!dashboard || !searchWorker.ready) return;
        if (resetLimit) {
            limit = 40;
            appScroll.cancelFlick();
            appScroll.contentY = 0;
        }
        searching = true;
        const request = {id: ++requestId, query: dashboard.packageQuery, mode: mode,
            category: category, limit: limit, pending: dashboard.pendingPackages.map(p => p.attribute)};
        if (newIndex) request.packages = dashboard.packageIndex;
        searchWorker.sendMessage(request);
    }
    WorkerScript {
        id: searchWorker
        source: "SearchWorker.mjs"
        onReadyChanged: if (ready) browser.requestSearch(true, true)
        onMessage: message => {
            if (message.id !== browser.requestId) return;
            browser.results = message.results;
            browser.matchCount = message.count;
            browser.searching = false;
        }
    }
    Component.onCompleted: requestSearch(true, true)
    Connections {
        target: dashboard
        function onPackageIndexChanged() { browser.requestSearch(true, true); }
        function onPackageQueryChanged() { browser.requestSearch(true, false); }
        function onPendingPackagesChanged() { if (browser.mode === 2) browser.requestSearch(false, false); }
    }
    function search(query) {
        searchDelay.stop();
        dashboard.packageQuery = query.trim();
    }
    Timer {
        id: searchDelay
        interval: 150
        onTriggered: browser.search(packageSearch.text)
    }
    RowLayout {
        Layout.fillWidth: true
        DFilterChips {
            objectName: "packageViews"
            Layout.fillWidth: true
            showCounts: false
            model: ["Browse", "Installed", "Pending (" + dashboard.pendingPackages.length + ")"]
            currentIndex: browser.mode
            onSelectionChanged: index => { browser.mode = index; browser.category = "Featured"; }
        }
        DIconButton {
            objectName: "refreshCatalogueButton"
            iconName: "refresh"
            Accessible.name: "Refresh app catalogue"
            enabled: !dashboard.catalogueBusy && !dashboard.busy
            onClicked: dashboard.refreshCatalogue()
        }
    }
    DTextField {
        id: packageSearch
        objectName: "packageSearchField"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        placeholderText: "Search apps and packages..."
        Accessible.name: "Search apps and packages"
        maximumLength: 80
        leftIconName: "search"
        showClearButton: true
        onCleared: forceActiveFocus()
        Keys.onEscapePressed: clear()
        onTextChanged: {
            if (text.trim().length < 2) browser.search(text);
            else searchDelay.restart();
        }
        enabled: !dashboard.busy
        onAccepted: browser.search(text)
    }
    RowLayout {
        Layout.fillWidth: true
        visible: dashboard.catalogueBusy || !!dashboard.catalogueError
        DSpinner {
            objectName: "packageSearchSpinner"
            size: Style.iconSize
            visible: dashboard.catalogueBusy
            running: visible && Style.currentAnimationSpeed !== Style.AnimationSpeed.None
            Accessible.role: Accessible.StaticText
            Accessible.name: "Refreshing app catalogue"
        }
        StyledText {
            objectName: "catalogueStatus"
            Layout.fillWidth: true
            text: dashboard.catalogueBusy ? (dashboard.packageIndex.length ? "Refreshing catalogue. You can keep browsing."
                : "Preparing the app catalogue. The first refresh can take a little while...")
                : "Couldn't refresh the catalogue. " + (dashboard.packageIndex.length ? "Showing the previous snapshot. " : "")
                    + "Try Refresh. Details are in Diagnostics."
            wrapMode: Text.Wrap
        }
    }
    StyledText {
        Layout.fillWidth: true
        visible: browser.mode === 1 && !!dashboard.catalogueNotice
        text: dashboard.catalogueNotice
        wrapMode: Text.Wrap
        color: Style.surfaceVariantText
        font.pixelSize: Style.fontSizeSmall
    }
    RowLayout {
        Layout.fillWidth: true
        Layout.fillHeight: true
        spacing: Style.spacingL
        DFlickable {
            id: categoriesScroll
            objectName: "categoryScroll"
            Layout.preferredWidth: Style.fontSizeMedium * 10
            Layout.maximumWidth: Style.fontSizeMedium * 10
            Layout.fillHeight: true
            visible: browser.mode !== 2
            contentHeight: categoryColumn.implicitHeight
            clip: true
            ColumnLayout {
                id: categoryColumn
                objectName: "packageCategories"
                width: parent.width
                spacing: Style.spacingXS
                Repeater {
                    model: ["Featured", "Internet", "Photo & video", "Music & audio", "Productivity", "Communication", "Development", "Utilities", "Games"]
                        .concat(browser.mode === 1 ? ["Command-line tools"] : [])
                    DButton {
                        required property string modelData
                        objectName: "packageCategory"
                        Layout.fillWidth: true
                        text: modelData === "Featured" && browser.mode === 1 ? "All apps"
                            : modelData === "Command-line tools" ? "Tools" : modelData
                        variant: browser.category === modelData ? "tonal" : "text"
                        textColor: browser.category === modelData ? Style.onSecondaryContainer : Style.surfaceText
                        Accessible.role: Accessible.RadioButton
                        Accessible.checked: browser.category === modelData
                        onActiveFocusChanged: if (activeFocus) categoriesScroll.revealRange(y, y + height)
                        onClicked: browser.category = modelData
                    }
                }
            }
        }
        DFlickable {
            id: appScroll
            objectName: "appListScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentHeight: resultsColumn.implicitHeight
            clip: true
            ColumnLayout {
                id: resultsColumn
                width: appScroll.width
                spacing: Style.spacingS
                StyledText {
                    objectName: "catalogueHeading"
                    Layout.fillWidth: true
                    text: dashboard.packageQuery.length >= 2 ? "Search results (" + browser.matchCount + ")"
                        : browser.mode === 1 ? (browser.category === "Command-line tools" ? "Installed tools" : "Installed apps")
                        : browser.mode === 2 ? "Pending changes"
                        : browser.category === "Featured" ? "Discover something useful" : browser.category
                    font.weight: Style.fontWeightMedium
                    wrapMode: Text.Wrap
                }
                ColumnLayout {
                    objectName: "packageResultsTable"
                    Layout.fillWidth: true
                    spacing: 0
                    Repeater {
                        model: browser.limit
                        Rectangle {
                            id: packageResult
                            required property int index
                            readonly property var modelData: browser.results[index] || {attribute: "", description: ""}
                            readonly property var choice: dashboard.packageChoice(modelData)
                            readonly property bool declared: choice.declared
                            readonly property var pending: choice.pending
                            readonly property string configuration: (modelData.owners || []).length ? modelData.owners.join(", ")
                                : declared ? "editable" : modelData.configuredElsewhere ? "Unknown"
                                : modelData.installed ? "Not in current configuration" : "Not configured"
                            objectName: "packageResult"
                            visible: index < browser.results.length
                            Layout.fillWidth: true
                            implicitHeight: Math.max(row.implicitHeight, Style.iconSize * 2) + Style.spacingM * 2
                            color: pending ? Style.withAlpha(Style.primary, 0.14)
                                : rowMouse.containsMouse || activeFocus ? Style.surfaceContainerHigh : Style.surfaceContainerLow
                            activeFocusOnTab: true
                            Accessible.role: Accessible.ListItem
                            Accessible.name: (modelData.displayName || modelData.attribute) + ", " + configuration
                            function reveal() {
                                const top = mapToItem(resultsColumn, 0, 0).y;
                                appScroll.revealRange(top, top + height);
                            }
                            onActiveFocusChanged: if (activeFocus) reveal()
                            Keys.onReturnPressed: dashboard.showPackage(modelData)
                            Keys.onSpacePressed: dashboard.showPackage(modelData)
                            MouseArea {
                                id: rowMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: dashboard.showPackage(packageResult.modelData)
                            }
                            RowLayout {
                                id: row
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.verticalCenter: parent.verticalCenter
                                anchors.margins: Style.spacingM
                                spacing: Style.spacingM
                                AppIconRenderer {
                                    objectName: "packageIcon"
                                    Layout.preferredWidth: Style.iconSize * 2
                                    Layout.preferredHeight: Style.iconSize * 2
                                    iconSize: Style.iconSize * 2
                                    iconValue: packageResult.modelData.icon || "material:apps"
                                    fallbackText: (packageResult.modelData.displayName || packageResult.modelData.attribute).slice(0, 1).toUpperCase()
                                }
                                ColumnLayout {
                                    objectName: "packageResultApplication"
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    spacing: Style.spacingXS
                                    RowLayout {
                                        Layout.fillWidth: true
                                        StyledText {
                                            objectName: "packageDisplayName"
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: packageResult.modelData.displayName || packageResult.modelData.attribute
                                            textFormat: Text.PlainText
                                            font.weight: Style.fontWeightMedium
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideRight
                                        }
                                        StyledText {
                                            Layout.maximumWidth: parent.width * 0.4
                                            text: packageResult.modelData.installedVersion || packageResult.modelData.version || ""
                                            textFormat: Text.PlainText
                                            color: Style.surfaceVariantText
                                            font.pixelSize: Style.fontSizeSmall
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideRight
                                        }
                                    }
                                    StyledText {
                                        objectName: "packageDescription"
                                        Layout.fillWidth: true
                                        text: packageResult.modelData.description
                                        textFormat: Text.PlainText
                                        wrapMode: Text.NoWrap
                                        elide: Text.ElideRight
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        StyledText {
                                            objectName: "packagePendingStatus"
                                            visible: !!packageResult.pending
                                            text: ["package-add", "source-package-add", "program-enable"].includes(packageResult.pending?.action) ? "Will install" : "Will remove"
                                            font.pixelSize: Style.fontSizeSmall
                                            color: Style.primary
                                        }
                                        StyledText {
                                            objectName: "packageResultConfiguration"
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: (packageResult.pending ? "- " : "") + packageResult.configuration
                                                + (packageResult.modelData.installed ? " - Installed"
                                                    : packageResult.declared && packageResult.modelData.sourceProfiles?.[dashboard.state.profile] === false ? " - On another laptop" : "")
                                            textFormat: Text.PlainText
                                            font.pixelSize: Style.fontSizeSmall
                                            color: Style.surfaceVariantText
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideRight
                                        }
                                    }
                                }
                                DIconButton {
                                    objectName: "packageDetailsButton"
                                    iconName: "info"
                                    enabled: !dashboard.busy
                                    Accessible.name: "Details for " + (packageResult.modelData.displayName || packageResult.modelData.attribute)
                                    onActiveFocusChanged: if (activeFocus) packageResult.reveal()
                                    onClicked: dashboard.showPackage(packageResult.modelData)
                                }
                                DButton {
                                    objectName: "packageResultAction"
                                    text: packageResult.choice.text
                                    enabled: packageResult.choice.enabled
                                    variant: packageResult.pending || packageResult.declared ? "tonal" : "filled"
                                    danger: packageResult.declared && !packageResult.pending
                                    Accessible.name: text + " " + (packageResult.modelData.displayName || packageResult.modelData.attribute)
                                    onActiveFocusChanged: if (activeFocus) packageResult.reveal()
                                    onClicked: dashboard.editPackage(packageResult.choice.action, packageResult.choice.attribute)
                                }
                            }
                            Rectangle {
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.bottom: parent.bottom
                                height: 1
                                color: Style.outlineVariant
                            }
                        }
                    }
                }
                StyledText {
                    objectName: "packageSearchSummary"
                    Layout.fillWidth: true
                    visible: !browser.searching && !browser.matchCount && !dashboard.catalogueBusy && dashboard.packageIndex.length > 0
                    text: browser.mode === 2 ? "No pending changes. Choose apps to install or remove."
                        : dashboard.packageQuery.length >= 2 ? "No matching apps or packages found."
                        : browser.mode === 1 ? "No installed apps in this category." : "No featured apps in this category."
                    wrapMode: Text.Wrap
                }
                DButton {
                    objectName: "morePackagesButton"
                    visible: browser.matchCount > browser.limit
                    text: "Show more"
                    variant: "text"
                    onClicked: { browser.limit += 40; browser.requestSearch(false, false); }
                }
            }
        }
    }
}
