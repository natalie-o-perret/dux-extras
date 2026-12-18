import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Io
import qs.DCommon.Common
import qs.DCommon.Widgets

FloatingWindow {
    id: dashboard
    title: "NixOS - Dux"
    implicitWidth: 980
    implicitHeight: 900
    minimumSize: Qt.size(650, 420)
    color: Style.surface
    visible: true

    property var helperCommand: [Quickshell.env("DUX_NIX_HELPER")]
    property var state: ({})
    property var preview: null
    property var historyDiff: null
    property int generationNumber: 0
    property int openHistoryNumber: 0
    property var generationSelection: []
    property int generationSelectionAnchor: 0
    property var generationDeletionPreview: null
    property var generationDeletionRequest: null
    property bool generationDeletionDialogOpen: false
    property string generationDeletionNotice: ""
    onGenerationSelectionChanged: {
        if (!generationSelection.length) generationSelectionAnchor = 0;
        generationDeletionPreview = null;
        generationDeletionDialogOpen = false;
        generationDeletionNotice = "";
    }
    onStateChanged: {
        const entries = state.generations || [];
        if (!entries.some(entry => entry.number === generationSelectionAnchor && generationDeletable(entry)))
            generationSelectionAnchor = 0;
        const remaining = (generationSelection || []).filter(number => entries.some(entry => entry.number === number && generationDeletable(entry)));
        if (remaining.length !== (generationSelection || []).length) generationSelection = remaining;
        if (generationDeletionPreview) {
            generationDeletionPreview = null;
            generationDeletionDialogOpen = false;
            generationDeletionNotice = "History changed. Review the selected versions again.";
        }
        if (openHistoryNumber && !entries.some(entry => entry.number === openHistoryNumber)) {
            openHistoryNumber = 0;
            historyDiff = null;
        }
    }
    property bool applyDialogOpen: false
    property string applyTarget: ""
    property string appliedSystem: ""
    property string error: ""
    property string log: ""
    property string action: "status"
    property string lastUpstreamCheck: "Not yet"
    property var packageState: null
    property var packageIndex: []
    property var catalogueCommand: [Quickshell.env("DUX_NIX_HELPER")]
    property string catalogueNotice: ""
    property string catalogueError: ""
    readonly property bool catalogueBusy: catalogueLoader.running
    property string packageQuery: ""
    property bool packageEdits: false
    property var pendingPackages: []
    property string packageFingerprint: ""
    property bool preparingInstall: false
    property var selectedPackage: null
    property var packageDetailsCache: ({})
    property int detailsRevision: 0
    property var detailsRequest: null
    property bool detailsBusy: false
    property string detailsError: ""
    readonly property bool detailsLoading: selectedPackage !== null && !selectedPackage.detailsLoaded && !detailsError
    onPackageIndexChanged: invalidatePackageDetails()
    onPackageStateChanged: invalidatePackageDetails()
    property int currentTab: 0
    onCurrentTabChanged: {
        scroll.cancelFlick();
        scroll.contentY = 0;
        if (currentTab === 2) loadHistory();
        if (currentTab === 0 && selectedPackage) Qt.callLater(() => loadPackageDetails());
    }
    readonly property bool busy: helper.running || diskSpace.busy || privacy.busy
        || diskSpace.confirmationOpen || privacy.confirmationOpen || generationDeletionDialogOpen
    readonly property bool packagePage: currentTab === 0 && selectedPackage !== null
    readonly property bool searchingPackages: busy && action === "package-search"
    readonly property bool canBuild: state.canBuild === true && !busy
    readonly property bool canApply: canBuild && pendingPackages.length === 0 && state.canApply === true && preview !== null && !preview.sameSystem && !preview.warning
    readonly property bool localEditsExcluded: preview?.preparedUpdate === true && (state.repositories || []).some(repo => repo.changes > 0)
    readonly property bool reviewLocalChanges: packageEdits || (state.repositories || []).some(repo => repo.changes > 0)

    function applyTheme(theme) {
        const durations = Object.assign({}, Style.expressiveDurations, {
            expressiveDefaultSpatial: 120,
            expressiveFastSpatial: 100,
            expressiveEffects: 80
        });
        Style.theme = Qt.binding(() => Object.assign({}, theme.tokens, {expressiveDurations: durations}));
        Style.settings = Qt.binding(() => theme.settings);
    }
    function shortRev(revision) { return revision ? revision.slice(0, 10) : "Uncommitted / unknown"; }
    function html(value) {
        return String(value ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;")
            .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;")
            .replace(/\n/g, "<br>");
    }
    function code(value) {
        return '<span style="background-color:' + Style.surfaceContainerHighest + '"><font face="'
            + html(Style.fontFor("mono")) + '">' + html(value) + '</font></span>';
    }
    function checkoutState(repo) {
        const running = repo.name === "editable" ? state.running?.publicRevision
            : state.running?.revision || state.running?.privateRevision;
        if (repo.changes) return "Local changes: not an exact match to the running source";
        if (!running) return "No installed revision recorded for comparison";
        return repo.revision === running ? "Matches the running revision" : "Different from the running revision";
    }
    function repoSummary(repo) {
        if (repo.error) return "checkout unavailable";
        let summary = repo.changes ? repo.changes + " local edit" + (repo.changes === 1 ? "" : "s") : "no local edits";
        if (repo.behind) summary += ", " + repo.behind + " commit" + (repo.behind === 1 ? "" : "s") + " behind";
        if (repo.ahead) summary += ", " + repo.ahead + " commit" + (repo.ahead === 1 ? "" : "s") + " ahead";
        return summary;
    }
    function generationTitle(entry) {
        const label = entry.running ? "Current system - " : entry.booted ? "Used at last startup - " : "";
        return label + Qt.formatDateTime(new Date(entry.created), "ddd d MMM yyyy, hh:mm");
    }
    function generationDeletable(entry) {
        return !(entry.running || entry.booted || entry.selected || entry.deletable === false);
    }
    function generationStatus(entry) {
        return [entry.running ? "Current system" : "", entry.booted ? "Used at last startup" : "",
            entry.selected ? "Selected for next boot" : ""].filter(Boolean).join(", ")
            || (entry.available ? "Saved version" : "Files unavailable");
    }
    function selectGeneration(entry, extend = false) {
        if (busy || !generationDeletable(entry)) return;
        const entries = state.generations || [];
        const anchorNumber = generationSelectionAnchor;
        const anchor = entries.findIndex(item => item.number === anchorNumber);
        const target = entries.findIndex(item => item.number === entry.number);
        const range = extend && anchor >= 0 && target >= 0
            ? entries.slice(Math.min(anchor, target), Math.max(anchor, target) + 1)
                .filter(generationDeletable).map(item => item.number)
            : [entry.number];
        generationSelection = generationSelection.includes(entry.number)
            ? generationSelection.filter(number => !range.includes(number))
            : generationSelection.concat(range.filter(number => !generationSelection.includes(number)));
        generationSelectionAnchor = extend && anchor >= 0 ? anchorNumber : entry.number;
    }
    function reviewGenerationDeletion() {
        if (busy || applyDialogOpen || !generationSelection.length || state.canDeleteGenerations !== true) return;
        generationDeletionNotice = "";
        launch("generation-delete-preview");
    }
    function confirmGenerationDeletion() {
        if (!generationDeletionDialogOpen || !generationDeletionPreview || helper.running || diskSpace.busy || privacy.busy) return;
        generationDeletionRequest = {numbers: generationDeletionPreview.numbers, token: generationDeletionPreview.token};
        generationDeletionDialogOpen = false;
        generationDeletionPreview = null;
        launch("generation-delete");
    }
    function appName(name) {
        const names = {"pi-coding-agent": "Pi", "opencode": "OpenCode", "spotify": "Spotify",
            "dux-nix": "Software manager", "dux-images": "Images", "signal-desktop": "Signal",
            "telegram-desktop": "Telegram", "discord": "Discord", "karere": "Karere"};
        return Object.prototype.hasOwnProperty.call(names, name) ? names[name] : name;
    }
    readonly property bool updatesAvailable: (state.repositories || []).some(repo => !repo.error && (
        repo.name === "editable" ? repo.upstreamRevision && (state.running?.publicRevision || state.publicPin)
            && repo.upstreamRevision !== (state.running?.publicRevision || state.publicPin)
            : (repo.upstreamRevision && (state.running?.revision || state.running?.privateRevision)
                ? repo.upstreamRevision !== (state.running.revision || state.running.privateRevision) : repo.behind > 0)));
    function updatesHeading() {
        if (busy && action === "check-upstream") return "Checking for updates...";
        if (busy && action === "prepare-update") return "Preparing the update preview...";
        if (action === "check-upstream" && error) return "Couldn't check for updates";
        if (preview?.preparedUpdate)
            return preview.sameSystem ? "This update is already installed" : "Update ready to review";
        if (lastUpstreamCheck === "Not yet") return "Check for system updates";
        if (!(state.repositories || []).length || (state.repositories || []).some(repo => repo.error || repo.upstreamError))
            return "Update information is unavailable";
        return updatesAvailable ? "System updates available" : "No new updates found";
    }
    function updatesBody() {
        if (preview?.preparedUpdate)
            return preview.sameSystem ? "No installation is needed for this update." : "Review the changes, then confirm installation.";
        return "Check for updates, then review what will change. Nothing is installed until you confirm.";
    }
    readonly property var applicationRows: {
        const rows = [];
        for (const repository of ["system", "editable"]) {
            const changes = preview?.applicationChanges?.[repository];
            if (!changes) continue;
            for (const category of ["added", "updated", "removed"])
                for (const app of changes[category]) {
                    let version = app.after || app.before;
                    if (category === "updated")
                        version = app.before === app.after ? (app.after ? app.after + " (rebuilt)" : "Rebuilt") : (app.before || "unknown") + " -> " + (app.after || "unknown");
                    rows.push({application: appName(app.name), version: version, category: category,
                        status: category[0].toUpperCase() + category.slice(1), repository: repository});
                }
        }
        return rows.sort((a, b) => a.application.localeCompare(b.application) || a.repository.localeCompare(b.repository));
    }
    readonly property string applicationNotice: preview?.applicationChangesError
        || (!preview ? "Review an update to see which applications will change."
            : !preview.applicationChanges ? "Application list unavailable."
            : applicationRows.length ? "" : "No application changes.")
    function loadHistory() {
        const entry = (state.generations || []).find(g => g.number === openHistoryNumber);
        if (entry?.available && entry.previous && historyDiff?.number !== entry.number)
            compareGeneration(entry.number);
    }
    function compareGeneration(number) {
        if (busy || !Number.isInteger(number) || number < 1) return;
        generationNumber = number;
        launch("generation-diff");
    }
    function requestApply() {
        if (!canApply) return;
        applyTarget = preview.system;
        applyDialogOpen = true;
    }
    function confirmApply() {
        if (!applyDialogOpen || !canApply || preview.system !== applyTarget) {
            applyDialogOpen = false;
            return;
        }
        applyDialogOpen = false;
        launch("apply");
    }
    function applyChanges() {
        if (!canBuild) return;
        if (canApply) { requestApply(); return; }
        preparingInstall = true;
        launch(pendingPackages.length ? "package-save" : "build");
    }
    function launch(next) {
        if (busy) return;
        action = next;
        error = "";
        log = "";
        const readingState = ["package-list", "package-search", "generation-diff", "generation-delete-preview", "generation-delete"].includes(next);
        if (!readingState && next !== "apply") preview = null;
        if (!readingState) appliedSystem = "";
        if (!next.startsWith("generation-delete")) historyDiff = null;
        helper.running = true;
    }
    function searchPackages(query) {
        softwareBrowser.search(query);
    }
    function refreshCatalogue() {
        if (!catalogueBusy) catalogueLoader.running = true;
    }
    function editPackage(next, attribute) {
        if (busy || !packageState?.fingerprint) return;
        const existing = pendingPackages.some(p => p.attribute === attribute);
        if (!pendingPackages.length) packageFingerprint = packageState.fingerprint;
        pendingPackages = existing ? pendingPackages.filter(p => p.attribute !== attribute)
            : pendingPackages.concat([{action: next, attribute: attribute}]);
        preview = null;
        appliedSystem = "";
        error = "";
    }
    function packageChoice(p) {
        const attribute = p?.editOption || p?.editSource || p?.editAttribute || p?.attribute;
        const declared = p?.editOption ? ((packageState?.programs || {})[p.editOption] ?? p.optionEnabled)
            : p?.editSource ? ((packageState?.sourcePackages || {})[p.sourceFile]?.includes(p.sourceAttribute) ?? p.sourceEnabled)
            : (packageState?.configured || []).includes(attribute);
        const pending = pendingPackages.find(edit => edit.attribute === attribute);
        return {declared: declared, pending: pending,
            attribute: attribute,
            action: p?.editOption ? (declared ? "program-disable" : "program-enable")
                : p?.editSource ? (declared ? "source-package-remove" : "source-package-add")
                : (declared ? "package-remove" : "package-add"),
            text: pending ? "Undo" : declared ? "Remove" : (p?.editOption || p?.editSource) ? "Install" : p?.configuredElsewhere ? "Not editable here"
                : p?.installed ? "Installed" : "Install",
            enabled: !busy && !!attribute && (!!pending
                || (!p?.removalReason && (!(p?.editAttribute || p?.editOption || p?.editSource) || (!catalogueBusy && !catalogueError))
                    && (!!p?.editOption || !!p?.editSource || declared || (!p.configuredElsewhere && !p.installed))))};
    }
    function showPackage(p) {
        if (busy) return;
        if (!selectedPackage) softwareBrowser.rememberPosition();
        if (selectedPackage?.attribute !== p.attribute) packageDetails.reset();
        selectedPackage = p;
        detailsError = "";
        loadPackageDetails();
        Qt.callLater(() => { if (dashboard.packagePage) packageBackButton.forceActiveFocus(); });
    }
    function closePackage() {
        selectedPackage = null;
        detailsError = "";
        softwareBrowser.restorePosition();
    }
    function refreshSelectedPackage() {
        if (!selectedPackage) return;
        const fresh = packageIndex.find(p => p.attribute === selectedPackage.attribute);
        if (!fresh) return;
        selectedPackage = fresh;
        if (packagePage) loadPackageDetails();
    }
    function invalidatePackageDetails() {
        ++detailsRevision;
        packageDetailsCache = ({});
    }
    function packageDetailsKey() {
        return detailsRevision + ":" + (selectedPackage?.editOption ? "program:" : selectedPackage?.editSource ? "source:" : selectedPackage?.editAttribute ? "selected:" : "package:")
            + (selectedPackage?.editOption || selectedPackage?.editSource || selectedPackage?.editAttribute || selectedPackage?.attribute || "");
    }
    function loadPackageDetails(technical = false) {
        if (!selectedPackage) return;
        const key = packageDetailsKey();
        if (!packageDetailsCache[key] && selectedPackage.programDetails)
            packageDetailsCache[key] = Object.assign({}, selectedPackage.programDetails, {detailsLoaded: true, technicalLoaded: false});
        const cached = packageDetailsCache[key] || {};
        selectedPackage = Object.assign({}, selectedPackage, cached, {attribute: selectedPackage.attribute});
        if (technical && (selectedPackage.editOption || selectedPackage.editSource) && !packageChoice(selectedPackage).declared) return;
        if (technical ? cached.technicalLoaded : cached.detailsLoaded) return;
        if (detailsBusy) return;
        detailsError = "";
        const program = !!selectedPackage.editOption && !!packageChoice(selectedPackage).declared;
        const source = !!selectedPackage.editSource && !!packageChoice(selectedPackage).declared;
        const selected = !selectedPackage.editOption && !!selectedPackage.editAttribute
            && (packageState?.configured || []).includes(selectedPackage.editAttribute);
        detailsRequest = {key: key, revision: detailsRevision, technical: technical,
            attribute: program ? selectedPackage.editOption : source ? selectedPackage.editSource : selected ? selectedPackage.editAttribute : selectedPackage.attribute,
            action: "package-" + (program ? "program-" : source ? "source-" : selected ? "selected-" : "")
                + (technical ? "technical-" : "") + "details"};
        detailsLoader.command = helperCommand.concat([detailsRequest.action, detailsRequest.attribute]);
        detailsBusy = true;
        detailsLoader.running = true;
    }
    function helperArguments() {
        if (action === "generation-diff") return [action, String(generationNumber)];
        if (action === "generation-delete-preview") return [action, JSON.stringify(generationSelection)];
        if (action === "generation-delete") return [action, JSON.stringify(generationDeletionRequest?.numbers || []), generationDeletionRequest?.token || ""];
        if (action === "apply") return [action, applyTarget];
        if (action === "package-search") return [action, "--", packageQuery];
        if (action === "package-save") return [action, JSON.stringify(pendingPackages), packageFingerprint];
        return [action];
    }
    Component.onCompleted: launch("status")

    Process {
        id: helper
        command: dashboard.helperCommand.concat(dashboard.helperArguments())
        property string response: ""
        onStarted: response = ""
        stdout: StdioCollector { onStreamFinished: helper.response = text }
        stderr: SplitParser {
            onRead: line => dashboard.log = (dashboard.log + line.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, "") + "\n").slice(-16000)
        }
        onExited: (code, exitStatus) => {
            if (dashboard.action === "apply")
                dashboard.state = Object.assign({}, dashboard.state, {canApply: false, applySupportError: "Refresh to check the system before trying again."});
            try {
                const result = JSON.parse(response);
                if (result.status) dashboard.state = result.status;
                if (result.error) dashboard.error = result.error;
                else if (code !== 0) dashboard.error = "The helper exited with code " + code;
                else {
                    if (result.status && dashboard.action === "status" && result.status.canBuild)
                        Qt.callLater(() => dashboard.refreshCatalogue());
                    if (result.packageState)
                        dashboard.packageState = Object.assign({}, dashboard.packageState || {}, result.packageState);
                    if (result.packageEdited) {
                        dashboard.packageEdits = true;
                        dashboard.pendingPackages = [];
                        if (dashboard.preparingInstall) Qt.callLater(() => dashboard.launch("build"));
                    }
                    if (result.preview) {
                        dashboard.preview = result.preview;
                        if (dashboard.preparingInstall) {
                            dashboard.preparingInstall = false;
                            Qt.callLater(() => dashboard.requestApply());
                        }
                    }
                    if (result.generationDeletionPreview) {
                        dashboard.generationDeletionPreview = result.generationDeletionPreview;
                        dashboard.generationDeletionDialogOpen = true;
                    }
                    if (result.generationDeleted) {
                        dashboard.historyDiff = null;
                        dashboard.generationSelection = [];
                        dashboard.generationDeletionNotice = "Deleted " + result.generationDeleted.length
                            + (result.generationDeleted.length === 1 ? " saved version." : " saved versions.")
                            + " Use Cleanup to reclaim unreferenced files.";
                    }
                    if (result.historyDiff) dashboard.historyDiff = result.historyDiff;
                    if (result.applied) {
                        dashboard.appliedSystem = result.applied;
                        dashboard.packageEdits = false;
                        dashboard.preview = Object.assign({}, dashboard.preview, {sameSystem: true});
                        Qt.callLater(() => dashboard.refreshCatalogue());
                    }
                    dashboard.error = (result.errors || []).join("\n");
                    if (dashboard.action === "check-upstream" && !dashboard.error)
                        dashboard.lastUpstreamCheck = Qt.formatDateTime(new Date(), "d MMM, hh:mm");
                }
            } catch (failure) {
                dashboard.error = "Could not read the helper result. " + failure.message;
            }
            Qt.callLater(() => dashboard.refreshSelectedPackage());
            if (dashboard.action === "generation-delete") {
                dashboard.generationDeletionRequest = null;
                dashboard.generationDeletionPreview = null;
            }
            if (dashboard.error) dashboard.preparingInstall = false;
            else if (dashboard.currentTab === 2 && !["generation-diff", "generation-delete-preview"].includes(dashboard.action))
                Qt.callLater(() => dashboard.loadHistory());
        }
    }

    Process {
        id: detailsLoader
        property string response: ""
        onStarted: response = ""
        onRunningChanged: {
            if (!running && dashboard.detailsBusy) {
                dashboard.detailsBusy = false;
                if (dashboard.detailsRequest?.key === dashboard.packageDetailsKey())
                    dashboard.detailsError = "Could not start the package details helper.";
                else if (dashboard.selectedPackage) Qt.callLater(() => dashboard.loadPackageDetails());
            }
        }
        stdout: StdioCollector { onStreamFinished: detailsLoader.response = text }
        stderr: StdioCollector {}
        onExited: (code, exitStatus) => {
            dashboard.detailsBusy = false;
            const request = dashboard.detailsRequest;
            const current = dashboard.selectedPackage && request.key === dashboard.packageDetailsKey();
            try {
                const result = JSON.parse(response);
                if (result.error || code !== 0 || !result.packageDetails || result.packageDetails.attribute !== request.attribute)
                    throw new Error(result.error || "Package details unavailable");
                if (request.revision === dashboard.detailsRevision) {
                    const metadata = Object.assign({}, dashboard.packageDetailsCache[request.key] || {}, result.packageDetails,
                        {detailsLoaded: true, technicalLoaded: request.technical});
                    dashboard.packageDetailsCache[request.key] = metadata;
                    if (current) dashboard.selectedPackage = Object.assign({}, dashboard.selectedPackage, metadata,
                        {attribute: dashboard.selectedPackage.attribute});
                }
            } catch (failure) {
                if (current) dashboard.detailsError = failure.message;
            }
            Qt.callLater(() => {
                if (dashboard.selectedPackage && !dashboard.detailsError)
                    dashboard.loadPackageDetails(dashboard.selectedPackage.detailsLoaded && packageDetails.technicalExpanded);
            });
        }
    }

    Process {
        id: catalogueLoader
        command: dashboard.catalogueCommand.concat(["package-index"])
        onStarted: dashboard.catalogueError = ""
        stdout: SplitParser {
            onRead: line => {
                try {
                    const result = JSON.parse(line);
                    if (result.error) dashboard.catalogueError = result.error;
                    if (result.packageBrowser) {
                        dashboard.packageIndex = result.packageBrowser.packages;
                        dashboard.packageState = Object.assign({}, dashboard.packageState || {}, result.packageBrowser.state);
                        dashboard.catalogueNotice = result.packageBrowser.notice || "";
                        Qt.callLater(() => dashboard.refreshSelectedPackage());
                    }
                } catch (failure) {
                    dashboard.catalogueError = "Could not read the app catalogue. " + failure.message;
                }
            }
        }
        onExited: (code, exitStatus) => {
            if (code !== 0 && !dashboard.catalogueError)
                dashboard.catalogueError = "The catalogue helper exited with code " + code;
        }
    }

    ColumnLayout {
        id: mainContent
        anchors.fill: parent
        anchors.margins: Style.spacingL
        spacing: Style.spacingS
        enabled: !dashboard.applyDialogOpen && !dashboard.generationDeletionDialogOpen
        Keys.onEscapePressed: event => {
            if (dashboard.packagePage) dashboard.closePackage();
            else event.accepted = false;
        }
        Keys.onPressed: event => {
            if (dashboard.packagePage && event.key === Qt.Key_Left && (event.modifiers & Qt.AltModifier)) {
                dashboard.closePackage();
                event.accepted = true;
            }
        }
        DWindowHeader {
            id: windowHeader
            objectName: "windowHeader"
            Layout.fillWidth: true
            verticalPadding: Style.spacingS
            titleFontSize: Style.fontSizeMedium
            controls: ({
                targetWindow: dashboard,
                canMaximize: windowControls.canMaximize,
                canMinimize: false,
                tryStartMove: () => windowControls.tryStartMove(),
                tryToggleMaximize: () => windowControls.tryToggleMaximize()
            })
            title: "NixOS"
            subtitle: dashboard.state.machine || "Reading this laptop..."
            onCloseRequested: Qt.quit()
        }
        DTabBar {
            objectName: "mainTabs"
            Layout.fillWidth: true
            showIcons: false
            enabled: !diskSpace.confirmationOpen && !privacy.confirmationOpen && !dashboard.generationDeletionDialogOpen
            model: [{text: "Packages"}, {text: "Updates"}, {text: "History"}, {text: "Cleanup"}, {text: "Privacy"}, {text: "Sources"}, {text: "Diagnostics"}]
            currentIndex: dashboard.currentTab
            onTabClicked: index => dashboard.currentTab = index
        }
        DButton {
            id: packageBackButton
            objectName: "packageBackButton"
            visible: dashboard.packagePage
            text: "Back to apps"
            variant: "text"
            iconName: "arrow_back"
            Accessible.name: "Back to apps"
            onClicked: dashboard.closePackage()
        }
        StyledText {
            Layout.fillWidth: true
            visible: dashboard.preview !== null && !dashboard.preview.sameSystem && !!dashboard.state.applySupportError
            text: "Applying isn't available right now. See Diagnostics for details."
            wrapMode: Text.Wrap
        }
        StyledText {
            objectName: "packageRecoveryNotice"
            Layout.fillWidth: true
            visible: dashboard.state.packageSaveRecovered === true
            text: "Your previous app changes couldn't be saved. They were rolled back."
            wrapMode: Text.Wrap
        }
        StyledText {
            objectName: "packageError"
            Layout.fillWidth: true
            visible: !!(dashboard.error || dashboard.preview?.warning || dashboard.state.machineError || dashboard.state.pinError || dashboard.state.packageSaveError || dashboard.state.applyInProgress)
            text: dashboard.error || dashboard.preview?.warning || dashboard.state.machineError || dashboard.state.pinError || dashboard.state.packageSaveError
                || (dashboard.state.applyInProgress ? "System operation in progress. Refresh when it finishes." : "")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        PackageBrowser {
            id: softwareBrowser
            dashboard: dashboard
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: dashboard.currentTab === 0 && dashboard.selectedPackage === null
        }
        DFlickable {
            objectName: "updatesScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: dashboard.currentTab === 1
            contentHeight: updatesContent.implicitHeight
            clip: true
            ColumnLayout {
                id: updatesContent
                objectName: "updatesSection"
                width: parent.width
                spacing: Style.spacingM
                StyledText {
                    Layout.fillWidth: true
                    text: "System updates"
                    font.pixelSize: Style.fontSizeLarge
                    font.weight: Style.fontWeightMedium
                }
                StyledText {
                    Layout.fillWidth: true
                    text: dashboard.updatesHeading()
                    wrapMode: Text.Wrap
                }
                StyledText {
                    Layout.fillWidth: true
                    text: dashboard.updatesBody()
                    wrapMode: Text.Wrap
                }
                StyledText {
                    objectName: "updateLocalChangesNotice"
                    Layout.fillWidth: true
                    visible: dashboard.reviewLocalChanges
                    text: "System updates don't include configuration changes saved only on this computer."
                    wrapMode: Text.Wrap
                }
                StyledText {
                    Layout.fillWidth: true
                    visible: dashboard.pendingPackages.length > 0
                    text: "Apply or cancel your app choices before reviewing a system update."
                    wrapMode: Text.Wrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    DButton {
                        objectName: "upstreamButton"
                        text: "Check for updates"
                        enabled: !dashboard.busy
                        variant: "tonal"
                        onClicked: dashboard.launch("check-upstream")
                    }
                    DButton {
                        objectName: "systemUpdateButton"
                        text: "Review changes"
                        visible: (dashboard.lastUpstreamCheck !== "Not yet" && dashboard.updatesAvailable
                            && !(dashboard.action === "check-upstream" && dashboard.error))
                            || (dashboard.preview?.preparedUpdate === true && !dashboard.preview.sameSystem)
                        enabled: visible && dashboard.canBuild && dashboard.pendingPackages.length === 0
                        busy: dashboard.busy && dashboard.action === "prepare-update"
                        onClicked: {
                            if (dashboard.preview?.preparedUpdate && dashboard.canApply) {
                                dashboard.requestApply();
                                return;
                            }
                            dashboard.preparingInstall = true;
                            dashboard.launch("prepare-update");
                        }
                    }
                }
                StyledText {
                    objectName: "updateLastChecked"
                    Layout.fillWidth: true
                    visible: dashboard.lastUpstreamCheck !== "Not yet"
                    text: "Last checked: " + dashboard.lastUpstreamCheck
                    wrapMode: Text.Wrap
                    color: Style.surfaceVariantText
                }
                Rectangle {
                    objectName: "applicationsTable"
                    Layout.fillWidth: true
                    visible: dashboard.preview !== null
                    implicitHeight: applications.implicitHeight + Style.spacingL * 2
                    color: Style.surfaceContainerLow
                    radius: Style.cornerRadiusL
                    ColumnLayout {
                        id: applications
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: Style.spacingL
                        spacing: Style.spacingS
                        RowLayout {
                            objectName: "applicationHeader"
                            Layout.fillWidth: true
                            Layout.leftMargin: Style.spacingM
                            Layout.rightMargin: Style.spacingM
                            spacing: Style.spacingM
                            StyledText { Layout.fillWidth: true; Layout.minimumWidth: 0; text: "Application"; wrapMode: Text.Wrap }
                            StyledText { Layout.preferredWidth: Style.fontSizeMedium * 8; Layout.minimumWidth: 0; text: "Status"; wrapMode: Text.Wrap }
                            StyledText { Layout.preferredWidth: Style.fontSizeMedium * 10; Layout.minimumWidth: 0; text: "Configuration"; wrapMode: Text.Wrap }
                        }
                        Repeater {
                            model: dashboard.applicationRows
                            Rectangle {
                                id: applicationRow
                                required property var modelData
                                objectName: "applicationRow"
                                readonly property color accent: modelData.category === "added"
                                    ? (Style.isLightMode ? "#1b5e20" : "#a5d6a7")
                                    : modelData.category === "updated" ? Style.warning : Style.error
                                Layout.fillWidth: true
                                implicitHeight: cells.implicitHeight + Style.spacingM * 2
                                radius: Style.cornerRadiusS
                                color: Style.withAlpha(accent, Style.isLightMode ? 0.08 : 0.12)
                                Accessible.role: Accessible.ListItem
                                Accessible.name: modelData.application + ", " + modelData.status + ", " + modelData.repository + ", " + modelData.version
                                Rectangle {
                                    anchors.left: parent.left
                                    anchors.verticalCenter: parent.verticalCenter
                                    width: 3
                                    height: parent.height - Style.spacingS
                                    radius: 2
                                    color: applicationRow.accent
                                }
                                RowLayout {
                                    id: cells
                                    anchors.left: parent.left
                                    anchors.right: parent.right
                                    anchors.top: parent.top
                                    anchors.margins: Style.spacingM
                                    spacing: Style.spacingM
                                    TextEdit {
                                        objectName: "applicationName"
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        text: applicationRow.modelData.application + (applicationRow.modelData.version ? "\n" + applicationRow.modelData.version : "")
                                        textFormat: TextEdit.PlainText
                                        wrapMode: TextEdit.Wrap
                                        readOnly: true
                                        selectByMouse: true
                                        activeFocusOnTab: true
                                        Accessible.name: applicationRow.Accessible.name
                                        color: Style.surfaceText
                                        selectionColor: Style.primary
                                        selectedTextColor: Style.primaryText
                                        font.family: Style.fontFor("ui")
                                        font.pixelSize: Style.fontSizeMedium
                                    }
                                    StyledText {
                                        objectName: "applicationStatus"
                                        Layout.preferredWidth: Style.fontSizeMedium * 8
                                        Layout.minimumWidth: 0
                                        text: applicationRow.modelData.status
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                    }
                                    StyledText {
                                        objectName: "applicationSource"
                                        Layout.preferredWidth: Style.fontSizeMedium * 10
                                        Layout.minimumWidth: 0
                                        text: applicationRow.modelData.repository
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                    }
                                }
                            }
                        }
                        StyledText {
                            objectName: "applicationNotice"
                            Layout.fillWidth: true
                            visible: dashboard.applicationNotice !== ""
                            text: dashboard.applicationNotice
                            wrapMode: Text.Wrap
                        }
                    }
                }
                StatusCard {
                    objectName: "localEditsWarning"
                    Layout.fillWidth: true
                    visible: dashboard.localEditsExcluded && !dashboard.preview.sameSystem
                    heading: "Your local changes aren't included"
                    body: "Applying this update may undo their effect on this laptop. Your local files won't be changed."
                }
            }
        }
        PackageDetails {
            id: packageDetails
            dashboard: dashboard
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: dashboard.packagePage
            technicalContent: [
                StatusCard {
                    objectName: "packageConfiguration"
                    Layout.fillWidth: true
                    visible: !!(dashboard.selectedPackage?.editOption || dashboard.selectedPackage?.editSource)
                    heading: "Configuration setting"
                    codeBlock: dashboard.selectedPackage?.editOption
                        || (dashboard.selectedPackage?.editSource ? dashboard.selectedPackage.sourceFile + ": home.packages (" + dashboard.selectedPackage.sourceAttribute + ")" : "")
                },
                StatusCard {
                    objectName: "packageSource"
                    Layout.fillWidth: true
                    heading: "Package definition"
                    codeBlock: dashboard.selectedPackage?.sourcePosition || "Not provided"
                },
                StatusCard {
                    id: temporaryShell
                    objectName: "packageTemporaryShell"
                    Layout.fillWidth: true
                    heading: "Temporary shell"
                    codeBlock: dashboard.selectedPackage?.temporaryCommand || ""
                },
                DButton {
                    objectName: "copyPackageCommand"
                    text: "Copy command"
                    iconName: "content_copy"
                    enabled: !!temporaryShell.codeBlock && !dashboard.busy
                        && !dashboard.detailsLoading
                    onClicked: temporaryShell.copyCode()
                }
            ]
        }
        DButton {
            objectName: "discardCleanupPreviewButton"
            visible: dashboard.currentTab === 3 && dashboard.preview !== null && !dashboard.preview.sameSystem
            text: "Discard build preview to enable cleanup"
            variant: "text"
            enabled: !dashboard.busy && !dashboard.preparingInstall && !dashboard.applyDialogOpen
            Accessible.description: "Discards only the built preview. Saved configuration edits and queued app choices are kept."
            onClicked: { dashboard.preview = null; dashboard.applyTarget = ""; }
        }
        StoragePanel {
            id: diskSpace
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: dashboard.currentTab === 3
            systemBusy: helper.running || dashboard.preparingInstall || dashboard.applyDialogOpen || !!dashboard.state.applyInProgress
                || dashboard.generationDeletionDialogOpen
                || privacy.busy || privacy.confirmationOpen
                || (dashboard.preview !== null && !dashboard.preview.sameSystem)
        }
        StoragePanel {
            id: privacy
            objectName: "privacyPanel"
            privacyMode: true
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: dashboard.currentTab === 4
            systemBusy: helper.running || dashboard.preparingInstall || dashboard.applyDialogOpen
                || dashboard.generationDeletionDialogOpen || !!dashboard.state.applyInProgress
                || diskSpace.busy || diskSpace.confirmationOpen
        }
        DFlickable {
            id: scroll
            objectName: "pageScroll"
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: dashboard.currentTab === 2 || dashboard.currentTab === 5 || dashboard.currentTab === 6
            contentHeight: content.implicitHeight
            clip: true
            ColumnLayout {
                id: content
                width: parent.width
                spacing: Style.spacingM
                ColumnLayout {
                    objectName: "sourcesSection"
                    Layout.fillWidth: true
                    visible: dashboard.currentTab === 5
                    spacing: Style.spacingM
                    StyledText {
                        Layout.fillWidth: true
                        text: "Sources (flakes)"
                        font.pixelSize: Style.fontSizeLarge
                        font.weight: Style.fontWeightMedium
                    }
                    StyledText {
                        Layout.fillWidth: true
                        text: "Flakes describe where your software and configuration come from. These are the versions saved in your local configuration, not necessarily the ones running now. Viewing them changes nothing."
                        wrapMode: Text.Wrap
                    }
                    Repeater {
                        model: (dashboard.state.repositories || []).slice().sort((a, b) => b.name.localeCompare(a.name))
                        ColumnLayout {
                            id: sourceRepository
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: Style.spacingS
                            StatusCard {
                                objectName: "repositorySection"
                                Layout.fillWidth: true
                                heading: sourceRepository.modelData.name
                                richText: true
                                body: sourceRepository.modelData.error ? dashboard.html(sourceRepository.modelData.error)
                                    : dashboard.code(sourceRepository.modelData.name) + "<br>"
                                        + "Configuration source supplied by the system integration."
                                        + "<br>" + dashboard.html(dashboard.repoSummary(sourceRepository.modelData))
                                        + "<br>" + dashboard.html(dashboard.checkoutState(sourceRepository.modelData))
                            }
                            DCollapsibleSection {
                                objectName: "flakeInputsSection"
                                Layout.fillWidth: true
                                title: "Software sources (" + (sourceRepository.modelData.inputs || []).length + ")"
                                description: "Pinned versions from flake.lock"
                                StyledText {
                                    Layout.fillWidth: true
                                    visible: !!sourceRepository.modelData.inputsError
                                    text: sourceRepository.modelData.inputsError || ""
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                }
                                StyledText {
                                    Layout.fillWidth: true
                                    visible: !sourceRepository.modelData.inputsError && !(sourceRepository.modelData.inputs || []).length
                                    text: "This flake has no direct software sources."
                                    wrapMode: Text.Wrap
                                }
                                Repeater {
                                    model: sourceRepository.modelData.inputs || []
                                    StatusCard {
                                        required property var modelData
                                        objectName: "flakeInput"
                                        Layout.fillWidth: true
                                        heading: modelData.name
                                        richText: true
                                        body: dashboard.code(modelData.source)
                                            + (modelData.ref ? "<br>Channel: " + dashboard.code(modelData.ref) : "")
                                            + "<br>Saved version: " + dashboard.code(dashboard.shortRev(modelData.revision))
                                            + (modelData.updated ? "<br>Source updated: " + dashboard.html(modelData.updated) : "")
                                            + (modelData.follows ? "<br>Uses the same version as " + dashboard.code(modelData.follows) : "")
                                            + (!modelData.flake ? "<br>Source files, not a flake" : "")
                                            + (modelData.name === "desktop-input" && dashboard.state.localPublic
                                                ? "<br>App changes use your local shared configuration instead of this saved pin." : "")
                                    }
                                }
                            }
                            DCollapsibleSection {
                                objectName: "flakeLocationSection"
                                Layout.fillWidth: true
                                title: "Files and revision"
                                StatusCard {
                                    Layout.fillWidth: true
                                    richText: true
                                    body: dashboard.code(sourceRepository.modelData.path + "/flake.nix")
                                        + "<br>" + dashboard.code(sourceRepository.modelData.path + "/flake.lock")
                                        + "<br>" + dashboard.code(sourceRepository.modelData.branch || "Unknown branch")
                                        + " at " + dashboard.code(dashboard.shortRev(sourceRepository.modelData.revision))
                                        + (sourceRepository.modelData.commits?.length ? "<br>Available commits:<br>" + sourceRepository.modelData.commits.map(line => dashboard.code(line)).join("<br>") : "")
                                }
                            }
                        }
                    }
                }
                ColumnLayout {
                    objectName: "diagnosticsSection"
                    Layout.fillWidth: true
                    visible: dashboard.currentTab === 6
                    spacing: Style.spacingM
                    DButton {
                        objectName: "refreshButton"
                        text: "Refresh status"
                        enabled: !dashboard.busy
                        variant: "tonal"
                        onClicked: dashboard.launch("status")
                    }
                    StatusCard {
                        Layout.fillWidth: true
                        heading: "Errors"
                        codeBlock: [dashboard.error, dashboard.catalogueError, dashboard.historyDiff?.applicationsError, dashboard.state.machineError, dashboard.state.pinError, dashboard.state.packageSaveError,
                            dashboard.state.applySupportError, dashboard.state.timelineError].filter(Boolean).join("\n")
                        visible: codeBlock !== ""
                    }
                    StatusCard {
                        objectName: "configurationSection"
                        Layout.fillWidth: true
                        heading: "Configuration"
                        richText: true
                        body: "Profile: " + dashboard.code(dashboard.state.profile || "Not verified")
                            + "<br>Running system: " + dashboard.code(dashboard.state.running?.system || "Unknown")
                            + (dashboard.state.running?.profile ? "<br>Installed profile: " + dashboard.code(dashboard.state.running.profile)
                             + "<br>Private revision: " + dashboard.code(dashboard.shortRev(dashboard.state.running?.privateRevision))
                             + "<br>Public revision: " + dashboard.code(dashboard.shortRev(dashboard.state.running?.publicRevision)) : "")
                            + "<br>Private lock's public pin: " + dashboard.code(dashboard.shortRev(dashboard.state.publicPin))
                            + (dashboard.state.setupNotice ? "<br>" + dashboard.html(dashboard.state.setupNotice) : "")
                            + (dashboard.state.selectedSystem && dashboard.state.selectedSystem !== dashboard.state.running?.system ? "<br>Warning: the selected system profile differs from the running system: " + dashboard.code(dashboard.state.selectedSystem) : "")
                            + (dashboard.state.bootedSystem && dashboard.state.bootedSystem !== dashboard.state.running?.system ? "<br>This session was booted on a different generation." : "")
                    }
                    StatusCard {
                        objectName: "buildResultSection"
                        Layout.fillWidth: true
                        visible: dashboard.preview !== null
                        heading: "Build result"
                        richText: true
                        body: dashboard.code(dashboard.preview?.system || "")
                            + (dashboard.preview?.warning ? "<br>" + dashboard.html(dashboard.preview.warning) : "")
                            + (dashboard.preview?.preparedUpdate ? "<br>Prepared private source: " + dashboard.code(dashboard.preview.privateRevision)
                                + "<br>Prepared public source: " + dashboard.code(dashboard.preview.publicRevision) : "")
                        codeBlock: dashboard.preview?.diff || "No package-version changes"
                    }
                    StatusCard {
                        objectName: "historyDiagnostics"
                        Layout.fillWidth: true
                        visible: dashboard.historyDiff !== null
                        heading: "History comparison"
                        richText: true
                        readonly property var entry: (dashboard.state.generations || []).find(g => g.number === dashboard.historyDiff?.number)
                        body: (entry ? "Saved on " + dashboard.html(Qt.formatDateTime(new Date(entry.created), "d MMM yyyy, hh:mm")) + "<br>" : "")
                            + dashboard.code(entry?.system || "")
                            + (entry?.privateRevision ? "<br>Private revision: " + dashboard.code(entry.privateRevision) : "")
                            + (entry?.publicRevision ? "<br>Public revision: " + dashboard.code(entry.publicRevision) : "")
                        codeBlock: dashboard.historyDiff?.diff || "No system package changes"
                    }
                    StatusCard {
                        objectName: "outputSection"
                        Layout.fillWidth: true
                        visible: dashboard.log !== ""
                        heading: "Command output"
                        codeBlock: dashboard.log
                    }
                }
                ColumnLayout {
                    objectName: "timelineSection"
                    Layout.fillWidth: true
                    visible: dashboard.currentTab === 2
                    spacing: Style.spacingM
                    StyledText {
                        Layout.fillWidth: true
                        text: dashboard.state.timelineError ? "History isn't available. Details are in Diagnostics."
                            : "Select saved system versions to delete, or view their app changes. Current, startup and next-boot versions are protected."
                        wrapMode: Text.Wrap
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        DButton {
                            objectName: "reviewGenerationDeletionButton"
                            text: "Delete selected (" + dashboard.generationSelection.length + ")"
                            danger: true
                            enabled: dashboard.generationSelection.length > 0 && !dashboard.busy && dashboard.state.canDeleteGenerations === true
                            onClicked: dashboard.reviewGenerationDeletion()
                        }
                        DButton {
                            objectName: "clearGenerationSelectionButton"
                            text: "Clear selection"
                            variant: "text"
                            enabled: dashboard.generationSelection.length > 0 && !dashboard.busy
                            onClicked: dashboard.generationSelection = []
                        }
                        Item { Layout.fillWidth: true }
                        DIconButton {
                            objectName: "refreshHistoryButton"
                            iconName: "refresh"
                            Accessible.name: "Refresh saved system versions"
                            enabled: !dashboard.busy
                            onClicked: dashboard.launch("status")
                        }
                    }
                    StyledText {
                        objectName: "generationDeletionNotice"
                        Layout.fillWidth: true
                        visible: !!dashboard.generationDeletionNotice
                        text: dashboard.generationDeletionNotice
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                    }
                    StyledText {
                        Layout.fillWidth: true
                        visible: dashboard.state.canDeleteGenerations !== true && !dashboard.state.timelineError
                        text: "Deletion isn't available during another system operation or when administrator access can't be verified. Refresh History to check again."
                        wrapMode: Text.Wrap
                    }
                    RowLayout {
                        objectName: "generationTableHeader"
                        Layout.fillWidth: true
                        Layout.leftMargin: Style.spacingM
                        Layout.rightMargin: Style.spacingM
                        spacing: Style.spacingM
                        StyledText { Layout.preferredWidth: Style.fontSizeMedium * 4; text: "Select" }
                        StyledText { Layout.fillWidth: true; text: "Saved version"; font.weight: Style.fontWeightMedium }
                        StyledText { Layout.preferredWidth: Style.fontSizeMedium * 14; text: "Status"; font.weight: Style.fontWeightMedium }
                        Item { Layout.preferredWidth: Style.iconSize + 16 }
                    }
                    Repeater {
                        model: dashboard.state.generations || []
                        ColumnLayout {
                            id: historyEntry
                            required property var modelData
                            readonly property var details: dashboard.historyDiff?.number === modelData.number ? dashboard.historyDiff : null
                            readonly property var previousEntry: (dashboard.state.generations || []).find(g => g.number === (details?.previous || modelData.previous))
                            property bool expanded: false
                            property string title: dashboard.generationTitle(modelData)
                            function toggle() { if (enabled) expanded = !expanded; }
                            objectName: "generationSection"
                            Layout.fillWidth: true
                            spacing: Style.spacingS
                            enabled: !dashboard.busy || (dashboard.action === "generation-diff" && dashboard.generationNumber === modelData.number)
                            onExpandedChanged: {
                                if (expanded) {
                                    dashboard.openHistoryNumber = modelData.number;
                                    dashboard.loadHistory();
                                } else if (dashboard.openHistoryNumber === modelData.number) dashboard.openHistoryNumber = 0;
                            }
                            Rectangle {
                                objectName: "generationRow"
                                Layout.fillWidth: true
                                implicitHeight: generationCells.implicitHeight + Style.spacingS * 2
                                color: dashboard.generationSelection.includes(historyEntry.modelData.number) || historyEntry.expanded
                                    ? Style.withAlpha(Style.primary, 0.12) : Style.surfaceContainerLow
                                RowLayout {
                                    id: generationCells
                                    anchors.fill: parent
                                    anchors.leftMargin: Style.spacingM
                                    anchors.rightMargin: Style.spacingM
                                    anchors.topMargin: Style.spacingS
                                    anchors.bottomMargin: Style.spacingS
                                    spacing: Style.spacingM
                                    DIconButton {
                                        id: generationCheckbox
                                        objectName: "generationSelect"
                                        readonly property int generationNumber: historyEntry.modelData.number
                                        Layout.preferredWidth: Style.fontSizeMedium * 4
                                        checkable: true
                                        checked: dashboard.generationSelection.includes(generationNumber)
                                        down: pressed || generationMouse.pressed
                                        iconName: checked ? "check_box" : "check_box_outline_blank"
                                        Accessible.role: Accessible.CheckBox
                                        Accessible.name: "Select saved version " + generationNumber + " from " + historyEntry.title
                                        Accessible.description: historyEntry.modelData.protectionReason || dashboard.generationStatus(historyEntry.modelData)
                                        enabled: dashboard.generationDeletable(historyEntry.modelData) && !dashboard.busy
                                        onClicked: dashboard.selectGeneration(historyEntry.modelData)
                                        MouseArea {
                                            id: generationMouse
                                            anchors.fill: parent
                                            onPressed: generationCheckbox.forceActiveFocus(Qt.MouseFocusReason)
                                            onClicked: mouse => dashboard.selectGeneration(historyEntry.modelData, (mouse.modifiers & Qt.ShiftModifier) !== 0)
                                        }
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        Layout.minimumWidth: 0
                                        spacing: Style.spacingXS
                                        StyledText {
                                            objectName: "generationDate"
                                            Layout.fillWidth: true
                                            text: Qt.formatDateTime(new Date(historyEntry.modelData.created), "ddd d MMM yyyy, hh:mm:ss")
                                            textFormat: Text.PlainText
                                            wrapMode: Text.Wrap
                                        }
                                        StyledText {
                                            Layout.fillWidth: true
                                            text: "Version " + historyEntry.modelData.number
                                            font.pixelSize: Style.fontSizeSmall
                                            color: Style.surfaceVariantText
                                        }
                                    }
                                    StyledText {
                                        objectName: "generationStatus"
                                        Layout.preferredWidth: Style.fontSizeMedium * 14
                                        text: dashboard.generationStatus(historyEntry.modelData)
                                        textFormat: Text.PlainText
                                        wrapMode: Text.Wrap
                                    }
                                    DIconButton {
                                        objectName: "generationChangesButton"
                                        iconName: historyEntry.expanded ? "expand_less" : "list_alt"
                                        Accessible.name: "View app changes for saved version " + historyEntry.modelData.number
                                        enabled: !dashboard.busy || (dashboard.action === "generation-diff" && dashboard.generationNumber === historyEntry.modelData.number)
                                        onClicked: historyEntry.toggle()
                                    }
                                }
                            }
                            Connections {
                                target: dashboard
                                function onOpenHistoryNumberChanged() {
                                    if (dashboard.openHistoryNumber !== historyEntry.modelData.number) historyEntry.expanded = false;
                                }
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.leftMargin: Style.spacingM
                                Layout.rightMargin: Style.spacingM
                                visible: historyEntry.expanded
                                spacing: Style.spacingM
                                StyledText {
                                    objectName: "historyComparisonLabel"
                                    Layout.fillWidth: true
                                    text: !historyEntry.modelData.available ? "The files for this version are no longer available."
                                        : !historyEntry.modelData.previous ? "This is the oldest saved version. There is no earlier version to compare."
                                        : dashboard.busy && dashboard.generationNumber === historyEntry.modelData.number ? "Loading app changes..."
                                        : historyEntry.previousEntry ? "Compared with " + Qt.formatDateTime(new Date(historyEntry.previousEntry.created), "d MMM yyyy, hh:mm")
                                        : "Compared with the previous available version"
                                    wrapMode: Text.Wrap
                                }
                                DButton {
                                    objectName: "retryHistoryButton"
                                    text: "Try again"
                                    visible: dashboard.action === "generation-diff" && dashboard.generationNumber === historyEntry.modelData.number && !!dashboard.error
                                    enabled: !dashboard.busy
                                    onClicked: dashboard.compareGeneration(historyEntry.modelData.number)
                                }
                                StyledText {
                                    objectName: "historyNotice"
                                    Layout.fillWidth: true
                                    visible: !!text
                                    text: historyEntry.details?.notice || (historyEntry.details?.applications
                                        && ["added", "updated", "removed"].every(key => !historyEntry.details.applications[key].length)
                                        ? "No apps were installed, updated or removed. System settings may still have changed." : "")
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                }
                                Repeater {
                                    model: [{key: "added", label: "Installed"}, {key: "updated", label: "Updated"}, {key: "removed", label: "Removed"}]
                                    ColumnLayout {
                                        id: historyGroup
                                        required property var modelData
                                        readonly property var apps: historyEntry.details?.applications?.[modelData.key] || []
                                        Layout.fillWidth: true
                                        Layout.topMargin: Style.spacingS
                                        spacing: Style.spacingS
                                        visible: apps.length > 0
                                        StyledText {
                                            objectName: "historyCategory"
                                            Layout.fillWidth: true
                                            text: historyGroup.modelData.label + " (" + historyGroup.apps.length + ")"
                                            font.weight: Style.fontWeightMedium
                                            font.pixelSize: Style.fontSizeLarge
                                            color: historyGroup.modelData.key === "added" ? (Style.isLightMode ? "#1b5e20" : "#a5d6a7")
                                                : historyGroup.modelData.key === "updated" ? Style.warning : Style.error
                                        }
                                        Repeater {
                                            model: historyGroup.apps
                                            RowLayout {
                                                required property var modelData
                                                objectName: "historyAppRow"
                                                Layout.fillWidth: true
                                                Layout.leftMargin: Style.spacingS
                                                StyledText {
                                                    objectName: "historyAppName"
                                                    Layout.fillWidth: true
                                                    Layout.minimumWidth: 0
                                                    text: dashboard.appName(parent.modelData.name)
                                                    textFormat: Text.PlainText
                                                    wrapMode: Text.Wrap
                                                }
                                                StyledText {
                                                    objectName: "historyAppVersion"
                                                    Layout.preferredWidth: Style.fontSizeMedium * 15
                                                    Layout.minimumWidth: 0
                                                    text: parent.modelData.before && parent.modelData.after && parent.modelData.before !== parent.modelData.after
                                                        ? parent.modelData.before + " to " + parent.modelData.after
                                                        : (parent.modelData.after || parent.modelData.before || "")
                                                            + (historyGroup.modelData.key === "updated" && parent.modelData.after ? " (same version)" : "")
                                                    textFormat: Text.PlainText
                                                    wrapMode: Text.Wrap
                                                    color: Style.surfaceVariantText
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        Rectangle {
            objectName: "applyBar"
            Layout.fillWidth: true
            implicitHeight: applyActions.implicitHeight + Style.spacingS * 2
            visible: dashboard.currentTab === 0 || (dashboard.currentTab === 1 && dashboard.preview !== null)
                || dashboard.pendingPackages.length > 0 || dashboard.busy || dashboard.preparingInstall
            color: Style.surfaceContainerLow
            RowLayout {
                id: applyActions
                anchors.fill: parent
                anchors.margins: Style.spacingS
                StyledText {
                    objectName: "pendingSummary"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: diskSpace.busy || privacy.busy ? "Cleanup in progress..."
                        : diskSpace.confirmationOpen || privacy.confirmationOpen ? "Review the cleanup confirmation"
                        : dashboard.generationDeletionDialogOpen ? "Review the saved-version deletion"
                        : dashboard.busy ? (dashboard.searchingPackages ? "Searching..."
                        : dashboard.action === "generation-diff" ? "Loading app history..."
                        : dashboard.action === "generation-delete-preview" ? "Reviewing saved versions..."
                        : dashboard.action === "generation-delete" ? "Deleting saved versions..."
                        : dashboard.action === "status" ? "Reading system status..."
                        : dashboard.action === "check-upstream" ? "Checking for updates..."
                        : dashboard.action === "apply" ? "Installing changes..." : "Preparing changes...")
                        : dashboard.pendingPackages.length ? dashboard.pendingPackages.length + (dashboard.pendingPackages.length === 1 ? " change pending" : " changes pending")
                            + (dashboard.pendingPackages.some(p => p.action.startsWith("program-")) ? ". Related launchers and integrations are included." : "")
                        : dashboard.appliedSystem ? "Changes installed"
                        : dashboard.preview?.preparedUpdate && !dashboard.preview.sameSystem ? "System update ready to review"
                        : dashboard.preview?.sameSystem ? "Nothing to apply"
                        : dashboard.reviewLocalChanges ? "Saved changes ready to apply" : "Choose apps to install or remove"
                    wrapMode: Text.Wrap
                }
                DButton {
                    objectName: "cancelSelectionButton"
                    text: "Cancel"
                    variant: "text"
                    visible: dashboard.pendingPackages.length > 0
                    enabled: !dashboard.busy
                    onClicked: dashboard.pendingPackages = []
                }
                DButton {
                    objectName: "applyButton"
                    visible: dashboard.currentTab === 0 || (dashboard.currentTab === 1 && dashboard.preview !== null)
                        || dashboard.pendingPackages.length > 0
                        || dashboard.preparingInstall || (dashboard.busy && dashboard.action === "apply")
                    text: dashboard.pendingPackages.length ? "Apply (" + dashboard.pendingPackages.length + ")"
                        : dashboard.preview?.preparedUpdate && !dashboard.preview.sameSystem ? "Review system update" : "Apply changes"
                    busy: dashboard.preparingInstall || (dashboard.busy && dashboard.action === "apply")
                    enabled: dashboard.canBuild && (dashboard.preview?.preparedUpdate && !dashboard.preview.sameSystem
                        ? dashboard.canApply : dashboard.pendingPackages.length > 0 || dashboard.reviewLocalChanges || dashboard.canApply)
                    onClicked: dashboard.applyChanges()
                }
            }
        }
    }

    FloatingWindowControls {
        id: windowControls
        objectName: "windowControls"
        targetWindow: dashboard
    }

    DDialog {
        objectName: "generationDeletionDialog"
        anchors.fill: parent
        embedded: false
        opened: dashboard.generationDeletionDialogOpen
        visible: opened
        title: "Delete selected saved versions?"
        supportingText: "These versions will no longer be available for rollback. Administrator authentication is required."
        onRejected: { dashboard.generationDeletionDialogOpen = false; dashboard.generationDeletionPreview = null; }
        onAccepted: { dashboard.generationDeletionDialogOpen = false; dashboard.generationDeletionPreview = null; }
        StyledText {
            objectName: "generationDeletionSummary"
            width: parent.width
            text: (dashboard.generationDeletionPreview?.entries || []).map(entry =>
                "Version " + entry.number + " - " + Qt.formatDateTime(new Date(entry.created), "ddd d MMM yyyy, hh:mm:ss")).join("\n")
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        StyledText {
            width: parent.width
            text: "The boot menu will be refreshed. Your running system, current boot choice, configuration files and personal data are kept. This doesn't switch the running system."
            wrapMode: Text.Wrap
        }
        StyledText {
            width: parent.width
            text: "No garbage collection is run. Use Cleanup separately to reclaim files that are no longer referenced. Closing this window won't stop a started deletion. Don't run other system updates at the same time."
            wrapMode: Text.Wrap
        }
        actions: [
            DButton { objectName: "cancelGenerationDeletionButton"; text: "Cancel"; variant: "text"; onClicked: { dashboard.generationDeletionDialogOpen = false; dashboard.generationDeletionPreview = null; } },
            DButton { objectName: "confirmGenerationDeletionButton"; text: "Delete saved versions"; danger: true; enabled: !!dashboard.generationDeletionPreview && !helper.running; onClicked: dashboard.confirmGenerationDeletion() }
        ]
    }

    DDialog {
        objectName: "applyDialog"
        anchors.fill: parent
        embedded: false
        opened: dashboard.applyDialogOpen
        visible: opened
        title: dashboard.preview?.preparedUpdate ? "Install this system update?" : "Apply these changes?"
        supportingText: dashboard.preview?.preparedUpdate
            ? "Installs the system update shown below on this laptop. Changes saved only on this computer aren't included. Authentication is required."
            : "Applies all current local changes to this laptop, including other saved edits. Shared app choices also affect your other machines when they update. Authentication is required."
        onRejected: dashboard.applyDialogOpen = false
        onAccepted: dashboard.applyDialogOpen = false
        StyledText {
            width: parent.width
            text: "Laptop: " + (dashboard.state.machine || "This laptop")
            wrapMode: Text.Wrap
        }
        StyledText {
            objectName: "applySummary"
            width: parent.width
            text: dashboard.applicationRows.length ? dashboard.applicationRows.map(row => row.status + ": " + row.application + " " + row.version).join("\n")
                : dashboard.applicationNotice
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        StyledText {
            width: parent.width
            visible: dashboard.localEditsExcluded
            text: "Installing this update may undo configuration changes you've made on this laptop. Your configuration files will be kept."
            wrapMode: Text.Wrap
        }
        DCollapsibleSection {
            width: parent.width
            objectName: "applyTechnicalSection"
            title: "Technical details"
            StyledText {
                Layout.fillWidth: true
                text: "Profile: " + dashboard.code(dashboard.preview?.profile || dashboard.state.profile || "")
                    + "<br>Exact built system: " + dashboard.code(dashboard.applyTarget)
                textFormat: Text.RichText
                wrapMode: Text.Wrap
            }
        }
        StyledText {
            width: parent.width
            text: "Services may restart. Closing the app won't stop an installation. A failed installation may leave partial changes."
            wrapMode: Text.Wrap
        }
        actions: [
            DButton { text: "Cancel"; variant: "text"; onClicked: dashboard.applyDialogOpen = false },
            DButton { objectName: "confirmApplyButton"; text: dashboard.preview?.preparedUpdate ? "Install update" : "Apply"; enabled: dashboard.canApply; onClicked: dashboard.confirmApply() }
        ]
    }

    component StatusCard: Rectangle {
        id: statusCard
        property string heading: ""
        property string body: ""
        property bool richText: false
        property string codeBlock: ""
        function copyCode() {
            codeText.selectAll();
            codeText.copy();
            codeText.deselect();
        }
        implicitHeight: card.implicitHeight + Style.spacingL * 2
        color: Style.surfaceContainerLow
        radius: Style.cornerRadiusL
        ColumnLayout {
            id: card
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.margins: Style.spacingL
            spacing: Style.spacingS
            StyledText {
                Layout.fillWidth: true
                text: heading
                font.pixelSize: Style.fontSizeLarge
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
            }
            TextEdit {
                objectName: "cardBody"
                Layout.fillWidth: true
                visible: text !== ""
                text: body
                textFormat: statusCard.richText ? TextEdit.RichText : TextEdit.PlainText
                wrapMode: TextEdit.Wrap
                readOnly: true
                selectByMouse: true
                activeFocusOnTab: true
                Accessible.name: statusCard.heading
                color: Style.surfaceText
                selectionColor: Style.primary
                selectedTextColor: Style.primaryText
                font.family: Style.fontFor("ui")
                font.pixelSize: Style.fontSizeMedium
            }
            Rectangle {
                Layout.fillWidth: true
                visible: statusCard.codeBlock !== ""
                implicitHeight: codeText.implicitHeight + Style.spacingM * 2
                color: Style.surfaceContainerHighest
                radius: Style.cornerRadiusS
                TextEdit {
                    id: codeText
                    objectName: "codeBlock"
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: Style.spacingM
                    text: statusCard.codeBlock
                    textFormat: TextEdit.PlainText
                    wrapMode: TextEdit.Wrap
                    readOnly: true
                    selectByMouse: true
                    activeFocusOnTab: true
                    Accessible.name: statusCard.heading + " output"
                    color: Style.surfaceText
                    selectionColor: Style.primary
                    selectedTextColor: Style.primaryText
                    font.family: Style.fontFor("mono")
                    font.pixelSize: Style.fontSizeMedium
                }
            }
        }
    }
}
