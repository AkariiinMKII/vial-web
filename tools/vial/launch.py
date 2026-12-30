"""Launch the pinned Vial GUI checkout with the MiniMi++ editor on macOS."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1] / ".vial-desktop"
REVISION = (HERE / "revision.txt").read_text().strip()


def prepare(destination):
    if not ROOT.exists():
        ROOT.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", ROOT], check=True)
        subprocess.run(["git", "-C", ROOT, "fetch", "--depth=1",
                        "https://github.com/vial-kb/vial-gui.git", REVISION], check=True)
        subprocess.run(["git", "-C", ROOT, "checkout", "--detach", REVISION], check=True)
    head = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip()
    if head != REVISION:
        raise SystemExit(f"Expected Vial GUI {REVISION} at {ROOT}, found {head}")
    # Ignore worktree edits left by older launchers. Each process owns its runtime.
    archive = destination / "gui.tar"
    subprocess.run(["git", "-C", ROOT, "archive", "--output", archive, REVISION, "src"], check=True)
    subprocess.run(["tar", "-xf", archive, "-C", destination], check=True)
    archive.unlink()
    subprocess.run([sys.executable, HERE / "install.py", destination], check=True)


class Resources:
    def __init__(self, root):
        self.root = root

    def get_resource(self, name):
        return str(self.root / "src/main/resources/base" / name)


def main(root):
    prepare(root)
    sys.path.insert(0, str(root / "src/main/python"))
    from PyQt5.QtCore import QLibraryInfo
    from PyQt5.QtWidgets import QApplication
    from main_window import MainWindow
    from util import init_logger

    os.environ.setdefault("QT_QPA_PLATFORM_PLUGIN_PATH",
                          str(Path(QLibraryInfo.location(QLibraryInfo.PluginsPath)) / "platforms"))
    app = QApplication(sys.argv)
    settings = json.loads((root / "src/build/settings/base.json").read_text())
    app.setApplicationName(settings["app_name"])
    app.setApplicationVersion(settings["version"])
    app.setOrganizationDomain("vial.today")
    init_logger()
    window = MainWindow(Resources(root))
    window.show()
    return app.exec_()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="vial-desktop-") as runtime:
        sys.exit(main(Path(runtime)))
