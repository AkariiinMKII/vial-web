# SPDX-License-Identifier: GPL-2.0-or-later
"""AKT Vial security challenge. Firmware-update authorization is independent."""
import sys

from PyQt5.QtCore import QByteArray, QBuffer, QIODevice
from editor.minimi_protocol import UNLOCK_BLOCKED, supports_akt, valid_unlock_poll
from unlocker import Unlocker


def unlock_dialog(native, keyboard):
    device = native.global_main_window.autorefresh.current_device
    if supports_akt(device) and device.keyboard is keyboard:
        return AktUnlocker
    return native


class AktUnlocker(Unlocker):
    def compact_reference(self):
        profile = self.keyboard.akt_profile
        if profile.model.casefold() not in {"minimi++", "s46r"}:
            return False
        # A custom chord on either model still needs the real matrix drawing.
        highlighted = {(key.desc.row, key.desc.col) for key in self.keyboard_reference.widgets if key.on}
        return highlighted == set(profile.unlock) == {(3, 3), (3, 6)}

    def reference_png(self):
        # Unlocker.update_reference already laid out and highlighted the active
        # Vial layout from get_unlock_keys(). Never infer positions from keycodes.
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.WriteOnly)
        self.keyboard_reference.grab().save(buffer, "PNG")
        return data.toBase64().data().decode("ascii")

    def perform_unlock(self):
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 50)
        self.progress.setValue(0)
        web = sys.platform == "emscripten"
        if web:
            import vialglue
            reference = None if self.compact_reference() else self.reference_png()
            self.keyboard_reference.hide()
        self.keyboard.unlock_start()
        if web:
            vialglue.dfu_prompt("unlock", 0, reference)
        self.timer.start(200)

    def unlock_poller(self):
        web = sys.platform == "emscripten"
        if web:
            import vialglue
        window = self.global_main_window
        device = window.autorefresh.current_device
        current = supports_akt(device) and device.keyboard is self.keyboard
        try:
            cancelled = not current or (web and vialglue.unlock_cancelled())
            data = None if cancelled else self.keyboard.unlock_poll()
            # The Close click may arrive during the final HID transaction.
            if data and (not valid_unlock_poll(data) or (web and vialglue.unlock_cancelled())):
                data = None
        except (RuntimeError, OSError):
            data = None

        if not data or data[:2] == bytes((0, 0)):
            self.timer.stop()
            if web:
                vialglue.unlock_done()
            if current and not data:
                window.minimi_upgrade.lock_device(device)
            elif current:
                window.statusBar().showMessage("Unlock stopped. Release all keys and try again.", 5000)
            self.reject()
            return

        unlocked, _, left, phase = data[:4]
        self.progress.setValue(self.progress.maximum() - left)
        if web:
            vialglue.unlock_status(left, phase)
        else:
            self.progress.setTextVisible(phase == UNLOCK_BLOCKED)
            self.progress.setFormat("Release all keys before trying again.")
        if unlocked:
            self.timer.stop()
            if web:
                vialglue.unlock_done()
            self.accept()
