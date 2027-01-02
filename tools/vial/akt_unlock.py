# SPDX-License-Identifier: GPL-2.0-or-later
"""AKT Vial security challenge. Firmware-update authorization is independent."""
import sys

from PyQt5.QtCore import QByteArray, QBuffer, QIODevice
from PyQt5.QtGui import QPalette
from editor.minimi_protocol import UNLOCK_BLOCKED, supports_akt, valid_unlock_poll
from unlocker import Unlocker
from widgets.keyboard_widget import KeyboardWidget


def is_akatech_model(profile):
    return profile.model.casefold() in {"minimi++", "s46r"}


def compact_chord(profile):
    return is_akatech_model(profile) and set(profile.unlock) == {(3, 3), (3, 6)}


def reference_png(widget):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.WriteOnly)
    widget.grab().save(buffer, "PNG")
    return data.toBase64().data().decode("ascii")


def challenge_reference(keyboard, positions=None):
    # DFU uses the AKT definition. Vial security reports its own physical keys.
    profile = keyboard.akt_profile
    if positions is not None:
        profile = profile._replace(unlock=tuple(positions))
    if compact_chord(profile):
        return None
    widget = KeyboardWidget(Unlocker.global_layout_editor)
    widget.set_enabled(False)
    widget.set_scale(0.5)
    widget.set_keys(keyboard.keys, keyboard.encoders)
    for key in widget.widgets:
        if (key.desc.row, key.desc.col) in profile.unlock:
            key.setOn(True)
    # The Web prompt grabs this widget before Qt adds it to a dialog. Match the
    # native Unlocker background and fit the drawing to the active layout.
    palette = widget.palette()
    palette.setColor(QPalette.Window, palette.color(QPalette.Button).lighter(130))
    widget.setPalette(palette)
    widget.resize(widget.minimumSizeHint())
    return widget


def unlock_dialog(native, keyboard):
    device = native.global_main_window.autorefresh.current_device
    if supports_akt(device) and device.keyboard is keyboard:
        return AktUnlocker
    return native


class AktUnlocker(Unlocker):
    def compact_reference(self):
        profile = self.keyboard.akt_profile
        # A custom chord on either model still needs the real matrix drawing.
        highlighted = {(key.desc.row, key.desc.col) for key in self.keyboard_reference.widgets if key.on}
        return compact_chord(profile) and highlighted == set(profile.unlock)

    def perform_unlock(self):
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 50)
        self.progress.setValue(0)
        web = sys.platform == "emscripten"
        if web:
            import vialglue
            reference = None if self.compact_reference() else reference_png(self.keyboard_reference)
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
