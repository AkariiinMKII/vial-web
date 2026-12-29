"""Only the complete MiniMi++ identity may enable model-specific behavior."""
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtWidgets import QApplication
from editor.minimi import MiniMi, MiniMiLighting, ModCombos
from editor.minimi_firmware import FirmwareUpgrade
from editor.minimi_protocol import is_minimi, is_minimi_candidate
from editor.rgb_configurator import RGBConfigurator
from vial_device import VialKeyboard

app = QApplication([])
panels = (MiniMi(), ModCombos(), FirmwareUpgrade())
uid = 0x4AAC8091BFB987CF
for vid, pid, keyboard_id in product((0xA1CA, 1), (0x323E, 2), (uid, 3)):
    desc = dict(vendor_id=vid, product_id=pid, manufacturer_string="Test", product_string="Board",
                minimi_transport="BLE", is_minimi_keyboard=True)
    device = VialKeyboard(desc)
    keyboard = device.keyboard = SimpleNamespace(keyboard_id=keyboard_id, dev=None, usb_send=Mock())
    candidate = vid == 0xA1CA and pid == 0x323E
    assert is_minimi_candidate(desc) == candidate
    assert is_minimi(device) == (candidate and keyboard_id == uid)
    if is_minimi(device):
        assert MiniMi.dropdown_title(device) == "Test Board [BLE]"
        continue
    assert MiniMi.dropdown_title(device, "USB") == "Test Board"
    for panel in panels:
        panel.rebuild(device)
        assert not panel.valid()
        try:
            panel.request("Firmware")
        except ValueError:
            pass
        else:
            raise AssertionError("Sent a MiniMi++ request to an unrelated device")
    panels[-1].start_usb()
    panels[-1].start_ble()
    panels[-1].unlock_keyboard()
    lighting = MiniMiLighting.__new__(MiniMiLighting)
    lighting.device = device
    with patch.object(RGBConfigurator, "activate") as activate, patch.object(RGBConfigurator, "on_save") as save:
        lighting.activate()
        lighting.on_save()
        activate.assert_called_once()
        save.assert_called_once()
    keyboard.usb_send.assert_not_called()

assert not is_minimi(None)
assert not is_minimi(SimpleNamespace(desc=desc))
assert not is_minimi(SimpleNamespace(keyboard=SimpleNamespace(keyboard_id=uid)))
assert not is_minimi(SimpleNamespace(desc={"product_string": "MiniMi++"}, keyboard=SimpleNamespace(keyboard_id=uid)))
print("VID, PID and Vial UID combinations, tab gating, MP requests and standard lighting PASS")
