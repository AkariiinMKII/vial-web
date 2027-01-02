"""Exercise Custom with a simulated MiniMi++ and Qt offscreen."""
from itertools import product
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
    HOST, OPTIONS, REVISION, GUI_OFF, custom_crc, CHANNEL_SEPARATION, OS_DETECTION, LAYER_INDICATORS,
    STATUS_INDICATORS, RGB, USB_INDICATOR, BLE_INDICATOR, OUTPUT_INDICATORS,
)


class Keyboard:
    keyboard_id = UID
    akt_profile = PROFILE
    dev = None
    reads = 0
    masks = (0, 0)
    offline = False
    defaults = bytes((2, 0, 0x51, 0x51, 0x51, 0x51, 15, 0x19, 0x29, 0x3d, 0x0d, 0, 0, 0, 15, 0x33, 30))
    saved = values = defaults

    def usb_send(self, dev, request):
        assert request[21] == custom_crc(request)
        request = bytearray(request)
        request[21] = 0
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
        reply[21] = custom_crc(reply)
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
for field in (page.disconnect_scope, page.status_rows[0][1], page.layer_rows[0][2], page.status_timeout, page.idle_interval):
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
    assert not page.auto_swap.isChecked() and not page.hide_status_indicators_on_apple.isChecked()
    assert page.encode()[15] & 0x30 == 0x30
    page.auto_switch_to_usb.toggle()
    assert page.encode()[15] == 0x32
    page.independent_vial.toggle()
    assert page.encode()[15] == (0x30 if separation else 0x32)
keyboard.akt_profile = PROFILE
page.rebuild(device)
app.processEvents()
assert page.status_panel.isVisible() and page.toggle_swap.isVisible()
print("Custom status, bounded reads, draft, visibility, disconnect and other keyboards PASS")

assert [label.text() for label, *_ in page.layer_rows] == ["Indicator 1", "Indicator 2", "Indicator 3", "Indicator 4"]
assert [row[0].isVisible() for row in page.status_rows] == [True, True, False, False]
assert page.status_section.title() == "Status indicators"
for _, source, *_ in page.status_rows:
    assert [(source.itemData(i), source.itemText(i)) for i in range(source.count())] == [
        (0, "Disabled"), (1, "NumLock"), (2, "CapsLock"), (4, "ScrollLock"), (8, "Compose"), (16, "Kana")]
    assert source.accessibleName().startswith("Status indicator ")
for status_count in range(1, 5):
    for layers in range(1, 5):
        keyboard.akt_profile = PROFILE._replace(status_masks=(3, 12, 15, 12)[:status_count], layer_masks=(3, 15, 12, 3)[:layers])
        page.rebuild(device)
        # The LED map follows call order, including repeated and non-contiguous references.
        for labels, masks in ((page.status_positions, keyboard.akt_profile.status_masks),
                              (page.layer_positions, keyboard.akt_profile.layer_masks)):
            for i, label in enumerate(labels):
                assert label.isVisible() == (i < len(masks))
                if i < len(masks):
                    pixels = ", ".join(str(p) for p in range(4) if masks[i] & (1 << p))
                    assert label.accessibleName() == "Logical LEDs: " + pixels
                    assert label.toolTip().startswith(label.accessibleName())
        # Each section numbers visible rows independently of the physical group indices.
        for rows, count in ((page.layer_rows, layers), (page.status_rows, status_count)):
            assert [label.text() for label, *_ in rows if label.isVisible()] == [
                f"Indicator {i + 1}" for i in range(count)]
            for i, row in enumerate(rows):
                assert all(field.isVisible() == (i < count) for field in row)
        for layer in range(4):
            page.layer_rows[0][1].setCurrentIndex(layer)
            assert page.encode()[7] == (layer << 4) | 9
        if layers == 4:
            _, target, color = page.layer_rows[3]
            assert target.currentData() == 0 and color.currentData() == 13
            target.setCurrentIndex(3)
            assert page.encode()[10] == 0x3d
        page.layer3_output.click()
        if layers == 4:
            assert not color.isEnabled() and page.encode()[10] == 0x3d
            target.setCurrentIndex(0)
            assert color.isEnabled() and page.encode()[10] == 0x0d
        assert page.encode()[9] == 0xbd and not page.layer_rows[0][2].isEnabled()
        page.layer_rows[0][1].setCurrentIndex(0)
        assert page.layer_rows[0][2].isEnabled()
        assert page.encode()[8] == 0x29 and page.encode()[7] == 9
# All 32 logical LEDs fit in eight columns, with logical LED 31 at bottom right.
keyboard.akt_profile = PROFILE._replace(pixel_count=32, status_masks=(0x80000001, 3, 0xffffffff, 3))
page.rebuild(device)
app.processEvents()
app.processEvents()  # The resized group changes the enclosing scroll area on the next pass.
label = page.status_positions[0]
assert label.accessibleName() == "Logical LEDs: 0, 31"
image = label.pixmap().toImage()
for i in range(32):
    x, y = (i % 8) * image.width() // 8, (i // 8) * image.height() // 4
    center = image.pixelColor(x + image.width() // 16, y + image.height() // 8)
    assert bool(center.alpha()) == (i in (0, 31))
assert label.height() >= image.height() / image.devicePixelRatio()
# Two rows use consecutive wire positions even for group lists such as [1, 0] and [0, 2].
keyboard.akt_profile = PROFILE._replace(layer_masks=(3, 15), status_masks=(12, 3))
page.rebuild(device)
for i, mask in enumerate((1, 4)):
    watch = page.status_rows[i][1]
    watch.setCurrentIndex(watch.findData(mask))
    page.layer_rows[i][1].setCurrentIndex(2 - i)
page.buttons["Preview"].click()
assert keyboard.values[:10] == bytes([0x31, 0, 0x51, 0x51, 0x51, 0x51, 15, 0x29, 0x19, 0x3d])
page.buttons["Read"].click()
assert [row[1].currentData() for row in page.status_rows[:2]] == [1, 4]
assert [row[1].currentData() for row in page.layer_rows[:2]] == [2, 1]
keyboard.values = keyboard.defaults
keyboard.akt_profile = PROFILE
page.rebuild(device)
page.layer_rows[0][1].setCurrentIndex(2)
page.layer_rows[1][1].setCurrentIndex(2)
page.layer_rows[2][1].setCurrentIndex(0)
page.buttons["Preview"].click()
assert keyboard.values[7:10] == bytes([0x29, 0x29, 0x0d]) and keyboard.saved == keyboard.defaults
page.buttons["Save"].click()
page.rebuild(device)
assert [row[1].currentData() for row in page.layer_rows if row[0].isVisible()] == [2, 2, 0]
page.reset_buttons["Layer indicators"].click()
assert page.encode()[7:10] == keyboard.defaults[7:10]
page.buttons["Save"].click()
# The fourth layer, duration and switches are independently editable.
keyboard.akt_profile = PROFILE._replace(layer_masks=(3, 12, 15, 3))
page.rebuild(device)
_, target, color = page.layer_rows[3]
target.setCurrentIndex(2)
color.setCurrentIndex(color.findData(7))
page.status_timeout.setValue(24)
for flags in range(4):
    page.show_status_indicators.setChecked(not (flags & 1))
    page.hold_status_indicators_on_layer.setChecked(bool(flags & 2))
    page.buttons["Save"].click()
    assert keyboard.saved[10] == 0x27 and keyboard.saved[6] == 24 and keyboard.saved[15] == 0x33 | (flags << 6)
    page.rebuild(device)
    assert target.currentData() == 2 and color.currentData() == 7
    assert page.show_status_indicators.isChecked() == (not (flags & 1))
    assert page.hold_status_indicators_on_layer.isChecked() == bool(flags & 2)
for index, invalid in ((10, 0x8d), (9, 0x4d), (6, 31), (0, 6), (0, 0x60)):
    raw = bytearray(keyboard.saved)
    raw[index] = invalid
    try:
        page.display(raw)
    except ValueError:
        assert page.encode() == keyboard.saved
    else:
        raise AssertionError((index, invalid))
page.reset_buttons["Layer indicators"].click()
assert page.encode()[10] == 0x0d and page.encode()[6] == 24 and page.encode()[15] == 0xf3
page.reset_buttons["Status indicators"].click()
assert page.encode() == keyboard.defaults
page.buttons["Save"].click()
keyboard.akt_profile = PROFILE
page.rebuild(device)
print("Configured indicator row counts, base and remapped layers, independent output overlay PASS")

# The output override belongs to Layer indicators, independent of status indicator visibility and host detection.
channel = page.layer3_output
picker = page.layer_rows[2][2]
assert channel.isVisible() and not channel.isChecked() and picker.isEnabled()
picker.setCurrentIndex(picker.findData(7))
page.hold_status_indicators_on_layer.setChecked(True)
channel.click()
assert page.encode()[9] == 0xb7 and not picker.isEnabled() and picker.currentData() == 7
assert page.layer_rows[0][2].isEnabled() and page.layer_rows[1][2].isEnabled()
assert page.hold_status_indicators_on_layer.isChecked()
page.buttons["Preview"].click()
assert keyboard.values[9] == 0xb7 and keyboard.saved[9] == 0x3d
page.buttons["Read"].click()
assert channel.isChecked() and not picker.isEnabled() and picker.currentData() == 7
page.buttons["Save"].click()
assert keyboard.saved[9] == 0xb7
page.reset_buttons["Status indicators"].click()
assert channel.isChecked() and not page.hold_status_indicators_on_layer.isChecked()
page.hold_status_indicators_on_layer.setChecked(True)
page.reset_buttons["Layer indicators"].click()
assert not channel.isChecked() and picker.isEnabled() and picker.currentData() == 13
assert page.hold_status_indicators_on_layer.isChecked() and keyboard.saved[9] == 0xb7
page.buttons["Read"].click()
channel.click()
assert picker.isEnabled() and page.encode()[9] == 0x37
keyboard.akt_profile = PROFILE._replace(flags=PROFILE.flags & ~(LAYER_INDICATORS | STATUS_INDICATORS | RGB | OUTPUT_INDICATORS))
page.rebuild(device)
assert not channel.isVisible() and page.encode()[9] == 0xb7
keyboard.akt_profile = PROFILE._replace(flags=PROFILE.flags & ~(OS_DETECTION | STATUS_INDICATORS))
page.rebuild(device)
assert channel.isVisible() and channel.isChecked() and not picker.isEnabled()
for feature, label in ((USB_INDICATOR, "USB"), (BLE_INDICATOR, "Bluetooth"), (0, "")):
    keyboard.akt_profile = PROFILE._replace(flags=(PROFILE.flags & ~OUTPUT_INDICATORS) | feature)
    page.rebuild(device)
    assert channel.isVisible() == bool(feature) and label in channel.text()
    assert picker.isEnabled() and picker.currentData() == 7
    assert channel.isChecked() == bool(feature)
    picker.setCurrentIndex(picker.findData(9))
    assert page.encode()[9] == 0xb9  # Preserve hidden bit even when editing the fallback color.
print("Layer 3 output, single or missing groups, preview, read, save, preserved color and resets PASS")

keyboard.akt_profile = PROFILE
page.rebuild(device)
# The earlier Preview and Save left 'hold on layer' enabled. Keep bit 5 across both resets.
scope = page.disconnect_scope
switch = page.disconnect_inactive
assert switch.isVisible() and not switch.isChecked() and not scope.isEnabled()
assert [scope.itemText(i) for i in range(scope.count())] == ["all", "Android"]
switch.click()
assert scope.isEnabled() and page.encode()[15] == 0xb3 | DISCONNECT_ENABLED
scope.setCurrentIndex(1)
assert page.disconnect_note.isVisible() and "Android" in page.disconnect_note.text()
page.buttons["Preview"].click()
assert keyboard.values[15] == 0xbf and keyboard.saved[15] == 0xb3
page.buttons["Read"].click()
assert switch.isChecked() and scope.currentData() == ANDROID_ONLY
switch.click()
assert not scope.isEnabled() and page.encode()[15] == 0xb3 | ANDROID_ONLY
switch.click()
page.buttons["Save"].click()
assert keyboard.saved[15] == 0xbf
page.reset_buttons["Connectivity"].click()
assert page.encode()[15] == 0xbf
page.auto_switch_to_usb.click()
page.reset_buttons["Experimental"].click()
assert page.encode()[15] == 0xb2 and not switch.isChecked() and scope.currentData() == 0
assert keyboard.saved[15] == 0xbf
# A device without OS detection offers all hosts only. No stale Android selection.
keyboard.values = keyboard.defaults
keyboard.akt_profile = PROFILE._replace(flags=DISCONNECT_INACTIVE)
page.rebuild(device)
assert switch.isVisible() and scope.count() == 1 and not scope.isEnabled()
switch.click()
assert page.encode()[15] == 0x37 and not scope.isEnabled()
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
for flags in (0, 2, 4, 6, 14, 0xf0, 0xf2, 0xf4, 0xf6, 0xfe):
    keyboard.values = keyboard.defaults[:15] + bytes((flags, 30))
    page.rebuild(device)
    armed = (flags & 6) == 6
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

# The editor must round-trip every switch combination, including disabled controls.
keyboard.akt_profile = PROFILE._replace(status_masks=(3, 12, 15, 12), layer_masks=(3, 12, 15, 3))
page.rebuild(device)
for flags in range(256):
    raw = bytearray(keyboard.defaults)
    raw[15] = flags
    page.display(raw)
    assert page.encode() == raw
    assert page.show_status_indicators.isChecked() == (not flags & 0x40)
    assert page.hold_status_indicators_on_layer.isChecked() == bool(flags & 0x80)
    assert page.auto_swap.isChecked() == bool(flags & 0x10)
    assert page.hide_status_indicators_on_apple.isChecked() == bool(flags & 0x20)
    for section, bits in (("Status indicators", 0xc0), ("Layer indicators", 0),
                          ("Experimental", 0x3e), ("Connectivity", 1), ("Power", 0)):
        result = minimi_custom.reset_section(raw, keyboard.defaults, section)
        assert result[15] == (flags & ~bits) | (keyboard.defaults[15] & bits)
for a, b, c, d in product(range(6), repeat=4):
    raw = bytes((a | (b << 4), c | (d << 4), 0x13, 0x24, 0x35, 0x46)) + keyboard.defaults[6:]
    page.display(raw)
    assert page.encode() == raw
    assert [row[1].currentData() for row in page.status_rows] == [(0, 1, 2, 4, 8, 16)[i] for i in (a, b, c, d)]
# Restore only the visible part of a packed source byte.
keyboard.values = bytes((0x53, 0x42, 0x21, 0x43, 0x65, 0x87)) + keyboard.defaults[6:]
keyboard.akt_profile = PROFILE._replace(status_masks=(3, 12, 15))
page.rebuild(device)
page.status_rows[2][1].setCurrentIndex(5)
page.buttons["Save"].click()
assert keyboard.saved[1] == 0x45 and keyboard.saved[5] == 0x87
page.reset_buttons["Status indicators"].click()
assert page.encode()[1] == 0x40 and page.encode()[5] == 0x87
# Updating the low nibble must not erase the hidden rows.
keyboard.akt_profile = PROFILE._replace(status_masks=(3,))
keyboard.values = bytes((0x53, 0x24, 0x21, 0x43, 0x65, 0x87)) + keyboard.defaults[6:]
page.rebuild(device)
page.status_rows[0][1].setCurrentIndex(1)
page.buttons["Save"].click()
assert keyboard.saved[:6] == bytes((0x51, 0x24, 0x21, 0x43, 0x65, 0x87))
page.reset_buttons["Status indicators"].click()
assert page.encode()[:6] == bytes((0x52, 0x24, 0x51, 0x43, 0x65, 0x87))
print("All switch combinations, independent resets, 1296 source combinations and hidden rows PASS")

# A malformed reply must never overwrite the previous draft or arm exit release.
for index, bad in ((0, 0x6), (0, 0xf0), (1, 0x06), (1, 0x60), (11, 1), (12, 1),
                   (2, 0x01), (4, 0xf1), (5, 0x10), (6, 31), (8, 0x1f), (9, 0x40), (14, 0), (16, 124)):
    draft, revision = page.encode(), page.revision
    keyboard.values = bytearray(keyboard.defaults)
    keyboard.values[15] = 0xff
    keyboard.values[index] = bad
    page.exchange("Read")
    assert "Invalid Custom settings" in page.status.text() and not page.exit_pin
    assert page.encode() == draft and page.revision == revision
print("Unknown source codes and nonzero reserved fields leave the draft intact PASS")

# Damaged replies never advance the draft, update host state or trigger a retry.
keyboard.values = keyboard.defaults
page.rebuild(device)
draft, revision = page.encode(), page.revision


def corrupt(dev, request):
    response = Keyboard.usb_send(keyboard, dev, request)
    response[offset] ^= 1 << bit
    return response


with patch.object(keyboard, "usb_send", corrupt):
    reads = keyboard.reads
    for offset, bit in product(range(8, 32), range(8)):
        page.exchange("Read")
        assert "data check failed" in page.status.text()
        assert not page.exit_pin and (page.encode(), page.revision) == (draft, revision)
    assert keyboard.reads == reads + 192
page.exchange("Read")
assert page.revision != revision
print("Logical LED positions and 192 corrupted Custom replies PASS")
