//@ pragma Env QT_IMAGEIO_MAXALLOC=128
//@ pragma UseQApplication

import QtQuick
import Quickshell
import Quickshell.Io
import qs.DCommon.Common
import qs.DCommon.FileBrowser

ShellRoot {
    id: test
    property int phase: 0
    property int waitTicks: 0
    property int formatIndex: 0
    property bool previewSaved: false
    property int animationStage: 0
    property string pastedFile: ""
    property int clipboardPhase: 0
    property bool clipboardWritePending: false
    readonly property var formats: ["png", "jpeg", "webp", "tiff", "bmp"]
    readonly property string exportDir: Quickshell.env("TEST_EXPORT_DIR")
    readonly property string first: Quickshell.env("TEST_FIRST")
    readonly property string second: Quickshell.env("TEST_SECOND")
    readonly property string broken: Quickshell.env("TEST_BROKEN")

    ThemeBridge { id: theme }
    ViewerWindow { id: viewer }

    Component.onCompleted: {
        Style.theme = Qt.binding(() => theme.tokens);
        Style.settings = Qt.binding(() => theme.settings);
        viewer.openUrl(test.first);
    }

    FileView {
        id: paletteWriter
        path: theme.cache + "/dms/dms-colors.json"
        printErrors: false
    }
    FileView {
        id: clipboardTypesWriter
        path: Quickshell.env("TEST_CLIPBOARD_TYPES")
        printErrors: false
        onSaved: {
            test.clipboardWritePending = false;
            Quickshell.clipboardTextChanged();
        }
    }
    function setClipboardTypes(types) {
        clipboardWritePending = true;
        clipboardTypesWriter.setText(types);
    }

    function check(condition, message) {
        if (!condition)
            throw new Error(message);
    }

    function findItem(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children || []) {
            const found = findItem(child, name);
            if (found)
                return found;
        }
        return null;
    }

    function checkPixels() {
        const image = findItem(viewer.contentItem, "imageView");
        check(image && Math.abs(image.width * viewer.devicePixelRatio - viewer.viewWidth * viewer.zoomFactor) < 0.01, "Physical-pixel image width");
        check(Math.abs(image.height * viewer.devicePixelRatio - viewer.viewHeight * viewer.zoomFactor) < 0.01, "Physical-pixel image height");
    }

    function wheel(angle, modifiers = Qt.NoModifier, pixels = 0, phase = Qt.NoScrollPhase) {
        const event = {angleDelta: Qt.point(0, angle), pixelDelta: Qt.point(0, pixels), modifiers: modifiers, phase: phase, x: 10, y: 10, accepted: false};
        viewer.handleWheel(event);
        check(event.accepted, "Image wheel events are consumed");
    }

    Timer {
        interval: 25
        running: true
        repeat: true
        onTriggered: {
            try {
                if (test.clipboardPhase < 5) {
                    if (viewer.clipboardChecking || test.clipboardWritePending) return;
                    const pasteButton = test.findItem(viewer.contentItem, "pasteButton");
                    switch (test.clipboardPhase) {
                    case 0:
                        if (!viewer.clipboardHasImage) return;
                        test.check(pasteButton.enabled, "Paste is enabled for an image clipboard");
                        test.setClipboardTypes("text/plain\n");
                        break;
                    case 1:
                        test.check(!viewer.clipboardHasImage && !pasteButton.enabled, "Text-only clipboard disables Paste");
                        test.setClipboardTypes("image/unknown\n");
                        break;
                    case 2:
                        test.check(!viewer.clipboardHasImage && !pasteButton.enabled, "Unsupported clipboard images disable Paste");
                        test.setClipboardTypes("");
                        break;
                    case 3:
                        test.check(!viewer.clipboardHasImage && !pasteButton.enabled, "Empty clipboard disables Paste");
                        test.setClipboardTypes("text/plain\nimage/jpeg\nimage/png\n");
                        break;
                    case 4:
                        test.check(viewer.clipboardHasImage && pasteButton.enabled, "A clipboard image enables Paste again without reopening Images");
                        break;
                    }
                    test.clipboardPhase++;
                    return;
                }
                switch (test.phase) {
                case 0:
                    if (!viewer.loaded || viewer.currentIndex < 0 || theme.tokens.primary !== "#e91e63")
                        return;
                    const strip = test.findItem(viewer.contentItem, "thumbnails");
                    strip.forceLayout();
                    const preview = test.findItem(viewer.contentItem, "thumbnail-image-0");
                    if (!strip.currentItem || !preview || preview.status !== Image.Ready)
                        return;
                    test.check(viewer.pixelWidth === 1600 && viewer.pixelHeight === 900, "Original image dimensions");
                    test.check(viewer.imageCount === 2 && viewer.currentIndex === 0, "Sorted folder navigation, including uppercase extensions");
                    test.check(viewer.folderPath === FilePaths.parentOf(test.first), "Opening a file opens its containing folder");
                    test.check(viewer.displayName === FilePaths.baseName(viewer.folderPath) && viewer.title.endsWith(" - Images"), "Images branding and folder title");
                    test.check(viewer.thumbnailsVisible && strip.visible && strip.count === 2, "Multiple images show thumbnails");
                    test.check(strip.currentIndex === 0 && strip.currentItem.selected && strip.currentItem.filePath === test.first, "Thumbnail selection follows the image");
                    test.check(preview.sourceSize.width <= Math.ceil(preview.width * viewer.devicePixelRatio) && preview.sourceSize.height <= Math.ceil(preview.height * viewer.devicePixelRatio), "Thumbnail decoding is bounded to display size");
                    test.check(viewer.fitMode && viewer.zoomFactor > 0 && viewer.zoomFactor <= 1, "Fit mode");
                    test.check(Math.abs(viewer.devicePixelRatio - Number(Quickshell.env("QT_SCALE_FACTOR"))) < 0.01, "Fractional display scaling");
                    test.check(Qt.colorEqual(Style.primary, "#e91e63"), "DMS accent reaches real shared widgets");
                    viewer.actualSize();
                    test.phase++;
                    break;
                case 1:
                    test.check(!viewer.fitMode && viewer.zoomFactor === 1, "Actual-pixel mode");
                    test.checkPixels();
                    viewer.zoomAt(2);
                    test.check(viewer.zoomFactor === 2, "Zoom in");
                    viewer.zoomAt(Infinity);
                    test.check(viewer.zoomFactor === 2, "Reject non-finite zoom");
                    viewer.zoomAt(1e9);
                    test.check(viewer.zoomFactor === 32, "Upper zoom bound");
                    viewer.zoomAt(1e-9);
                    test.check(viewer.zoomFactor === 0.01, "Lower zoom bound");
                    viewer.rotate();
                    test.check(viewer.quarterTurns === 1 && viewer.rotatedWidth === 900 && viewer.rotatedHeight === 1600, "Rotation bounds");
                    viewer.fit();
                    test.wheel(-120);
                    test.phase++;
                    break;
                case 2:
                    if (!viewer.loaded || viewer.filePath !== test.second)
                        return;
                    test.check(viewer.quarterTurns === 0 && viewer.fitMode, "New images reset the view");
                    const beforeWheelZoom = viewer.zoomFactor;
                    test.wheel(120, Qt.ControlModifier);
                    test.check(viewer.filePath === test.second && viewer.zoomFactor > beforeWheelZoom, "Ctrl+scroll zooms without changing images");
                    const beforeTouchpadZoom = viewer.zoomFactor;
                    test.wheel(0, Qt.ControlModifier, 20, Qt.ScrollUpdate);
                    test.check(viewer.filePath === test.second && viewer.zoomFactor > beforeTouchpadZoom, "Ctrl+touchpad zoom accepts pixel-only deltas");
                    viewer.trashPath = viewer.filePath;
                    test.wheel(120);
                    test.check(viewer.filePath === test.second, "Modal dialogs block wheel navigation");
                    viewer.trashPath = "";
                    const thumbnails = test.findItem(viewer.contentItem, "thumbnails");
                    thumbnails.forceLayout();
                    test.check(thumbnails.currentIndex === 1 && thumbnails.currentItem.selected, "Navigation updates the thumbnail highlight");
                    test.wheel(-120);
                    test.check(viewer.filePath === test.second, "Stop at the last image");
                    thumbnails.itemAtIndex(0).click();
                    test.phase++;
                    break;
                case 3:
                    if (!viewer.loaded || viewer.filePath !== test.first)
                        return;
                    viewer.step(-1);
                    test.check(viewer.filePath === test.first, "Stop at the first image");
                    test.wheel(-60);
                    test.check(viewer.filePath === test.first, "Partial high-resolution wheel input waits for a notch");
                    test.wheel(-60);
                    test.check(viewer.filePath === test.second, "High-resolution wheel deltas accumulate");
                    test.wheel(120);
                    test.check(viewer.filePath === test.first, "Scroll up selects the previous image");
                    test.wheel(-60);
                    test.wheel(0, Qt.NoModifier, -20, Qt.ScrollUpdate);
                    test.check(viewer.filePath === test.first, "Switching devices does not mix angle and pixel deltas");
                    test.wheel(0, Qt.NoModifier, -20, Qt.ScrollUpdate);
                    test.check(viewer.filePath === test.second, "Touchpad scrolling selects the next image");
                    test.wheel(0, Qt.NoModifier, 100, Qt.ScrollUpdate);
                    test.check(viewer.filePath === test.second, "One touchpad gesture cannot skip through multiple images");
                    test.wheel(0, Qt.NoModifier, 0, Qt.ScrollEnd);
                    test.wheel(0, Qt.NoModifier, 100, Qt.ScrollMomentum);
                    test.check(viewer.filePath === test.second, "Touchpad momentum never browses images");
                    test.wheel(0, Qt.NoModifier, 0, Qt.ScrollBegin);
                    test.wheel(0, Qt.NoModifier, 40, Qt.ScrollUpdate);
                    test.check(viewer.filePath === test.first, "A new touchpad gesture can browse backwards");
                    test.wheel(0, Qt.NoModifier, 0, Qt.ScrollEnd);
                    test.check(!viewer.openUrl("https://example.invalid/image.png") && viewer.filePath === test.first, "Reject remote URLs");
                    viewer.fullscreen = true;
                    test.check(viewer.fullscreen, "Enter fullscreen");
                    viewer.fullscreen = false;
                    viewer.openUrl(test.broken);
                    test.phase++;
                    break;
                case 4:
                    if (!viewer.failed)
                        return;
                    test.check(!viewer.loaded, "Corrupt images show an error, not stale content");
                    viewer.openUrl(test.broken + ".missing");
                    test.phase++;
                    break;
                case 5:
                    if (!viewer.failed)
                        return;
                    viewer.openUrl(Quickshell.env("TEST_VECTOR"));
                    test.phase++;
                    break;
                case 6:
                    if (!viewer.loaded)
                        return;
                    test.check(viewer.pixelWidth === 640 && viewer.pixelHeight === 480, "SVG pixel dimensions at fractional scaling");
                    test.checkPixels();
                    viewer.openUrl(Quickshell.env("TEST_RETINA"));
                    test.phase++;
                    break;
                case 7:
                    if (!viewer.loaded)
                        return;
                    test.check(viewer.pixelWidth === 400 && viewer.pixelHeight === 200, "Retina-image pixel dimensions");
                    test.checkPixels();
                    viewer.openUrl(Quickshell.env("TEST_ANIMATED"));
                    test.phase++;
                    break;
                case 8:
                    if (!viewer.loaded)
                        return;
                    if (test.animationStage < 3) {
                        const animation = test.findItem(viewer.contentItem, "animationSource");
                        switch (test.animationStage) {
                        case 0:
                            if (!animation || animation.currentFrame < 1)
                                return;
                            test.check(animation.frameCount === 2 && animation.playing, "Animated GIFs play all frames");
                            test.check(test.findItem(viewer.contentItem, "imageView").source === animation, "The view draws the animated frames");
                            test.check(viewer.pixelWidth === 40 && viewer.pixelHeight === 30, "Animated GIF pixel dimensions");
                            viewer.togglePlaying();
                            test.check(animation.paused, "Play/pause pauses the animation");
                            const frame = animation.currentFrame;
                            viewer.stepFrame(1);
                            test.check(animation.currentFrame === (frame + 1) % 2 && animation.paused, "Next frame steps while paused");
                            viewer.stepFrame(-1);
                            test.check(animation.currentFrame === frame, "Previous frame steps back");
                            viewer.copyImage();
                            break;
                        case 1:
                            if (viewer.exportMessage !== "Copied to the clipboard")
                                return;
                            test.check(viewer.editError === "", "Copying the original GIF: " + viewer.editError);
                            viewer.rotate();
                            viewer.copyImage();
                            test.check(viewer.copyingRender, "Edited copies render a PNG");
                            break;
                        case 2:
                            if (viewer.busy || viewer.exportMessage !== "Copied to the clipboard")
                                return;
                            test.check(viewer.editError === "" && viewer.unexportedEdits, "Copying an edit is not an export: " + viewer.editError);
                            viewer.openUrl(Quickshell.env("TEST_ORIENTED"));
                            break;
                        }
                        test.animationStage++;
                        return;
                    }
                    test.check(viewer.pixelWidth === 2 && viewer.pixelHeight === 4, "EXIF photo orientation");
                    test.checkPixels();
                    test.check(!viewer.openFolder("https://example.invalid/folder"), "Reject remote folder URLs");
                    viewer.openFolder(FilePaths.toFileUrl(Quickshell.env("TEST_FOLDER")) + "/");
                    test.phase++;
                    break;
                case 9:
                    if (!viewer.loaded || viewer.filePath !== test.first)
                        return;
                    test.check(viewer.currentIndex === 0 && viewer.imageCount === 2, "Folders select the first supported image");
                    viewer.step(1);
                    test.phase++;
                    break;
                case 10:
                    if (!viewer.loaded || viewer.filePath !== test.second)
                        return;
                    viewer.openFolder(Quickshell.env("TEST_FOLDER"));
                    test.phase++;
                    break;
                case 11:
                    if (!viewer.loaded || viewer.filePath !== test.first)
                        return;
                    test.check(viewer.fitMode && viewer.quarterTurns === 0, "Reopening the same folder resets to its first image");
                    viewer.openFolder(Quickshell.env("TEST_EMPTY_FOLDER"));
                    test.phase++;
                    break;
                case 12:
                    if (!viewer.emptyFolder)
                        return;
                    test.check(!viewer.loaded && !viewer.failed && viewer.imageCount === 0 && viewer.filePath === "", "Empty folders ignore non-images and subfolders");
                    viewer.openUrl(FilePaths.toFileUrl(test.first));
                    test.phase++;
                    break;
                case 13:
                    if (!viewer.loaded || viewer.filePath !== test.first)
                        return;
                    test.check(viewer.folderPath === FilePaths.parentOf(test.first) && viewer.currentIndex === 0, "Opening an image stays in folder mode");
                    viewer.selectImage(-1);
                    viewer.selectImage(Infinity);
                    viewer.selectImage(500);
                    test.check(viewer.filePath === test.first, "Invalid thumbnail selections are ignored");
                    viewer.openUrl(Quickshell.env("TEST_SINGLE"));
                    test.phase++;
                    break;
                case 14:
                    if (!viewer.loaded || viewer.currentIndex !== 0 || viewer.imageCount !== 1)
                        return;
                    test.check(!viewer.thumbnailsVisible && !test.findItem(viewer.contentItem, "thumbnails").visible, "Single-image folders hide the thumbnail strip");
                    test.check(viewer.folderPath === FilePaths.parentOf(Quickshell.env("TEST_SINGLE")), "Single images still have folder context");
                    viewer.openFolder(Quickshell.env("TEST_MANY"));
                    test.phase++;
                    break;
                case 15:
                    if (!viewer.loaded || viewer.imageCount !== 24 || viewer.currentIndex !== 0)
                        return;
                    test.wheel(-240);
                    test.check(viewer.currentIndex === 2, "Coalesced wheel notches advance the corresponding image count");
                    viewer.selectImage(23);
                    test.phase++;
                    break;
                case 16:
                    if (!viewer.loaded || viewer.currentIndex !== 23)
                        return;
                    const lastStrip = test.findItem(viewer.contentItem, "thumbnails");
                    lastStrip.forceLayout();
                    test.check(lastStrip.currentItem?.filePath === viewer.filePath && lastStrip.currentItem.selected, "Off-screen thumbnail selection");
                    test.check(lastStrip.currentItem.x >= lastStrip.contentX - 1 && lastStrip.currentItem.x + lastStrip.currentItem.width <= lastStrip.contentX + lastStrip.width + 1, "Selected thumbnails scroll into view");
                    let instantiated = 0;
                    for (const item of lastStrip.contentItem.children) {
                        if (item.objectName.startsWith("thumbnail-") && item.index >= 0)
                            instantiated++;
                    }
                    test.check(instantiated < lastStrip.count, "Only nearby thumbnails are instantiated");
                    viewer.step(-1);
                    test.phase++;
                    break;
                case 17:
                    if (!viewer.loaded || viewer.currentIndex !== 22)
                        return;
                    viewer.openFolder(Quickshell.env("TEST_EMPTY_FOLDER"));
                    test.phase++;
                    break;
                case 18:
                    if (!viewer.emptyFolder)
                        return;
                    test.check(!viewer.thumbnailsVisible, "Empty folders have no thumbnails");
                    paletteWriter.setText(JSON.stringify({mode: "dark", colors: {dark: {primary: "#00aaff", on_primary: "#000000"}}}));
                    test.phase++;
                    break;
                case 19:
                    if (theme.tokens.primary !== "#00aaff")
                        return;
                    test.check(Qt.colorEqual(Style.primary, "#00aaff"), "Live DMS theme changes");
                    test.check(viewer.emptyFolder && !viewer.loaded && !viewer.failed, "Empty folder state");
                    paletteWriter.setText("{");
                    test.phase++;
                    break;
                case 20:
                    if (++test.waitTicks < 12)
                        return;
                    test.check(theme.tokens.primary === "#00aaff", "Malformed theme preserves the last valid palette");
                    viewer.openUrl(Quickshell.env("TEST_XPM"));
                    test.phase++;
                    break;
                case 21:
                    if (!viewer.loaded || viewer.currentIndex < 0)
                        return;
                    test.check(viewer.pixelWidth === 2 && viewer.pixelHeight === 2, "XPM decoding and folder navigation");
                    viewer.openUrl(Quickshell.env("TEST_XBM"));
                    test.phase++;
                    break;
                case 22:
                    if (!viewer.loaded || viewer.currentIndex < 0)
                        return;
                    test.check(viewer.pixelWidth === 8 && viewer.pixelHeight === 2, "XBM decoding and folder navigation");
                    viewer.pasteClipboard();
                    test.phase++;
                    break;
                case 23:
                    if (!viewer.loaded || viewer.currentIndex < 0 || !viewer.filePath.startsWith(Quickshell.env("XDG_RUNTIME_DIR") + "/dux-images/clipboard/"))
                        return;
                    test.check(viewer.pixelWidth === 64 && viewer.pixelHeight === 48 && viewer.pasteError === "", "Ctrl+V opens the clipboard image");
                    test.pastedFile = viewer.filePath;
                    viewer.requestTrash();
                    test.findItem(viewer.contentItem, "confirmTrashButton").click();
                    test.phase = 46;
                    break;
                case 24:
                    if (!viewer.loaded || viewer.filePath !== Quickshell.env("TEST_EDIT")) return;
                    test.check(!viewer.hasEdits && !viewer.unexportedEdits, "Fresh edit state");
                    viewer.actualSize();
                    test.check(viewer.exportImage(test.exportDir + "/baseline.png"), "Start original-resolution export");
                    test.check(!viewer.openUrl(test.first), "Navigation is locked during export");
                    test.phase++;
                    break;
                case 25:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "" && viewer.exportMessage !== "", "Baseline export: " + viewer.editError);
                    viewer.toggleCrop();
                    for (const value of ["Original", "1:1", "4:3", "16:9"]) {
                        viewer.crop = Qt.rect(0, 0, 1, 1);
                        viewer.chooseCropRatio(value);
                        test.check(Math.abs(viewer.cropPixels.width / viewer.cropPixels.height - viewer.aspectRatio) < 0.025, "Crop ratio " + value);
                    }
                    viewer.crop = Qt.rect(0, 0, 1, 1);
                    viewer.chooseCropRatio("Free");
                    const overlay = test.findItem(viewer.contentItem, "cropOverlay");
                    overlay.resize(viewer.cropPixels, 3, -40, -40);
                    test.check(viewer.cropPixels.width === 80 && viewer.cropPixels.height === 40, "Crop handles resize");
                    overlay.move(viewer.cropPixels, 10, 15);
                    test.check(viewer.cropPixels.x === 10 && viewer.cropPixels.y === 15, "Crop moves");
                    viewer.rotate();
                    test.check(viewer.cropPixels.width === 40 && viewer.cropPixels.height === 80 && viewer.cropPixels.x === 25 && viewer.cropPixels.y === 10, "Rotation preserves selected source pixels");
                    viewer.toggleCrop();
                    viewer.brightness = 0.2;
                    viewer.contrast = 0.1;
                    viewer.saturation = -0.3;
                    viewer.temperature = 0.4;
                    viewer.tint = -0.2;
                    test.check(viewer.hasEdits && viewer.unexportedEdits && viewer.title.endsWith(" *"), "Unexported edits are visible");
                    viewer.actualSize();
                    test.phase++;
                    break;
                case 26:
                    viewer.exportFormat = test.formats[test.formatIndex];
                    test.check(viewer.exportImage(test.exportDir + "/edited." + viewer.exportFormat), "Start edited export");
                    test.phase++;
                    break;
                case 27:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "" && !viewer.unexportedEdits, "Edited export " + viewer.exportFormat + ": " + viewer.editError);
                    if (++test.formatIndex < test.formats.length) {
                        test.phase = 26;
                        break;
                    }
                    viewer.exportFormat = "png";
                    test.phase++;
                    break;
                case 28:
                    test.findItem(viewer.contentItem, "imageView").grabToImage(result => {
                        test.previewSaved = result.saveToFile(test.exportDir + "/preview.png");
                    }, Qt.size(40, 80));
                    test.phase++;
                    break;
                case 29:
                    if (!test.previewSaved) return;
                    viewer.exportFormat = "jpeg";
                    viewer.exportQuality = 10;
                    viewer.exportImage(test.exportDir + "/low-quality.jpeg");
                    test.phase++;
                    break;
                case 30:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "JPEG quality export: " + viewer.editError);
                    viewer.exportFormat = "webp";
                    viewer.exportImage(test.exportDir + "/low-quality.webp");
                    test.phase++;
                    break;
                case 31:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "WebP quality export: " + viewer.editError);
                    viewer.exportImage(Quickshell.env("TEST_EDIT"));
                    test.phase++;
                    break;
                case 32:
                    if (viewer.busy) return;
                    test.check(viewer.editError.includes("overwrite"), "Refuse to overwrite original");
                    viewer.exportImage(test.exportDir + "/missing/output.png");
                    test.phase++;
                    break;
                case 33:
                    if (viewer.busy) return;
                    test.check(viewer.editError !== "", "Failed export reports an error");
                    viewer.brightness = 0.5;
                    test.check(viewer.unexportedEdits, "Changes after export are dirty");
                    const brightnessSlider = test.findItem(viewer.contentItem, "brightnessSlider");
                    test.check(brightnessSlider.value === 50, "Slider follows adjustment state");
                    brightnessSlider.commit(75);
                    test.check(viewer.brightness === 0.75, "Slider updates preview state");
                    viewer.resetAdjustments();
                    test.check(viewer.brightness === 0 && viewer.contrast === 0 && viewer.saturation === 0 && viewer.temperature === 0 && viewer.tint === 0, "Reset all adjustments");
                    test.check(brightnessSlider.value === 0, "Reset updates the sliders too");
                    const resetCropButton = test.findItem(viewer.contentItem, "resetCropButton");
                    resetCropButton.forceActiveFocus(Qt.TabFocusReason);
                    test.check(test.findItem(viewer.contentItem, "editorScroll").contentY > 0, "Keyboard focus reveals controls below the panel fold");
                    viewer.openUrl(Quickshell.env("TEST_WIDE"));
                    test.phase++;
                    break;
                case 34:
                    if (!viewer.loaded) return;
                    test.check(!viewer.hasEdits && !viewer.unexportedEdits && viewer.quarterTurns === 0, "Switching images resets edits");
                    test.check(!viewer.exportImage(test.exportDir + "/wide.png") && viewer.editError.includes("too large"), "Oversized exports report an error");
                    viewer.openUrl(Quickshell.env("TEST_OVERSIZED"));
                    test.phase++;
                    break;
                case 35:
                    if (!viewer.failed) return;
                    viewer.openUrl(Quickshell.env("TEST_TRASH"));
                    test.phase++;
                    break;
                case 36:
                    if (!viewer.loaded || viewer.currentIndex !== 0 || viewer.imageCount !== 2) return;
                    viewer.requestTrash();
                    test.check(viewer.trashPath === viewer.filePath && !viewer.busy, "Trash requires confirmation");
                    viewer.trashPath = "";
                    test.check(viewer.loaded, "Cancelling trash keeps the original open");
                    viewer.requestTrash();
                    viewer.confirmTrash();
                    test.phase++;
                    break;
                case 37:
                    if (viewer.busy || !viewer.loaded || !viewer.filePath.endsWith("02 keep.png")) return;
                    test.check(viewer.editError === "" && !viewer.hasEdits, "Trash selects the next image and resets edits");
                    viewer.openUrl(Quickshell.env("TEST_EDIT"));
                    test.phase++;
                    break;
                case 38:
                    if (!viewer.loaded || viewer.filePath !== Quickshell.env("TEST_EDIT")) return;
                    viewer.exportFormat = "png";
                    viewer.setCrop(Qt.rect(7, 11, 13, 9));
                    viewer.exportImage(test.exportDir + "/odd.png");
                    test.phase++;
                    break;
                case 39:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "Odd-sized pixel-exact export: " + viewer.editError);
                    viewer.setCrop(Qt.rect(7, 11, 1, 1));
                    viewer.exportImage(test.exportDir + "/tiny.png");
                    test.phase++;
                    break;
                case 40:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "Single-pixel export: " + viewer.editError);
                    viewer.openUrl(Quickshell.env("TEST_ALPHA"));
                    test.phase++;
                    break;
                case 41:
                    if (!viewer.loaded || viewer.filePath !== Quickshell.env("TEST_ALPHA")) return;
                    viewer.exportImage(test.exportDir + "/alpha.png");
                    test.phase++;
                    break;
                case 42:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "Alpha export: " + viewer.editError);
                    viewer.exportFormat = "bmp";
                    viewer.exportImage(test.exportDir + "/alpha.bmp");
                    test.phase++;
                    break;
                case 43:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "Flattened BMP export: " + viewer.editError);
                    viewer.exportFormat = "jpeg";
                    viewer.exportQuality = 100;
                    viewer.exportImage(test.exportDir + "/alpha.jpeg");
                    test.phase++;
                    break;
                case 44:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "", "Flattened JPEG export: " + viewer.editError);
                    viewer.trashPath = viewer.filePath + ".missing";
                    viewer.confirmTrash();
                    test.phase++;
                    break;
                case 45:
                    if (viewer.busy) return;
                    test.check(viewer.editError !== "" && viewer.filePath === Quickshell.env("TEST_ALPHA"), "Failed trash reports an error and stays on the original");
                    console.log("DUX_IMAGES_TEST_PASS");
                    Qt.quit();
                    break;
                case 46:
                    if (viewer.busy) return;
                    test.check(viewer.editError === "" && viewer.filePath !== test.pastedFile, "Confirm button trashes clipboard images: " + viewer.editError);
                    viewer.openUrl(Quickshell.env("TEST_EDIT"));
                    test.phase = 24;
                    break;
                }
            } catch (error) {
                console.error("DUX_IMAGES_TEST_FAIL:", error.message);
                Qt.quit();
            }
        }
    }

    Timer {
        interval: 30000
        running: true
        onTriggered: {
            console.error("DUX_IMAGES_TEST_FAIL: timeout in phase", test.phase, "loaded", viewer.loaded, "failed", viewer.failed, "count", viewer.imageCount, "index", viewer.currentIndex, "accent", theme.tokens.primary, "path", viewer.filePath);
            Qt.quit();
        }
    }
}
