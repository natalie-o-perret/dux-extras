import QtQuick
import QtTest
import Quickshell
import qs.DCommon.Common as DC

ShellRoot {
    ThemeBridge { id: theme }
    Component.onCompleted: dashboard.applyTheme(theme)
    NixWindow { id: dashboard }
    TextEdit { id: clipboardProbe; visible: false }
    Item {
        parent: dashboard.contentItem
        TestEvent { id: keyboard }
        TestResult { id: testEvents }
    }
    property int attempts: 0
    property var searchFixtureState: null
    property bool progressChecked: false
    property var packageFixture: null
    property var previewFixture: null
    property int editStep: 0
    // QTest waits can re-enter timed test phases before the current checks finish.
    property bool checking: false
    property real originalRowHeight: 0
    property bool waitingForSearch: false
    property int itemSearchDepth: 0
    property var browserProbe: null
    property real detailsReturnY: 0
    property real lastTypingTick: 0
    property real maxTypingGap: 0
    property var historyFixture: ({number: 2, previous: 1, diff: "dux-nix: added\nopencode: 2.2.4 -> 2.2.5", notice: "",
        applications: {
            added: [{name: "dux-nix", before: "", after: "0.1.0"}],
            updated: [{name: "opencode", before: "2.2.4", after: "2.2.5"}, {name: "dux-images", before: "0.1.0", after: "0.1.0"}],
            removed: [{name: "spotify", before: "1.2", after: ""}]
        }})
    Connections {
        target: dashboard
        function onCatalogueBusyChanged() {
            if (searchFixtureState !== null) {
                if (dashboard.catalogueBusy) Qt.callLater(checkSearchProgress);
                else {
                    dashboard.packageState = searchFixtureState;
                    finish.restart();
                }
            }
        }
    }
    Timer {
        id: finish
        interval: 300
        onTriggered: {
            check(progressChecked, "Catalogue progress was tested while the helper was running");
            const spinner = namedItems(dashboard.contentItem, "packageSearchSpinner")[0];
            check(!dashboard.catalogueBusy && !spinner.visible && !spinner.running, "Catalogue completion hides and stops the spinner");
            packageFixture = dashboard.packageState;
            previewFixture = dashboard.preview;
            searchFixtureState = null;
            originalRowHeight = packageRow("hello").implicitHeight;
            setHelper({"generation-diff": {historyDiff: historyFixture}});
            dashboard.historyDiff = null;
            editStep = -1;
            dashboard.currentTab = 2;
            namedItems(dashboard.contentItem, "generationSection")[0].toggle();
            check(dashboard.action === "generation-diff", "Opening a date loads changes without another button");
            editChecks.start();
        }
    }
    function packageRow(attribute) {
        return namedItems(dashboard.contentItem, "packageResult").find(row => row.modelData.attribute === attribute);
    }
    function setHelper(responses) {
        dashboard.helperCommand = ["python3", "-c", "import json, sys, time; time.sleep(0.1); print(json.dumps(json.loads("
            + JSON.stringify(JSON.stringify(responses)) + ")[sys.argv[1]]))"];
    }
    function setCatalogueHelper(state, packages) {
        dashboard.catalogueCommand = ["python3", "-c", "import time; time.sleep(0.2); print("
            + JSON.stringify(JSON.stringify({packageBrowser: {state: state, packages: packages, notice: ""}})) + ")"];
    }
    Timer {
        id: editChecks
        interval: 50
        repeat: true
        onTriggered: {
            if (checking || dashboard.busy || dashboard.catalogueBusy || dashboard.preparingInstall || dashboard.detailsBusy || dashboard.detailsLoading) return;
            checking = true;
            if (editStep === -1) {
                const history = namedItems(dashboard.contentItem, "timelineSection")[0];
                const names = namedItems(history, "historyAppName").map(item => item.text);
                const versions = namedItems(history, "historyAppVersion").map(item => item.text);
                check(names.includes("Software manager") && names.includes("OpenCode") && names.includes("Spotify"), "History lists real app names, not a vague this-app summary");
                check(versions.includes("2.2.4 to 2.2.5") && versions.includes("0.1.0 (same version)"), "History explains version upgrades and same-version refreshes");
                check(namedItems(history, "historyAppRow").length === 4 && !namedItems(history, "codeBlock").length
                    && !namedItems(history, "historyTechnicalSection").length, "History shows app lists without paths or nested raw logs");
                check(dashboard.preview.system === previewFixture.system && !dashboard.applyDialogOpen && !dashboard.packageEdits, "Reading history doesn't invalidate or activate a prepared change");
                dashboard.historyDiff = Object.assign({}, historyFixture, {applications: {added: [], updated: [], removed: []}});
                check(namedItems(history, "historyNotice")[0].text.includes("No apps were installed"), "A verified empty app comparison is plain English");
                dashboard.historyDiff = Object.assign({}, historyFixture, {applications: null, notice: "App changes aren't available for this version."});
                check(namedItems(history, "historyNotice")[0].text.includes("aren't available") && !namedItems(history, "historyAppRow").length, "Missing history is never presented as no changes");
                dashboard.historyDiff = historyFixture;
                dashboard.currentTab = 6;
                check(namedItems(dashboard.contentItem, "historyDiagnostics")[0].visible, "Raw history details remain in Diagnostics");
                dashboard.openHistoryNumber = 0;
                dashboard.currentTab = 0;
                setHelper({"package-details": {packageDetails: packageRow("hello").modelData},
                    "package-technical-details": {packageDetails: packageRow("hello").modelData}});
                namedItems(dashboard.contentItem, "packageSearchField")[0].text = "hello";
                dashboard.searchPackages("hello");
                const listScroll = namedItems(dashboard.contentItem, "appListScroll")[0];
                listScroll.contentY = 80;
                detailsReturnY = listScroll.contentY;
                editStep = 0;
                namedItems(packageRow("hello"), "packageDetailsButton")[0].clicked();
                check(dashboard.detailsRequest.action === "package-details" && dashboard.selectedPackage.attribute === "hello",
                    "Opening an app loads metadata independently of system operations");
                check(!dashboard.busy && dashboard.canBuild && dashboard.packageChoice(dashboard.selectedPackage).enabled,
                    "Fetching metadata doesn't block queued choices or Apply");
            } else if (editStep === 0) {
                check(packageRow("hello").implicitHeight === originalRowHeight, "Details never expand the table row");
                const dialog = namedItems(dashboard.contentItem, "packageDetailsPage")[0];
                const technical = namedItems(dialog, "packageTechnicalDetails")[0];
                check(dialog.visible && !technical.expanded && !namedItems(dashboard.contentItem, "packageDetailsDialog").length,
                    "Details are a full page, with no modal or technical plumbing by default");
                check(!namedItems(dashboard.contentItem, "packagesSection")[0].visible
                    && namedItems(dashboard.contentItem, "mainTabs")[0].visible
                    && namedItems(dialog, "packageDetailsIcon")[0].visible, "App details stay inside Packages with top-level tabs visible");
                const detailsTabs = namedItems(dashboard.contentItem, "mainTabs")[0];
                const selected = dashboard.selectedPackage;
                for (const index of [1, 2, 3, 4, 5, 6]) {
                    detailsTabs.tabClicked(index);
                    check(!dialog.visible && !namedItems(dashboard.contentItem, "packageBackButton")[0].visible
                        && dashboard.selectedPackage === selected && detailsTabs.visible,
                        "Other tabs are independent of package details and retain its navigation state");
                }
                detailsTabs.tabClicked(0);
                check(dialog.visible && dashboard.selectedPackage === selected && dashboard.packageQuery === "hello",
                    "Returning to Packages restores its app page and query");
                check(namedItems(dialog, "packageLicense")[0].text.includes("GNU General Public License"), "Details show the effective licence");
                check(namedItems(dialog, "packageHomepage")[0].enabled, "Web homepage links can open");
                const detailAction = namedItems(dialog, "packageDetailsAction")[0];
                detailAction.clicked();
                check(detailAction.text === "Undo" && dashboard.pendingPackages.length === 1 && !dashboard.busy, "Details queue the same instant choice as the app list");
                check(namedItems(dashboard.contentItem, "applyButton")[0].enabled, "The shared bottom Apply action remains usable from details");
                detailAction.clicked();
                check(dashboard.pendingPackages.length === 0 && !dashboard.busy, "Details can undo without writing configuration");
                technical.toggle();
                const technicalDeadline = Date.now() + 3000;
                while (dashboard.detailsBusy && Date.now() < technicalDeadline) testEvents.wait(1);
                check(dashboard.selectedPackage.technicalLoaded, "Technical evaluation runs only when expanded");
                namedItems(dialog, "copyPackageCommand")[0].clicked();
                clipboardProbe.paste();
                check(clipboardProbe.text === dashboard.selectedPackage.temporaryCommand, "The technical command copies without executing it");
                const hello = packageRow("hello").modelData;
                const detailsHelper = dashboard.helperCommand;
                dashboard.closePackage();
                dashboard.helperCommand = ["python3", "-c", "import json,sys,time; time.sleep(0.2); print(json.dumps({'packageDetails': {'attribute': sys.argv[2], 'description': 'Old slow response'}}))"];
                dashboard.showPackage({attribute: "slow-details", description: "Slow metadata"});
                check(dashboard.detailsBusy && !dashboard.busy && dashboard.canBuild,
                    "Even slow details leave the system workflow responsive");
                const slowChoice = namedItems(dialog, "packageDetailsAction")[0];
                slowChoice.clicked();
                check(dashboard.pendingPackages[0]?.attribute === "slow-details" && dashboard.detailsBusy,
                    "Install can queue immediately while metadata is still loading");
                slowChoice.clicked();
                check(!dashboard.pendingPackages.length, "Undo also works while metadata loads");
                dashboard.showPackage(hello);
                check(!dashboard.detailsLoading && dashboard.selectedPackage.technicalLoaded,
                    "Reopening cached details is immediate while another request is still running");
                const staleDeadline = Date.now() + 3000;
                while (dashboard.detailsBusy && Date.now() < staleDeadline) testEvents.wait(1);
                check(dashboard.selectedPackage.attribute === "hello" && dashboard.selectedPackage.description !== "Old slow response",
                    "A late response cannot replace the current app");
                const cachedRevision = dashboard.detailsRevision;
                dashboard.packageState = Object.assign({}, dashboard.packageState);
                check(dashboard.detailsRevision > cachedRevision && !Object.keys(dashboard.packageDetailsCache).length,
                    "Package-state refresh invalidates cached metadata");
                dashboard.helperCommand = ["python3", "-c", "import json; print(json.dumps({'error': 'Metadata unavailable'}))"];
                dashboard.showPackage(hello);
                const failureDeadline = Date.now() + 3000;
                while (dashboard.detailsBusy && Date.now() < failureDeadline) testEvents.wait(1);
                check(dashboard.detailsError.includes("Metadata unavailable") && !dashboard.busy
                    && dashboard.packageChoice(dashboard.selectedPackage).enabled,
                    "Metadata failure is visible without blocking package choices");
                dashboard.helperCommand = detailsHelper;
                namedItems(dialog, "retryPackageDetailsButton")[0].clicked();
                const retryDeadline = Date.now() + 3000;
                while (dashboard.detailsBusy && Date.now() < retryDeadline) testEvents.wait(1);
                check(dashboard.selectedPackage.detailsLoaded && !dashboard.detailsError, "Failed metadata requests can be retried");
                dashboard.selectedPackage = packageFixture.results.find(p => p.attribute === "older-app") || {homepages: ["file:///bad"]};
                check(!namedItems(dialog, "packageHomepage")[0].enabled && !namedItems(dialog, "copyPackageCommand")[0].enabled, "Missing metadata and non-web links stay safe");
                namedItems(dashboard.contentItem, "packageBackButton")[0].clicked();
                testEvents.waitForRendering(browserProbe, 1000);
                const returnedList = namedItems(dashboard.contentItem, "appListScroll")[0];
                check(!dashboard.selectedPackage && Math.abs(returnedList.contentY - Math.max(0, Math.min(detailsReturnY, returnedList.contentHeight - returnedList.height))) <= 1,
                    "Back returns to the same list position");
                dashboard.selectedPackage = packageFixture.results[0];
                testEvents.waitForRendering(dialog, 1000);
                namedItems(dashboard.contentItem, "packageBackButton")[0].forceActiveFocus();
                check(keyboard.keyClick(Qt.Key_Escape, Qt.NoModifier, 0) && !dashboard.selectedPackage,
                    "Escape leaves the app page without clearing the search");
                testEvents.waitForRendering(browserProbe, 1000);
                check(dashboard.packageQuery === "hello" && namedItems(dashboard.contentItem, "packageSearchField")[0].text === "hello",
                    "Back and Escape preserve the original search text");
                dashboard.selectedPackage = packageFixture.results[0];
                testEvents.waitForRendering(dialog, 1000);
                namedItems(dashboard.contentItem, "packageBackButton")[0].forceActiveFocus();
                check(keyboard.keyClick(Qt.Key_Left, Qt.AltModifier, 0) && !dashboard.selectedPackage,
                    "Alt+Left also returns from the app page");
                testEvents.waitForRendering(browserProbe, 1000);
                const search = namedItems(dashboard.contentItem, "packageSearchField")[0];
                search.text = "hello";
                dashboard.searchPackages("hello");
                let install = namedItems(packageRow("hello"), "packageResultAction")[0];
                install.clicked();
                check(!dashboard.busy && dashboard.pendingPackages.length === 1 && install.text === "Undo", "Install queues instantly without saving or starting a helper");
                const clear = namedItems(search, "clearButton")[0];
                check(clear.visible && clear.iconName === "close" && !!clear.Accessible.name, "Search has an accessible clear X");
                const pending = JSON.stringify(dashboard.pendingPackages);
                clear.clicked();
                check(search.text === "" && search.getActiveFocus() && !dashboard.packageQuery
                    && namedItems(dashboard.contentItem, "catalogueHeading")[0].text === "Discover something useful"
                    && !namedItems(dashboard.contentItem, "packageSearchSummary")[0].visible
                    && JSON.stringify(dashboard.pendingPackages) === pending && !dashboard.busy, "Clear resets the input and results without changing choices or starting a helper");
                check(!clear.visible, "The clear X hides when the input is empty");
                search.text = "hello";
                dashboard.searchPackages("hello");
                check(keyboard.keyClick(Qt.Key_Escape, Qt.NoModifier, 0), "Escape reaches the focused search input");
                check(search.text === "" && search.getActiveFocus() && !clear.visible
                    && !dashboard.packageQuery && namedItems(dashboard.contentItem, "packageResult").length === 5
                    && !namedItems(dashboard.contentItem, "packageSearchSummary")[0].visible
                    && dashboard.packageState.fingerprint === packageFixture.fingerprint
                    && JSON.stringify(dashboard.packageState.configured) === JSON.stringify(packageFixture.configured)
                    && JSON.stringify(dashboard.pendingPackages) === pending && !dashboard.busy, "Escape clears input and results, keeping focus, choices and save metadata without starting a helper");
                check(keyboard.keyClick(Qt.Key_Escape, Qt.NoModifier, 0) && search.getActiveFocus(), "Escape on an empty search keeps focus");
                const views = namedItems(dashboard.contentItem, "packageViews")[0];
                views.selectionChanged(2);
                check(namedItems(dashboard.contentItem, "packageResult").length === 1 && !!packageRow("hello"), "Pending keeps queued choices accessible after clearing search");
                views.selectionChanged(0);
                install = namedItems(packageRow("hello"), "packageResultAction")[0];
                check(!packageRow("hello").declared && namedItems(packageRow("hello"), "packagePendingStatus")[0].text === "Will install", "Queued is not mislabelled as installed");
                install.clicked();
                check(dashboard.pendingPackages.length === 0 && install.text === "Install", "Undo cancels without writing");
                install.clicked();
                namedItems(packageRow("ripgrep"), "packageResultAction")[0].clicked();
                check(dashboard.pendingPackages.length === 2, "Several choices share one Apply action");
                const tabs = namedItems(dashboard.contentItem, "mainTabs")[0];
                tabs.tabClicked(2);
                check(dashboard.pendingPackages.length === 2 && !namedItems(dashboard.contentItem, "packagesSection")[0].visible
                    && namedItems(dashboard.contentItem, "timelineSection")[0].visible, "Changing tabs preserves the queued selection");
                check(namedItems(dashboard.contentItem, "applyButton")[0].visible, "Pending changes remain accessible from History");
                tabs.tabClicked(0);
                check(namedItems(dashboard.contentItem, "packageSearchField")[0].text === "", "Returning to Packages preserves the cleared search");
                const updates = namedItems(dashboard.contentItem, "updatesSection")[0];
                tabs.tabClicked(1);
                check(updates.visible && !namedItems(dashboard.contentItem, "packagesSection")[0].visible
                    && dashboard.pendingPackages.length === 2, "Updates is separate from the catalogue and preserves queued app choices");
                check(!namedItems(updates, "systemUpdateButton")[0].enabled, "Published updates cannot bypass queued app choices");
                namedItems(dashboard.contentItem, "cancelSelectionButton")[0].clicked();
                check(dashboard.pendingPackages.length === 0 && !dashboard.busy, "Cancel discards all unsaved choices");
                check(!namedItems(updates, "systemUpdateButton")[0].visible, "Clearing the queue doesn't skip checking for updates");
                tabs.tabClicked(0);
                install.clicked();
                namedItems(packageRow("ripgrep"), "packageResultAction")[0].clicked();
                search.text = "hello";
                dashboard.searchPackages("hello");
                dashboard.contentItem.Window.window.width = 650;
                setHelper({"package-save": {packageState: {configured: ["hello"], fingerprint: "e".repeat(64)}, packageEdited: true}, build: {preview: previewFixture}});
                editStep = 1;
                namedItems(dashboard.contentItem, "applyButton")[0].clicked();
                check(dashboard.action === "package-save" && dashboard.helperArguments()[2] === "d".repeat(64), "Apply submits one batch with the original fingerprint");
                check(JSON.parse(dashboard.helperArguments()[1]).length === 2, "The whole selection is saved together");
            } else if (editStep === 1) {
                check(dashboard.applyDialogOpen && dashboard.canApply && dashboard.action === "build", "Apply automatically prepares changes then asks for confirmation, never installs silently");
                const confirmation = namedItems(dashboard.contentItem, "applyDialog")[0];
                check(dashboard.contentItem.width === 650 && confirmation.contentItem.width > 0 && confirmation.contentItem.width < 650, "Confirmation fits at minimum window width");
                check(dashboard.pendingPackages.length === 0 && dashboard.packageEdits && !!packageRow("hello"), "Saved choices keep the search results visible");
                check(namedItems(dashboard.contentItem, "applySummary")[0].text.includes("OpenCode"), "Confirmation includes other local application changes");
                check(keyboard.keyClick(Qt.Key_Escape, Qt.NoModifier, 0), "Escape reaches the confirmation dialog");
                check(!dashboard.applyDialogOpen && namedItems(dashboard.contentItem, "packageSearchField")[0].text === "hello"
                    && !!packageRow("hello"), "Dialog Escape cancels confirmation without clearing search or results");
                dashboard.applyChanges();
                check(dashboard.applyDialogOpen && !dashboard.busy, "A prepared selection can reopen confirmation without rebuilding");
                dashboard.applyDialogOpen = false;
                dashboard.editPackage("package-remove", "hello");
                setHelper({"package-save": {error: "Configuration changed. Refresh the package list before editing."}});
                editStep = 2;
                dashboard.applyChanges();
            } else if (editStep === 2) {
                check(dashboard.pendingPackages.length === 1 && !!packageRow("hello") && !dashboard.canApply && !dashboard.applyDialogOpen, "Failed saves keep the selection and cannot apply an old preview");
                check(dashboard.error.includes("Configuration changed") && namedItems(dashboard.contentItem, "packageError")[0].visible, "Failed saves have visible errors");
                dashboard.pendingPackages = [];
                setHelper({build: {error: "Build failed"}});
                editStep = 3;
                dashboard.applyChanges();
            } else if (editStep === 3) {
                check(dashboard.error === "Build failed" && !dashboard.applyDialogOpen && !dashboard.canApply, "A failed build stops the install workflow");
                setHelper({build: {preview: Object.assign({}, previewFixture, {warning: "Configuration changed"})}});
                editStep = 4;
                dashboard.applyChanges();
            } else if (editStep === 4) {
                check(!dashboard.applyDialogOpen && !dashboard.canApply, "A stale build never opens an actionable confirmation");
                const refreshed = Object.assign({}, packageFixture, {configured: ["hello"], fingerprint: "e".repeat(64),
                    results: packageFixture.results.map(p => ["hello", "ripgrep"].includes(p.attribute)
                        ? Object.assign({}, p, {configuredElsewhere: p.attribute === "hello", owners: p.attribute === "hello" ? ["editable"] : []}) : p)});
                setHelper({build: {preview: previewFixture}, apply: {applied: previewFixture.system}});
                setCatalogueHelper(refreshed, refreshed.results.map(p => Object.assign({}, p, {featured: true})));
                editStep = 5;
                dashboard.applyChanges();
            } else if (editStep === 5) {
                check(dashboard.applyDialogOpen && dashboard.canApply, "Retry prepares a fresh confirmation");
                editStep = 6;
                namedItems(dashboard.contentItem, "confirmApplyButton")[0].clicked();
                check(dashboard.action === "apply", "Only explicit confirmation starts activation (fake helper in this test)");
            } else if (editStep === 6) {
                check(!!dashboard.appliedSystem && !dashboard.packageEdits && !dashboard.applyDialogOpen, "Successful installation clears pending state");
                namedItems(dashboard.contentItem, "packageSearchField")[0].text = "";
                const catalogueDeadline = Date.now() + 3000;
                while ((dashboard.catalogueBusy || packageRow("hello")?.configuration !== "editable"
                    || packageRow("ripgrep")?.configuration !== "Not configured")
                    && Date.now() < catalogueDeadline) testEvents.wait(1);
                check(packageRow("hello").configuration === "editable" && packageRow("ripgrep").configuration === "Not configured", "Installation refreshes real ownership rather than guessing after removal");
                dashboard.currentTab = 1;
                setHelper({"check-upstream": {status: Object.assign({}, dashboard.state, {canApply: true})},
                    "prepare-update": {preview: Object.assign({}, previewFixture, {preparedUpdate: true}),
                    status: Object.assign({}, dashboard.state, {canApply: true})}});
                editStep = 7;
                namedItems(dashboard.contentItem, "upstreamButton")[0].clicked();
                check(dashboard.action === "check-upstream" && !dashboard.applyDialogOpen,
                    "Check for updates never prepares or installs a system");
            } else if (editStep === 7) {
                check(dashboard.lastUpstreamCheck !== "Not yet" && namedItems(dashboard.contentItem, "systemUpdateButton")[0].visible,
                    "A successful check reveals Review changes when updates are available");
                editStep = 8;
                namedItems(dashboard.contentItem, "systemUpdateButton")[0].clicked();
                check(dashboard.action === "prepare-update", "Review changes prepares an isolated update, not an installation");
            } else {
                check(dashboard.applyDialogOpen && dashboard.canApply && dashboard.localEditsExcluded, "System updates also prepare a confirmation with the local-edit warning");
                const updateDialog = namedItems(dashboard.contentItem, "applyDialog")[0];
                check(updateDialog.title === "Install this system update?"
                    && updateDialog.supportingText.includes("aren't included")
                    && !updateDialog.supportingText.includes("Applies all current local changes")
                    && namedItems(dashboard.contentItem, "confirmApplyButton")[0].text === "Install update",
                    "Update confirmation names the exact action and doesn't claim to include local changes");
                dashboard.applyDialogOpen = false;
                namedItems(dashboard.contentItem, "systemUpdateButton")[0].clicked();
                check(dashboard.applyDialogOpen && !dashboard.busy, "Review can reopen a prepared update without rebuilding or installing it");
                dashboard.applyDialogOpen = false;
                stop();
                dashboard.preview = null;
                dashboard.packageState = packageFixture;
                dashboard.appliedSystem = "";
                dashboard.error = "";
                dashboard.editPackage("package-add", "hello");
                dashboard.contentItem.Window.window.width = 980;
                const screenshot = Quickshell.env("DUX_NIX_SCREENSHOT");
                if (screenshot) {
                    dashboard.contentItem.Window.window.height = 900;
                    dashboard.pendingPackages = [];
                    dashboard.currentTab = 0;
                    dashboard.packageIndex = [
                        {attribute: "firefox", displayName: "Firefox", description: "Browse the web privately and securely", version: "154.0.1", icon: "material:public", category: "Internet", featured: true, installed: true, installedVersion: "154.0.1", configuredElsewhere: true, owners: ["editable"]},
                        {attribute: "blender", displayName: "Blender", description: "Create 3D models, animations and visual effects", version: "5.0", icon: "material:view_in_ar", category: "Photo & video", featured: true, configuredElsewhere: false, owners: []},
                        {attribute: "inkscape", displayName: "Inkscape", description: "Draw and edit scalable vector graphics", version: "1.4", icon: "material:draw", category: "Photo & video", featured: true, configuredElsewhere: false, owners: []},
                        {attribute: "vlc", displayName: "VLC", description: "Play your music and videos", version: "3.0.23", icon: "material:play_circle", category: "Music & audio", featured: true, configuredElsewhere: false, owners: []},
                        {attribute: "signal-desktop", displayName: "Signal", description: "Private conversations with friends and family", version: "7.85", icon: "material:chat", category: "Communication", featured: true, configuredElsewhere: true, owners: ["editable"]},
                        {attribute: "opencode", displayName: "OpenCode", description: "An AI coding agent for your terminal", version: "2.2.5", icon: "material:terminal", category: "Development", featured: true, configuredElsewhere: true, owners: ["system"]}
                    ];
                    dashboard.packageState = {configured: ["firefox"], fingerprint: "f".repeat(64)};
                    capture.restart();
                } else complete();
            }
            checking = false;
        }
    }
    Timer {
        id: typingHeartbeat
        interval: 16
        repeat: true
        onTriggered: {
            const now = Date.now();
            maxTypingGap = Math.max(maxTypingGap, now - lastTypingTick);
            lastTypingTick = now;
        }
    }
    Timer {
        id: capture
        interval: 300
        onTriggered: dashboard.contentItem.children[0].grabToImage(image => {
            check(image.saveToFile(Quickshell.env("DUX_NIX_SCREENSHOT")), "Screenshot saved");
            complete();
        })
    }
    Timer {
        // Leave time for diagnostics before the build's 30-second process timeout.
        interval: 25000
        running: true
        onTriggered: check(false, "UI test timed out: edit=" + editStep + ", generation=" + generationStep
            + ", cleanup=" + cleanupStep + ", checking=" + checking + ", detailsBusy=" + dashboard.detailsBusy)
    }
    function check(condition, message) {
        if (!condition) {
            console.error("DUX_NIX_TEST_FAIL: " + message);
            Qt.exit(1);
        }
    }
    function complete() {
        generationChecks.start();
    }
    property int generationStep: 0
    property var generationQueue: null
    property var generationPlan: null
    function checkGenerationRanges(history) {
        const original = dashboard.state;
        const entries = original.generations;
        const extra = number => ({number: number, created: "2026-12-11T10:00:00+00:00", available: true, deletable: true});
        dashboard.state = Object.assign({}, original, {generations: [entries[2], extra(9), entries[0], entries[3], entries[1], extra(10)]});
        function box(number) { return namedItems(history, "generationSelect").find(item => item.generationNumber === number); }
        function click(number, modifiers) {
            const checkbox = box(number);
            testEvents.waitForRendering(checkbox, 1000);
            check(keyboard.mouseClick(checkbox, checkbox.width / 2, checkbox.height / 2, Qt.LeftButton, modifiers, 0), "Checkbox receives a mouse click");
        }
        dashboard.selectGeneration(dashboard.state.generations[5]);
        click(7, Qt.NoModifier);
        click(8, Qt.ShiftModifier);
        check([7, 9, 8, 10].every(number => dashboard.generationSelection.includes(number))
            && dashboard.generationSelection.length === 4 && !box(2).checked && !box(1).checked,
            "Shift-click selects the displayed range, skips protected versions and keeps outside choices");
        check(dashboard.generationSelectionAnchor === 7, "Repeated range gestures keep the original anchor");
        click(9, Qt.ShiftModifier);
        check(dashboard.generationSelection.length === 2 && box(10).checked && box(8).checked
            && !box(7).checked && !box(9).checked, "Shift-clicking a checked endpoint clears only that range");
        click(8, Qt.NoModifier);
        click(7, Qt.ShiftModifier);
        check([7, 9, 8, 10].every(number => dashboard.generationSelection.includes(number))
            && dashboard.generationSelection.length === 4, "Reverse ranges follow displayed order, not generation numbers");
        namedItems(history, "clearGenerationSelectionButton")[0].clicked();
        check(!dashboard.generationSelection.length && dashboard.generationSelectionAnchor === 0, "Clear selection resets the range anchor");
        click(9, Qt.ShiftModifier);
        check(dashboard.generationSelection.join() === "9", "Shift-click without an anchor acts like a single click");
        click(7, Qt.NoModifier);
        dashboard.state = Object.assign({}, dashboard.state, {generations: dashboard.state.generations.filter(entry => entry.number !== 7)});
        check(dashboard.generationSelectionAnchor === 0, "A removed anchor cannot select an unrelated range after refresh");
        click(8, Qt.ShiftModifier);
        check(dashboard.generationSelection.length === 2 && box(9).checked && box(8).checked,
            "A stale anchor falls back to one checkbox, preserving the other choices");
        dashboard.generationSelection = [];
        dashboard.state = original;
    }
    Timer {
        id: generationChecks
        interval: 50
        repeat: true
        onTriggered: {
            if (checking || (dashboard.busy && !dashboard.generationDeletionDialogOpen)) return;
            // Wait for result handling, not just the process's running flag.
            if ([1, 2, 4, 5].includes(generationStep) && !dashboard.generationDeletionPreview) return;
            if ([3, 6].includes(generationStep) && dashboard.generationDeletionRequest) return;
            checking = true;
            const history = namedItems(dashboard.contentItem, "timelineSection")[0];
            if (generationStep === 0) {
                dashboard.currentTab = 2;
                dashboard.openHistoryNumber = 0;
                dashboard.preview = previewFixture;
                generationQueue = JSON.stringify(dashboard.pendingPackages);
                generationChecks.stop();
                checkGenerationRanges(history);
                generationChecks.start();
                const boxes = namedItems(history, "generationSelect");
                check(boxes.length === 4 && boxes.slice(0, 2).every(box => !box.enabled && !box.checked),
                    "Current, selected and startup versions have disabled checkboxes");
                boxes[2].clicked();
                boxes[3].clicked();
                check(dashboard.generationSelection.length === 2 && boxes[2].checked && boxes[3].checked,
                    "Saved versions can be selected independently without loading details");
                boxes[3].clicked();
                check(dashboard.generationSelection.join() === "7" && !boxes[3].checked,
                    "Unchecking one version preserves the other selection");
                check(!namedItems(history, "generationSection").some(row => row.expanded),
                    "Selecting a checkbox never expands app changes");
                dashboard.contentItem.Window.window.width = 650;
                testEvents.waitForRendering(history, 1000);
                const row = namedItems(history, "generationRow")[2];
                const date = namedItems(row, "generationDate")[0];
                const status = namedItems(row, "generationStatus")[0];
                check(date.width > 0 && date.mapToItem(row, date.width, 0).x <= status.mapToItem(row, 0, 0).x,
                    "Date and status columns fit without overlap at minimum width");
                generationPlan = {numbers: [7], token: "g".repeat(64), entries: [dashboard.state.generations[2]]};
                setHelper({"generation-delete-preview": {generationDeletionPreview: generationPlan},
                    "generation-delete": {generationDeleted: [7], status: Object.assign({}, dashboard.state,
                        {generations: dashboard.state.generations.filter(entry => entry.number !== 7)})}});
                namedItems(history, "reviewGenerationDeletionButton")[0].clicked();
            } else if (generationStep === 1) {
                check(dashboard.generationDeletionDialogOpen && !dashboard.canBuild
                    && !namedItems(dashboard.contentItem, "mainTabs")[0].enabled,
                    "Review displays a modal and excludes competing operations");
                const dialog = namedItems(dashboard.contentItem, "generationDeletionDialog")[0];
                check(dialog.contentItem.width > 0 && dialog.contentItem.width < 650
                    && namedItems(dialog, "generationDeletionSummary")[0].text.includes("Version 7"),
                    "Confirmation fits and identifies the reviewed version and date");
                check(keyboard.keyClick(Qt.Key_Escape, Qt.NoModifier, 0), "Escape reaches generation confirmation");
                check(!dashboard.generationDeletionDialogOpen && !dashboard.busy
                    && dashboard.generationSelection.join() === "7" && dashboard.action === "generation-delete-preview",
                    "Cancelling keeps selection without starting deletion");
                dashboard.reviewGenerationDeletion();
            } else if (generationStep === 2) {
                namedItems(dashboard.contentItem, "confirmGenerationDeletionButton")[0].clicked();
                check(dashboard.action === "generation-delete" && dashboard.helperArguments()[1] === "[7]"
                    && dashboard.helperArguments()[2] === generationPlan.token && !dashboard.generationDeletionDialogOpen,
                    "Only explicit confirmation launches the reviewed deletion, retaining its arguments");
            } else if (generationStep === 3) {
                check(!dashboard.state.generations.some(entry => entry.number === 7)
                    && !dashboard.generationSelection.length && dashboard.generationDeletionNotice.includes("Deleted 1"),
                    "Confirmed fake deletion refreshes History and clears selection");
                check(JSON.stringify(dashboard.pendingPackages) === generationQueue && dashboard.preview.system === previewFixture.system,
                    "Review, cancellation and deletion preserve queued apps and prepared builds");
                dashboard.selectGeneration(dashboard.state.generations.find(entry => entry.number === 8));
                setHelper({"generation-delete-preview": {generationDeletionPreview: {numbers: [8], token: "h".repeat(64), entries: [dashboard.state.generations.find(entry => entry.number === 8)]}},
                    "generation-delete": {error: "Boot menu refresh failed. See Diagnostics.", status: Object.assign({}, dashboard.state,
                        {generations: dashboard.state.generations.filter(entry => entry.number !== 8)})}});
                dashboard.reviewGenerationDeletion();
            } else if (generationStep === 4) {
                dashboard.state = Object.assign({}, dashboard.state);
                check(!dashboard.generationDeletionDialogOpen && !dashboard.generationDeletionPreview
                    && dashboard.generationDeletionNotice.includes("Review"), "Refreshed state invalidates an open review");
                dashboard.reviewGenerationDeletion();
            } else if (generationStep === 5) {
                dashboard.confirmGenerationDeletion();
            } else {
                check(dashboard.error.includes("Boot menu") && namedItems(dashboard.contentItem, "packageError")[0].visible
                    && !dashboard.state.generations.some(entry => entry.number === 8) && !dashboard.generationSelection.length,
                    "Failed deletion still refreshes partial results and shows a visible error");
                check(JSON.stringify(dashboard.pendingPackages) === generationQueue && dashboard.preview.system === previewFixture.system,
                    "A deletion failure also preserves the app queue and prepared build");
                dashboard.error = "";
                dashboard.contentItem.Window.window.width = 980;
                stop();
                cleanupStep = 0;
                cleanupChecks.start();
            }
            ++generationStep;
            checking = false;
        }
    }
    function done() {
        console.log("DUX_NIX_TEST_PASS");
        namedItems(dashboard.contentItem, "closeWindow")[0].clicked();
    }
    property int cleanupStep: 0
    Timer {
        id: cleanupChecks
        interval: 50
        repeat: true
        onTriggered: {
            if (checking) return;
            checking = true;
            const storage = namedItems(dashboard.contentItem, "storagePanel")[0];
            const privacy = namedItems(dashboard.contentItem, "privacyPanel")[0];
            if (storage.busy || privacy.busy) { checking = false; return; }
            if (cleanupStep === 0) {
                check(storage.report === null && privacy.report === null && !storage.busy && !privacy.busy,
                    "Cleanup and Privacy never scan or delete on startup or tab navigation");
                check(storage.formatBytes(undefined) === "Unknown" && storage.formatBytes(1073741824) === "1.0 GiB",
                    "Unknown sizes stay unknown and known sizes use binary units");
                const report = {disk: {total: 100000000000, free: 20000000000}, scannedAt: "2026-12-17T12:00:00Z",
                    warnings: ["Partial scan"], podman: {rows: []}, folders: [],
                    actions: [{id: "nix-gc", title: "Unreferenced Nix paths", available: true, warning: "Saved generations are kept."}]};
                const plan = {id: "nix-gc", title: "Unreferenced Nix paths", token: "fixture", command: ["nix", "--store", "daemon", "store", "gc"], warning: "Saved generations are kept."};
                storage.helperCommand = ["python3", "-c", "import json,sys,time; time.sleep(0.1); replies="
                    + JSON.stringify(JSON.stringify({scan: {storage: report}, preview: {plan: plan}, clean: {cleaned: "nix-gc", output: "Fake cleanup only"}}))
                    + "; print(json.dumps(json.loads(replies)[sys.argv[1]]))"];
                dashboard.currentTab = 3;
                dashboard.preview = {sameSystem: false};
                storage.launch("scan");
                check(!storage.busy && storage.systemBusy, "Prepared system previews are protected from Nix garbage collection");
                namedItems(dashboard.contentItem, "discardCleanupPreviewButton")[0].clicked();
                check(dashboard.preview === null && dashboard.pendingPackages.length > 0,
                    "Discarding a build preview keeps queued choices");
                namedItems(storage, "scanStorageButton")[0].clicked();
                check(storage.busy && dashboard.busy && !dashboard.canBuild, "Scanning blocks competing system operations, including process startup");
            } else if (cleanupStep === 1) {
                check(storage.report?.warnings[0] === "Partial scan", "Partial measurements remain visible");
                namedItems(storage, "reviewCleanupButton")[0].clicked();
            } else if (cleanupStep === 2) {
                check(storage.confirmationOpen && !storage.busy && dashboard.busy, "Preview waits for explicit cleanup confirmation");
                check(!namedItems(dashboard.contentItem, "mainTabs")[0].enabled && !dashboard.canBuild,
                    "Confirmation cannot be hidden by switching tabs or bypassed by Apply");
                namedItems(storage, "cancelCleanupButton")[0].clicked();
                check(!storage.confirmationOpen && !storage.busy && storage.plan === null, "Cancel never executes cleanup");
                namedItems(storage, "reviewCleanupButton")[0].clicked();
            } else if (cleanupStep === 3) {
                namedItems(storage, "confirmCleanupButton")[0].clicked();
                check(storage.busy && storage.stale && !storage.confirmationOpen, "Explicit confirmation starts only the selected cleanup");
            } else if (cleanupStep === 4) {
                check(storage.notice.includes("completed") && storage.output === "Fake cleanup only" && storage.stale,
                    "Successful cleanup preserves output and marks measurements stale");
                privacy.helperCommand = ["python3", "-c", "import json,sys,time; time.sleep(0.1); replies="
                    + JSON.stringify(JSON.stringify({"privacy-scan": {storage: {actions: [
                        {id: "recent-files", title: "Desktop recent files", available: true, warning: "2 recent entries"},
                        {id: "journals", title: "System and user journals", available: true, warning: "Administrator authentication required. Removes audit history for all users."},
                        {id: "system-logs", title: "Recognised system log files", available: true, warning: "Unknown files are kept."},
                        {id: "browser:chromium:history", title: "Browser browsing and form history", available: true, warning: "Passwords and bookmarks are kept."},
                        {id: "browser:chromium:cache", title: "Browser cache", available: false, warning: "Close this browser first."}]}},
                        preview: {plan: {id: "recent-files", title: "Desktop recent files", entries: 2, token: "privacy-fixture", cachePath: "/example/recently-used.xbel", warning: "Files are kept."}},
                        clean: {cleaned: "recent-files", output: "Fake recent list cleared"}}))
                    + "; print(json.dumps(json.loads(replies)[sys.argv[1]]))"];
                dashboard.currentTab = 4;
                namedItems(privacy, "scanStorageButton")[0].clicked();
            } else if (cleanupStep === 5) {
                check(privacy.report.actions.length === 5 && !privacy.report.disk
                    && namedItems(privacy, "reviewCleanupButton").length === 5
                    && !namedItems(privacy, "reviewCleanupButton")[4].enabled,
                    "Privacy offers separate recent files, journals, log files and browser actions, blocking an open browser");
                namedItems(privacy, "reviewCleanupButton")[0].clicked();
            } else if (cleanupStep === 6) {
                check(privacy.confirmationOpen && dashboard.busy && !storage.busy, "Privacy has its own explicit confirmation");
                check(keyboard.keyClick(Qt.Key_Escape, Qt.NoModifier, 0), "Escape reaches Privacy confirmation");
                check(!privacy.confirmationOpen && !privacy.busy, "Escape cancels without clearing recent files");
                namedItems(privacy, "reviewCleanupButton")[0].clicked();
            } else if (cleanupStep === 7) {
                namedItems(privacy, "confirmCleanupButton")[0].clicked();
            } else if (cleanupStep === 8) {
                check(privacy.notice.includes("completed") && privacy.output === "Fake recent list cleared", "Privacy only clears after explicit confirmation");
                privacy.helperCommand = ["python3", "-c", "import json; print(" + JSON.stringify(JSON.stringify({plan: {
                    id: "journals", title: "System and user journals", token: "journal-fixture",
                    warning: "Removes audit history for all users. Administrator authentication required.",
                    summary: "Active journals rotate. New records can be written immediately.", command: ["journalctl", "--rotate", "--vacuum-size=1"]}})) + ")"];
                namedItems(privacy, "reviewCleanupButton")[1].clicked();
            } else if (cleanupStep === 9) {
                const dialog = namedItems(privacy, "cleanupDialog")[0];
                check(privacy.confirmationOpen && dialog.title.includes("journals") && dialog.supportingText.includes("all users"),
                    "Journal clearing has its own explicit warning and confirmation");
                namedItems(privacy, "cancelCleanupButton")[0].clicked();
                check(!privacy.confirmationOpen && privacy.plan === null && privacy.action === "preview", "Cancelling journal review never launches clearing");
                privacy.helperCommand = ["/not-an-installed-cleanup-helper"];
                privacy.launch("privacy-scan");
            } else if (cleanupStep === 10) {
                check(!privacy.busy && !!privacy.error, "A missing helper reports an error and releases operation guards");
                const id = "earthly-cache:" + "a".repeat(64);
                const report = {folders: [], podman: {rows: []}, actions: [
                    {id: id, title: "Earthly build cache (earthly-buildkitd)", available: true, warning: "Stop builds first. No remote builder or reset is used."}]};
                const plan = {id: id, title: report.actions[0].title, token: "earthly-fixture", bytes: null,
                    warning: report.actions[0].warning, summary: "Local Podman builder: earthly-buildkitd\nContainer: " + "a".repeat(64) + "\nRecoverable space is not estimated.",
                    command: ["podman", "--remote=false", "exec", "a".repeat(64), "/usr/bin/buildctl", "--addr", "unix:///run/buildkit/buildkitd.sock", "prune", "--all"]};
                storage.helperCommand = ["python3", "-c", "import json,sys; replies="
                    + JSON.stringify(JSON.stringify({scan: {storage: report}, preview: {plan: plan}, clean: {cleaned: id, output: "Fake Earthly prune only"}}))
                    + "; print(json.dumps(json.loads(replies)[sys.argv[1]]))"];
                dashboard.currentTab = 3;
                dashboard.contentItem.Window.window.width = 650;
                storage.launch("scan");
            } else if (cleanupStep === 11) {
                namedItems(storage, "reviewCleanupButton")[0].clicked();
                check(storage.target === "earthly-cache:" + "a".repeat(64), "Earthly review targets the selected builder, not the CLI default");
            } else if (cleanupStep === 12) {
                const dialog = namedItems(storage, "cleanupDialog")[0];
                const summary = namedItems(dialog, "cleanupSummary")[0];
                check(storage.confirmationOpen && dialog.title.includes("Earthly")
                    && summary.text.includes("Local Podman builder: earthly-buildkitd")
                    && summary.text.includes("a".repeat(64)) && summary.text.includes('"prune" "--all"')
                    && summary.text.includes("not estimated") && !summary.text.includes("0 B"),
                    "Earthly review shows the exact local builder and native command without claiming zero cache");
                check(dialog.contentItem.width > 0 && dialog.contentItem.width < 650, "Earthly review fits at minimum window width");
                namedItems(storage, "cancelCleanupButton")[0].clicked();
                check(!storage.confirmationOpen && storage.plan === null && storage.action === "preview",
                    "Cancelling Earthly review never launches pruning");
                namedItems(storage, "reviewCleanupButton")[0].clicked();
            } else if (cleanupStep === 13) {
                namedItems(storage, "confirmCleanupButton")[0].clicked();
                check(storage.action === "clean" && storage.target === "earthly-cache:" + "a".repeat(64)
                    && storage.token === "earthly-fixture", "Explicit Earthly confirmation submits only the reviewed builder and token");
            } else {
                check(storage.output === "Fake Earthly prune only" && storage.stale, "Confirmed fake Earthly cleanup marks measurements stale");
                storage.report = {actions: [{id: "earthly-cache", title: "Local Earthly build cache", available: false,
                    warning: "Remote builders aren't cleaned here.", unavailableReason: "No verified running Earthly builder found."}]};
                check(!namedItems(storage, "reviewCleanupButton")[0].enabled
                    && namedItems(storage, "cleanupWarning")[0].text.includes("No verified running Earthly builder found."),
                    "Unavailable Earthly cleanup stays visible, disabled and explained");
                stop();
                done();
            }
            ++cleanupStep;
            checking = false;
        }
    }
    function checkSearchProgress() {
        const packages = namedItems(dashboard.contentItem, "packagesSection")[0];
        const spinner = namedItems(packages, "packageSearchSpinner")[0];
        const search = namedItems(packages, "packageSearchField")[0];
        check(dashboard.catalogueBusy && spinner.visible && spinner.running, "An asynchronous catalogue refresh shows and animates the spinner");
        check(search.enabled && !dashboard.busy, "Catalogue refresh doesn't block search or queued choices");
        check(namedItems(packages, "catalogueStatus")[0].text.includes("keep browsing"), "A refresh explains that the existing catalogue stays available");
        const tabs = namedItems(dashboard.contentItem, "mainTabs")[0];
        tabs.tabClicked(2);
        check(dashboard.catalogueBusy && !packages.visible, "Tabs don't interrupt an ongoing catalogue refresh");
        tabs.tabClicked(0);
        const typography = theme.typography;
        theme.typography = Object.assign({}, typography, {currentAnimationSpeed: DC.Style.AnimationSpeed.None});
        check(spinner.visible && !spinner.running, "Reduced motion keeps progress visible without animation");
        theme.typography = typography;
        progressChecked = true;
    }
    function namedItems(item, name) {
        if (!itemSearchDepth && name !== "packagesSection" && !waitingForSearch) settleSearch();
        if (item.objectName === "packageResult" && !item.modelData.attribute) return [];
        itemSearchDepth++;
        let matches = item.objectName === name ? [item] : [];
        for (const child of item.children || [])
            matches = matches.concat(namedItems(child, name));
        itemSearchDepth--;
        return matches;
    }
    function settleSearch() {
        waitingForSearch = true;
        if (!browserProbe) browserProbe = namedItems(dashboard.contentItem, "packagesSection")[0];
        const packages = browserProbe;
        const running = editChecks.running;
        editChecks.stop();
        const deadline = Date.now() + 5000;
        while (packages.searching && Date.now() < deadline) testEvents.wait(1);
        check(!packages.searching, "The search worker completes");
        if (running) editChecks.start();
        waitingForSearch = false;
    }
    Timer {
        interval: 100
        running: true
        repeat: true
        onTriggered: {
            if (++attempts > 100) {
                check(false, "Helper timed out");
                return;
            }
            if (dashboard.busy || !dashboard.state.repositories) return;
            stop();
            check(!dashboard.canBuild, "Missing checkout must disable builds");
            check(!!dashboard.state.setupNotice && !dashboard.state.machineError, "Missing installed metadata is a setup notice, not an error");
            check(dashboard.error === "", "Status result must parse");
            check(!dashboard.canApply, "Apply is disabled without a built preview");
            check(DC.Style.expressiveDurations.expressiveDefaultSpatial === 120, "Accordion expansion uses the snappy app timing");
            check(DC.Style.expressiveDurations.expressiveEffects === 80, "Accordion fades stay short");
            const typography = theme.typography;
            theme.typography = Object.assign({}, typography, {currentAnimationSpeed: DC.Style.AnimationSpeed.None});
            check(DC.Style.currentAnimationSpeed === DC.Style.AnimationSpeed.None, "Animation-off preference is preserved");
            theme.typography = typography;
            for (const profile of ["laptop-a", "laptop-b"]) {
                dashboard.state = {
                    profile: profile, machine: profile, canBuild: true, canApply: true, canDeleteGenerations: true,
                    publicPin: "b".repeat(40),
                    running: {system: "/nix/store/example", privateRevision: "a".repeat(40)},
                    repositories: [{name: "system", path: "/example", branch: "main", revision: "a".repeat(40), changes: 1, untracked: 1, ahead: 0, behind: 1, commits: ["abc <not markup>"],
                        inputs: [{name: "nixpkgs", source: "github:NixOS/nixpkgs", ref: "nixos-unstable", revision: "b".repeat(40), updated: "2026-12-17", follows: "", flake: true}]}],
                    generations: [
                        {number: 2, previous: 1, created: "2026-12-13T12:00:00+00:00", system: "/nix/store/example", running: true, selected: true, available: true},
                        {number: 1, previous: null, created: "2026-12-13T10:00:00+00:00", system: "/nix/store/older", booted: true, available: true},
                        {number: 7, created: "2026-12-12T10:00:00+00:00", available: true, deletable: true},
                        {number: 8, created: "2026-12-12T11:00:00+00:00", available: true, deletable: true}
                    ]
                };
                check(dashboard.canBuild, "Verified " + profile + " can build");
            }
            check(dashboard.html('<img src="file:///private"> &') === '&lt;img src=&quot;file:///private&quot;&gt; &amp;', "Inline formatting escapes external text");
            const status = dashboard.state;
            dashboard.state = Object.assign({}, status, {packageSaveRecovered: true});
            check(namedItems(dashboard.contentItem, "packageRecoveryNotice")[0].visible
                && namedItems(dashboard.contentItem, "packageRecoveryNotice")[0].text.includes("rolled back"),
                "Interrupted-save recovery is visible without exposing its journal or source files");
            dashboard.state = Object.assign({}, status, {pinError: "Public pin unavailable"});
            check(namedItems(dashboard.contentItem, "packageError")[0].text === "Public pin unavailable", "Source errors remain visible outside Diagnostics");
            dashboard.state = Object.assign({}, status, {applyInProgress: true});
             check(namedItems(dashboard.contentItem, "packageError")[0].text.includes("System operation in progress"), "An ongoing system operation isn't hidden in Diagnostics");
            dashboard.state = status;
            dashboard.preview = {
                system: "/nix/store/new", diff: "library:  1 -> 2\n<literal>", sameSystem: false, warning: "",
                applicationChanges: {
                    "system": {added: [], updated: [{name: "work-cli", before: "1", after: "2"}], removed: []},
                    "editable": {
                        added: [{name: "pi-coding-agent", before: "", after: "1.5.0"}],
                        updated: [{name: "opencode", before: "2.2.4", after: "2.2.5"}],
                        removed: [{name: "spotify", before: "1.2", after: ""}]
                    }
                }
            };
            check(dashboard.applicationRows.find(row => row.application === "Pi").version === "1.5.0", "App names and added versions are readable");
            check(dashboard.applicationRows.find(row => row.application === "OpenCode").version === "2.2.4 -> 2.2.5", "Updated applications show both versions");
            check(dashboard.applicationRows.find(row => row.application === "Spotify").status === "Removed", "Removed applications remain visible");
            check(dashboard.applicationRows.every(row => row.application !== "library"), "Dependency changes aren't application changes");
            check(dashboard.applicationRows.length === 4, "Each changed application has one row, without empty categories");
            dashboard.packageState = {
                configured: ["ripgrep"], fingerprint: "d".repeat(64), query: "hello",
                results: [
                    {attribute: "hello", version: "2.12.3", description: "Program that produces a familiar, friendly greeting", configuredElsewhere: false, owners: [],
                        longDescription: "GNU Hello prints a friendly greeting. <Not markup>", licenses: ["GNU General Public License v3.0 or later"],
                        homepages: ["https://www.gnu.org/software/hello/"], sourcePosition: "/nix/store/example-source/pkgs/hello/package.nix:57",
                        temporaryCommand: "nix shell '/nix/store/example-hello.drv^out'"},
                    {attribute: "ripgrep", version: "15.2", description: "Fast text search", configuredElsewhere: true, owners: ["editable"]},
                    {attribute: "openssh", version: "10.5", description: "Configured by a system service", configuredElsewhere: true, owners: ["editable"]},
                    {attribute: "restish", version: "2.2", description: "HTTP API client", configuredElsewhere: true, owners: ["system"]},
                    {attribute: "older-app", version: "1", description: "Ownership not recorded", configuredElsewhere: true, owners: [], homepages: ["file:///not-a-web-link"]}
                ]
            };
            dashboard.packageIndex = dashboard.packageState.results.map(p => Object.assign({}, p,
                {featured: true, category: "Development", installed: p.attribute === "ripgrep", installedApp: p.attribute === "ripgrep", icon: "material:terminal"}));
            dashboard.packageQuery = "hello";
            dashboard.action = "package-search";
            check(dashboard.helperArguments().join("|") === "package-search|--|hello", "Search terms are separate positional arguments, never command options");
            dashboard.action = "status";
            dashboard.packageQuery = "";
            check(dashboard.canApply, "A successful different preview enables confirmation");
            dashboard.requestApply();
            check(dashboard.applyDialogOpen && dashboard.applyTarget === "/nix/store/new" && !dashboard.busy, "Apply first opens confirmation without starting a process");
            dashboard.applyDialogOpen = false;
            check(!dashboard.busy, "Cancelling confirmation starts nothing");
            const preview = dashboard.preview;
            dashboard.preview = Object.assign({}, preview, {warning: "Checkout changed"});
            check(!dashboard.canApply, "A stale build cannot be applied");
            dashboard.preview = Object.assign({}, preview, {sameSystem: true});
            check(!dashboard.canApply, "An already running preview cannot be applied");
            check(namedItems(dashboard.contentItem, "pendingSummary")[0].text === "Nothing to apply", "An unchanged local build doesn't imply published updates are installed");
            check(dashboard.updatesHeading() === "Check for system updates", "Cached revisions don't claim a fresh update check");
            const updateSection = namedItems(dashboard.contentItem, "updatesSection")[0];
            dashboard.currentTab = 1;
            check(!namedItems(updateSection, "systemUpdateButton")[0].visible
                && !namedItems(updateSection, "updateLastChecked")[0].visible,
                "Before checking, only Check for updates is offered and no contradictory timestamp is shown");
            check(dashboard.updatesBody().includes("Nothing is installed until you confirm"), "Update steps explain that review isn't installation");
            check(namedItems(updateSection, "updateLocalChangesNotice")[0].text.includes("saved only on this computer"),
                "Local changes use plain language, not Git terminology");
            dashboard.lastUpstreamCheck = "17 Dec, 12:00";
            check(dashboard.updatesHeading() === "System updates available", "Freshly checked updates use a plain-English status");
            dashboard.currentTab = 0;
            const repositories = dashboard.state.repositories;
            const running = dashboard.state.running;
            const unified = {name: "configuration", revision: "a".repeat(40), upstreamRevision: "b".repeat(40), behind: 0};
            dashboard.state = Object.assign({}, dashboard.state, {repositories: [unified], running: {revision: "a".repeat(40)}});
            check(dashboard.updatesHeading() === "System updates available", "Unified checkout compares the installed revision, even when local main is current");
            check(dashboard.checkoutState(unified) === "Matches the running revision", "Unified checkout recognises its installed revision");
            dashboard.state = Object.assign({}, dashboard.state, {running: {revision: "b".repeat(40)}});
            check(dashboard.updatesHeading() === "No new updates found", "An installed unified update isn't advertised again");
            check(dashboard.checkoutState(unified) === "Different from the running revision", "Unified checkout detects a different installed source");
            dashboard.state = Object.assign({}, dashboard.state, {running: running});
            dashboard.state = Object.assign({}, dashboard.state, {repositories: [{name: "editable", behind: 1, upstreamRevision: "b".repeat(40)}]});
            check(dashboard.updatesHeading() !== "System updates available", "A stale sibling checkout doesn't imply the laptop's pin needs updating");
            dashboard.state = Object.assign({}, dashboard.state, {repositories: [{name: "editable", behind: 0, upstreamRevision: "c".repeat(40)}]});
            check(dashboard.updatesHeading() === "System updates available", "Public updates compare the laptop's actual pin, not the sibling checkout");
            check(!dashboard.canApply, "Available public commits alone cannot be applied");
            dashboard.state = Object.assign({}, dashboard.state, {running: Object.assign({}, running, {publicRevision: "c".repeat(40)})});
            check(dashboard.updatesHeading() === "No new updates found", "A stale checkout pin doesn't advertise an update already running");
            dashboard.state = Object.assign({}, dashboard.state, {running: running,
                repositories: [{name: "system", behind: 0, upstreamRevision: "b".repeat(40)}]});
            check(dashboard.updatesHeading() === "System updates available", "A current checkout doesn't hide an update newer than the running system");
            dashboard.state = Object.assign({}, dashboard.state, {repositories: [{name: "system", behind: 0}]});
            dashboard.lastUpstreamCheck = "Not yet";
            check(dashboard.updatesHeading() === "Check for system updates", "No cached commits doesn't mean the remote was checked");
            dashboard.lastUpstreamCheck = "13 Dec, 23:27";
            check(dashboard.updatesHeading() === "No new updates found", "A successful check has a plain-English result");
            dashboard.preview = Object.assign({}, preview, {preparedUpdate: true, sameSystem: true});
            check(!dashboard.localEditsExcluded, "Clean checkouts don't show a local-edit warning");
            check(dashboard.updatesBody().includes("No installation is needed"), "An unchanged published update has a clear result");
            check(dashboard.updatesHeading() === "This update is already installed", "An unchanged published preview doesn't keep advertising an unapplied update");
            dashboard.preview = Object.assign({}, preview, {sameSystem: true});
            dashboard.state = Object.assign({}, dashboard.state, {repositories: [{name: "system", upstreamError: "No cached main"}]});
            check(dashboard.updatesHeading() === "Update information is unavailable", "Unavailable upstream information never claims there are no updates");
            dashboard.action = "check-upstream";
            dashboard.error = "Fetch failed";
            check(dashboard.updatesHeading() === "Couldn't check for updates", "Failed refresh doesn't claim there are no updates");
            dashboard.error = "";
            dashboard.action = "status";
            dashboard.lastUpstreamCheck = "Not yet";
            dashboard.state = Object.assign({}, dashboard.state, {repositories: repositories});
            dashboard.preview = Object.assign({}, preview, {preparedUpdate: true});
            check(dashboard.localEditsExcluded, "A published preview warns when local edits aren't included");
            dashboard.preview = {system: "/nix/store/new", applicationChangesError: "Application list unavailable"};
            check(dashboard.applicationNotice === "Application list unavailable", "Missing catalogues don't claim no changes");
            check(dashboard.applicationRows.length === 0, "Unavailable comparisons don't invent rows");
            dashboard.preview = {applicationChanges: {
                "system": {added: [], updated: [], removed: []},
                "editable": {added: [], updated: [], removed: []}
            }};
            check(dashboard.applicationNotice === "No application changes.", "A verified empty comparison is explicit");
            check(!namedItems(dashboard.contentItem, "pendingSummary")[0].text.includes("/nix/store/"), "Main status does not expose store paths");
            dashboard.preview = preview;
            check(dashboard.appName("dux-images") === "Images", "Known app changes use their display names");
            check(dashboard.appName("__proto__") === "__proto__", "Unknown app names cannot resolve object-prototype properties");
            dashboard.requestApply();
            dashboard.preview = Object.assign({}, preview, {system: "/nix/store/different"});
            dashboard.confirmApply();
            check(!dashboard.applyDialogOpen && !dashboard.busy, "A changed target invalidates confirmation");
            dashboard.preview = preview;
            dashboard.log = "Build <output> & details";
            Qt.callLater(() => {
                check(dashboard.contentItem.width >= 650, "Window has a readable width");
                const header = namedItems(dashboard.contentItem, "windowHeader")[0];
                const maximize = namedItems(header, "maximizeWindow")[0];
                const close = namedItems(header, "closeWindow")[0];
                check(maximize.visible && close.visible && close.iconName === "close", "The title bar has standard maximize and close icons");
                check(!namedItems(header, "minimizeWindow")[0].visible, "The title bar has no extra minimize button");
                check(header.controls.targetWindow === dashboard, "Window controls target this app");
                maximize.clicked();
                check(dashboard.maximized && maximize.Accessible.name === "Restore", "Maximize switches to an accessible restore control");
                maximize.clicked();
                check(!dashboard.maximized && maximize.Accessible.name === "Maximize", "Restore returns to normal window state");
                const repos = namedItems(dashboard.contentItem, "repositorySection");
                const timeline = namedItems(dashboard.contentItem, "timelineSection")[0];
                const tabs = namedItems(dashboard.contentItem, "mainTabs")[0];
                const updates = namedItems(dashboard.contentItem, "updatesSection")[0];
                const diagnostics = namedItems(dashboard.contentItem, "diagnosticsSection")[0];
                check(tabs.model.map(tab => tab.text).join("|") === "Packages|Updates|History|Cleanup|Privacy|Sources|Diagnostics" && tabs.currentIndex === 0, "The English tabs include a separate Updates page and start on Packages");
                check(!namedItems(dashboard.contentItem, "advancedSection").length && !namedItems(dashboard.contentItem, "configuredPackagesSection").length
                    && !namedItems(dashboard.contentItem, "buildButton").length, "The Advanced drawer and duplicate controls are removed");
                const table = namedItems(dashboard.contentItem, "applicationsTable")[0];
                check(!updates.visible && !table.visible, "The catalogue contains no system update controls or preview grid");
                tabs.tabClicked(1);
                const rows = namedItems(dashboard.contentItem, "applicationRow");
                check(table.visible && updates.visible && !timeline.visible && !diagnostics.visible
                    && namedItems(updates, "upstreamButton")[0].visible, "Updates shows its controls and preview without a collapsed drawer");
                check(rows.length === 4, "The grid has one row per application");
                check(rows.some(row => row.modelData.repository === "system") && rows.some(row => row.modelData.repository === "editable"), "Configuration is a column in the same grid");
                const added = rows.find(row => row.modelData.category === "added");
                const updated = rows.find(row => row.modelData.category === "updated");
                const removed = rows.find(row => row.modelData.category === "removed");
                check(!Qt.colorEqual(added.color, updated.color) && !Qt.colorEqual(updated.color, removed.color) && !Qt.colorEqual(added.color, removed.color), "Statuses have distinct row colours");
                check(added.accent.g > added.accent.r && added.accent.g > added.accent.b, "Added applications use green");
                check(Qt.colorEqual(updated.accent, DC.Style.warning) && Qt.colorEqual(removed.accent, DC.Style.error), "Updated and removed apps use the shared warning and error colours");
                check(rows.every(row => row.Accessible.name.includes(row.modelData.status) && row.Accessible.name.includes(row.modelData.repository)), "Status and configuration don't rely on colour alone");
                check(namedItems(table, "applicationName").every(item => item.textFormat === TextEdit.PlainText && item.readOnly && item.selectByMouse && item.activeFocusOnTab), "App names and versions are plain, selectable and keyboard-accessible");
                const packages = namedItems(dashboard.contentItem, "packagesSection")[0];
                tabs.tabClicked(0);
                check(packages.visible, "Package search is directly visible without an accordion");
                const search = namedItems(packages, "packageSearchField")[0];
                const spinner = namedItems(packages, "packageSearchSpinner")[0];
                check(!spinner.visible && !spinner.running, "The search spinner is idle before searching");
                search.text = "h";
                check(dashboard.packageQuery === "h" && !dashboard.busy, "Short input doesn't launch a helper");
                search.text = "hello";
                dashboard.searchPackages(search.text);
                check(namedItems(packages, "packageResult").length === 1 && !!packageRow("hello") && !dashboard.busy, "Search filters the loaded catalogue locally");
                search.text = "";
                const packageActions = namedItems(packages, "packageResultAction");
                check(packageActions.some(button => button.text === "Install" && button.enabled), "Available packages can be installed");
                check(packageActions.some(button => button.text === "Remove" && button.enabled), "Explicit shared entries can be removed");
                check(packageActions.some(button => button.text === "Not editable here" && !button.enabled), "Protected packages describe the editor limitation, not a different kind of Nix management");
                const packageRows = namedItems(packages, "packageResult");
                check(namedItems(packages, "packageIcon").length === packageRows.length, "Apps have icons instead of a package table header");
                check(packageRows.find(row => row.modelData.attribute === "ripgrep").configuration === "editable", "Shared package ownership is visible");
                check(packageRows.find(row => row.modelData.attribute === "restish").configuration === "system", "Private package ownership is visible");
                check(packageRows.find(row => row.modelData.attribute === "hello").configuration === "Not configured", "Available packages don't claim an owner before being added");
                check(packageRows.find(row => row.modelData.attribute === "older-app").configuration === "Unknown", "Missing ownership metadata is not guessed");
                check(packageRows.every(row => row.implicitHeight >= namedItems(row, "packageResultApplication")[0].implicitHeight + DC.Style.spacingM * 2), "Package rows have generous vertical padding");
                check(namedItems(packages, "packageDetailsButton").length === packageRows.length, "Details use info buttons, not expanding names");
                const apply = namedItems(dashboard.contentItem, "applyButton")[0];
                check(apply.visible && apply.enabled && namedItems(dashboard.contentItem, "prepareUpdateButton").length === 0, "There is one main Apply action, no separate review step");
                check(!updates.visible && !diagnostics.visible && !timeline.visible, "Packages stays focused on browsing apps");
                check(!namedItems(diagnostics, "buildResultSection")[0].visible, "Build details stay inside the Diagnostics tab");
                check(repos[0].body.includes("1 local edit, 1 commit behind"), "Repository diagnostics keep the source-state summary");
                namedItems(dashboard.contentItem, "pageScroll")[0].contentY = 80;
                tabs.tabClicked(2);
                check(timeline.visible && !diagnostics.visible && !packages.visible && tabs.currentIndex === 2, "History is its own page");
                check(namedItems(dashboard.contentItem, "pageScroll")[0].contentY === 0, "Switching pages resets the scroll position");
                const generation = namedItems(dashboard.contentItem, "generationSection")[0];
                check(!generation.title.includes("#2") && generation.title.includes("Current system"), "History clearly identifies the current system without generation IDs");
                check(namedItems(dashboard.contentItem, "generationSection")[1].title.includes("Used at last startup"), "The startup version has a plain-language label");
                dashboard.historyDiff = historyFixture;
                generation.toggle();
                check(generation.expanded, "Generation accordion opens");
                const bodies = namedItems(dashboard.contentItem, "cardBody");
                check(bodies.filter(item => item.visible).every(item => !item.getText(0, item.length).includes("/nix/store/")), "Normal view keeps technical paths hidden");
                check(bodies.some(item => item.getText(0, item.length).includes("abc <not markup>")), "Commit text renders literally inside inline code");
                const blocks = namedItems(dashboard.contentItem, "codeBlock");
                const output = blocks.find(item => item.text === dashboard.log);
                check(!!output && output.textFormat === TextEdit.PlainText, "Logs stay plain text in code blocks");
                output.selectAll();
                check(output.selectedText === dashboard.log, "Code output can be selected without markup");
                output.deselect();
                check(blocks.some(item => item.text === dashboard.preview.diff), "Diff whitespace is preserved");
                tabs.tabClicked(5);
                const sources = namedItems(dashboard.contentItem, "sourcesSection")[0];
                check(sources.visible && !diagnostics.visible && !packages.visible && repos[0].visible,
                    "Flakes and repositories have their own Sources page, not a Diagnostics-only location");
                const sourceInputs = namedItems(sources, "flakeInputsSection")[0];
                sourceInputs.expanded = true;
                const sourceInput = namedItems(sources, "flakeInput")[0];
                check(sourceInput.heading === "nixpkgs" && sourceInput.body.includes("nixos-unstable")
                    && sourceInput.body.includes("Saved version") && sourceInput.body.includes("2026-12-17"),
                    "Flake inputs show their source, channel, saved revision and date without fetching or editing");
                check(dashboard.preview.system === preview.system && !dashboard.busy && !dashboard.pendingPackages.length,
                    "Viewing Sources preserves the prepared preview and never starts a system operation");
                tabs.tabClicked(6);
                check(diagnostics.visible && !timeline.visible && !packages.visible && !table.visible, "Diagnostics contains only troubleshooting information");
                tabs.tabClicked(0);
                dashboard.openHistoryNumber = 0;
                dashboard.contentItem.Window.window.width = 650;
                Qt.callLater(() => {
                    const resizeDeadline = Date.now() + 1000;
                    while (dashboard.contentItem.width !== 650 && Date.now() < resizeDeadline) testEvents.wait(1);
                    check(dashboard.contentItem.width === 650, "Layout checks use the actual minimum window width");
                    tabs.tabClicked(1);
                    testEvents.waitForRendering(updates, 1000);
                    check(rows.every(row => namedItems(row, "applicationName")[0].width > 0), "The application column still fits at minimum window width");
                    check(rows.every(row => {
                        const name = namedItems(row, "applicationName")[0];
                        const status = namedItems(row, "applicationStatus")[0];
                        const source = namedItems(row, "applicationSource")[0];
                        return name.x + name.width <= status.x && status.x + status.width <= source.x && source.x + source.width <= source.parent.width + 1;
                    }), "Grid columns don't overlap or overflow at minimum width");
                    tabs.tabClicked(0);
                    check(packageRows.every(row => {
                        const application = namedItems(row, "packageResultApplication")[0];
                        const configuration = namedItems(row, "packageResultConfiguration")[0];
                        const info = namedItems(row, "packageDetailsButton")[0];
                        const action = namedItems(row, "packageResultAction")[0];
                        return application.width > 0 && configuration.width > 0
                            && application.x + application.width <= info.x
                            && info.x + info.width <= action.x
                            && action.x + action.width <= action.parent.width + 1;
                    }), "Compact app rows fit without overlap at minimum width");
                    check(packageRows.every((row, i) => !i || row.y >= packageRows[i - 1].y + packageRows[i - 1].height), "Apps use one compact list, not a card grid");
                    dashboard.contentItem.Window.window.width = 1800;
                    testEvents.waitForRendering(packages, 1000);
                    const wideScroll = namedItems(packages, "appListScroll")[0];
                    check(Math.abs(namedItems(packages, "packageResultsTable")[0].width - wideScroll.width) <= 1,
                        "Search results fill the space beside categories on wide windows");
                    dashboard.contentItem.Window.window.width = 650;
                    const appScroll = namedItems(packages, "appListScroll")[0];
                    const searchY = search.mapToItem(dashboard.contentItem, 0, 0).y;
                    const categoriesY = namedItems(packages, "packageCategories")[0].mapToItem(dashboard.contentItem, 0, 0).y;
                    appScroll.contentY = 100;
                    check(search.mapToItem(dashboard.contentItem, 0, 0).y === searchY
                        && namedItems(packages, "packageCategories")[0].mapToItem(dashboard.contentItem, 0, 0).y === categoriesY, "Search and categories stay fixed while the app list scrolls");
                    const applyBar = namedItems(dashboard.contentItem, "applyBar")[0];
                    check(applyBar.mapToItem(dashboard.contentItem, 0, applyBar.height).y <= dashboard.contentItem.height
                        && applyBar.mapToItem(dashboard.contentItem, 0, 0).y > searchY, "The Apply bar stays at the bottom of the window");
                    const views = namedItems(packages, "packageViews")[0];
                    views.selectionChanged(1);
                    check(namedItems(packages, "packageResult").length === 1 && !!packageRow("ripgrep"), "Installed uses actual installed state, not configuration ownership");
                    const appIndex = dashboard.packageIndex;
                    const appState = dashboard.packageState;
                    const savedPreview = dashboard.preview;
                    dashboard.packageState = Object.assign({}, appState, {configured: appState.configured.concat(["scaledPlayer"])});
                    dashboard.packageIndex = appIndex.concat([
                        {attribute: "binutils", description: "System toolchain", installed: true, installedApp: false},
                        {attribute: "gcc", description: "An explicitly chosen compiler", installed: true, installedApp: false, installedTool: true, category: "Command-line tools"},
                        {attribute: "vlc", displayName: "VLC", description: "Media player", installed: true, installedApp: true, editAttribute: "scaledPlayer", owners: ["editable"]},
                        {attribute: "orphan-app", description: "An app outside the editable list", installed: true, installedApp: true, category: "Utilities"}
                    ]);
                    check(namedItems(packages, "packageResult").length === 3 && !packageRow("binutils"), "Installed hides system plumbing without hiding real apps");
                    setHelper({"package-selected-details": {packageDetails: {attribute: "scaledPlayer", version: "1"}},
                        "package-selected-technical-details": {packageDetails: {attribute: "scaledPlayer", temporaryCommand: "nix shell /nix/store/wrapper.drv^out"}}});
                    dashboard.showPackage(packageRow("vlc").modelData);
                    const detailsDeadline = Date.now() + 3000;
                    while ((dashboard.detailsBusy || !dashboard.selectedPackage?.detailsLoaded) && Date.now() < detailsDeadline) testEvents.wait(1);
                    check(!dashboard.busy && dashboard.detailsRequest.action === "package-selected-details"
                        && dashboard.selectedPackage.attribute === "vlc" && dashboard.selectedPackage.editAttribute === "scaledPlayer"
                        && !dashboard.selectedPackage.temporaryCommand, "Basic wrapper metadata preserves identity without evaluating its derivation");
                    namedItems(dashboard.contentItem, "packageTechnicalDetails")[0].expanded = true;
                    const wrapperDeadline = Date.now() + 3000;
                    while (dashboard.detailsBusy && Date.now() < wrapperDeadline) testEvents.wait(1);
                    check(dashboard.selectedPackage.temporaryCommand?.includes("wrapper.drv") && dashboard.selectedPackage.attribute === "vlc",
                        "Expanded technical details load the actual wrapper without replacing catalogue identity");
                    check(dashboard.preview.system === savedPreview.system, "Reading configured details doesn't invalidate a prepared preview");
                    namedItems(dashboard.contentItem, "packageBackButton")[0].clicked();
                    testEvents.waitForRendering(browserProbe, 1000);
                    const removeAlias = namedItems(packageRow("vlc"), "packageResultAction")[0];
                    check(removeAlias.text === "Remove" && removeAlias.enabled, "A configured wrapper gets Remove, not a disabled Installed action");
                    removeAlias.clicked();
                    check(dashboard.pendingPackages[0].attribute === "scaledPlayer" && dashboard.pendingPackages[0].action === "package-remove", "Removal queues the actual editable binding, not the catalogue attribute");
                    dashboard.catalogueError = "Refresh unavailable";
                    check(removeAlias.text === "Undo" && removeAlias.enabled, "Undo remains available even when catalogue validation fails");
                    dashboard.catalogueError = "";
                    views.selectionChanged(2);
                    check(namedItems(packages, "packageResult").length === 1 && !!packageRow("vlc"), "Pending finds an app queued through its wrapper binding");
                    namedItems(packageRow("vlc"), "packageResultAction")[0].clicked();
                    views.selectionChanged(1);
                    const orphanAction = namedItems(packageRow("orphan-app"), "packageResultAction")[0];
                    check(orphanAction.text === "Installed" && !orphanAction.enabled, "Already installed apps never offer Install when configuration ownership is missing");
                    check(packageRow("orphan-app").configuration === "Not in current configuration", "Missing ownership isn't mislabelled as an available install");
                    namedItems(packages, "packageCategory").find(c => c.modelData === "Command-line tools").clicked();
                    check(namedItems(packages, "packageResult").length === 1 && !!packageRow("gcc"), "Explicit command-line tools have their own category, not app cards in All apps");
                    dashboard.packageIndex = appIndex;
                    dashboard.packageState = appState;
                    dashboard.preview = savedPreview;
                    views.selectionChanged(0);
                    const categories = namedItems(packages, "packageCategory");
                    categories.find(c => c.modelData === "Internet").clicked();
                    check(!namedItems(packages, "packageResult").length && namedItems(packages, "packageSearchSummary")[0].visible, "Empty categories have a clear message");
                    categories[0].clicked();
                    const loadedIndex = dashboard.packageIndex;
                    dashboard.packageState = Object.assign({}, appState, {configured: appState.configured.concat(["audacity"])});
                    dashboard.packageIndex = [
                        {attribute: "audacity", displayName: "Audacity", icon: "audacity", description: "Sound editor", installed: true, installedApp: true, owners: ["editable"]},
                        {attribute: "haskellPackages.audacity", description: "Interchange with Audacity", configuredElsewhere: false, owners: []}
                    ];
                    dashboard.searchPackages("audacity");
                    const library = packageRow("haskellPackages.audacity");
                    check(namedItems(library, "packageDisplayName")[0].text === "haskellPackages.audacity"
                        && namedItems(library, "packageIcon")[0].iconValue === "material:apps",
                        "An unrelated library keeps its full attribute and generic icon");
                    const libraryAction = namedItems(library, "packageResultAction")[0];
                    check(libraryAction.text === "Install" && libraryAction.enabled
                        && namedItems(packageRow("audacity"), "packageResultAction")[0].text === "Remove",
                        "The real app and same-name library have independent edit actions");
                    dashboard.packageIndex = [
                        {attribute: "ghostty", description: "Terminal", editOption: "programs.ghostty.enable", optionEnabled: true, configuredElsewhere: true, installed: true, owners: ["editable"], programDetails: {version: "1", licenses: ["MIT"]}},
                        {attribute: "zed-editor", description: "Editor", configuredElsewhere: true, editOption: "programs.zed-editor.enable", optionEnabled: true, owners: ["editable"], programDetails: {version: "1"}}
                    ];
                    dashboard.searchPackages("ghostty");
                    const moduleAction = namedItems(packageRow("ghostty"), "packageResultAction")[0];
                    check(moduleAction.text === "Remove" && moduleAction.enabled, "A supported Nix program option gets Remove, not a disabled label");
                    moduleAction.clicked();
                    check(dashboard.pendingPackages[0].action === "program-disable"
                        && dashboard.pendingPackages[0].attribute === "programs.ghostty.enable",
                        "Module removal queues its enable setting rather than deleting an unrelated package");
                    check(namedItems(dashboard.contentItem, "pendingSummary")[0].text.includes("Related launchers and integrations are included"),
                        "The queue explains automatically included integrations without exposing Nix internals");
                    views.selectionChanged(2);
                    check(namedItems(packages, "packageResult").length === 1 && !!packageRow("ghostty"), "Pending finds an app queued by its program option");
                    namedItems(packageRow("ghostty"), "packageResultAction")[0].clicked();
                    views.selectionChanged(0);
                    settleSearch();
                    setHelper({"package-program-technical-details": {packageDetails: {attribute: "programs.ghostty.enable", temporaryCommand: "nix shell /nix/store/ghostty.drv^out"}}});
                    dashboard.showPackage(packageRow("ghostty").modelData);
                    check(dashboard.selectedPackage.detailsLoaded && !dashboard.detailsBusy
                        && namedItems(dashboard.contentItem, "programChangeNotice")[0].text.includes("handled automatically")
                        && !namedItems(dashboard.contentItem, "programChangeNotice")[0].text.includes("programs."),
                        "Module metadata opens immediately without asking users to understand Nix settings");
                    namedItems(dashboard.contentItem, "packageTechnicalDetails")[0].expanded = true;
                    const programDeadline = Date.now() + 3000;
                    while (dashboard.detailsBusy && Date.now() < programDeadline) testEvents.wait(1);
                    check(dashboard.detailsRequest.action === "package-program-technical-details"
                        && dashboard.selectedPackage.attribute === "ghostty" && dashboard.selectedPackage.temporaryCommand?.includes("ghostty.drv"),
                        "Module technical details resolve the option's package without replacing its catalogue identity");
                    dashboard.closePackage();
                    dashboard.packageState = Object.assign({}, appState, {programs: {"programs.ghostty.enable": false}});
                    dashboard.showPackage(packageRow("ghostty").modelData);
                    check(dashboard.selectedPackage.detailsLoaded && !dashboard.detailsBusy
                        && !namedItems(dashboard.contentItem, "packageTechnicalDetails")[0].enabled,
                        "A disabled module keeps known metadata without evaluating an unavailable package default");
                    dashboard.closePackage();
                    check(moduleAction.text === "Install" && moduleAction.enabled, "A disabled module can be restored even before activation removes the running app");
                    moduleAction.clicked();
                    check(dashboard.pendingPackages[0].action === "program-enable", "Install restores the original module setting");
                    moduleAction.clicked();
                    dashboard.searchPackages("zed-editor");
                    const zedAction = namedItems(packageRow("zed-editor"), "packageResultAction")[0];
                    check(zedAction.enabled && zedAction.text === "Remove", "Apps with automatically linked integrations offer ordinary Remove");
                    zedAction.clicked();
                    check(dashboard.pendingPackages[0].attribute === "programs.zed-editor.enable", "Removing Zed queues its owning module like other apps");
                    zedAction.clicked();
                    dashboard.showPackage({attribute: "protected-app", configuredElsewhere: true,
                        owners: ["editable", "system"], programDetails: {version: "1"}});
                    const managedNotice = namedItems(dashboard.contentItem, "packageManagedNotice")[0];
                    const sourceNotice = namedItems(dashboard.contentItem, "packageConfigurationSource")[0];
                    check(sourceNotice.textFormat === Text.RichText
                        && sourceNotice.text.includes("Configuration: " + dashboard.code("editable") + ", " + dashboard.code("system") + "."),
                        "Legacy configuration owners remain available in the source notice");
                    dashboard.selectedPackage = Object.assign({}, dashboard.selectedPackage, {owners: ["<owner> & config"]});
                    check(sourceNotice.text.includes(dashboard.code("<owner> & config")) && !sourceNotice.text.includes("<owner>"),
                        "Inline configuration names remain escaped text");
                    dashboard.selectedPackage = Object.assign({}, dashboard.selectedPackage, {removalReason: "Keep <launcher> & settings"});
                    check(managedNotice.text === dashboard.html("Keep <launcher> & settings"),
                        "Custom removal explanations remain literal text when the notice uses rich text");
                    dashboard.closePackage();
                    dashboard.showPackage({attribute: "discord", configuredElsewhere: true,
                        owners: ["editable"], configurationSources: ["modules/chat.nix"],
                        editSource: "modules/chat.nix::discord",
                        sourceFile: "modules/chat.nix", sourceAttribute: "discord", sourceEnabled: true,
                        programDetails: {version: "1"}});
                    check(namedItems(dashboard.contentItem, "packageDetailsAction")[0].text === "Remove"
                        && sourceNotice.visible && sourceNotice.text.includes("modules/chat.nix")
                        && !sourceNotice.text.includes("editable"),
                        "Discord offers an individual list edit and shows its actual shared module");
                    dashboard.closePackage();
                    dashboard.packageIndex = [{attribute: "example-editor", description: "An editor in an imported public list",
                        configuredElsewhere: true, installed: false, editSource: "extras/creative-tools.nix::example-editor",
                        sourceFile: "extras/creative-tools.nix", sourceAttribute: "example-editor", sourceEnabled: true,
                        sourceProfiles: {"laptop-a": true, "laptop-b": false},
                        programDetails: {version: "1", licenses: ["MIT"]}}];
                    dashboard.packageState = Object.assign({}, appState, {sourcePackages: {"extras/creative-tools.nix": ["example-editor"]}});
                    dashboard.searchPackages("example-editor");
                    const sourceAction = namedItems(packageRow("example-editor"), "packageResultAction")[0];
                    check(sourceAction.enabled && sourceAction.text === "Remove", "Imported public choices are removable even when inactive on this profile");
                    check(namedItems(packageRow("example-editor"), "packageResultConfiguration")[0].text.includes("On another laptop"),
                        "Conditional choices explain their laptop scope without exposing Nix internals");
                    sourceAction.clicked();
                    check(dashboard.pendingPackages[0].action === "source-package-remove"
                        && dashboard.pendingPackages[0].attribute === "extras/creative-tools.nix::example-editor", "Imported choices queue their exact owning source");
                    views.selectionChanged(2);
                    check(!!packageRow("example-editor"), "Pending finds an app queued by imported-source identity");
                    namedItems(packageRow("example-editor"), "packageResultAction")[0].clicked();
                    views.selectionChanged(0);
                    settleSearch();
                    setHelper({"package-source-technical-details": {packageDetails: {attribute: "extras/creative-tools.nix::example-editor", temporaryCommand: "nix shell /nix/store/example-editor.drv^out"}}});
                    dashboard.showPackage(packageRow("example-editor").modelData);
                    check(dashboard.selectedPackage.detailsLoaded && !dashboard.detailsBusy, "Imported app details use cached descriptive metadata");
                    namedItems(dashboard.contentItem, "packageTechnicalDetails")[0].expanded = true;
                    const sourceDeadline = Date.now() + 3000;
                    while (dashboard.detailsBusy && Date.now() < sourceDeadline) testEvents.wait(1);
                    check(dashboard.detailsRequest.action === "package-source-technical-details"
                        && dashboard.detailsRequest.attribute === "extras/creative-tools.nix::example-editor"
                        && dashboard.selectedPackage.temporaryCommand?.includes("example-editor.drv"), "Technical lookup resolves the package in its owning module");
                    dashboard.closePackage();
                    dashboard.packageState = Object.assign({}, appState, {sourcePackages: {"extras/creative-tools.nix": []}});
                    check(sourceAction.text === "Install" && sourceAction.enabled, "Removed imported choices reinstall into the same source instead of the main list");
                    sourceAction.clicked();
                    check(dashboard.pendingPackages[0].action === "source-package-add", "Reinstall queues the imported-source add action");
                    sourceAction.clicked();
                    dashboard.packageState = appState;
                    dashboard.preview = savedPreview;
                    dashboard.searchPackages("");
                    dashboard.packageIndex = Array.from({length: 100000}, (_, i) => ({attribute: "example-" + i, description: "Indexed application", version: "1", featured: false}));
                    settleSearch();
                    const started = Date.now();
                    dashboard.searchPackages("example-99999");
                    check(namedItems(packages, "packageResult").length === 1 && !!packageRow("example-99999") && !dashboard.busy, "A 100,000-package catalogue is searched locally without a helper");
                    console.log("DUX_NIX_LOCAL_SEARCH_MS: " + (Date.now() - started));
                    dashboard.searchPackages("indexed");
                    check(namedItems(packages, "packageResult").length === 40, "Broad searches initially render only 40 cards");
                    namedItems(packages, "morePackagesButton")[0].clicked();
                    settleSearch();
                    check(namedItems(packages, "packageResult").length === 80, "Show more makes the remaining matches reachable");
                    const lastResult = namedItems(packages, "packageResult")[79];
                    testEvents.waitForRendering(appScroll, 1000);
                    lastResult.forceActiveFocus();
                    check(lastResult.activeFocus && appScroll.contentY > 0, "Keyboard focus reveals off-screen app rows");
                    search.text = "";
                    settleSearch();
                    search.forceActiveFocus();
                    maxTypingGap = 0;
                    lastTypingTick = Date.now();
                    typingHeartbeat.start();
                    for (const word of ["vlc", "bababababa", "babababa"]) {
                        search.text = "";
                        for (const character of word) {
                            check(keyboard.keyClickChar(character, Qt.NoModifier, 0), "Typing reaches the package search field");
                            testEvents.wait(20);
                        }
                        testEvents.wait(180);
                        check(search.text === word, "Rapid typing never drops or replaces characters");
                    }
                    typingHeartbeat.stop();
                    console.log("DUX_NIX_TYPING_MAX_GAP_MS: " + maxTypingGap);
                    check(!dashboard.busy, "Typing package names or nonsense doesn't launch helpers");
                    dashboard.searchPackages("example-1");
                    dashboard.searchPackages("example-99999");
                    settleSearch();
                    check(namedItems(packages, "packageResult").length === 1 && !!packageRow("example-99999"), "An older search response cannot replace the latest query");
                    dashboard.packageIndex = loadedIndex;
                    search.text = "";
                    dashboard.searchPackages("");
                    dashboard.contentItem.Window.window.width = 980;
                    searchFixtureState = dashboard.packageState;
                    setCatalogueHelper(searchFixtureState, dashboard.packageIndex);
                    dashboard.refreshCatalogue();
                });
            });
            stop();
        }
    }
}
