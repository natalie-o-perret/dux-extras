import QtQuick
import QtQuick.Layouts
import qs.DCommon.Common
import qs.DCommon.Widgets

DFlickable {
    id: details
    required property var dashboard
    property alias technicalContent: technicalColumn.data
    property alias technicalExpanded: technical.expanded
    readonly property var app: dashboard.selectedPackage
    readonly property var choice: dashboard.packageChoice(app)
    objectName: "packageDetailsPage"
    contentHeight: content.implicitHeight + Style.spacingL * 2
    clip: true

    function reset() {
        technical.expanded = false;
        cancelFlick();
        contentY = 0;
    }
    ColumnLayout {
        id: content
        width: Math.min(details.width, Style.fontSizeMedium * 56)
        x: Math.max(0, (details.width - width) / 2)
        spacing: Style.spacingL
        RowLayout {
            Layout.alignment: Qt.AlignHCenter
            Layout.fillWidth: false
            Layout.preferredWidth: Math.min(content.width, Style.fontSizeMedium * 34)
            Layout.maximumWidth: Math.min(content.width, Style.fontSizeMedium * 34)
            Layout.topMargin: Style.spacingL
            spacing: Style.spacingL
            AppIconRenderer {
                objectName: "packageDetailsIcon"
                Layout.preferredWidth: Style.iconSize * 3
                Layout.preferredHeight: Style.iconSize * 3
                iconSize: Style.iconSize * 3
                iconValue: details.app?.icon || "material:apps"
                fallbackText: (details.app?.displayName || details.app?.attribute || "A").slice(0, 1).toUpperCase()
            }
            ColumnLayout {
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                spacing: Style.spacingS
                StyledText {
                    objectName: "packageDetailsTitle"
                    Layout.fillWidth: true
                    text: details.app?.displayName || details.app?.attribute || ""
                    textFormat: Text.PlainText
                    font.pixelSize: Style.fontSizeLarge
                    font.weight: Style.fontWeightMedium
                    wrapMode: Text.Wrap
                }
                StyledText {
                    Layout.fillWidth: true
                    text: details.app?.installedVersion || details.app?.version || ""
                    textFormat: Text.PlainText
                    color: Style.surfaceVariantText
                    wrapMode: Text.Wrap
                }
                StyledText {
                    Layout.fillWidth: true
                    text: details.app?.description || ""
                    textFormat: Text.PlainText
                    wrapMode: Text.Wrap
                }
            }
        }
        DButton {
            objectName: "packageDetailsAction"
            Layout.alignment: Qt.AlignHCenter
            text: details.choice.text
            enabled: details.choice.enabled
            busy: dashboard.busy || (!!details.app?.editAttribute && dashboard.catalogueBusy)
            danger: details.choice.declared && !details.choice.pending
            onClicked: dashboard.editPackage(details.choice.action, details.choice.attribute)
        }
        StyledText {
            objectName: "packageManagedNotice"
            Layout.fillWidth: true
            visible: !!details.app?.removalReason || (!(details.app?.editOption || details.app?.editSource) && !details.choice.declared && !!(details.app?.installed || details.app?.configuredElsewhere))
            text: details.app?.removalReason ? dashboard.html(details.app.removalReason)
                : "This app is managed by Nix, but this editor can't change the setting that enables it."
            textFormat: Text.RichText
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            color: Style.surfaceVariantText
        }
        StyledText {
            objectName: "packageConfigurationSource"
            Layout.fillWidth: true
            visible: (details.app?.configurationSources || details.app?.owners || []).length > 0
            text: "Configuration: " + (details.app?.configurationSources || details.app?.owners || []).map(source => dashboard.code(source)).join(", ") + "."
            textFormat: Text.RichText
            horizontalAlignment: Text.AlignHCenter
            wrapMode: Text.Wrap
            color: Style.surfaceVariantText
        }
        StyledText {
            objectName: "programChangeNotice"
            Layout.fillWidth: true
            visible: !!(details.app?.editOption || details.app?.editSource)
            text: details.choice.declared
                ? "Your personal data and saved settings are kept. Related launchers and integrations are handled automatically."
                : "Your saved settings and integrations will be restored."
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        StyledText {
            objectName: "packageProfileNotice"
            Layout.fillWidth: true
            visible: details.choice.declared && details.app?.sourceProfiles?.[dashboard.state.profile] === false
            text: "Configured for another laptop. Your change keeps the existing laptop-specific rules."
            wrapMode: Text.Wrap
        }
        StyledText {
            Layout.fillWidth: true
            visible: !!(details.app?.editOption || details.app?.editSource) && !details.choice.declared
            text: "Showing the module's last known package details. Enable it again to inspect its current derivation."
            wrapMode: Text.Wrap
        }
        StyledText {
            Layout.fillWidth: true
            visible: !!details.app?.editAttribute && !!dashboard.catalogueError
            text: "The current app configuration couldn't be verified. Go back and refresh the catalogue before changing it."
            wrapMode: Text.Wrap
        }
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Style.outlineVariant
        }
        StyledText {
            Layout.fillWidth: true
            text: "Details"
            font.weight: Style.fontWeightMedium
        }
        StyledText {
            Layout.fillWidth: true
            visible: !!text
            text: details.app?.longDescription?.trim() || ""
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        StyledText {
            objectName: "packageLicense"
            Layout.fillWidth: true
            text: dashboard.detailsLoading ? "Loading details..." : "Licence: " + ((details.app?.licenses || []).join(", ") || "Not provided")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        StyledText {
            Layout.fillWidth: true
            visible: !!dashboard.detailsError
            text: dashboard.detailsError
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        DButton {
            objectName: "retryPackageDetailsButton"
            visible: !!dashboard.detailsError
            text: "Try again"
            enabled: !dashboard.detailsBusy
            onClicked: dashboard.loadPackageDetails(details.app?.detailsLoaded && technical.expanded)
        }
        Repeater {
            model: details.app?.homepages || []
            DButton {
                required property string modelData
                objectName: "packageHomepage"
                text: "Website"
                variant: "text"
                iconName: "open_in_new"
                enabled: /^https?:\/\//i.test(modelData)
                Accessible.name: "Open homepage: " + modelData
                onClicked: Qt.openUrlExternally(modelData)
            }
        }
        DCollapsibleSection {
            id: technical
            objectName: "packageTechnicalDetails"
            Layout.fillWidth: true
            title: "Technical details"
            enabled: !(details.app?.editOption || details.app?.editSource) || !!details.choice.declared
            onExpandedChanged: if (expanded) dashboard.loadPackageDetails(true)
            StyledText {
                Layout.fillWidth: true
                visible: dashboard.detailsBusy && !!dashboard.detailsRequest?.technical
                text: "Loading technical details..."
            }
            ColumnLayout {
                id: technicalColumn
                Layout.fillWidth: true
                spacing: Style.spacingM
            }
        }
    }
}
