# Images

A local image viewer and editor built with Quickshell and the same pinned `DCommon` library as Dux Files. It follows DMS's published colours and typography, including live theme changes.

Images is the default viewer for its supported image formats. Run `dimages [IMAGE|FOLDER]` or open an image from the file manager. Without arguments it opens Pictures, falling back to Home if Pictures does not exist.

Images always browses a folder. Opening a file selects it in its containing folder. For example, `dimages ~/Pictures` opens the first supported image there. When the folder has multiple images, a clickable thumbnail strip follows the selection. Browse with Left/Right or the thumbnails. Images are sorted by name, and subfolders are not scanned. Folders without supported images show an empty state.

| Action | Shortcut |
| --- | --- |
| Open image | Ctrl+O |
| Open folder | Ctrl+Shift+O |
| Paste image from the clipboard | Ctrl+V |
| Previous / next | Scroll up / down, or Left / Right |
| Zoom | Ctrl+scroll or Ctrl++ / Ctrl+- |
| Pan | Drag |
| Fit | F |
| Actual pixels | 1 |
| Rotate clockwise (also exported) | R |
| Toggle adjustments panel | E |
| Toggle crop overlay | C |
| Export a new file | Ctrl+Shift+S |
| Move original to trash, after confirmation | Delete |
| Fullscreen | F11 |
| Leave fullscreen / close | Escape |

Pasting saves the clipboard image to a private folder, `$XDG_RUNTIME_DIR/dux-images/clipboard`, and opens it there. Earlier pastes stay one arrow key away until you log out. `dimages --clipboard` does the same from a terminal or a compositor shortcut.

The Paste button is greyed out unless the clipboard offers a supported image format.
It refreshes on clipboard changes and when the window gains focus. Availability checks
request MIME types only, never clipboard contents. Ctrl+V still performs a fresh check
when you explicitly paste, including if the clipboard changed after the button updated.

Scroll over the image to browse. Mouse-wheel notches move through the folder, including high-resolution wheel input. A touchpad swipe moves one image after a short movement, ignoring momentum until the gesture ends. Hold Ctrl to zoom instead. Scrolling over the editing controls keeps its normal behaviour.

Trashed clipboard images stay in the private session trash at `$XDG_RUNTIME_DIR/dux-images/trash/Trash/files`, also until logout. You can recover them from that folder. This keeps clipboard history session-only and avoids GIO's refusal to trash files on runtime tmpfs mounts. Other images use the normal desktop trash.

Originals are never overwritten. Export always creates a new file and refuses existing paths, including symbolic links. Delete asks for confirmation, then uses `gio trash`, never permanent deletion. The next image opens afterwards, or the previous one if there is no next image.

The edit panel offers brightness, contrast, saturation, temperature and tint, with live preview and a reset button. Crop has draggable corner handles and Free, Original, 1:1, 4:3 and 16:9 ratios. Drag inside the selection to move it. Focus the selection or a handle and use arrow keys for one-pixel steps, or Shift+arrow for ten. Apply crop to preview just the selected area. Rotation keeps the selected source pixels.

Export supports PNG, JPEG, WebP, TIFF and BMP, with quality controls for JPEG and WebP. The preview and full-resolution offscreen export use the same shader, including crop, rotation and adjustments. JPEG and BMP flatten transparency onto white, also shown in the preview when that format is selected. Lossy JPEG/WebP encoding can change pixels. Exports contain the rendered still image, not the original metadata, colour profile or animation.

An asterisk and "Unexported edits" mark changes not yet exported. Switching images discards edits. Exporting does not switch away from the original. At 100%, one image pixel occupies one physical screen pixel, including on fractional-scale displays.

Images displays still images, including the first frame of GIFs. RAW/HEIC and tiled decoding are out of scope. Qt's 128 MiB decoded-image allocation limit protects against oversized images. Export also limits source and output textures to 8192 pixels per side and 128 MiB. Images beyond these limits show an error rather than exporting a reduced-resolution copy. Editing requires a shader-capable OpenGL or Vulkan backend.

The package runs `tests/check.py` during its Nix build, including headless QML checks at 1x and 1.5x with Mesa software OpenGL, pixel comparisons, all export formats, overwrite refusal and an isolated trash. Run `nix build .#dux-images -L` from the repository root.

## Run without Nix

You need Quickshell, the Qt 6 image formats and SVG plugins, `wl-clipboard` to paste, and GLib (`gio`) for trash. Building the export helper and shader needs a C++17 compiler, `pkg-config`, Qt 6 Gui development files and Qt Shader Tools (`qsb`, packaged as `qt6.qtshadertools` in Nix). Use the same Qt version as Quickshell. Images uses the shared Dux components from `dux-qml-common`:

```sh
git clone https://github.com/duxlabs-dev/dux-qml-common
ln -s "$PWD/dux-qml-common/DCommon" apps/dux-images/DCommon
c++ -std=c++17 -fPIC apps/dux-images/export-image.cpp -o apps/dux-images/export-image $(pkg-config --cflags --libs Qt6Gui)
qsb --glsl '100 es,120,150' --hlsl 50 --msl 12 -o apps/dux-images/edits.frag.qsb apps/dux-images/edits.frag
DIMAGES_FILE="$HOME/Pictures/photo.png" quickshell -p apps/dux-images
```

`DIMAGES_FILE` takes an absolute image path and `DIMAGES_FOLDER` a folder. The
`dimages` launcher in the Nix package sets them for you.
