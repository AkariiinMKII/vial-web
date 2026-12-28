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
    resets = prepares = 0
    unlocked = False
    loader = b"2.0.0-rc1"

    def get_unlock_status(self):
        return int(self.unlocked)

    def reset(self):
        assert self.unlocked
        self.resets += 1

    def usb_send(self, dev, request):
        assert request[5] in (7, 8)
        if request[5] == 8:
            assert self.unlocked
            self.prepares += 1
            self.state = State.ARMED
        reply = bytearray(32)
        reply[:7] = request[:7]
        reply[8:14] = bytes((1, self.layout, self.typing, self.config, self.state, 30))
        if self.layout == State.MCUBOOT:
            reply[14:24] = self.loader.ljust(10, b"\0")
        if self.state == State.RECEIVING:
            reply[24:] = b"12345678"
        return reply


keyboard = Keyboard()
device = SimpleNamespace(desc={"web_bluetooth": True}, keyboard=keyboard)
page.rebuild(SimpleNamespace(keyboard=None))
assert not page.valid()
page.rebuild(device)
page.activate()
assert page.valid() and page.usb.isEnabled() and not page.ble.isEnabled()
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
    assert keyboard.resets == 1
    page.activate()
    for layout in (State.UF2, State.MCUBOOT):
        keyboard.layout = layout
        for typing in range(4):
            for config in range(4):
                keyboard.typing, keyboard.config = typing, config
                page.refresh()
                assert page.usb.isEnabled() == (layout == State.UF2 and typing == config == 0)
                assert page.ble.isEnabled() == (layout == State.MCUBOOT and typing == config != 0)

    keyboard.loader = b""
    page.refresh()
    assert not page.ble.isEnabled()
    keyboard.loader = b"2.0.0-rc1"
    for state in (State.UNKNOWN_LOADER, State.SMALL_MTU, State.BUSY, State.NO_POWER, State.NO_PEER, State.TESTING):
        keyboard.state = state
        page.refresh()
        assert not page.ble.isEnabled() and page.ble_info.text()
    keyboard.state = State.READY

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
    keyboard.state = State.RECEIVING
    with patch.object(firmware, "WEB", True), patch.object(firmware, "vialglue", create=True) as glue:
        device.desc["web_bluetooth"] = False
        page.start_ble()
        assert not glue.ble_upload.called
        device.desc["web_bluetooth"] = True
        page.start_ble()
        glue.ble_upload.assert_called_once_with("3132333435363738")
        keyboard.state = State.RECEIVED
        page.refresh()
        assert not page.ble.isEnabled()
    keyboard.layout = 0
    page.refresh()
    assert not page.usb.isEnabled() and not page.ble.isEnabled()
page.deactivate()
assert not page.timer.isActive()
print("Firmware Upgrade tab, 32 routes, unlock, unsupported loader, transfer gates PASS")
