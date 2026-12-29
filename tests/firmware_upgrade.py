"""Run with the installed Python GUI on PYTHONPATH and Qt offscreen."""
from types import SimpleNamespace
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication, QMessageBox, QWidget
from editor import minimi_firmware as firmware
from editor.minimi_protocol import MINIMI_VIAL_UID, FirmwareStatus as State

app = QApplication([])
host = QWidget()
page = firmware.FirmwareUpgrade()
host.setLayout(page)
host.resize(780, 600)
host.show()
app.processEvents()


class Keyboard:
    keyboard_id = MINIMI_VIAL_UID
    dev = None
    layout, typing, config, state = State.UF2, 0, 0, State.READY
    resets = prepares = version_reads = 0
    schema = 2
    bad_version = False
    unlocked = False
    loader = b"2.0.0-rc1"

    def get_unlock_status(self):
        return int(self.unlocked)

    def reset(self):
        assert self.unlocked
        self.resets += 1

    def usb_send(self, dev, request):
        assert request[5] in (7, 8, 9)
        if request[5] == 8:
            assert self.unlocked
            self.prepares += 1
            self.state = State.ARMED
        reply = bytearray(32)
        reply[:7] = request[:7]
        if request[5] == 9:
            self.version_reads += 1
            version = b"0.1.0+42" if self.layout == State.MCUBOOT else b"123456abcd"
            if self.bad_version:
                version = b"invalid"
            reply[8:] = version.ljust(24, b"\0")
            return reply
        reply[8:15] = bytes((self.schema, self.layout, self.typing, self.config, self.state, 30, self.unlocked))
        if self.layout == State.MCUBOOT:
            reply[15:24] = self.loader.ljust(9, b"\0")
        if self.state == State.RECEIVING:
            reply[24:] = b"12345678"
        return reply


keyboard = Keyboard()
device = SimpleNamespace(desc={"vendor_id": 0xA1CA, "product_id": 0x323E, "web_bluetooth": True}, keyboard=keyboard)
page.rebuild(SimpleNamespace(keyboard=None))
assert not page.valid()
page.rebuild(device)
page.activate()
assert page.valid() and page.usb.isEnabled() and not page.ble.isEnabled()


def marks():
    return "".join(field.text()[0] for field in page.checks)


assert marks() == "✓✓✓✓×"
assert [field.text() for field in page.details] == [
    "MiniMi++", "UF2 layout (version unknown)", "Build 123456abcd", "USB", "USB"]
page.refresh()
assert keyboard.version_reads == 1 and not keyboard.resets and not keyboard.prepares
keyboard.schema = 1
page.refresh()
assert marks() == "✓×———" and not page.usb.isEnabled() and not page.ble.isEnabled()
assert page.details[2].text() == "—" and not page.timer.isActive()
keyboard.schema = 2
keyboard.bad_version = True
page.refresh()
assert marks() == "✓×———" and not page.usb.isEnabled()
keyboard.bad_version = False
page.refresh()
assert marks() == "✓✓✓✓×"


info = page.details[0].parentWidget()
checklist = page.checks[0].parentWidget()
assert info.title() == "Device information" and checklist.title() == "DFU checklist"
assert page.unlock_button.parentWidget() is checklist
for width in (780, 440, 780):
    host.resize(width, 600)
    app.processEvents()
    assert not page.panel.horizontalScrollBar().maximum()
    if width == 780:
        assert info.geometry().right() < checklist.geometry().left()
    else:
        assert info.geometry().bottom() < checklist.geometry().top()
    assert page.checks[-1].geometry().right() < page.unlock_button.geometry().left()


with patch.object(firmware.Unlocker, "unlock", return_value=False) as unlock:
    assert page.unlock_button.isEnabled()
    page.unlock_button.click()
    assert unlock.called and marks() == "✓✓✓✓×" and page.unlock_button.isEnabled()

    # Check the route again even if it changed after the last refresh.
    keyboard.typing = 1
    page.unlock_button.click()
    assert unlock.call_count == 1 and not page.unlock_button.isEnabled()
    keyboard.typing = 0
    page.refresh()

    def unlock_only(kb):
        assert page.busy and kb is keyboard
        kb.unlocked = True
        return True

    unlock.side_effect = unlock_only
    page.unlock_button.click()
    assert marks() == "✓✓✓✓✓" and not page.unlock_button.isEnabled()
    assert not keyboard.resets and not keyboard.prepares
    keyboard.unlocked = False
    page.refresh()

    unlock.side_effect = lambda kb: page.rebuild(SimpleNamespace(keyboard=None))
    page.unlock_button.click()
    assert not page.busy and not page.valid() and not page.unlock_button.isEnabled()
    page.rebuild(device)
    page.activate()


assert "Esc and Q" in page.security_hint.text()
assert ".uf2" in page.usb_info.text() and "MCUboot" in page.ble_info.text()
assert "180 seconds" not in page.ble_info.text()


def confirm_usb(button=QMessageBox.Yes):
    page.start_usb()
    app.activeModalWidget().button(button).click()


with patch.object(firmware.Unlocker, "unlock", return_value=False) as unlock:
    confirm_usb(QMessageBox.Cancel)
    assert not keyboard.resets and not unlock.called
    confirm_usb()
    assert not keyboard.resets and unlock.called
    unlock.return_value = True
    confirm_usb()
    assert not keyboard.resets
    keyboard.unlocked = True
    confirm_usb()
    assert keyboard.resets == 1 and marks() == "✓————"
    page.activate()
    for layout in (State.UF2, State.MCUBOOT):
        keyboard.layout = layout
        page.rebuild(device)
        for typing in range(4):
            for config in range(4):
                keyboard.typing, keyboard.config = typing, config
                page.refresh()
                assert page.usb.isEnabled() == (layout == State.UF2 and typing == config == 0)
                assert page.ble.isEnabled() == (layout == State.MCUBOOT and typing == config != 0)

                assert marks()[2] == ("✓" if typing == config else "×")
                assert marks()[3] == ("✓" if page.usb.isEnabled() or page.ble.isEnabled() else "×")
                assert marks()[4] == "✓"

    assert [field.text() for field in page.details] == [
        "MiniMi++", "MCUboot 2.0.0-rc1", "0.1.0+42", "BLE CH3", "BLE CH3"]
    assert "Security → Lock" in page.security_hint.text()
    assert "30 seconds" in page.ble_info.text() and "180 seconds" in page.ble_info.text()
    assert ".uf2" not in page.usb_info.text()
    keyboard.loader = b""
    page.refresh()
    assert not page.ble.isEnabled() and marks() == "✓✓✓×✓"
    assert page.details[1].text() == "MCUboot (unverified)"
    keyboard.loader = b"2.0.0-rc1"
    for state in (State.UNKNOWN_LOADER, State.SMALL_MTU, State.BUSY, State.NO_POWER, State.NO_PEER, State.TESTING):
        keyboard.state = state
        page.refresh()
        assert not page.ble.isEnabled() and page.ble_info.text()
    assert "rollback" in page.ble_info.text() and "Trial firmware running" in page.checks[3].text()
    keyboard.state = State.READY
    keyboard.unlocked = False
    page.start_ble()
    assert not keyboard.prepares
    page.refresh()
    assert marks() == "✓✓✓✓×"
    keyboard.unlocked = True

    def switch(_):
        keyboard.typing = 1
        return True

    unlock.side_effect = switch
    page.start_ble()
    assert not keyboard.prepares
    keyboard.typing = 3
    unlock.side_effect = None
    page.start_ble()
    assert keyboard.prepares == 1 and not page.ble.isEnabled()
    assert "30 s to complete" in page.ble_info.text() and "180 seconds" not in page.ble_info.text()
    assert "Locking" in page.security_hint.text() and marks() == "✓✓✓✓✓"
    assert not page.unlock_button.isEnabled()
    keyboard.state = State.RECEIVING
    page.refresh()
    assert "SMP client" in page.ble_info.text()
    with patch.object(firmware, "WEB", True), patch.object(firmware, "vialglue", create=True) as glue:
        device.desc["web_bluetooth"] = False
        page.start_ble()
        assert not glue.ble_upload.called
        device.desc["web_bluetooth"] = True
        page.start_ble()
        assert "Bluetooth picker" in page.ble_info.text()
        glue.ble_upload.assert_called_once_with("3132333435363738")
        keyboard.state = State.RECEIVED
        page.refresh()
        assert not page.ble.isEnabled()
        assert "Upload complete" in page.ble_info.text() and "Image received" in page.checks[3].text()
        for width in (440, 780):
            host.resize(width, 640)
            for _ in range(4):
                app.processEvents()
            for label in (page.usb_info, page.ble_info, page.security_hint):
                assert label.height() >= label.heightForWidth(label.width())
    keyboard.layout = 0
    page.refresh()
    assert not page.usb.isEnabled() and not page.ble.isEnabled()
page.rebuild(SimpleNamespace(keyboard=None))
assert not page.valid() and all(field.text() == "—" for field in page.details)
page.deactivate()
assert not page.timer.isActive()
print("Firmware Upgrade tab, 32 routes, unlock, unsupported loader, transfer gates PASS")
