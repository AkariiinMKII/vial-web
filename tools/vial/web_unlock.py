"""Teach the pinned Vial GUI to respect interrupted MiniMi++ unlocks."""


def replace(path, before, after, count=1):
    source = path.read_text()
    if source.count(after) == count:
        return
    if source.count(before) != count:
        raise SystemExit(f"Unsupported unlock flow in {path.name}")
    source = source.replace(before, after)
    compile(source, str(path), "exec")
    path.write_text(source)


def install_unlock_cancellation(root):
    # Only replace the reference image for a verified MiniMi++ with its known chord.
    replace(root / "unlocker.py", "        lock_keys = self.keyboard.get_unlock_keys()", """        lock_keys = self.keyboard.get_unlock_keys()
        from editor.minimi_protocol import UNLOCK_POSITIONS, is_minimi
        device = self.global_main_window.autorefresh.current_device
        self.minimi_unlock = (is_minimi(device) and device.keyboard is self.keyboard
                              and tuple(lock_keys) == UNLOCK_POSITIONS)
        self.compact_unlock = sys.platform == "emscripten" and self.minimi_unlock
        if self.minimi_unlock:
            self.progress.setTextVisible(False)
        if self.compact_unlock:
            self.keyboard_reference.hide()
            return""")
    replace(root / "unlocker.py", "            pixmap = self.keyboard_reference.grab()", """            if self.compact_unlock:
                vialglue.dfu_prompt("unlock", 0)
                return
            pixmap = self.keyboard_reference.grab()""")

    replace(root / "unlocker.py", "        self.progress.setMaximum(1)",
            "        self.progress.setMaximum(50 if self.minimi_unlock else 1)")
    replace(root / "unlocker.py", "        data = self.keyboard.unlock_poll()", """        from editor.minimi_protocol import is_minimi
        if sys.platform == "emscripten":
            import vialglue

        device = self.global_main_window.autorefresh.current_device
        mini_mi = is_minimi(device) and device.keyboard is self.keyboard
        try:
            cancelled = (self.minimi_unlock and not mini_mi) or (self.compact_unlock and vialglue.unlock_cancelled())
            data = None if cancelled else self.keyboard.unlock_poll()
            # A click can race the last poll. Cancel before accepting its result.
            if self.compact_unlock and data and vialglue.unlock_cancelled():
                data = None
        except (RuntimeError, OSError):
            if not mini_mi:
                raise
            data = None
        # A lost poll lease or an explicit Lock clears both flags. A blocked
        # hold stays pending and reports a full counter plus the release flag.
        if self.minimi_unlock and data:
            from editor.minimi_protocol import UNLOCK_BLOCKED, valid_unlock_poll
            if not valid_unlock_poll(data):
                data = None
        if (mini_mi or self.minimi_unlock) and (not data or data[:2] == bytes((0, 0))):
            self.timer.stop()
            if sys.platform == "emscripten":
                vialglue.unlock_done()
            if mini_mi and not data:
                self.global_main_window.minimi_upgrade.lock_device(device)
            elif mini_mi:
                self.global_main_window.statusBar().showMessage("Unlock stopped. Release all keys and try again.", 5000)
            self.reject()
            return
        if self.minimi_unlock and not self.compact_unlock:
            self.progress.setTextVisible(data[3] == UNLOCK_BLOCKED)
            self.progress.setFormat("Release all keys before trying again.")""")
    replace(root / "unlocker.py", "            vialglue.unlock_status(unlock_counter)",
            "            vialglue.unlock_status(unlock_counter, data[3] if self.compact_unlock else 0)")

    # Upstream assumes the modal dialog can only succeed. Never commit the
    # pending change to either the keyboard or the local cache on rejection.
    for module in ("keyboard_comm", "tap_dance", "key_override", "alt_repeat_key", "combo", "macro"):
        indent = " " * (12 if module in ("combo", "macro") else 16)
        replace(root / "protocol" / (module + ".py"), indent + "Unlocker.unlock(self)",
                indent + "if not Unlocker.unlock(self):\n" + indent + "    return",
                count=2 if module == "keyboard_comm" else 1)

    replace(root / "editor/macro_recorder.py", "        Unlocker.unlock(self.device.keyboard)",
            """        if not Unlocker.unlock(self.device.keyboard):
            return""")
    replace(root / "editor/firmware_flasher.py", "            Unlocker.unlock(self.device.keyboard)",
            """            if not Unlocker.unlock(self.device.keyboard):
                self.unlock_ui(False)
                return""")
