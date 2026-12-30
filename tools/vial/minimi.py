# SPDX-License-Identifier: GPL-2.0-or-later
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QAction, QMessageBox
from editor.rgb_configurator import RGBConfigurator
from protocol.constants import CMD_VIA_LIGHTING_SAVE
from editor.minimi_combos import ModCombos
from editor.minimi_custom import MiniMi
from editor.minimi_protocol import RGB, supports_akt

__all__ = ["MiniMi", "ModCombos", "MiniMiLighting", "add_akatech_about"]


def add_akatech_about(window):
    def show_about():
        client = "Vial Web" if sys.platform == "emscripten" else "Vial"
        dialog = QMessageBox(window)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("About AkaTech Edition")
        dialog.setTextFormat(Qt.RichText)
        dialog.setText(
            f"<b>{client} — AkaTech Edition</b><br><br>"
            f"A customized version of {client} for AkaTech keyboards running ZMK firmware.<br><br>"
            'Based on <a href="https://github.com/vial-kb/vial-web">Vial Web</a>.<br>'
            'Modified by AkaTech.<br><br>'
            '<a href="https://github.com/AkariiinMKII/vial-web">Source Code</a>'
        )
        dialog.setStandardButtons(QMessageBox.Ok)
        dialog.setModal(True)
        dialog.show()

    window.about_menu.addSeparator()
    action = QAction("About AkaTech Edition...", window)
    # Keep the second About action in this menu on macOS.
    action.setMenuRole(QAction.NoRole)
    action.triggered.connect(show_about)
    window.about_menu.addAction(action)


class MiniMiLighting(RGBConfigurator):
    """Keep the standard Lighting tab in sync with hardware RGB keys."""

    def valid(self):
        if supports_akt(self.device) and not supports_akt(self.device, RGB):
            return False
        return super().valid()

    def activate(self):
        if not supports_akt(self.device, RGB):
            return super().activate()
        try:
            self.update_from_keyboard()
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(None, "Lighting", "Unable to read lighting. Check the connection.")

    def on_save(self):
        if not supports_akt(self.device, RGB):
            return super().on_save()
        kb = self.device.keyboard
        # An untouched report during Vial unlock must not count as a flash acknowledgement.
        try:
            reply = kb.usb_send(kb.dev, bytes([CMD_VIA_LIGHTING_SAVE, 255]), retries=20)
            if reply and bytes(reply[:2]) == bytes([CMD_VIA_LIGHTING_SAVE, 0]):
                return
        except (OSError, RuntimeError, ValueError):
            pass
        QMessageBox.warning(None, "Lighting", "Save not confirmed. Check the connection and firmware, then retry.")
