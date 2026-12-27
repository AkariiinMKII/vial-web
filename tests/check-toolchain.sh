#!/usr/bin/env bash
# Invoked inside the disposable AMD64 container by docker-local.sh check.
set -eu

echo 'int main(void) {return 0;}' > /tmp/check.c
emcc -pthread /tmp/check.c -o /tmp/check.js
test -s /tmp/check.wasm
cp -R vial-gui/src/main/python /tmp/gui
python3 tools/vial/install.py --web /tmp/gui
grep -F '(self.mod_combos, "Mod Combos"), (self.minimi, "Custom")' /tmp/gui/main_window.py
