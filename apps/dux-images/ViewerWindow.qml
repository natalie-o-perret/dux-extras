import QtQuick
import QtQuick.Window
import QtQuick.Layouts
import QtQuick.Dialogs
import QtCore
import Qt.labs.folderlistmodel
import Quickshell
import Quickshell.Io
import qs.DCommon.Common
import qs.DCommon.Widgets
import qs.DCommon.FileBrowser
import "DCommon/Common/WheelInput.js" as WheelInput

FloatingWindow {
    id: viewer

    property string filePath: ""
    property string folderPath: ""
    property bool selectFirstPending: false
    property bool fitMode: true
    property real manualZoom: 1
    property int quarterTurns: 0
    property string pasteError: ""
    property bool clipboardHasImage: false
    property bool clipboardProbePending: false
    readonly property bool clipboardChecking: clipboardProbe.running || clipboardProbePending
    readonly property bool clipboardWindowActive: contentItem.Window.window?.active ?? false
    onClipboardWindowActiveChanged: if (clipboardWindowActive) refreshClipboard()
    property bool editing: false
    property bool cropping: false
    property real brightness: 0
    property real contrast: 0
    property real saturation: 0
    property real temperature: 0
    property real tint: 0
    property rect crop: Qt.rect(0, 0, 1, 1)
    property string cropRatio: "Free"
    property string exportFormat: "png"
    property int exportQuality: 90
    property string exportPath: ""
    property string editError: ""
    property string exportMessage: ""
    property bool exporting: false
    property bool renderingExport: false
    // Export renders a PNG for edited copies, then hands it to the clipboard instead of reporting an export.
    property bool copyingRender: false
    property bool trashing: false
    property bool exportDialogOpen: false
    property string trashPath: ""
    property string trashNext: ""
    property real browseWheelDelta: 0
    property bool browseWheelTouchpad: false
    property bool browsedTouchpadGesture: false
    property string exportedState: ""
    readonly property bool busy: exporting || trashing
    readonly property vector4d adjustments: Qt.vector4d(brightness, contrast, saturation, temperature)
    readonly property string editState: JSON.stringify([brightness, contrast, saturation, temperature, tint, quarterTurns, crop.x, crop.y, crop.width, crop.height])
    readonly property bool hasEdits: brightness !== 0 || contrast !== 0 || saturation !== 0 || temperature !== 0 || tint !== 0 || quarterTurns !== 0 || crop.x !== 0 || crop.y !== 0 || crop.width !== 1 || crop.height !== 1
    readonly property bool unexportedEdits: hasEdits && editState !== exportedState
    readonly property rect cropPixels: Qt.rect(Math.round(crop.x * rotatedWidth), Math.round(crop.y * rotatedHeight), Math.max(1, Math.round(crop.width * rotatedWidth)), Math.max(1, Math.round(crop.height * rotatedHeight)))
    readonly property real aspectRatio: cropRatio === "Original" ? rotatedWidth / Math.max(1, rotatedHeight) : cropRatio === "1:1" ? 1 : cropRatio === "4:3" ? 4 / 3 : cropRatio === "16:9" ? 16 / 9 : 0
    readonly property real viewWidth: cropping ? rotatedWidth : cropPixels.width
    readonly property real viewHeight: cropping ? rotatedHeight : cropPixels.height
    readonly property bool flattenExport: !copyingRender && (exportFormat === "jpeg" || exportFormat === "bmp")
    readonly property bool animated: animation.frameCount > 1
    // Unedited files are copied as-is, so a GIF keeps its animation. Other formats copy the rendered PNG.
    readonly property var copyTypes: ({png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", bmp: "image/bmp", tif: "image/tiff", tiff: "image/tiff", svg: "image/svg+xml"})
    readonly property bool rendererFailed: editedPreview.status === ShaderEffect.Error || exportRender.GraphicsInfo.api === GraphicsInfo.Software
    readonly property bool loaded: image.status === Image.Ready
    readonly property bool failed: image.status === Image.Error
    readonly property bool dialogOpen: picker.visible || folderPicker.visible || exportPicker.visible || exportDialogOpen || trashPath !== "" || busy
    // SVG and @2x implicit sizes are logical. Zoom needs the actual source pixels.
    readonly property real pixelWidth: Math.max(0, image.sourceSize.width)
    readonly property real pixelHeight: Math.max(0, image.sourceSize.height)
    readonly property real rotatedWidth: quarterTurns % 2 ? pixelHeight : pixelWidth
    readonly property real rotatedHeight: quarterTurns % 2 ? pixelWidth : pixelHeight
    readonly property real fitZoom: loaded ? Math.min(1, viewport.width * devicePixelRatio / viewWidth, viewport.height * devicePixelRatio / viewHeight) : 1
    readonly property real zoomFactor: fitMode ? fitZoom : manualZoom
    readonly property int imageCount: folder.count
    readonly property bool emptyFolder: folderPath !== "" && !filePath && folder.status === FolderListModel.Ready && folder.count === 0
    readonly property string displayName: FilePaths.baseName(folderPath) || folderPath || "Images"
    readonly property int currentIndex: folder.status === FolderListModel.Ready && folder.count > 0 && filePath !== "" ? folder.indexOf(FilePaths.toFileUrl(filePath)) : -1
    readonly property bool thumbnailsVisible: folder.status === FolderListModel.Ready && imageCount > 1 && FilePaths.parentOf(folder.get(0, "filePath")) === folderPath
    readonly property var imageFilters: ["*.bmp", "*.gif", "*.ico", "*.jpeg", "*.jpg", "*.png", "*.svg", "*.svgz", "*.tif", "*.tiff", "*.webp", "*.xbm", "*.xpm"]

    title: (folderPath ? displayName + " - Images" : displayName) + (unexportedEdits ? " *" : "")
    implicitWidth: 1000
    implicitHeight: 720
    minimumSize: Qt.size(620, 360)
    color: Style.surface
    visible: true

    onFilePathChanged: {
        browseWheelDelta = 0;
        pasteError = "";
        fitMode = true;
        manualZoom = 1;
        quarterTurns = 0;
        resetAdjustments();
        crop = Qt.rect(0, 0, 1, 1);
        cropRatio = "Free";
        cropping = false;
        exportedState = "";
        editError = rendererFailed ? "Editing and export require a working shader-capable graphics backend (OpenGL or Vulkan)." : "";
        exportMessage = "";
    }
    onFolderPathChanged: Qt.callLater(syncDirectory)
    onEditStateChanged: exportMessage = ""
    onRendererFailedChanged: if (rendererFailed) editError = "Editing and export require a working shader-capable graphics backend (OpenGL or Vulkan)."
    Component.onCompleted: {
        syncDirectory();
        refreshClipboard();
    }

    function syncDirectory() {
        // shortcut: Qt 6.11 reparses decoded folders as URLs, remove this extra escaping once its resolvePath is fixed.
        folder.folder = FilePaths.toFileUrl(folderPath).replace(/%/g, "%25");
        selectFirstImage();
    }

    function openUrl(url) {
        if (busy) return false;
        const path = FilePaths.fromUrl(url);
        if (!path.startsWith("/"))
            return false;
        selectFirstPending = false;
        folderPath = FilePaths.parentOf(path);
        filePath = path;
        return true;
    }

    function openFolder(url) {
        if (busy) return false;
        const path = FilePaths.fromUrl(url);
        if (!path.startsWith("/"))
            return false;
        selectFirstPending = false;
        filePath = "";
        folderPath = path.replace(/\/+$/, "") || "/";
        selectFirstPending = true;
        Qt.callLater(selectFirstImage);
        return true;
    }

    function refreshClipboard() {
        clipboardHasImage = false;
        if (clipboardProbe.running) {
            clipboardProbePending = true;
            return;
        }
        clipboardProbePending = false;
        clipboardProbe.running = true;
    }

    function pasteClipboard() {
        if (paster.running || busy)
            return;
        pasteError = "";
        paster.running = true;
    }

    function selectFirstImage() {
        if (!selectFirstPending || folder.status !== FolderListModel.Ready || folder.count === 0)
            return;
        selectImage(0);
    }

    function selectImage(index) {
        if (busy) return;
        if (!Number.isInteger(index) || index < 0 || index >= folder.count)
            return;
        const path = folder.get(index, "filePath");
        if (FilePaths.parentOf(path) !== folderPath)
            return;
        selectFirstPending = false;
        filePath = path;
    }

    function step(direction) {
        if (currentIndex >= 0)
            selectImage(currentIndex + direction);
    }

    function handleWheel(event) {
        event.accepted = true;
        if (event.phase === Qt.ScrollBegin || event.phase === Qt.ScrollEnd) {
            browseWheelDelta = 0;
            browsedTouchpadGesture = false;
        }
        if (dialogOpen || event.phase === Qt.ScrollEnd) return;
        if (event.modifiers & Qt.ControlModifier) {
            browseWheelDelta = 0;
            const delta = event.angleDelta.y || event.pixelDelta.y;
            if (delta) zoomAt(Math.pow(1.0015, delta), event.x, event.y);
            return;
        }
        if (event.phase === Qt.ScrollMomentum) return;
        const touchpad = WheelInput.isTouchpad(event);
        const delta = touchpad ? event.pixelDelta.y : event.angleDelta.y;
        if (!delta) return;
        if (touchpad !== browseWheelTouchpad) {
            browseWheelDelta = 0;
            browsedTouchpadGesture = false;
            browseWheelTouchpad = touchpad;
        }
        if (touchpad && browsedTouchpadGesture) return;
        if (delta * browseWheelDelta < 0) browseWheelDelta = 0;
        browseWheelDelta += delta;
        const threshold = touchpad ? 40 : 120;
        if (Math.abs(browseWheelDelta) < threshold) return;
        const steps = (browseWheelDelta < 0 ? 1 : -1) * (touchpad ? 1 : Math.floor(Math.abs(browseWheelDelta) / threshold));
        const remainder = touchpad ? 0 : browseWheelDelta % threshold;
        browsedTouchpadGesture = touchpad;
        step(Math.max(0, Math.min(imageCount - 1, currentIndex + steps)) - currentIndex);
        browseWheelDelta = remainder;
    }

    function centerImage() {
        viewport.contentX = Math.max(0, (viewport.contentWidth - viewport.width) / 2);
        viewport.contentY = Math.max(0, (viewport.contentHeight - viewport.height) / 2);
    }

    function fit() {
        fitMode = true;
        Qt.callLater(centerImage);
    }

    function actualSize() {
        manualZoom = 1;
        fitMode = false;
        Qt.callLater(centerImage);
    }

    function zoomAt(factor, x = viewport.width / 2, y = viewport.height / 2) {
        if (!loaded || !Number.isFinite(factor) || factor <= 0)
            return;
        const before = zoomFactor;
        const pointX = (viewport.contentX + x - viewport.contentWidth / 2) / before;
        const pointY = (viewport.contentY + y - viewport.contentHeight / 2) / before;
        manualZoom = Math.max(0.01, Math.min(32, before * factor));
        fitMode = false;
        viewport.contentX = Math.max(0, Math.min(viewport.contentWidth - viewport.width, viewport.contentWidth / 2 + pointX * manualZoom - x));
        viewport.contentY = Math.max(0, Math.min(viewport.contentHeight - viewport.height, viewport.contentHeight / 2 + pointY * manualZoom - y));
    }

    function rotate() {
        if (busy) return;
        const before = crop;
        quarterTurns = (quarterTurns + 1) % 4;
        crop = Qt.rect(1 - before.y - before.height, before.x, before.height, before.width);
        cropRatio = "Free";
        Qt.callLater(centerImage);
    }

    function resetAdjustments() {
        brightness = contrast = saturation = temperature = tint = 0;
    }

    function setCrop(rect) {
        if (!loaded || busy || ![rect.x, rect.y, rect.width, rect.height].every(Number.isFinite)) return;
        const w = Math.max(1, Math.min(rotatedWidth, Math.round(rect.width)));
        const h = Math.max(1, Math.min(rotatedHeight, Math.round(rect.height)));
        const x = Math.max(0, Math.min(rotatedWidth - w, Math.round(rect.x)));
        const y = Math.max(0, Math.min(rotatedHeight - h, Math.round(rect.y)));
        crop = Qt.rect(x / rotatedWidth, y / rotatedHeight, w / rotatedWidth, h / rotatedHeight);
    }

    function chooseCropRatio(value) {
        cropRatio = value;
        if (aspectRatio <= 0) return;
        const w = Math.min(cropPixels.width, cropPixels.height * aspectRatio);
        const h = w / aspectRatio;
        setCrop(Qt.rect(cropPixels.x + (cropPixels.width - w) / 2, cropPixels.y + (cropPixels.height - h) / 2, w, h));
    }

    function toggleCrop() {
        cropping = !cropping;
        if (cropping) editing = true;
        fit();
    }

    function toggleEditing() {
        editing = !editing;
        if (!editing && cropping) {
            cropping = false;
            fit();
        }
    }

    function showExport() {
        if (!loaded || busy) return;
        cropping = false;
        exportPath = filePath.replace(/\.[^/.]+$/, "") + "-edited." + (exportFormat === "jpeg" ? "jpg" : exportFormat);
        exportDialogOpen = true;
    }

    function exportImage(path) {
        if (!loaded || busy) return false;
        editError = "";
        exportMessage = "";
        if (rendererFailed) {
            editError = "Editing and export require a working shader-capable graphics backend (OpenGL or Vulkan).";
            return false;
        }
        // shortcut: bound source and output textures to 8192px / 128 MiB, use tiled rendering for larger exports.
        if (pixelWidth > 8192 || pixelHeight > 8192 || exportStage.captureWidth > 8192 || exportStage.captureHeight > 8192 || exportStage.captureWidth * exportStage.captureHeight * 4 > 128 * 1024 * 1024) {
            editError = "Image is too large to export (8192 pixels per side, 128 MiB decoded).";
            return false;
        }
        if (!path.startsWith("/")) {
            editError = "Choose an absolute path for the new export file.";
            return false;
        }
        exportPath = path;
        exportDialogOpen = false;
        exporting = true;
        encoder.command = [FilePaths.fromUrl(Qt.resolvedUrl("export-image")), path, copyingRender ? "png" : exportFormat, String(exportQuality), String(cropPixels.width), String(cropPixels.height)];
        encoder.running = true;
        return true;
    }

    function renderExport(path) {
        renderingExport = true;
        Qt.callLater(() => {
            if (exportRender.status === ShaderEffect.Error || !exportStage.grabToImage(result => {
                if (!exporting || !renderingExport) return;
                renderingExport = false;
                if (!result.saveToFile(path)) {
                    editError = "Could not save the full-resolution render. Check free disk space and image size.";
                    encoder.write("cancel\n");
                } else {
                    encoder.write("save\n");
                }
            }, Qt.size(exportStage.width, exportStage.height))) {
                editError = "Could not render the export. A shader-capable graphics backend is required.";
                encoder.write("cancel\n");
            }
        });
    }

    Timer {
        interval: 30000
        running: viewer.exporting && viewer.renderingExport
        onTriggered: {
            viewer.renderingExport = false;
            viewer.editError = "Rendering timed out. Restore the window and try exporting again.";
            encoder.write("cancel\n");
        }
    }

    function togglePlaying() {
        if (animated)
            animation.paused = !animation.paused;
    }

    function stepFrame(direction) {
        if (!animated) return;
        animation.paused = true;
        animation.currentFrame = (animation.currentFrame + direction + animation.frameCount) % animation.frameCount;
    }

    function copyImage() {
        if (!loaded || busy || copier.running) return;
        editError = "";
        exportMessage = "";
        const type = hasEdits ? "" : copyTypes[(filePath.match(/\.([^./]+)$/)?.[1] ?? "").toLowerCase()] ?? "";
        if (type) {
            copier.command = [FilePaths.fromUrl(Qt.resolvedUrl("copy-clipboard")), type, filePath];
            copier.running = true;
            return;
        }
        const runtime = Quickshell.env("XDG_RUNTIME_DIR");
        if (!runtime) {
            editError = "XDG_RUNTIME_DIR is not set, so there is nowhere private to render the copy.";
            return;
        }
        copyingRender = true;
        if (!exportImage(runtime + "/dux-images-copy-" + Date.now() + ".png"))
            copyingRender = false;
    }

    function requestTrash() {
        if (!filePath || busy) return;
        trashPath = filePath;
    }

    function isClipboardImage(path) {
        const runtime = Quickshell.env("XDG_RUNTIME_DIR");
        return runtime !== "" && path.startsWith(runtime + "/dux-images/clipboard/");
    }

    function confirmTrash() {
        if (!trashPath || busy) return;
        const runtime = Quickshell.env("XDG_RUNTIME_DIR");
        // GIO rejects runtime tmpfs mounts unless its home trash is on that filesystem too.
        trasher.environment = isClipboardImage(trashPath) ? {HOME: runtime + "/dux-images", XDG_DATA_HOME: runtime + "/dux-images/trash"} : ({});
        trashNext = currentIndex >= 0 && currentIndex + 1 < folder.count ? folder.get(currentIndex + 1, "filePath") : currentIndex > 0 ? folder.get(currentIndex - 1, "filePath") : "";
        trasher.command = ["gio", "trash", "--", trashPath];
        trashPath = "";
        editError = "";
        trashing = true;
        trasher.running = true;
    }

    Process {
        id: encoder
        stdinEnabled: true
        stdout: SplitParser { onRead: data => viewer.renderExport(data) }
        stderr: StdioCollector { id: encodeMessage }
        onRunningChanged: {
            if (!running && viewer.exporting) {
                viewer.exporting = false;
                viewer.editError = "Could not start the image export helper. Check that export-image is built and executable.";
            }
        }
        onExited: exitCode => {
            viewer.renderingExport = false;
            viewer.exporting = false;
            const copying = viewer.copyingRender;
            viewer.copyingRender = false;
            if (exitCode !== 0) {
                viewer.editError = viewer.editError || encodeMessage.text.trim() || "Export failed. Check the destination and free disk space.";
            } else if (copying) {
                copier.command = [FilePaths.fromUrl(Qt.resolvedUrl("copy-clipboard")), "image/png", viewer.exportPath, "--remove"];
                copier.running = true;
            } else {
                viewer.exportedState = viewer.editState;
                viewer.exportMessage = "Exported to " + viewer.exportPath;
            }
        }
    }

    Process {
        id: copier
        stderr: StdioCollector { id: copyMessage }
        onExited: exitCode => {
            if (exitCode !== 0)
                viewer.editError = copyMessage.text.trim() || "Could not copy to the clipboard.";
            else
                viewer.exportMessage = "Copied to the clipboard";
        }
    }

    Process {
        id: trasher
        stderr: StdioCollector { id: trashMessage }
        onRunningChanged: {
            if (!running && viewer.trashing) {
                viewer.trashing = false;
                viewer.editError = "Could not start gio trash. Install GLib and check PATH. The original was not deleted.";
            }
        }
        onExited: exitCode => {
            viewer.trashing = false;
            if (exitCode !== 0)
                viewer.editError = trashMessage.text.trim() || "Could not move this image to the trash. The original was not deleted.";
            else
                viewer.filePath = viewer.trashNext;
        }
    }

    Image {
        id: image
        source: FilePaths.toFileUrl(viewer.filePath)
        asynchronous: true
        autoTransform: true
        cache: false
        visible: false
        onStatusChanged: if (status === Image.Ready) Qt.callLater(viewer.centerImage)
    }

    // Image only decodes the 1st frame. Animated GIF and WebP play through the same edits instead.
    AnimatedImage {
        id: animation
        objectName: "animationSource"
        source: /\.(gif|webp)$/i.test(viewer.filePath) ? FilePaths.toFileUrl(viewer.filePath) : ""
        cache: false
        visible: false
        onSourceChanged: paused = false
    }

    Item {
        id: exportStage
        x: -width - 100
        // Qt scales integer grab sizes by DPR. Pad the canvas, never resample the rendered pixels.
        width: Math.ceil(viewer.cropPixels.width / viewer.devicePixelRatio)
        height: Math.ceil(viewer.cropPixels.height / viewer.devicePixelRatio)
        readonly property int captureWidth: Math.round(width * viewer.devicePixelRatio)
        readonly property int captureHeight: Math.round(height * viewer.devicePixelRatio)
        visible: viewer.exporting
        EditedImage {
            id: exportRender
            width: viewer.cropPixels.width * exportStage.width / exportStage.captureWidth
            height: viewer.cropPixels.height * exportStage.height / exportStage.captureHeight
            source: viewer.animated ? animation : image
            region: Qt.vector4d(viewer.crop.x, viewer.crop.y, viewer.crop.width, viewer.crop.height)
            adjustments: viewer.adjustments
            tint: viewer.tint
            turns: viewer.quarterTurns
            flatten: viewer.flattenExport ? 1 : 0
        }
    }

    FolderListModel {
        id: folder
        nameFilters: viewer.imageFilters
        showDirs: false
        showOnlyReadable: true
        caseSensitive: false
        sortCaseSensitive: false
        sortField: FolderListModel.Name
        onStatusChanged: viewer.selectFirstImage()
        onCountChanged: viewer.selectFirstImage()
    }

    FileDialog {
        id: picker
        parentWindow: viewport.Window.window
        title: "Open image"
        currentFolder: viewer.folderPath ? FilePaths.toFileUrl(viewer.folderPath) : StandardPaths.writableLocation(StandardPaths.PicturesLocation)
        nameFilters: ["Images (" + viewer.imageFilters.join(" ") + ")", "All files (*)"]
        onAccepted: viewer.openUrl(selectedFile)
    }

    FileDialog {
        id: exportPicker
        parentWindow: viewport.Window.window
        title: "Choose a new export file"
        fileMode: FileDialog.SaveFile
        options: FileDialog.DontConfirmOverwrite
        currentFolder: picker.currentFolder
        selectedFile: FilePaths.toFileUrl(viewer.exportPath)
        nameFilters: ["Image (*." + (viewer.exportFormat === "jpeg" ? "jpg *.jpeg" : viewer.exportFormat === "tiff" ? "tif *.tiff" : viewer.exportFormat) + ")"]
        onAccepted: viewer.exportPath = FilePaths.fromUrl(selectedFile)
    }

    Connections {
        target: Quickshell
        // This signal also covers image MIME changes without reading clipboard text.
        function onClipboardTextChanged() { viewer.refreshClipboard(); }
    }

    Process {
        id: clipboardProbe
        command: ["timeout", "2s", FilePaths.fromUrl(Qt.resolvedUrl("paste-clipboard")), "--check"]
        onExited: exitCode => {
            if (viewer.clipboardProbePending) {
                Qt.callLater(viewer.refreshClipboard);
                return;
            }
            viewer.clipboardHasImage = exitCode === 0;
        }
    }

    // The script saves the clipboard image to a private session folder and prints its path.
    Process {
        id: paster
        command: [FilePaths.fromUrl(Qt.resolvedUrl("paste-clipboard"))]
        stdout: StdioCollector {
            id: pastedPath
        }
        stderr: StdioCollector {
            id: pasteMessage
        }
        onExited: exitCode => {
            if (exitCode === 0 && viewer.openUrl(FilePaths.toFileUrl(pastedPath.text.trim())))
                return;
            viewer.pasteError = pasteMessage.text.trim() || "Could not read the clipboard image";
        }
    }

    FolderDialog {
        id: folderPicker
        parentWindow: viewport.Window.window
        title: "Open image folder"
        currentFolder: picker.currentFolder
        onAccepted: viewer.openFolder(selectedFolder)
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        DWindowHeader {
            Layout.fillWidth: true
            controls: windowControls
            title: viewer.displayName
            subtitle: FilePaths.baseName(viewer.filePath) + (viewer.unexportedEdits ? " - Unexported edits" : "")
            onCloseRequested: Qt.quit()
        }

        RowLayout {
            enabled: !viewer.busy && !viewer.exportDialogOpen && viewer.trashPath === ""
            Layout.fillWidth: true
            Layout.leftMargin: Style.spacingM
            Layout.rightMargin: Style.spacingM
            Layout.bottomMargin: Style.spacingS
            spacing: Style.spacingXS

            DIconButton {
                iconName: "add_photo_alternate"
                tooltipText: "Open image (Ctrl+O)"
                onClicked: picker.open()
            }
            DIconButton {
                iconName: "folder_open"
                tooltipText: "Open folder (Ctrl+Shift+O)"
                onClicked: folderPicker.open()
            }
            DIconButton {
                objectName: "pasteButton"
                iconName: "content_paste"
                tooltipText: viewer.clipboardChecking ? "Checking clipboard..." : viewer.clipboardHasImage ? "Paste image from the clipboard (Ctrl+V)" : "No supported image in the clipboard"
                enabled: viewer.clipboardHasImage && !viewer.clipboardChecking && !paster.running
                onClicked: viewer.pasteClipboard()
            }
            DIconButton {
                iconName: "navigate_before"
                tooltipText: "Previous image (Left)"
                enabled: viewer.currentIndex > 0
                onClicked: viewer.step(-1)
            }
            DIconButton {
                iconName: "navigate_next"
                tooltipText: "Next image (Right)"
                enabled: viewer.currentIndex >= 0 && viewer.currentIndex + 1 < viewer.imageCount
                onClicked: viewer.step(1)
            }
            Item { Layout.fillWidth: true }
            DIconButton {
                iconName: "remove"
                tooltipText: "Zoom out (Ctrl+-)"
                enabled: viewer.loaded
                onClicked: viewer.zoomAt(1 / 1.25)
            }
            DButton {
                text: Math.round(viewer.zoomFactor * 100) + "%"
                variant: "text"
                tooltipText: "Actual pixels (1)"
                enabled: viewer.loaded
                onClicked: viewer.actualSize()
            }
            DIconButton {
                iconName: "add"
                tooltipText: "Zoom in (Ctrl++)"
                enabled: viewer.loaded
                onClicked: viewer.zoomAt(1.25)
            }
            DIconButton {
                iconName: "fit_screen"
                tooltipText: "Fit image (F)"
                variant: viewer.fitMode ? "tonal" : "standard"
                enabled: viewer.loaded
                onClicked: viewer.fit()
            }
            DIconButton {
                iconName: "rotate_right"
                tooltipText: "Rotate image (R), included in exports"
                enabled: viewer.loaded
                onClicked: viewer.rotate()
            }
            DIconButton {
                iconName: animation.paused ? "play_arrow" : "pause"
                tooltipText: (animation.paused ? "Play" : "Pause") + " animation (Space)"
                Accessible.name: animation.paused ? "Play animation" : "Pause animation"
                visible: viewer.animated
                onClicked: viewer.togglePlaying()
            }
            DIconButton {
                iconName: "skip_previous"
                tooltipText: "Previous frame (,)"
                Accessible.name: "Previous frame"
                visible: viewer.animated
                onClicked: viewer.stepFrame(-1)
            }
            DIconButton {
                iconName: "skip_next"
                tooltipText: "Next frame (.)"
                Accessible.name: "Next frame"
                visible: viewer.animated
                onClicked: viewer.stepFrame(1)
            }
            DIconButton {
                iconName: viewer.fullscreen ? "fullscreen_exit" : "fullscreen"
                tooltipText: "Fullscreen (F11)"
                onClicked: viewer.fullscreen = !viewer.fullscreen
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: Style.spacingM
            Layout.rightMargin: Style.spacingM
            Layout.bottomMargin: Style.spacingS
            spacing: Style.spacingXS
            enabled: !viewer.busy && !viewer.exportDialogOpen && viewer.trashPath === ""
            DIconButton {
                iconName: "tune"
                tooltipText: "Edit adjustments (E)"
                Accessible.name: "Edit adjustments"
                enabled: viewer.loaded
                variant: viewer.editing ? "tonal" : "standard"
                onClicked: viewer.toggleEditing()
            }
            DIconButton {
                iconName: "crop"
                tooltipText: "Crop image (C)"
                Accessible.name: "Crop image"
                enabled: viewer.loaded
                variant: viewer.cropping ? "tonal" : "standard"
                onClicked: viewer.toggleCrop()
            }
            DIconButton {
                iconName: "save_as"
                tooltipText: "Export a new file (Ctrl+Shift+S)"
                Accessible.name: "Export a new file"
                enabled: viewer.loaded
                onClicked: viewer.showExport()
            }
            DIconButton {
                objectName: "copyButton"
                iconName: "content_copy"
                tooltipText: viewer.hasEdits ? "Copy the edited image as PNG (Ctrl+C)" : "Copy the original file (Ctrl+C)"
                Accessible.name: "Copy to the clipboard"
                enabled: viewer.loaded
                onClicked: viewer.copyImage()
            }
            DIconButton {
                iconName: "delete"
                tooltipText: "Move image to trash (Delete)"
                Accessible.name: "Move image to trash"
                enabled: viewer.filePath !== ""
                onClicked: viewer.requestTrash()
            }
            StyledText {
                text: viewer.unexportedEdits ? "Unexported edits" : ""
                font.pixelSize: Style.fontSizeSmall
                color: Style.surfaceTextMedium
            }
            Item { Layout.fillWidth: true }
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.leftMargin: Style.spacingM
            Layout.rightMargin: Style.spacingM
            spacing: Style.spacingM

            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: Style.cornerRadiusL
                color: Style.surfaceContainerLow

                DFlickable {
                    id: viewport
                    anchors.fill: parent
                    anchors.margins: Style.spacingS
                    clip: true
                    contentWidth: Math.max(width, viewer.viewWidth * viewer.zoomFactor / viewer.devicePixelRatio)
                    contentHeight: Math.max(height, viewer.viewHeight * viewer.zoomFactor / viewer.devicePixelRatio)
                    interactive: !viewer.cropping && !viewer.busy
                    wheelEnabled: false
                    fadeEdges: false
                    flickableDirection: Flickable.HorizontalAndVerticalFlick
                    onWidthChanged: if (viewer.fitMode) Qt.callLater(viewer.centerImage)
                    onHeightChanged: if (viewer.fitMode) Qt.callLater(viewer.centerImage)

                    // shortcut: full-image decoding uses Qt's 128 MiB allocation limit; add tiled decoding for larger panoramas.
                    EditedImage {
                        id: editedPreview
                        objectName: "imageView"
                        anchors.centerIn: parent
                        source: viewer.animated ? animation : image
                        visible: viewer.loaded
                        width: viewer.viewWidth * viewer.zoomFactor / viewer.devicePixelRatio
                        height: viewer.viewHeight * viewer.zoomFactor / viewer.devicePixelRatio
                        region: viewer.cropping ? Qt.vector4d(0, 0, 1, 1) : Qt.vector4d(viewer.crop.x, viewer.crop.y, viewer.crop.width, viewer.crop.height)
                        adjustments: viewer.adjustments
                        tint: viewer.tint
                        turns: viewer.quarterTurns
                        flatten: viewer.flattenExport ? 1 : 0
                        Accessible.role: Accessible.Graphic
                        Accessible.name: FilePaths.baseName(viewer.filePath)
                        CropOverlay {
                            objectName: "cropOverlay"
                            anchors.fill: parent
                            visible: viewer.cropping
                            enabled: !viewer.busy
                            selection: viewer.cropPixels
                            imageWidth: viewer.rotatedWidth
                            imageHeight: viewer.rotatedHeight
                            ratio: viewer.aspectRatio
                            onEdited: selection => viewer.setCrop(selection)
                        }
                    }

                    WheelHandler {
                        target: null
                        acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                        onWheel: event => viewer.handleWheel(event)
                    }
                }

                Column {
                    anchors.centerIn: parent
                    width: Math.min(parent.width - Style.spacingXL * 2, 480)
                    spacing: Style.spacingL
                    visible: !viewer.loaded

                    DIcon {
                        anchors.horizontalCenter: parent.horizontalCenter
                        name: viewer.failed ? "broken_image" : "image"
                        size: 56
                        color: viewer.failed ? Style.error : Style.primary
                    }
                    StyledText {
                        width: parent.width
                        horizontalAlignment: Text.AlignHCenter
                        wrapMode: Text.WordWrap
                        text: {
                            if (viewer.failed)
                                return "Couldn't open this image. It may be damaged, unsupported, or exceed the 128 MiB decoded-image limit.";
                            if (viewer.emptyFolder)
                                return "No supported images in this folder.";
                            if (viewer.selectFirstPending)
                                return "Loading folder...";
                            return viewer.filePath ? "Loading image..." : "Drop an image here, or choose an image or folder.";
                        }
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                    Row {
                        anchors.horizontalCenter: parent.horizontalCenter
                        spacing: Style.spacingS
                        visible: image.status !== Image.Loading
                        DButton {
                            text: "Open image"
                            iconName: "add_photo_alternate"
                            onClicked: picker.open()
                        }
                        DButton {
                            text: "Open folder"
                            iconName: "folder_open"
                            variant: "tonal"
                            onClicked: folderPicker.open()
                        }
                    }
                }

                DropArea {
                    enabled: !viewer.dialogOpen
                    anchors.fill: parent
                    onEntered: drag => drag.accepted = drag.hasUrls && drag.urls.length === 1 && String(drag.urls[0]).startsWith("file:///")
                    onDropped: drop => {
                        if (drop.urls.length === 1 && viewer.openUrl(drop.urls[0]))
                            drop.acceptProposedAction();
                    }
                }
            }

            EditorPanel {
                Layout.preferredWidth: 250
                Layout.fillHeight: true
                visible: viewer.editing && viewer.loaded
                enabled: !viewer.dialogOpen
                viewer: viewer
            }
        }

        DCarousel {
            id: thumbnails
            objectName: "thumbnails"
            Layout.fillWidth: true
            Layout.preferredHeight: 104
            Layout.leftMargin: Style.spacingM
            Layout.rightMargin: Style.spacingM
            Layout.topMargin: Style.spacingS
            visible: viewer.thumbnailsVisible
            enabled: !viewer.dialogOpen
            model: folder
            preferredItemWidth: 120
            currentIndex: viewer.currentIndex
            keyNavigationEnabled: false
            onCurrentIndexChanged: if (currentIndex >= 0) positionViewAtIndex(currentIndex, ListView.Contain)

            delegate: DActionButton {
                id: thumbnail
                required property int index
                required property string filePath
                required property string fileName
                readonly property bool selected: ListView.isCurrentItem

                objectName: "thumbnail-" + index
                width: thumbnails.itemWidth
                height: thumbnails.height
                circular: false
                radius: Style.cornerRadiusM
                backgroundColor: selected ? Style.selectedContainer : Style.surfaceContainer
                border.width: selected ? Style.focusRingWidth : 0
                border.color: Style.primary
                tooltipText: fileName
                Accessible.role: Accessible.ListItem
                Accessible.name: fileName
                Accessible.selected: selected
                onClicked: viewer.selectImage(index)

                Image {
                    id: preview
                    objectName: "thumbnail-image-" + thumbnail.index
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.margins: Style.spacingS
                    height: thumbnail.height - Style.spacingS * 3 - fileLabel.implicitHeight
                    source: FilePaths.toFileUrl(thumbnail.filePath)
                    sourceSize: Qt.size(Math.max(1, Math.ceil(width * viewer.devicePixelRatio)), Math.max(1, Math.ceil(height * viewer.devicePixelRatio)))
                    asynchronous: true
                    autoTransform: true
                    cache: false
                    fillMode: Image.PreserveAspectFit
                }
                DIcon {
                    anchors.centerIn: preview
                    name: preview.status === Image.Error ? "broken_image" : "image"
                    color: Style.surfaceTextMedium
                    visible: preview.status !== Image.Ready
                }
                StyledText {
                    id: fileLabel
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    anchors.margins: Style.spacingS
                    text: thumbnail.fileName
                    font.pixelSize: Style.fontSizeSmall
                    color: thumbnail.selected ? Style.primary : Style.surfaceText
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.NoWrap
                }
            }
        }

        StyledText {
            Layout.fillWidth: true
            Layout.margins: Style.spacingM
            font.pixelSize: Style.fontSizeSmall
            color: viewer.pasteError || viewer.editError ? Style.error : Style.surfaceTextMedium
            wrapMode: Text.Wrap
            textFormat: Text.PlainText
            text: viewer.editError || viewer.pasteError || (viewer.busy ? "Working..." : viewer.exportMessage) || (viewer.loaded ? viewer.cropPixels.width + " x " + viewer.cropPixels.height + " px" + (viewer.animated ? "   |   Frame " + (animation.currentFrame + 1) + " / " + animation.frameCount : "") + (viewer.unexportedEdits ? "   |   Unexported edits" : "") + (viewer.currentIndex >= 0 ? "   |   " + (viewer.currentIndex + 1) + " / " + viewer.imageCount : "") + "   |   Scroll to browse, Ctrl+scroll to zoom, drag to pan" : "F: fit   |   1: actual pixels   |   R: rotate   |   F11: fullscreen")
            Accessible.name: text
        }
    }

    FloatingWindowControls {
        id: windowControls
        targetWindow: viewer
    }

    DDialog {
        anchors.fill: parent
        embedded: false
        opened: viewer.exportDialogOpen
        visible: opened
        title: "Export a new image"
        supportingText: "Originals are never overwritten. JPEG and BMP use a white background."
        onRejected: viewer.exportDialogOpen = false
        onAccepted: viewer.exportImage(viewer.exportPath)
        DDropdown {
            width: parent.width
            text: "Format"
            options: ["PNG", "JPEG", "WebP", "TIFF", "BMP"]
            optionValues: ["png", "jpeg", "webp", "tiff", "bmp"]
            currentValue: viewer.exportFormat
            Accessible.name: "Export format"
            onValueChanged: value => {
                viewer.exportFormat = value;
                viewer.exportPath = viewer.exportPath.replace(/\.[^/.]+$/, "") + "." + (value === "jpeg" ? "jpg" : value);
            }
        }
        StyledText { text: "Quality"; visible: quality.visible }
        DSlider {
            id: quality
            width: parent.width
            minimum: 0
            maximum: 100
            visible: viewer.exportFormat === "jpeg" || viewer.exportFormat === "webp"
            Accessible.name: "Export quality"
            Binding on value { value: viewer.exportQuality }
            onSliderValueChanged: newValue => viewer.exportQuality = newValue
        }
        DTextField {
            width: parent.width
            text: viewer.exportPath
            labelText: "New file path"
            Accessible.name: "New export file path"
            onTextChanged: viewer.exportPath = text
        }
        DButton { text: "Choose location"; onClicked: exportPicker.open() }
        StyledText {
            width: parent.width
            text: viewer.editError
            textFormat: Text.PlainText
            color: Style.error
            wrapMode: Text.Wrap
            visible: text !== ""
        }
        actions: [
            DButton { text: "Cancel"; variant: "text"; onClicked: viewer.exportDialogOpen = false },
            DButton { text: "Export"; onClicked: viewer.exportImage(viewer.exportPath) }
        ]
    }

    DDialog {
        anchors.fill: parent
        embedded: false
        opened: viewer.trashPath !== ""
        visible: opened
        title: "Move image to trash?"
        supportingText: (viewer.isClipboardImage(viewer.trashPath) ? "This moves the clipboard image to private session trash, recoverable until logout." : "This moves the original to the trash, never deletes it permanently.") + (viewer.unexportedEdits ? " Unexported edits will be lost." : "")
        onRejected: viewer.trashPath = ""
        // Return defaults to cancellation, not a destructive action.
        onAccepted: viewer.trashPath = ""
        StyledText {
            width: parent.width
            text: FilePaths.baseName(viewer.trashPath)
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
        }
        actions: [
            DButton { text: "Cancel"; variant: "text"; onClicked: viewer.trashPath = "" },
            DButton { objectName: "confirmTrashButton"; text: "Move to trash"; danger: true; Accessible.name: "Confirm move to trash"; onClicked: viewer.confirmTrash() }
        ]
    }

    Shortcut { sequence: "Ctrl+O"; enabled: !viewer.dialogOpen; onActivated: picker.open() }
    Shortcut { sequence: "Ctrl+Shift+O"; enabled: !viewer.dialogOpen; onActivated: folderPicker.open() }
    Shortcut { sequence: "Ctrl+V"; enabled: !viewer.dialogOpen; onActivated: viewer.pasteClipboard() }
    Shortcut { sequence: "Ctrl+Q"; onActivated: Qt.quit() }
    Shortcut { sequences: ["Left", "PgUp"]; enabled: !viewer.dialogOpen && !viewer.editing && !viewer.cropping; onActivated: viewer.step(-1) }
    Shortcut { sequences: ["Right", "PgDown"]; enabled: !viewer.dialogOpen && !viewer.editing && !viewer.cropping; onActivated: viewer.step(1) }
    Shortcut { sequences: ["Ctrl++", "Ctrl+="]; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.zoomAt(1.25) }
    Shortcut { sequence: "Ctrl+-"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.zoomAt(1 / 1.25) }
    Shortcut { sequence: "1"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.actualSize() }
    Shortcut { sequence: "F"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.fit() }
    Shortcut { sequence: "R"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.rotate() }
    Shortcut { sequence: "E"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.toggleEditing() }
    Shortcut { sequence: "C"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.toggleCrop() }
    Shortcut { sequence: "Ctrl+C"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.copyImage() }
    Shortcut { sequence: "Space"; enabled: viewer.animated && !viewer.dialogOpen; onActivated: viewer.togglePlaying() }
    Shortcut { sequence: ","; enabled: viewer.animated && !viewer.dialogOpen; onActivated: viewer.stepFrame(-1) }
    Shortcut { sequence: "."; enabled: viewer.animated && !viewer.dialogOpen; onActivated: viewer.stepFrame(1) }
    Shortcut { sequence: "Ctrl+Shift+S"; enabled: viewer.loaded && !viewer.dialogOpen; onActivated: viewer.showExport() }
    Shortcut { sequence: "Delete"; enabled: viewer.filePath !== "" && !viewer.dialogOpen; onActivated: viewer.requestTrash() }
    Shortcut { sequence: "F11"; enabled: !viewer.dialogOpen; onActivated: viewer.fullscreen = !viewer.fullscreen }
    Shortcut {
        sequence: "Escape"
        enabled: !viewer.dialogOpen
        onActivated: {
            if (viewer.fullscreen)
                viewer.fullscreen = false;
            else
                Qt.quit();
        }
    }
}
