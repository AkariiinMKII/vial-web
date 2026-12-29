"""Exercise Custom with a simulated MiniMi++ and Qt offscreen."""
from types import SimpleNamespace

from PyQt5.QtCore import QPoint, QPointF, Qt
from PyQt5.QtGui import QWheelEvent
from PyQt5.QtWidgets import QApplication, QWidget
from editor.minimi_custom import MiniMi
from editor.minimi_protocol import HOST, MINIMI_VIAL_UID, OPTIONS, REVISION


class Keyboard:
    keyboard_id = MINIMI_VIAL_UID
    dev = None
    reads = 0
    masks = (0, 0)
    offline = False

    def usb_send(self, dev, request):
        assert request[5] == 0
        self.reads += 1
        if self.offline:
            raise OSError()
        reply = bytearray(32)
        reply[:7] = request[:7]
        reply[OPTIONS] = bytes((2, 1, 5, 0, 1, 5, 9, 9, 13, 15, 0, 0, 1, 1, 15, 3, 30))
        # Configure over USB while typing on CH2.
        applied, target = self.masks
        reply[HOST] = bytes((0x80 | applied, target, 0x2e))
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
for field in (page.lock_pairs[0][0], page.layer_colors[0], page.lock_timeout, page.idle_interval):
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
keyboard.masks = (3, 3)
for _ in range(8):
    page.poll_host()
assert keyboard.reads == 7 and not page.host_timer.isActive()
assert page.mapping.text() == "Swapped" and page.toggle_swap.isEnabled()
keyboard.masks = (0, 0)
page.refresh_status.click()
assert keyboard.reads == 8 and page.mapping.text() == "Unswapped"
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
            page.show_host(bytes((0x80, 0, (pin << 5) | (code << 2) | channel)))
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
print("Custom status, bounded reads, draft, visibility, disconnect and other keyboards PASS")
