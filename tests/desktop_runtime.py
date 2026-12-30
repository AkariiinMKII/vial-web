"""A dirty desktop cache must yield the same editors as a fresh upstream checkout."""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "tools/vial"))
import launch


def snapshot(path):
    return {f.relative_to(path): f.read_bytes() for f in path.rglob("*.py")}


with TemporaryDirectory() as temp:
    work = Path(temp)
    launch.ROOT = work / "cache"
    shutil.copytree(root / "vial-gui", launch.ROOT)
    clean, reused = work / "clean", work / "reused"
    clean.mkdir()
    reused.mkdir()
    launch.prepare(clean)
    stale = launch.ROOT / "src/main/python/main_window.py"
    stale.write_text("stale local checkout")
    launch.prepare(reused)
    assert stale.read_text() == "stale local checkout"
    assert snapshot(clean) == snapshot(reused)
    subprocess.run([sys.executable, launch.HERE / "install.py", reused], check=True)
    assert snapshot(clean) == snapshot(reused)
    assert Path(launch.Resources(reused).get_resource("qmk_settings.json")).is_file()
print("Fresh, stale-cache and repeated desktop installs PASS")
