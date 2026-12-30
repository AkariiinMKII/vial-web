"""Verify cache invalidation without changing the source or an installed site."""
from pathlib import Path
from tempfile import TemporaryDirectory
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


with TemporaryDirectory() as temp:
    root = Path(temp)
    (root / "src").mkdir()
    script = root / "src/ble-dfu.js"
    script.write_text("first")
    with patch("subprocess.check_output", return_value="fixed"):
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
