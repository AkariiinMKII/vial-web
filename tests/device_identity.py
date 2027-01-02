"""Grant only features reported by both a live AKT v1 device and its embedded definition."""
from itertools import product
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtWidgets import QApplication
from editor import minimi_protocol as akt
from editor.minimi import MiniMi, MiniMiLighting, ModCombos
from editor.minimi_firmware import FirmwareUpgrade
from editor.minimi_protocol import COMBO_FIELDS, REVISION, parse_profile, supports_akt
from editor.rgb_configurator import RGBConfigurator
from vial_device import VialKeyboard
from akt_fixture import UID, PROFILE, identity, definition

app = QApplication([])
custom, combos, upgrade = MiniMi(), ModCombos(), FirmwareUpgrade()
assert PROFILE and not supports_akt(None)
for malformed in (identity(0), bytes(32), identity()[:-1], identity().replace(b"AKT\x01", b"AKT\x02")):
    assert not parse_profile(malformed, definition())
for seconds in (0, 1, 6, 10, 11):
    candidate = definition()
    candidate["akatech"]["defaults"][7:] = [seconds] * 4
    assert bool(parse_profile(identity(), candidate)) == (1 <= seconds <= 10)
for invalid in (None, "both", [], 3, {}):
    candidate = definition()
    candidate["akatech"]["indicators"] = invalid
    assert not parse_profile(identity(), candidate)
for key in ("layers", "status"):
    for masks in ([], [0], [-1], [16], [1] * 5, [1.0], [True], None):
        candidate = definition()
        candidate["akatech"]["indicators"][key] = masks
        assert not parse_profile(identity(), candidate)
for pixels in (0, 1, 33, 4.0, True, None):
    candidate = definition()
    candidate["akatech"]["indicators"]["pixels"] = pixels
    assert not parse_profile(identity(), candidate)
candidate = definition()
candidate["akatech"]["indicators"] = dict(pixels=32, layers=[0x80000000], status=[0xffffffff])
assert parse_profile(identity(), candidate).layer_masks == (1 << 31,)
candidate["akatech"]["indicators"]["layers"] = [1 << 32]
assert not parse_profile(identity(), candidate)
full = akt.KNOWN_CAPABILITIES
assert identity()[20:24] == bytes((15, 63, 7, 15))
for flags in (akt.BLE_DFU, akt.USB_UF2, akt.STATUS_INDICATORS, akt.LAYER_INDICATORS, akt.USB_INDICATOR,
              akt.BLE_INDICATOR, full | (1 << 31)):
    assert not parse_profile(identity(flags=flags), definition(flags))
for invalid in ({}, definition(full ^ akt.USB_DFU), definition(full, "<b>spoof</b>"), definition(full, shift=28)):
    assert not parse_profile(identity(), invalid)
for vid, pid in ((0xa1ca, 0x323e), (0xa1ca, 0xa546), (1, 2)):
    desc = dict(vendor_id=vid, product_id=pid, manufacturer_string="Test", product_string="Board",
                minimi_transport="BLE", is_minimi_keyboard=True)
    device = VialKeyboard(desc)
    keyboard = device.keyboard = SimpleNamespace(keyboard_id=UID, dev=None, usb_send=Mock())
    assert MiniMi.dropdown_title(device, "USB") == "Test Board"
    for panel in (custom, combos, upgrade):
        panel.rebuild(device)
        assert not panel.valid()
        try:
            panel.request("Firmware")
        except ValueError:
            pass
        else:
            raise AssertionError("Sent an AKT command to an unrelated device")
    upgrade.start_usb()
    upgrade.start_ble()
    upgrade.start_uf2()
    lighting = MiniMiLighting.__new__(MiniMiLighting)
    lighting.device = device
    with patch.object(RGBConfigurator, "activate") as activate, patch.object(RGBConfigurator, "on_save") as save:
        lighting.activate()
        lighting.on_save()
        activate.assert_called_once()
        save.assert_called_once()
    keyboard.usb_send.assert_not_called()
    keyboard.akt_profile = PROFILE
    assert MiniMi.dropdown_title(device) == "Test Board [BLE]"
    keyboard.sideload = True
    assert not supports_akt(device)

# Switch between layouts and a partial-capability device in the same client.
keyboard.sideload = False
cases = [akt.RGB | akt.USB_INDICATOR | akt.POWER, akt.COMBOS, akt.SWAP, akt.USB_DFU, akt.CONNECTIVITY, akt.POWER, akt.BATTERY | akt.BLE_DFU,
         akt.OS_DETECTION, akt.CHANNEL_SEPARATION, akt.DISCONNECT_INACTIVE, akt.RGB | akt.STATUS_INDICATORS, akt.RGB | akt.LAYER_INDICATORS]
for indicators in (akt.USB_INDICATOR, akt.BLE_INDICATOR, akt.OUTPUT_INDICATORS):
    cases.append(akt.RGB | akt.LAYER_INDICATORS | indicators)
for rgb, battery, detect, separate, disconnect in product((False, True), repeat=5):
    flags = akt.SWAP | akt.COMBOS | akt.CONNECTIVITY | akt.POWER | akt.USB_DFU
    if rgb:
        flags |= akt.RGB | akt.STATUS_INDICATORS | akt.LAYER_INDICATORS
    if battery:
        flags |= akt.BATTERY | akt.BLE_DFU
    if detect:
        flags |= akt.OS_DETECTION
    if separate:
        flags |= akt.CHANNEL_SEPARATION
    if disconnect:
        flags |= akt.DISCONNECT_INACTIVE
    cases.append(flags)

for index, flags in enumerate(cases):
    shift = 34 if index % 2 else 36
    keyboard.keyboard_id = 0x12345678
    profile = keyboard.akt_profile = parse_profile(identity(keyboard.keyboard_id, flags),
                                                  definition(flags, "Another keyboard", shift))
    reply = bytearray(32)
    reply[REVISION] = bytes([1, 0, 0, 0])
    assert profile and profile.flags == flags
    if flags & akt.COMBOS:
        reply[COMBO_FIELDS] = profile.defaults
    with patch.object(combos, "request", return_value=reply), patch.object(custom, "exchange"):
        for panel in (custom, combos, upgrade):
            panel.rebuild(device)
    detect = bool(flags & akt.OS_DETECTION)
    separate = bool(flags & akt.CHANNEL_SEPARATION)
    disconnect = bool(flags & akt.DISCONNECT_INACTIVE)
    swap = bool(flags & akt.SWAP)
    has_status = bool(flags & akt.STATUS_INDICATORS)
    layers = bool(flags & akt.LAYER_INDICATORS)
    assert custom.valid() == bool(flags & akt.CUSTOM)
    for widget, visible in (
        (custom.status_section, has_status), (custom.layer_section, layers),
        (custom.hold_status_indicators_on_layer, has_status and layers),
        (custom.layer3_output, layers and bool(flags & akt.OUTPUT_INDICATORS)),
        (custom.connectivity_section, bool(flags & akt.CONNECTIVITY)),
        (custom.power_section, bool(flags & akt.POWER)),
        (custom.experimental_section, detect or separate or disconnect),
        (custom.disconnect_row, disconnect),
        (custom.status_panel, detect), (custom.auto_swap, detect and swap),
        (custom.toggle_swap, detect and swap), (custom.hide_status_indicators_on_apple, detect and has_status),
        (custom.independent_vial, separate), (custom.separation_hint, separate),
        (upgrade.usb.parentWidget(), bool(flags & akt.USB_DFU)),
        (upgrade.ble.parentWidget(), bool(flags & akt.BLE_DFU)),
    ):
        assert widget.isHidden() != visible, (hex(flags), widget)
    with patch.object(RGBConfigurator, "valid", return_value=True):
        assert lighting.valid() == bool(flags & akt.RGB)
    assert upgrade.valid() == bool(flags & akt.DFU)
    assert combos.valid() == bool(flags & akt.COMBOS)
    if combos.valid():
        assert combos.battery_section.isHidden() == (not flags & akt.BATTERY)
        assert combos.enable_checkboxes[0].isChecked() == bool(flags & akt.BATTERY)
        assert len(combos.hold_time_sliders) == 4
        for slider in combos.hold_time_sliders:
            assert (slider.minimum(), slider.maximum(), slider.singleStep()) == (1, 10, 1)
        for seconds in range(1, 11):
            values = profile.defaults[:7] + bytes([seconds] * 4)
            combos.display(values)
            assert combos.encode() == values
        for section in range(2, 6):
            combos.reset_section(section)
        combos.reset_section(0)
        combos.reset_section(1)
        assert combos.encode() == profile.defaults
        assert combos.key_pickers[1].currentData() == shift
        assert combos.key_pickers[2].findData(28) == -1
        assert combos.key_pickers[2].findData(shift) == -1

# Exercise both write paths with a known profile, independently of the last capability case.
keyboard.keyboard_id, keyboard.akt_profile = UID, PROFILE
revision = bytes.fromhex("12345678")
with patch.object(custom, "exchange"), patch.object(combos, "exchange"):
    custom.rebuild(device)
    combos.rebuild(device)
combos.display(PROFILE.defaults)
for panel, operation, size, other in ((custom, "Preview", 17, 11), (custom, "Save", 17, 11),
                                      (combos, True, 11, 17)):
    custom.show_host(bytes((0, 0, 0x2e)))
    route = custom.transport, custom.host.text(), custom.release_routes
    values = panel.encode()
    assert len(values) == size
    for width, rev in ((size - 1, 4), (size + 1, 4), (other, 4), (21, 4), (size, 3), (size, 5)):
        panel.revision = bytes(rev)
        if panel is combos:
            combos.apply.setEnabled(True)
        with patch.object(panel, "encode", return_value=bytes(width)), patch.object(panel, "request") as send:
            panel.exchange(operation)
            send.assert_not_called()
            assert "size" in panel.status.text().lower()
            assert (custom.transport, custom.host.text(), custom.release_routes) == route

    # A fresh read restores the revision and allows a correctly padded write.
    expected = values + bytes(20 - size) + revision
    with patch.object(panel, "request", return_value=bytes(8) + expected) as send:
        panel.exchange(False if panel is combos else "Read")
        send.reset_mock()
        panel.exchange(operation)
        send.assert_called_once_with("ApplyCombos" if panel is combos else operation, expected)
        assert panel.revision == revision and panel.encode() == values
print("AKT write sizes, route preservation and retry after read PASS")
print("AKT identity, capability isolation, layout switch, defaults and standard Vial PASS")
