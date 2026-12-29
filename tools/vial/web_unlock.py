"""Teach the pinned WebAssembly GUI to respect interrupted MiniMi++ unlocks."""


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
    replace(root / "unlocker.py", "        data = self.keyboard.unlock_poll()", """        from editor.minimi_protocol import is_minimi
        import vialglue

        device = self.global_main_window.autorefresh.current_device
        mini_mi = is_minimi(device) and device.keyboard is self.keyboard
        try:
            data = self.keyboard.unlock_poll()
        except (RuntimeError, OSError):
            if not mini_mi:
                raise
            data = None
        # Poll flags are (unlocked, in progress). A released key just resets
        # the counter, while an external Lock clears both flags.
        if mini_mi and (not data or data[:2] == bytes((0, 0))):
            self.timer.stop()
            vialglue.unlock_done()
            self.reject()
            return""")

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
