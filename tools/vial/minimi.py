# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtWidgets import QMessageBox
from editor.rgb_configurator import RGBConfigurator
from protocol.constants import CMD_VIA_LIGHTING_SAVE
from editor.minimi_combos import ModCombos
from editor.minimi_custom import MiniMi
from editor.minimi_protocol import MINIMI_VIAL_UID, is_minimi

__all__ = ["MiniMi", "ModCombos", "MiniMiLighting", "MINIMI_VIAL_UID"]


class MiniMiLighting(RGBConfigurator):
    """Keep the standard Lighting tab in sync with hardware RGB keys."""

    def activate(self):
        if not is_minimi(self.device):
            return super().activate()
        try:
            self.update_from_keyboard()
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(None, "Lighting", "Unable to read lighting. Check the connection.")

    def on_save(self):
        if not is_minimi(self.device):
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
