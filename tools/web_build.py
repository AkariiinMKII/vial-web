"""Bind generated resources to both their inputs and the exact compiled bytes."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER = "vialassetid_" * 5 + "stub"


def inputs(root=ROOT):
    digest = hashlib.sha256()
    for repo in (".", "vial-gui", "via-keymap-precompiled"):
        rev = os.environ.get("VIAL_WEB_REVISION") if repo == "." else None
        if not rev:
            rev = subprocess.check_output(["git", "-C", root / repo, "rev-parse", "HEAD"],
                                          text=True).strip()
        digest.update(rev.encode())
    for pattern in ("src/*.*", "tools/vial/*.py", "tools/vial/revision.txt", "tools/web_build.py",
                    "patches/**/*", "*.sh", "Dockerfile", "via-keymap-precompiled/via_keyboard_stack.json",
                    "vial-gui/src/main/python/**/*", "vial-gui/src/main/resources/base/qmk_settings.json",
                    "vial-gui/src/build/settings/base.json"):
        for path in sorted(root.glob(pattern)):
            if path.is_file() and not path.name.startswith(".") and "__pycache__" not in path.parts:
                digest.update(path.relative_to(root).as_posix().encode() + b"\0")
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def assets(version):
    return ["index.html", "icon.png", f"ble-dfu-{version}.js"] + [
        f"main-{version}{suffix}" for suffix in (".js", ".worker.js", ".data", ".wasm")]


def content(build, version):
    digest = hashlib.sha256()
    for name in assets(version):
        data = (build / name).read_bytes()
        if name.endswith((".html", ".js")):
            data = data.replace(version.encode(), PLACEHOLDER.encode())
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest()


def finish(build, source_id):
    if inputs() != source_id:
        raise SystemExit("Vial Web inputs changed during compilation")
    index = build / "index.html"
    index.write_text(index.read_text().replace("</head>", f'<meta name="vial-source" content="{source_id}">\n</head>'))
    version = content(build, PLACEHOLDER)
    for name in assets(PLACEHOLDER):
        path = build / name
        if name.endswith((".html", ".js")):
            path.write_bytes(path.read_bytes().replace(PLACEHOLDER.encode(), version.encode()))
        if PLACEHOLDER in name:
            path.rename(build / name.replace(PLACEHOLDER, version))


def verify(build):
    html = (build / "index.html").read_text()
    if f'<meta name="vial-source" content="{inputs()}">' not in html:
        raise SystemExit("Stale Vial Web build. Rebuild before packaging.")
    match = re.search(r'<script src="main-([a-f0-9]{64})\.js"', html)
    if not match or content(build, match[1]) != match[1]:
        raise SystemExit("Vial Web build contents changed")
    return match[1]


if __name__ == "__main__":
    if sys.argv[1:] == ["--placeholder"]:
        print(PLACEHOLDER)
    elif len(sys.argv) == 1:
        print(inputs())
    else:
        finish(Path.cwd(), sys.argv[1])
