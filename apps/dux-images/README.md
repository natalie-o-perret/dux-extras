# Images

A local, read-only image viewer built with Quickshell and the same pinned `DCommon` library as Dux Files. It follows DMS's published colours and typography, including live theme changes.

Images is the default viewer for its supported image formats. Run `dimages [IMAGE|FOLDER]` or open an image from the file manager. Without arguments it opens Pictures, falling back to Home if Pictures does not exist.

Images always browses a folder. Opening a file selects it in its containing folder. For example, `dimages ~/Pictures` opens the first supported image there. When the folder has multiple images, a clickable thumbnail strip follows the selection. Browse with Left/Right or the thumbnails. Images are sorted by name, and subfolders are not scanned. Folders without supported images show an empty state.

| Action | Shortcut |
| --- | --- |
| Open image | Ctrl+O |
| Open folder | Ctrl+Shift+O |
| Paste image from the clipboard | Ctrl+V |
| Previous / next | Left / Right |
| Zoom | Mouse wheel or Ctrl++ / Ctrl+- |
| Pan | Drag, or two-finger scroll |
| Fit | F |
| Actual pixels | 1 |
| Rotate the view | R |
| Fullscreen | F11 |
| Leave fullscreen / close | Escape |

Pasting saves the clipboard image to a private folder, `$XDG_RUNTIME_DIR/dux-images/clipboard`, and opens it there. Earlier pastes stay one arrow key away until you log out. `dimages --clipboard` does the same from a terminal or a compositor shortcut.

Rotation only changes the view. Files are never saved, deleted or modified. At 100%, one image pixel occupies one physical screen pixel, including on fractional-scale displays.

This first version displays still images, including the first frame of GIFs. RAW/HEIC, image editing and tiled decoding are out of scope. Qt's 128 MiB decoded-image allocation limit protects against oversized images.

The package runs the checks in `tests/check.py` during its Nix build, including headless QML integration checks.

## Run without Nix

You need Quickshell, the Qt 6 image formats and SVG plugins, and `wl-clipboard` to paste. Images uses the
shared Dux components from `dux-qml-common`:

```sh
git clone https://github.com/duxlabs-dev/dux-qml-common
ln -s "$PWD/dux-qml-common/DCommon" apps/dux-images/DCommon
DIMAGES_FILE="$HOME/Pictures/photo.png" quickshell -p apps/dux-images
```

`DIMAGES_FILE` takes an absolute image path and `DIMAGES_FOLDER` a folder. The
`dimages` launcher in the Nix package sets them for you.
