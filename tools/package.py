"""Validate Vial Web and package the same static files for preview and production."""
import json
import re
import shutil
import sys
from pathlib import Path

source, output = map(Path, sys.argv[1:])
html = (source / "index.html").read_text()
match = re.search(r'<script src="(main-[a-f0-9]{64})\.js"', html)
if not match or re.search(r"@[A-Z_]+@", html):
    raise SystemExit("Unresolved Vial Web version or missing entry script")
base = match.group(1)
dfu = base.replace("main-", "ble-dfu-") + ".js"
if f'<script src="{dfu}"' not in html:
    raise SystemExit("Missing BLE upload client")
files = ["index.html", "icon.png", dfu] + [base + suffix for suffix in
                                    (".js", ".worker.js", ".data", ".wasm")]
for name in files:
    if not (source / name).stat().st_size:
        raise SystemExit(f"Empty build output: {name}")
with (source / (base + ".wasm")).open("rb") as wasm:
    if wasm.read(8) != b"\0asm\x01\0\0\0":
        raise SystemExit("Invalid WebAssembly header")
payload = (source / (base + ".data")).read_bytes()
markers = (b'(self.mod_combos, "Mod Combos"), (self.minimi, "Custom")', b'class MiniMi(',
           b'idle mode', b'deep sleep',
           b'Automatically switch to USB', b'Experimental',
           b'Firmware Upgrade', b'USB DFU', b'BLE DFU', b'Global modifiers', b'Factory reset')
if not all(marker in payload for marker in markers):
    raise SystemExit("Missing embedded MiniMi++ editors")
static = output / "static"
static.mkdir(parents=True)
for name in files:
    shutil.copyfile(source / name, static / name)
headers = {"Cross-Origin-Opener-Policy": "same-origin",
           "Cross-Origin-Embedder-Policy": "require-corp"}
config = {"version": 3, "routes": [
    {"src": "/(.*)", "headers": headers, "continue": True},
    {"src": "/", "dest": "/index.html"},
]}
(output / "config.json").write_text(json.dumps(config, indent=2) + "\n")
print(f"Verified {len(files)} files for {base}")
