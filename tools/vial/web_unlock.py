"""Teach the pinned Vial GUI to respect interrupted AKT unlocks."""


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
    # Route all entry points once. Keep the pinned GUI's native dialog,
    # reference renderer and unlock poller intact for ordinary Vial devices.
    replace(root / "unlocker.py", "        cls.dlg_retval = None", """        from editor.akt_unlock import unlock_dialog
        cls = unlock_dialog(cls, keyboard)
        cls.dlg_retval = None""")

    # An AKT restore authorizes before the first write. Never open a second
    # challenge inside a partially applied restore if the device relocks.
    replace(root / "unlocker.py", "        if keyboard.get_unlock_status() == 1:",
            """        if getattr(keyboard, "restoring_akt_layout", False):
            from editor.minimi_protocol import unlock_flags
            if unlock_flags(keyboard.dev, keyboard.usb_send) != bytes((1, 0)):
                raise RuntimeError("Keyboard locked during restore.")
            return True
        if keyboard.get_unlock_status() == 1:""")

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
