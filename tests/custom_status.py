"""Exercise Custom with a simulated MiniMi++ and Qt offscreen."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QApplication, QWidget
from editor.minimi_custom import MiniMi
from editor import minimi_custom
from akt_fixture import PROFILE, UID
from editor.minimi_protocol import (
    DISCONNECT_INACTIVE, DISCONNECT_ENABLED, ANDROID_ONLY,
    HOST, OPTIONS, REVISION, GUI_OFF, CHANNEL_SEPARATION, OS_DETECTION, LAYER_INDICATORS,
    LOCK_INDICATORS, RGB, USB_INDICATOR, BLE_INDICATOR, OUTPUT_INDICATORS,
)


class Keyboard:
    keyboard_id = UID
    akt_profile = PROFILE
    dev = None
    reads = 0
    masks = (0, 0)
    offline = False
    defaults = bytes((2, 0x51, 0, 0x51, 0, 0x51, 0x19, 0x29, 0x3d, 15, 0, 0, 1, 1, 15, 3, 30))
    saved = values = defaults

    def usb_send(self, dev, request):
        action = request[5]
        assert action in (0, 1, 2, 3)
        self.reads += 1
        if self.offline:
            raise OSError()
        reply = bytearray(32)
        reply[:7] = request[:7]
        if action in (2, 3):
            self.values = bytes(request[OPTIONS])
            if action == 3:
                self.saved = self.values
        reply[OPTIONS] = self.defaults if action == 1 else self.values
        # Configure over USB while typing on CH2.
        applied, target = self.masks
        reply[HOST] = bytes((applied, target, 0x2e))
        reply[REVISION] = self.reads.to_bytes(4, "little")
        return reply


app = QApplication([])
window = QWidget()
page = MiniMi()
window.setLayout(page)
window.resize(780, 570)
keyboard = Keyboard()
page.rebuild(SimpleNamespace(desc={"vendor_id": 0xA1CA, "product_id": 0x323E}, keyboard=keyboard))
window.show()
window.activateWindow()
app.processEvents()
page.activate()
bar = page.panel.verticalScrollBar()
assert bar.maximum() > 0 and keyboard.reads == 1
# A wheel gesture crossing a combo or slider must not edit the draft.
before = page.encode()
for field in (page.disconnect_scope, page.lock_rows[0][1], page.layer_rows[0][2], page.lock_timeout, page.idle_interval):
    for delta in (-120, 120):
        event = QWheelEvent(QPointF(), QPointF(), QPoint(), QPoint(0, delta),
                            Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        field.wheelEvent(event)
        assert not event.isAccepted() and page.encode() == before

page.auto_swap.toggle()
draft, revision = page.encode(), page.revision
bar.setValue(bar.maximum())
assert keyboard.reads == 2 and page.mapping.text() == "Unswapped"
assert page.configuration.text() == "USB" and page.output.text() == "Bluetooth CH2"
keyboard.masks = (0, 3)
page.poll_host()
assert page.mapping.text() == "Unswapped" and not page.toggle_swap.isEnabled()
keyboard.masks = (GUI_OFF | 3, GUI_OFF | 3)
for _ in range(8):
    page.poll_host()
assert keyboard.reads == 7 and not page.host_timer.isActive()
assert page.mapping.text() == "Swapped" and page.toggle_swap.isEnabled()
keyboard.masks = (GUI_OFF, GUI_OFF)
page.refresh_status.click()
assert keyboard.reads == 8 and page.mapping.text() == "Unswapped" and page.toggle_swap.isEnabled()
assert (page.encode(), page.revision) == (draft, revision)
bar.setValue(0)
page.poll_host()
assert keyboard.reads == 8
bar.setValue(bar.maximum())
assert keyboard.reads == 9
page.deactivate()
page.poll_host()
assert keyboard.reads == 9
# The typing transport determines the label even if the configuration link differs.
for channel in range(4):
    for pin in range(5):
        for code, usb, ble in ((4, "Windows (USB)", "Android (AIS)"),
                               (5, "Linux-like (USB)", "Linux-like (BlueZ)")):
            page.show_host(bytes((0, 0, (pin << 5) | (code << 2) | channel)))
            assert page.host.text() == (ble if channel else usb)
            assert page.swap_channel == channel and page.mapping.text() == "Unswapped"
            assert page.separate_channels == bool(pin and pin - 1 != channel)
assert (page.encode(), page.revision) == (draft, revision)
keyboard.offline = True
page.activate()
page.poll_host()
assert keyboard.reads == 10 and not page.toggle_swap.isEnabled()
assert (page.encode(), page.revision) == (draft, revision)
assert not page.host_timer.isActive()
keyboard.keyboard_id = 42
page.rebuild(SimpleNamespace(desc={"vendor_id": 0xA1CA, "product_id": 0x323E}, keyboard=keyboard))
page.poll_host()
assert keyboard.reads == 10 and not page.host_timer.isActive()
# Reconnect without OS detection. Separation can still be edited independently.
keyboard.offline = False
keyboard.keyboard_id = UID
device = SimpleNamespace(desc={}, keyboard=keyboard)
for separation in (True, False, True):
    flags = PROFILE.flags & ~(OS_DETECTION | DISCONNECT_INACTIVE)
    if not separation:
        flags &= ~CHANNEL_SEPARATION
    keyboard.akt_profile = PROFILE._replace(flags=flags)
    page.rebuild(device)
    app.processEvents()
    bar.setValue(bar.maximum())
    reads = keyboard.reads
    assert page.experimental_section.isVisible() == separation
    assert page.independent_vial.isVisible() == separation
    assert page.connection_note.isVisible() == separation
    assert page.release_button.isVisible() == separation
    assert not page.status_panel.isVisible() and not page.toggle_swap.isVisible()
    assert not page.toggle_swap.isEnabled() and not page.host_timer.isActive()
    page.watch_host()
    page.exchange("Toggle")
    assert keyboard.reads == reads
    assert not page.auto_swap.isChecked() and not page.hide_locks_on_apple.isChecked()
    assert page.encode()[12:14] == bytes((1, 1))
    page.auto_switch_to_usb.toggle()
    assert page.encode()[15] == 2
    page.independent_vial.toggle()
    assert page.encode()[15] == (0 if separation else 2)
keyboard.akt_profile = PROFILE
page.rebuild(device)
app.processEvents()
assert page.status_panel.isVisible() and page.toggle_swap.isVisible()
print("Custom status, bounded reads, draft, visibility, disconnect and other keyboards PASS")

assert [label.text() for label, *_ in page.layer_rows] == ["Indicator 1", "Indicator 2", "Indicator 3"]
assert [row[0].isVisible() for row in page.lock_rows] == [True, True, False]
for locks in range(1, 4):
    for layers in range(1, 4):
        keyboard.akt_profile = PROFILE._replace(lock_indicator_count=locks, layer_indicator_count=layers)
        page.rebuild(device)
        for rows, count in ((page.layer_rows, layers), (page.lock_rows, locks)):
            for i, row in enumerate(rows):
                assert all(field.isVisible() == (i < count) for field in row)
        for layer in range(4):
            page.layer_rows[0][1].setCurrentIndex(layer)
            assert page.encode()[6] == (layer << 4) | 9
        page.layer3_output.click()
        assert page.encode()[8] == 0xbd and not page.layer_rows[0][2].isEnabled()
        page.layer_rows[0][1].setCurrentIndex(0)
        assert page.layer_rows[0][2].isEnabled()
        assert page.encode()[7] == 0x29 and page.encode()[6] == 9
keyboard.akt_profile = PROFILE
page.rebuild(device)
page.layer_rows[0][1].setCurrentIndex(2)
page.layer_rows[1][1].setCurrentIndex(2)
page.layer_rows[2][1].setCurrentIndex(0)
page.buttons["Preview"].click()
assert keyboard.values[6:9] == bytes([0x29, 0x29, 0x0d]) and keyboard.saved == keyboard.defaults
page.buttons["Save"].click()
page.rebuild(device)
assert [row[1].currentData() for row in page.layer_rows] == [2, 2, 0]
page.reset_buttons["Layer indicators"].click()
assert page.encode()[6:9] == keyboard.defaults[6:9]
page.buttons["Save"].click()
print("Configured indicator row counts, base and remapped layers, independent output overlay PASS")

# The output override belongs to Layer indicators, independent of lock visibility and host detection.
channel = page.layer3_output
picker = page.layer_rows[2][2]
assert channel.isVisible() and not channel.isChecked() and picker.isEnabled()
picker.setCurrentIndex(picker.findData(7))
page.hold_locks_on_layer.setChecked(True)
channel.click()
assert page.encode()[8] == 0xb7 and not picker.isEnabled() and picker.currentData() == 7
assert page.layer_rows[0][2].isEnabled() and page.layer_rows[1][2].isEnabled()
assert page.hold_locks_on_layer.isChecked()
page.buttons["Preview"].click()
assert keyboard.values[8] == 0xb7 and keyboard.saved[8] == 0x3d
page.buttons["Read"].click()
assert channel.isChecked() and not picker.isEnabled() and picker.currentData() == 7
page.buttons["Save"].click()
assert keyboard.saved[8] == 0xb7
page.reset_buttons["Lock indicators"].click()
assert channel.isChecked() and not page.hold_locks_on_layer.isChecked()
page.hold_locks_on_layer.setChecked(True)
page.reset_buttons["Layer indicators"].click()
assert not channel.isChecked() and picker.isEnabled() and picker.currentData() == 13
assert page.hold_locks_on_layer.isChecked() and keyboard.saved[8] == 0xb7
page.buttons["Read"].click()
channel.click()
assert picker.isEnabled() and page.encode()[8] == 0x37
keyboard.akt_profile = PROFILE._replace(flags=PROFILE.flags & ~(LAYER_INDICATORS | LOCK_INDICATORS | RGB | OUTPUT_INDICATORS))
page.rebuild(device)
assert not channel.isVisible() and page.encode()[8] == 0xb7
keyboard.akt_profile = PROFILE._replace(flags=PROFILE.flags & ~(OS_DETECTION | LOCK_INDICATORS))
page.rebuild(device)
assert channel.isVisible() and channel.isChecked() and not picker.isEnabled()
for feature, label in ((USB_INDICATOR, "USB"), (BLE_INDICATOR, "Bluetooth"), (0, "")):
    keyboard.akt_profile = PROFILE._replace(flags=(PROFILE.flags & ~OUTPUT_INDICATORS) | feature)
    page.rebuild(device)
    assert channel.isVisible() == bool(feature) and label in channel.text()
    assert picker.isEnabled() and picker.currentData() == 7
    assert channel.isChecked() == bool(feature)
    picker.setCurrentIndex(picker.findData(9))
    assert page.encode()[8] == 0xb9  # Preserve hidden bit even when editing the fallback color.
print("Layer 3 output, single or missing groups, preview, read, save, preserved color and resets PASS")

keyboard.akt_profile = PROFILE
page.rebuild(device)
scope = page.disconnect_scope
switch = page.disconnect_inactive
assert switch.isVisible() and not switch.isChecked() and not scope.isEnabled()
assert [scope.itemText(i) for i in range(scope.count())] == ["all", "Android"]
switch.click()
assert scope.isEnabled() and page.encode()[15] == 3 | DISCONNECT_ENABLED
scope.setCurrentIndex(1)
assert page.disconnect_note.isVisible() and "Android" in page.disconnect_note.text()
page.buttons["Preview"].click()
assert keyboard.values[15] == 15 and keyboard.saved[15] == 3
page.buttons["Read"].click()
assert switch.isChecked() and scope.currentData() == ANDROID_ONLY
switch.click()
assert not scope.isEnabled() and page.encode()[15] == 3 | ANDROID_ONLY
switch.click()
page.buttons["Save"].click()
assert keyboard.saved[15] == 15
page.reset_buttons["Connectivity"].click()
assert page.encode()[15] == 15
page.auto_switch_to_usb.click()
page.reset_buttons["Experimental"].click()
assert page.encode()[15] == 2 and not switch.isChecked() and scope.currentData() == 0
assert keyboard.saved[15] == 15
# A device without OS detection offers all hosts only. No stale Android selection.
keyboard.values = keyboard.defaults
keyboard.akt_profile = PROFILE._replace(flags=DISCONNECT_INACTIVE)
page.rebuild(device)
assert switch.isVisible() and scope.count() == 1 and not scope.isEnabled()
switch.click()
assert page.encode()[15] == 7 and not scope.isEnabled()
keyboard.akt_profile = PROFILE
page.rebuild(device)
assert scope.count() == 2 and not switch.isChecked()
print("Inactive Bluetooth host scope, capability changes, read, preview, save and independent resets PASS")

# CH1 owns Vial, CH2 types. Explicit release affects the link, never the draft or saved flags.
keyboard.akt_profile = PROFILE
page.rebuild(device)
page.disconnect_inactive.setChecked(True)
assert "excludes" in page.disconnect_note.text()
draft, saved = page.encode(), keyboard.saved
page.show_host(bytes((0, 0, 0x41)))
assert page.release_button.isEnabled() and "Typing stays on Bluetooth CH1" in page.connection_note.text()
page.show_host(bytes((0, 0, 1)))
assert not page.release_button.isEnabled()
for result in ("rejected", "lost", "released"):
    page.show_host(bytes((0, 0, 0x42)))
    assert page.release_button.isEnabled()
    assert "CH1" in page.connection_note.text() and "CH2" in page.connection_note.text()
    response = bytearray(32)
    response[7:10] = bytes((int(result == "rejected"), 2, 2))
    release = Mock(return_value=response, side_effect=OSError() if result == "lost" else None)
    with patch.object(page, "request", release), patch.object(minimi_custom, "WEB", True), \
            patch.object(minimi_custom, "vialglue", create=True) as bridge:
        page.release_button.click()
        release.assert_called_once_with("ReleaseVial", bytes((2, 2)))
        assert bridge.close_device.call_count == int(result == "released")
    assert not page.release_button.isEnabled() and page.independent_vial.isChecked()
    assert (page.encode(), keyboard.saved) == (draft, saved)
    assert page.panel.isEnabled() == (result != "released")
assert "Reconnect Vial on Bluetooth CH2" in page.status.text()
print("Independent Vial release, protected channel, stale routes, lost reply and settings preservation PASS")

# Exit is armed by live flags only. The form and the last typing host may be stale.
for flags in (0, 2, 4, 6, 14):
    keyboard.values = keyboard.defaults[:15] + bytes((flags, 30))
    page.rebuild(device)
    armed = flags in (6, 14)
    assert page.exit_pin == int(armed)
    page.disconnect_inactive.toggle()
    with patch.object(page, "request", side_effect=OSError()) as send:
        page.release_on_close()
        page.release_on_close()
        if armed:
            send.assert_called_once_with("ReleaseVial", bytes((1, 255)))
        else:
            send.assert_not_called()
with patch.object(minimi_custom, "WEB", True), patch.object(minimi_custom, "vialglue", create=True) as bridge:
    page.exchange("Status")
    packet = b"\x08AKT\x01\x12\x00\xff\x01\xff".ljust(32, b"\0")
    bridge.exit_release.assert_called_once_with(packet)
    page.exchange("Status")
    assert bridge.exit_release.call_count == 1
    page.exchange("Defaults")
    assert page.exit_pin == 1
    page.clear_host()
    bridge.exit_release.assert_called_with(b"")
print("Desktop and Web close policy, draft isolation, same-channel release and no retries PASS")
