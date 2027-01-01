"""Verify cache invalidation without changing the source or an installed site."""
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import subprocess
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import web_build as web


def generate(build, source_id, script):
    for name in web.assets(web.PLACEHOLDER):
        data = name if not name.startswith("ble-dfu-") else script
        if name == "index.html":
            data = f'</head><script src="main-{web.PLACEHOLDER}.js"></script>'
        (build / name).write_text(data)
    web.finish(build, source_id)
    return web.verify(build)


def rejected(build):
    try:
        web.verify(build)
    except SystemExit:
        return
    raise AssertionError("stale output accepted")


def upstream(root, repo, name, pin):
    checkout = root / repo
    checkout.mkdir()
    (checkout / name).write_text("{}")
    subprocess.run(["git", "init", "-q"], cwd=checkout, check=True)
    subprocess.run(["git", "add", name], cwd=checkout, check=True)
    subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@localhost",
                    "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"], cwd=checkout, check=True)
    pin.write_text(web.revision(checkout) + "\n")
    return checkout / name


def reject_input(root, expected):
    try:
        web.inputs(root)
    except SystemExit as error:
        assert expected in str(error), error
        return
    raise AssertionError("invalid upstream accepted")


with TemporaryDirectory() as temp, patch.dict(os.environ, VIAL_WEB_REVISION="fixed"):
    root = Path(temp)
    pins = root / "tools/vial"
    pins.mkdir(parents=True)
    gui_pin = pins / "revision.txt"
    via_pin = pins / "via-revision.txt"
    upstream(root, "vial-gui", "gui.py", gui_pin)
    database = upstream(root, "via-keymap-precompiled", "via_keyboard_stack.json", via_pin)
    for pin in (gui_pin, via_pin):
        expected = pin.read_text()
        pin.write_text("main")
        reject_input(root, "full Git commit ID")
        pin.write_text("0" * 40)
        reject_input(root, "Wrong")
        pin.write_text(expected)
    database.write_text("[]")
    reject_input(root, "modified VIA database")
    database.unlink()
    reject_input(root, "Missing")
    database.write_text("{}")
    print("GUI and VIA pins, changed and missing database checks PASS")
    (root / "src").mkdir()
    script = root / "src/ble-dfu.js"
    script.write_text("first")
    first = web.inputs(root)
    script.write_text("second")
    second = web.inputs(root)
    assert first != second
    with patch.object(web, "inputs", return_value=first):
        original = generate(root, first, "first")
        assert generate(root, first, "first") == original
        assert generate(root, first, "different bytes") != original
    with patch.object(web, "inputs", return_value=second):
        rejected(root)
        updated = generate(root, second, "second")
        assert original != updated
        (root / f"main-{updated}.wasm").write_bytes(b"other")
        rejected(root)
print("Web source, compiled resources and stale-site checks PASS")


def check_archive(root):
    import preview

    def publish(script):
        with TemporaryDirectory(dir=root) as temp:
            site = Path(temp) / "site"
            (site / "static").mkdir(parents=True)
            (site / "config.json").write_text("{}")
            generate(site / "static", "fixed", script)
            return preview.publish(site, root, "abcdef0123456789")

    def reject_changes():
        try:
            publish("first")
        except SystemExit as error:
            assert "Test package has changed" in str(error)
        else:
            raise AssertionError("modified archive accepted")

    original = publish("first")
    assert original.name.startswith("abcdef012345-")
    manifest = original / "SHA256SUMS"
    assert len(manifest.read_text().splitlines()) == 8
    (original / "static/.DS_Store").touch()
    assert publish("first") == original
    assert publish("second") != original
    extra = original / "static/unexpected.txt"
    extra.touch()
    reject_changes()
    extra.unlink()
    icon = original / "static/icon.png"
    icon.write_bytes(b"changed")
    reject_changes()
    assert icon.read_bytes() == b"changed"
    icon.unlink()
    icon.symlink_to(original / "config.json")
    reject_changes()
    assert len(list(root.iterdir())) == 2


with TemporaryDirectory() as temp, patch.object(web, "inputs", return_value="fixed"):
    check_archive(Path(temp))
print("Versioned preview packages, reuse and tamper checks PASS")
