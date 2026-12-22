import base64
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import select
import struct
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote
import zlib

from PIL import Image, ImageChops, ImageStat


def png(path, width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pixels = (b"\0" + b"\xe9\x1e\x63" * width) * height
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


package, quickshell = Path(sys.argv[1]), sys.argv[2]
app = package / "bin/dimages"
desktop = (package / "share/applications/local.dux.images.desktop").read_text()
assert "\nName=Images\n" in desktop
mime_types = next(line.removeprefix("MimeType=") for line in desktop.splitlines() if line.startswith("MimeType=")).split(";")
assert {"image/x-xbitmap", "image/x-xpixmap"} <= set(mime_types)
with tempfile.TemporaryDirectory(prefix="dux-images-check-", dir=os.environ.get("TMPDIR")) as temporary, ExitStack() as cleanup:
    root = Path(temporary)
    images = root / "images #%? \u00fc"
    images.mkdir()
    first = images / "01 <b> space #% \u00fc.png"
    second = images / "02 next.PNG"
    png(first, 1600, 900)
    png(second, 200, 100)
    (images / "ignored.txt").write_text("not an image")
    empty = root / "empty folder"
    empty.mkdir()
    (empty / "ignored.txt").write_text("not an image")
    (empty / "nested").mkdir()
    png(empty / "nested/ignored.png", 10, 10)
    single = root / "single image"
    single.mkdir()
    single_image = single / "only.png"
    png(single_image, 120, 80)
    many = root / "many images"
    many.mkdir()
    for index in range(24):
        png(many / f"{index:02}.png", 30, 20)
    pictures = root / "Pictures"
    pictures.mkdir()
    png(pictures / "default.png", 60, 40)
    broken = root / "broken.png"
    broken.write_text("not a PNG")
    vector = root / "vector.svg"
    vector.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="640" height="480"><rect width="640" height="480" fill="#e91e63"/></svg>')
    retina = root / "retina@2x.png"
    png(retina, 400, 200)
    oriented = root / "oriented.jpg"
    jpeg = base64.b64decode('/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYGBcUFhYaHSUfGhsjHBYWICwgIyYnKSopGR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCj/wAARCAACAAQDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAb/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFQEBAQAAAAAAAAAAAAAAAAAAAAf/xAAUEQEAAAAAAAAAAAAAAAAAAAAA/9oADAMBAAIRAxEAPwCYAFuf/9k=')
    exif = b'Exif\0\0II*\0' + struct.pack('<IH', 8, 1) + struct.pack('<HHIHHI', 0x112, 3, 1, 6, 0, 0)
    oriented.write_bytes(jpeg[:2] + b'\xff\xe1' + struct.pack('>H', len(exif) + 2) + exif + jpeg[2:])
    animated = root / "animated.gif"
    Image.new("RGB", (40, 30), "red").save(
        animated, save_all=True, append_images=[Image.new("RGB", (40, 30), "blue")], duration=50, loop=0
    )
    pixmap = root / "icon.xpm"
    pixmap.write_text('/* XPM */\nstatic char *icon[] = {\n"2 2 1 1",\n"x c #e91e63",\n"xx",\n"xx"};\n')
    bitmap = root / "icon.xbm"
    bitmap.write_text('#define icon_width 8\n#define icon_height 2\nstatic unsigned char icon_bits[] = {0x55, 0xaa};\n')
    edit_source = root / "edit source.png"
    pixels = Image.new("RGB", (120, 80))
    pixels.putdata([(30 + x, 20 + y, 50 + (x + y) // 2) for y in range(80) for x in range(120)])
    pixels.save(edit_source)
    alpha_source = root / "alpha.png"
    alpha = Image.new("RGBA", (17, 11))
    alpha.putdata([(60, 120, 180, x * 15) for y in range(11) for x in range(17)])
    alpha.save(alpha_source)
    too_wide = root / "wide.png"
    png(too_wide, 9000, 1)
    oversized = root / "oversized.png"
    Image.new("RGB", (10000, 4000)).save(oversized)
    trash_sources = {}
    for scale in ("1", "1.5"):
        trash_folder = root / f"trash source {scale}"
        trash_folder.mkdir()
        trash_sources[scale] = trash_folder / "01 trash #% ü.png"
        png(trash_sources[scale], 40, 30)
        png(trash_folder / "02 keep.png", 50, 20)
        (root / f"exports-{scale}").mkdir()
    clipboard_source = root / "clipboard source.png"
    png(clipboard_source, 64, 48)
    fakebin = root / "fakebin"
    fakebin.mkdir()
    # Lists JPEG before PNG to check the PNG preference, and serves only the PNG.
    (fakebin / "wl-paste").write_text(
        '#!/bin/sh\n'
        'if [ -n "${FAKE_CLIPBOARD_EMPTY-}" ]; then echo text/plain; exit 0; fi\n'
        'case "$*" in\n'
        '  --list-types) cat "$FAKE_CLIPBOARD_TYPES_FILE" ;;\n'
        '  "--no-newline --type image/png") printf "data\\n" >> "$FAKE_CLIPBOARD_READ_LOG"; cat "$FAKE_CLIPBOARD_IMAGE" ;;\n'
        '  "--no-newline --type image/gif") cat "$FAKE_CLIPBOARD_GIF" ;;\n'
        '  *) exit 1 ;;\n'
        'esac\n'
    )
    (fakebin / "wl-paste").chmod(0o755)
    # Logs each copy as its type and content hash.
    (fakebin / "wl-copy").write_text('#!/bin/sh\nprintf "%s %s\\n" "$2" "$(sha256sum | cut -c1-64)" >> "$FAKE_COPY_LOG"\n')
    (fakebin / "wl-copy").chmod(0o755)
    copy_log = root / "copy-log"
    original = {p: hashlib.sha256(p.read_bytes()).digest() for p in root.rglob("*") if p.is_file()}
    clipboard_types = root / "clipboard-types"
    clipboard_types.write_text("text/plain\nimage/jpeg\nimage/png\n")
    clipboard_reads = root / "clipboard-reads"

    # A real runtime directory is tmpfs, unlike the home/trash filesystem.
    if Path("/dev/shm").is_dir() and os.access("/dev/shm", os.W_OK) and Path("/dev/shm").stat().st_dev != root.stat().st_dev:
        runtime = Path(cleanup.enter_context(tempfile.TemporaryDirectory(prefix="dux-images-check-", dir="/dev/shm")))
    else:
        runtime = root / "runtime"
        runtime.mkdir(mode=0o700)
    env = {
        **os.environ,
        "HOME": str(root),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_RUNTIME_DIR": str(runtime),
        "QT_QPA_PLATFORM": "xcb",
        "QT_QUICK_BACKEND": "rhi",
        "QSG_RHI_BACKEND": "opengl",
        "QT_LOGGING_RULES": "qml.debug=true;qml.info=true",
        "QS_DISABLE_CRASH_HANDLER": "1",
        "PATH": str(fakebin) + os.pathsep + os.environ["PATH"],
        "FAKE_CLIPBOARD_IMAGE": str(clipboard_source),
        "FAKE_CLIPBOARD_TYPES_FILE": str(clipboard_types),
        "FAKE_CLIPBOARD_READ_LOG": str(clipboard_reads),
        "TEST_CLIPBOARD_TYPES": str(clipboard_types),
        "TEST_FIRST": str(first),
        "TEST_SECOND": str(second),
        "TEST_BROKEN": str(broken),
        "TEST_VECTOR": str(vector),
        "TEST_RETINA": str(retina),
        "TEST_ORIENTED": str(oriented),
        "TEST_ANIMATED": str(animated),
        "FAKE_COPY_LOG": str(copy_log),
        "TEST_XPM": str(pixmap),
        "TEST_XBM": str(bitmap),
        "TEST_FOLDER": str(images),
        "TEST_EMPTY_FOLDER": str(empty),
        "TEST_SINGLE": str(single_image),
        "TEST_MANY": str(many),
        "TEST_EDIT": str(edit_source),
        "TEST_ALPHA": str(alpha_source),
        "TEST_WIDE": str(too_wide),
        "TEST_OVERSIZED": str(oversized),
    }
    clipboard_folder = runtime / "dux-images/clipboard"
    paste = package / "share/dux-images/paste-clipboard"
    for offered, expected in [("", 1), ("text/plain\n", 1), ("image/unknown\n", 1)] + [
        (f"image/{mime}\n", 0) for mime in ("png", "jpeg", "gif", "webp", "bmp", "tiff", "svg+xml")
    ]:
        clipboard_types.write_text(offered)
        result = subprocess.run([str(paste), "--check"], env=env, capture_output=True, text=True, timeout=5)
        assert result.returncode == expected and result.stdout == "", (offered, result.stdout, result.stderr)
    result = subprocess.run([str(paste), "--unknown"], env=env, capture_output=True, text=True, timeout=5)
    assert result.returncode == 2
    assert not clipboard_reads.exists() and not clipboard_folder.exists(), "Availability checks must not read or save clipboard content"
    clipboard_types.write_text("text/plain\nimage/jpeg\nimage/png\n")
    result = subprocess.run([str(paste)], env={**env, "FAKE_CLIPBOARD_EMPTY": "1"}, capture_output=True, text=True, timeout=5)
    assert result.returncode == 1 and "No image" in result.stderr, (result.stdout, result.stderr)
    result = subprocess.run([str(paste)], env=env, capture_output=True, text=True, timeout=5)
    pasted = Path(result.stdout.strip())
    assert result.returncode == 0 and pasted.parent == clipboard_folder and pasted.suffix == ".png", (result.stdout, result.stderr)
    assert pasted.read_bytes() == clipboard_source.read_bytes()
    assert clipboard_folder.stat().st_mode & 0o777 == 0o700 and clipboard_folder.parent.stat().st_mode & 0o777 == 0o700
    clipboard_types.write_text("image/png\nimage/gif\n")
    result = subprocess.run([str(paste)], env={**env, "FAKE_CLIPBOARD_GIF": str(animated)}, capture_output=True, text=True, timeout=5)
    pasted = Path(result.stdout.strip())
    assert result.returncode == 0 and pasted.suffix == ".gif" and pasted.read_bytes() == animated.read_bytes(), (result.stdout, result.stderr)
    pasted.unlink()
    print("Clipboard paste checks passed")

    for arguments, expected in [(["--help"], 0), (["--unknown"], 2), ([str(root / "absent")], 1), ([str(first), str(second)], 2), (["--clipboard", str(first)], 2)]:
        result = subprocess.run([str(app), *arguments], env=env, capture_output=True, text=True, timeout=5)
        assert result.returncode == expected, (arguments, result.stdout, result.stderr)

    def write_theme():
        files = {
            root / "cache/dms/dms-colors.json": {"mode": "dark", "colors": {"dark": {"primary": "#e91e63", "on_primary": "#000000", "surface": "#191112", "on_surface": "#f0dee0"}}},
            root / "cache/dms/dms-typography.json": {"fontFamily": "Google Sans Flex", "fontScale": 1},
            root / "config/dms/settings.json": {"radiusStrength": 50},
        }
        for path, value in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(value))

    for scale in ("1", "1.5"):
        clipboard_types.write_text("text/plain\nimage/jpeg\nimage/png\n")
        reads_before = len(clipboard_reads.read_text().splitlines())
        write_theme()
        result = subprocess.run(
            [quickshell, "--no-color", "-p", str(package / "share/dux-images/tests.qml")],
            env={**env, "QT_SCALE_FACTOR": scale, "XDG_DATA_HOME": str(root / f"data-{scale}"),
                 "TEST_EXPORT_DIR": str(root / f"exports-{scale}"), "TEST_TRASH": str(trash_sources[scale])},
            capture_output=True, text=True, timeout=40,
        )
        output = result.stdout + result.stderr
        assert result.returncode == 0 and "DUX_IMAGES_TEST_PASS" in output and "DUX_IMAGES_TEST_FAIL" not in output, output
        assert not any(error in output for error in ("TypeError:", "ReferenceError:", "Binding loop", "Unable to assign", "Cannot assign")), output
        assert len(clipboard_reads.read_text().splitlines()) == reads_before + 1, "Only the explicit paste may request image data"
        copies = copy_log.read_text().splitlines()[-2:]
        assert copies[0] == "image/gif " + hashlib.sha256(animated.read_bytes()).hexdigest(), copies
        assert copies[1].startswith("image/png ") and copies[1] != "image/png " + hashlib.sha256(b"").hexdigest(), copies
        assert not list(runtime.glob("dux-images-copy-*")) and not list(runtime.glob(".dux-images-*")), "Copy renders are removed"
        print(f"QML integration checks passed at {scale}x display scaling")
        session_trash = runtime / "dux-images/trash/Trash"
        clipboard_trash = list((session_trash / "files").glob("clipboard-*.png"))
        assert len(clipboard_trash) == (1 if scale == "1" else 2)
        assert session_trash.stat().st_mode & 0o777 == 0o700
        for path in clipboard_trash:
            assert path.read_bytes() == clipboard_source.read_bytes()
            info = (session_trash / "info" / (path.name + ".trashinfo")).read_text()
            source = Path(unquote(next(line.removeprefix("Path=") for line in info.splitlines() if line.startswith("Path="))))
            assert source.parent == clipboard_folder and not source.exists()
        print("Clipboard confirmation and recoverable session-trash checks passed" + (" across filesystems" if runtime.stat().st_dev != root.stat().st_dev else ""))
        exports = root / f"exports-{scale}"
        with Image.open(exports / "baseline.png") as baseline:
            assert baseline.format == "PNG" and baseline.size == pixels.size
            assert ImageChops.difference(baseline.convert("RGB"), pixels).getbbox() is None
        edited = pixels.crop((10, 15, 90, 55)).transpose(Image.Transpose.ROTATE_270)
        expected = Image.new("RGB", edited.size)
        adjusted = []
        for r, g, b in edited.get_flattened_data():
            colour = [r / 255 + 0.1, g / 255 + 0.05, b / 255 - 0.1]
            grey = sum(c * weight for c, weight in zip(colour, (0.2126, 0.7152, 0.0722)))
            colour = [(grey + (c - grey) * 0.7 - 0.5) * 1.1 + 0.5 + 0.2 for c in colour]
            adjusted.append(tuple(round(max(0, min(1, c)) * 255) for c in colour))
        expected.putdata(adjusted)
        for extension, format_name in (("png", "PNG"), ("jpeg", "JPEG"), ("webp", "WEBP"), ("tiff", "TIFF"), ("bmp", "BMP")):
            with Image.open(exports / f"edited.{extension}") as output_image:
                assert output_image.format == format_name and output_image.size == (40, 80)
                rgb = output_image.convert("RGB")
                difference = ImageStat.Stat(ImageChops.difference(rgb, expected))
                assert max(difference.mean) < (3 if extension in ("jpeg", "webp") else 1), (extension, difference.mean)
                assert sum(ImageStat.Stat(rgb).mean) > sum(ImageStat.Stat(edited).mean)
        with Image.open(exports / "preview.png") as preview, Image.open(exports / "edited.png") as exported:
            # The visible preview grab has Qt's DPR multiplication too.
            preview = preview.resize(exported.size, Image.Resampling.NEAREST)
            assert max(ImageStat.Stat(ImageChops.difference(preview.convert("RGB"), exported.convert("RGB"))).mean) < 1, "Export must match the preview"
        for extension in ("jpeg", "webp"):
            assert (exports / f"low-quality.{extension}").read_bytes() != (exports / f"edited.{extension}").read_bytes()
        assert not trash_sources[scale].exists()
        trashed = root / f"data-{scale}/Trash/files" / trash_sources[scale].name
        assert hashlib.sha256(trashed.read_bytes()).digest() == original[trash_sources[scale]]
        assert list((root / f"data-{scale}/Trash/info").glob("*.trashinfo"))
        print(f"Export format, dimensions, pixels, preview parity, quality and trash checks passed at {scale}x")
        for name, box in (("odd", (7, 11, 20, 20)), ("tiny", (7, 11, 8, 12))):
            with Image.open(exports / f"{name}.png") as image:
                assert image.size == (box[2] - box[0], box[3] - box[1])
                assert ImageChops.difference(image.convert("RGB"), pixels.crop(box)).getbbox() is None, name
        with Image.open(exports / "alpha.png") as image:
            assert image.size == alpha.size and image.getchannel("A").tobytes() == alpha.getchannel("A").tobytes()
        white = Image.new("RGB", alpha.size, "white")
        white.paste(alpha, mask=alpha.getchannel("A"))
        for extension in ("bmp", "jpeg"):
            with Image.open(exports / f"alpha.{extension}") as image:
                assert image.size == alpha.size
                assert max(ImageStat.Stat(ImageChops.difference(image.convert("RGB"), white)).mean) < (2 if extension == "jpeg" else 1)

    # Create the destination only after the helper's preflight to exercise the publication race.
    helper = package / "share/dux-images/export-image"
    destination = root / "racing export.png"
    process = subprocess.Popen([str(helper), str(destination), "png", "90", "120", "80"], env=env,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    render_path = Path(process.stdout.readline().strip())
    render_path.write_bytes(edit_source.read_bytes())
    destination.write_bytes(b"existing file wins")
    stdout, stderr = process.communicate("save\n", timeout=5)
    assert process.returncode == 1 and "overwrite" in stderr, (stdout, stderr)
    assert destination.read_bytes() == b"existing file wins" and not render_path.exists()
    link = root / "original symlink.png"
    link.symlink_to(edit_source)
    result = subprocess.run([str(helper), str(link), "png", "90", "120", "80"], env=env, capture_output=True, text=True, timeout=5)
    assert result.returncode == 1 and "overwrite" in result.stderr
    assert not list(root.rglob(".dux-images-*")), "Export temporary files were not cleaned up"
    print("Atomic overwrite-race and symlink refusal checks passed")

    write_theme()
    for target, variable in ((first, "DIMAGES_FILE"), (images, "DIMAGES_FOLDER"), (empty, "DIMAGES_FOLDER"), (None, "DIMAGES_FILE"), ("--clipboard", "DIMAGES_FILE")):
        arguments = [str(app)] + ([str(target)] if target is not None else [])
        process = subprocess.Popen(arguments, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        logs = ""
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and process.poll() is None:
                environment = (Path("/proc") / str(process.pid) / "environ").read_bytes().split(b"\0")
                if target == "--clipboard":
                    # The launcher saves the clipboard image first, then opens that file.
                    prefix = os.fsencode(variable + "=" + str(clipboard_folder) + "/clipboard-")
                    if any(entry.startswith(prefix) and entry.endswith(b".png") for entry in environment):
                        break
                    time.sleep(0.02)
                    continue
                value = str(target.resolve()) if target is not None else ""
                if os.fsencode(variable + "=" + value) in environment:
                    break
                time.sleep(0.02)
            else:
                raise AssertionError(f"Launcher did not preserve {target}")
            while time.monotonic() < deadline and "Configuration Loaded" not in logs:
                if not select.select([process.stdout], [], [], max(0, deadline - time.monotonic()))[0]:
                    break
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                logs += chunk.decode(errors="replace")
            assert "Configuration Loaded" in logs, logs
            assert not any(error in logs for error in ("TypeError:", "ReferenceError:", "Binding loop", "Unable to assign", "Cannot assign")), logs
        finally:
            process.terminate()
            try:
                process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()

    for path, digest in original.items():
        if path in trash_sources.values():
            continue
        assert hashlib.sha256(path.read_bytes()).digest() == digest, f"Image modified: {path}"
    print("CLI validation, filename handling and read-only checks passed")
