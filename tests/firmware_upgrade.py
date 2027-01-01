"""Run with the installed Python GUI on PYTHONPATH and Qt offscreen."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch
from unlocker import Unlocker

from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QWidget
from editor import minimi_firmware as firmware
from main_window import MainWindow
from vial_device import VialKeyboard
from themes import palettes
from akt_fixture import PROFILE, UID, definition, identity, parse_profile
from editor.minimi_protocol import FirmwareStatus as State, USB_DFU, USB_UF2, BLE_DFU, BATTERY, TRIAL_MANAGEMENT

app = QApplication([])
host = QWidget()
page = firmware.FirmwareUpgrade()
host.setLayout(page)
host.resize(780, 600)
host.show()
app.processEvents()


def check_step(dialog, step):
    heading = dialog.findChild(QLabel, "dfuHeading")
    assert heading.text() == dialog.windowTitle() == {1: "Authorize", 3: "Restart", 4: "Confirm"}[step]
    assert dialog.steps.accessibleName() == f"Step {step} of 4"
    assert dialog.steps.step == step
    assert dialog.steps.geometry().right() < heading.x()
    assert abs(dialog.steps.geometry().center().y() - heading.geometry().center().y()) <= 1


class Keyboard:
    keyboard_id = UID
    akt_profile = PROFILE
    dev = None
    typing, config, state = 0, 0, State.READY
    prepares = version_reads = trials = 0
    seconds = 30
    window = b"12345678"
    bad_version = unlocked = False
    loader = b"2.0.0-rc1"

    def lock(self):
        self.unlocked = False

    def usb_send(self, dev, request, retries=1):
        if request == b"\xfe\x08":
            assert retries == 1
            self.lock()
            return request.ljust(32, b"\0")
        if request == b"\xfe\x05":
            return bytes((self.unlocked, 0, 3, 3, 3, 6)) + b"\xff" * 26
        assert request[:5] == b"\x08AKT\x01" and request[5] in (7, 9)
        reply = bytearray(32)
        reply[:7] = request[:7]
        if request[5] == 9:
            self.version_reads += 1
            if not self.bad_version:
                reply[8:16] = bytes((0, 1, 0, 0, 42, 0, 0, 0))
                reply[16:] = bytes(range(16))
            return reply
        reply[8:13] = bytes((self.typing, self.config, self.state, self.seconds, 0))
        reply[13:24] = self.loader.ljust(11, b"\0")
        if self.state in (State.RECEIVING, State.RECEIVED, State.TESTING):
            reply[12] = self.state != State.TESTING
            reply[24:] = self.window
        return reply


keyboard = Keyboard()
device = VialKeyboard({"vendor_id": 0xA1CA, "product_id": 0x323E, "web_bluetooth": True})
device.keyboard = keyboard
page.rebuild(SimpleNamespace(keyboard=None))
assert not page.valid()
page.rebuild(device)
desktop = firmware.WEB
firmware.WEB = True
firmware.vialglue = Mock()
page.activate()
assert page.valid() and page.usb.isEnabled() and not page.ble.isEnabled()


def marks():
    return "".join(firmware.CHECK_MARKS[field.passed] for field in page.checks if not field.isHidden())


assert marks() == "✓✓✓✓✓"
assert [field.text() for field in page.details] == ["MiniMi++", "MCUboot 2.0.0-rc1", "0.1.0+42", "USB", "USB"]
assert page.target == bytes(range(16)).hex()
page.refresh()
assert keyboard.version_reads == 1 and not keyboard.prepares

# The Security menu must not infer UF2 support from signed uploads.
action = Mock()
menu = SimpleNamespace(minimi=SimpleNamespace(device=device), keyboard_reset_act=action)
keyboard.akt_profile = PROFILE._replace(flags=BATTERY | BLE_DFU)
MainWindow.update_bootloader_action(menu, "BLE")
action.setVisible.assert_called_with(False)
keyboard.akt_profile = None
MainWindow.update_bootloader_action(menu, "")
action.setVisible.assert_called_with(True)
action.setEnabled.assert_called_with(True)
menu.autorefresh = SimpleNamespace(current_device=device)
menu.minimi_upgrade = page
keyboard.reset = Mock()
with patch.object(Unlocker, "unlock", return_value=True) as unlock:
    MainWindow.reboot_to_bootloader(menu)
    unlock.assert_called_once_with(keyboard)
    keyboard.reset.assert_called_once_with()
    keyboard.akt_profile = PROFILE._replace(flags=USB_DFU)
    MainWindow.update_bootloader_action(menu, "USB")
    action.setVisible.assert_called_with(False)
    MainWindow.reboot_to_bootloader(menu)
    assert unlock.call_count == keyboard.reset.call_count == 1 and page.dialog is None
keyboard.akt_profile = PROFILE
assert PROFILE.flags & USB_UF2
for transport in ("BLE", "unknown", "USB"):
    MainWindow.update_bootloader_action(menu, transport)
    action.setVisible.assert_called_with(True)
    action.setEnabled.assert_called_with(transport == "USB")
action.setText.assert_called_with("Enter UF2 bootloader…")


class RecoveryKeyboard(Keyboard):
    token = bytes(range(16))

    def __init__(self):
        self.actions = []
        self.dev = Mock()
        self.unlocked = True  # Vial is already unlocked. UF2 still needs its own challenge.

    def usb_send(self, dev, request, retries=1):
        if request[5] == 7:
            return super().usb_send(dev, request, retries)
        assert request[:6] == b"\x08AKT\x01\x11" and request[7] == 255 and retries == 1
        reply = bytearray(32)
        reply[:7] = request[:7]
        self.actions.append(request[8])
        if request[8] == 1:
            reply[8:24] = self.token
            reply[24:26] = (5000).to_bytes(2, "little")
        else:
            assert request[8] in (2, 3, 4) and request[9:] == self.token
        return reply


def test_recovery(web, model):
    firmware.WEB = web
    glue = firmware.vialglue = Mock()
    glue.unlock_cancelled.return_value = False
    kb = device.keyboard = RecoveryKeyboard()
    kb.akt_profile = PROFILE._replace(model=model)
    page.rebuild(device)
    assert page.displayed is None
    with patch.object(page, "uf2_error") as error:
        for kb.typing, kb.config, kb.state in [(1, 1, State.READY), (1, 0, State.READY),
                                              (0, 0, State.RECEIVING), (0, 0, State.TESTING)]:
            MainWindow.reboot_to_bootloader(menu)
        assert not kb.actions and error.call_count == 4
        kb.state = State.READY
        MainWindow.reboot_to_bootloader(menu)
        page.dialog.reject()
        assert kb.actions == [1, 3] and page.dialog is None
        for choice in ("Cancel", "timeout", "late click", "channel changed", "restart"):
            kb.actions.clear()
            MainWindow.reboot_to_bootloader(menu)
            MainWindow.reboot_to_bootloader(menu)
            if web:
                glue.dfu_prompt.assert_called_with("uf2_unlock", 5)
            hold = page.dialog
            if not web:
                assert hold.isVisible() and hold.restart.isHidden()
            hold.poll()
            assert hold is page.dialog and kb.actions == [1, 2]
            assert hold.timer.interval() == 120000 and hold.timer.isActive()
            if web:
                glue.unlock_done.assert_called_once()  # Only the earlier cancellation.
                content = json.loads(glue.dfu_decision.call_args.args[0])
                assert content["recovery"] and "MCUboot" in content["detail"]
                assert content["action"] == "Restart into UF2" and content["seconds"] == 120
                token = content["token"]
                page.finish_decision(token - 1, 1)
                assert page.dialog is hold and kb.actions == [1, 2]
            else:
                assert hold.isVisible() and hold.restart.isVisible()
                assert hold.cancel.isDefault() and not hold.restart.isDefault()
                assert "MCUboot" in hold.detail.text()
                assert hold.bar.maximum() == 120000 and hold.repaint_timer.isActive()
                app.processEvents()
                for message in (hold.hint, hold.detail):
                    assert message.height() >= message.heightForWidth(message.width())
                assert hold.countdown.geometry().bottom() < hold.bar.geometry().top()
                for left, seconds in [(120000, 120), (60000, 60), (1, 1)]:
                    with patch.object(firmware, "monotonic", return_value=hold.deadline - left / 1000):
                        hold.update_countdown()
                    assert hold.bar.value() == left
                    assert hold.countdown.text() == f"Authorized. Revoking in {seconds} s"
            if choice == "timeout":
                hold.timer.timeout.emit()
            elif choice == "late click":
                with patch.object(firmware, "monotonic", return_value=hold.deadline):
                    if web:
                        page.finish_decision(token, 1)
                    else:
                        hold.restart.click()
            else:
                if choice == "channel changed":
                    kb.typing = 1
                if web:
                    page.finish_decision(token, int(choice != "Cancel"))
                elif choice == "Cancel":
                    QTest.keyClick(hold, Qt.Key_Return)
                else:
                    hold.restart.click()
                kb.typing = 0
            if web:
                page.finish_decision(token, 1)  # Queued duplicate or expired confirmation.
            assert page.dialog is None
            if not web:
                assert not hold.repaint_timer.isActive()
            assert kb.actions == [1, 2, 4 if choice == "restart" else 3]
        assert error.call_count == 5
        assert glue.close_device.call_count == int(web)
        assert kb.dev.close.call_count == int(not web)
    assert kb.unlocked
    # Losing the device must never send an old grant to the next keyboard.
    MainWindow.reboot_to_bootloader(menu)
    page.dialog.poll()
    device.keyboard = keyboard
    page.rebuild(device)
    assert page.dialog is None and kb.actions[-2:] == [1, 2]


for web in (False, True):
    for model in ("MiniMi++", "S46r"):
        test_recovery(web, model)
    # Other AKT models retain their keyboard drawing and separate confirmation.
    firmware.WEB = web
    kb = device.keyboard = RecoveryKeyboard()
    kb.akt_profile = PROFILE._replace(model="Other keyboard")
    page.rebuild(device)
    with patch.object(firmware, "challenge_reference", return_value=QLabel()), \
            patch.object(firmware, "reference_png", return_value="image"):
        MainWindow.reboot_to_bootloader(menu)
        page.dialog.poll()
        box = page.dialog.decision
        assert isinstance(box, QMessageBox) and "MCUboot" in box.informativeText()
        assert box.defaultButton() is box.button(QMessageBox.Cancel)
        box.defaultButton().click()
        assert page.dialog is None and kb.actions == [1, 2, 3]
    device.keyboard = keyboard
    page.rebuild(device)
print("Native reboot, third-party confirmation and in-place AKT USB recovery on desktop and Web PASS")

# A USB-only DFU build keeps Vial on BLE but never offers a Bluetooth upload.
flags = USB_DFU | BATTERY
keyboard.akt_profile = parse_profile(identity(flags=flags), definition(flags=flags))
page.rebuild(device)
page.refresh()
assert page.usb.isEnabled() and page.ble.parentWidget().isHidden()
assert page.checks[2].isHidden() and page.checks[3].isHidden()
assert page.detail_labels[3].text() == "Connection" and page.details[4].isHidden()
keyboard.typing = keyboard.config = 1
keyboard.state = State.UNAVAILABLE
page.refresh()
assert not page.ble.isEnabled() and not page.usb.isEnabled()
assert page.checks[-1].passed is False
keyboard.typing = 0
page.refresh()
assert not page.checks[2].isHidden() and page.checks[2].passed is False
keyboard.akt_profile = PROFILE
keyboard.typing = keyboard.config = 0
keyboard.state = State.READY
page.rebuild(device)
page.refresh()

# Read back the device after a Security menu operation, including cancellation.
window = SimpleNamespace(autorefresh=SimpleNamespace(current_device=device), minimi_upgrade=page)
assert page.ble.parentWidget().title() == "BLE DFU"
assert page.checks[-2].isHidden() and page.check_info[-2].isHidden()
assert page.checks[-1].text().endswith("DFU transport ready")
with patch.object(keyboard, "usb_send", wraps=keyboard.usb_send) as send:
    with patch.object(Unlocker, "unlock", return_value=False):
        MainWindow.unlock_keyboard(window)
    assert not page.displayed.unlocked and marks() == "✓✓✓✓✓" and send.call_count == 1
    with patch.object(Unlocker, "unlock", side_effect=lambda kb: setattr(kb, "unlocked", True) or True):
        MainWindow.unlock_keyboard(window)
    assert not page.displayed.unlocked and marks() == "✓✓✓✓✓" and send.call_count == 2
    assert keyboard.unlocked and not page.displayed.unlocked
    MainWindow.lock_keyboard(window)
    assert not page.displayed.unlocked and marks() == "✓✓✓✓✓" and send.call_count == 5
    assert [c.args[1] for c in send.call_args_list[2:4]] == [b"\xfe\x08", b"\xfe\x05"]
    assert send.call_args_list[-1].args[1][5] == 7
    page.refresh_security(VialKeyboard(device.desc))
    host.hide()
    MainWindow.lock_keyboard(window)
    host.show()
    app.processEvents()
    assert send.call_count == 7 and not page.timer.isActive()
    assert [c.args[1] for c in send.call_args_list[-2:]] == [b"\xfe\x08", b"\xfe\x05"]

with patch.object(firmware, "QMessageBox") as warning, patch.object(keyboard, "lock"):
    keyboard.unlocked = True
    MainWindow.lock_keyboard(window)
    warning.return_value.show.assert_called_once()
    assert keyboard.unlocked and not page.displayed.unlocked and marks() == "✓✓✓✓✓"
MainWindow.lock_keyboard(window)

# Delayed BLE notifications must not cause another write or authorize stale state.
with patch.object(keyboard, "usb_send", side_effect=[RuntimeError("timeout"),
                  keyboard.usb_send(None, b"\x08AKT\x01\x07" + bytes([(page.protocol.sequence + 2) % 256]))]) as send:
    page.refresh()
    assert send.call_count == 2 and marks() == "✓✓✓✓✓"
    assert send.call_args_list[0].args[1][6] != send.call_args_list[1].args[1][6]
with patch.object(keyboard, "usb_send", side_effect=RuntimeError("timeout")) as send:
    try:
        page.read_state("PrepareDFU")
        raise AssertionError("Expected a failed prepare")
    except RuntimeError:
        assert send.call_count == 1
    page.refresh()
    assert send.call_count == 3 and not page.timer.isActive()
    assert not page.ble.isEnabled() and not page.usb.isEnabled()
page.refresh()
assert marks() == "✓✓✓✓✓"
keyboard.bad_version = True
page.rebuild(device)  # Reconnecting clears the cached image identity.
page.refresh()
assert marks() == "✓×———" and not page.usb.isEnabled() and not page.ble.isEnabled()
# Each entire checklist label follows the theme without another device read.
original_palette = app.palette()
for palette in palettes.values():
    app.setPalette(palette)
    app.processEvents()
    passed, failed, unknown = (field.palette().windowText().color() for field in page.checks[:3])
    assert passed.green() > max(passed.red(), passed.blue())
    assert failed.red() > max(failed.green(), failed.blue())
    assert unknown.saturation() < 40
    for label, state in zip(page.checks, ("Passed", "Failed", "Not evaluated")):
        assert label.accessibleName() == f"{label.text()}, {state}"
        assert label.contentsRect().left() > label.diameter
        assert label.height() >= label.diameter
    dark = palette.window().color().lightness() < 128
    assert all((color.lightness() > 128) == dark for color in (passed, failed, unknown))
app.setPalette(original_palette)
app.processEvents()
assert page.details[2].text() == "—" and not page.timer.isActive()
keyboard.bad_version = False
page.refresh()
assert marks() == "✓✓✓✓✓"


info = page.details[0].parentWidget()
checklist = page.checks[0].parentWidget()
assert info.title() == "Device information" and checklist.title() == "DFU checklist"
assert not checklist.findChildren(QPushButton)
precautions = page.connection_hint.parentWidget()
assert precautions.title() == "Update precautions"
items = precautions.layout()
assert items.count() == 3
for index in range(3):
    item = items.itemAt(index).layout()
    assert item.itemAt(0).widget().text() == f"{index + 1}."
    assert item.itemAt(1).widget().wordWrap()
assert items.itemAt(1).layout().itemAt(1).widget() is page.connection_hint
assert items.itemAt(2).layout().itemAt(1).widget() is page.security_hint
for width in (1280, 440, 360, 780):
    host.resize(width, 600)
    for _ in range(4):
        app.processEvents()
    assert not page.panel.horizontalScrollBar().maximum()
    for index in range(3):
        item = items.itemAt(index).layout()
        marker, text = (item.itemAt(i).widget() for i in range(2))
        assert marker.geometry().right() < text.geometry().left()
        assert text.height() >= text.heightForWidth(text.width())
    if width >= 780:
        assert info.geometry().right() < checklist.geometry().left()
    else:
        assert info.geometry().bottom() < checklist.geometry().top()
    assert all(check.parentWidget() is checklist for check in page.checks)
    assert all(icon.isHidden() and not icon.toolTip() for icon in page.check_info[:2])
    for label, icon in zip(page.checks[2:], page.check_info[2:]):
        if label.isHidden():
            assert icon.isHidden()
            continue
        assert icon.isVisible() and icon.toolTip()
        assert label.geometry().right() < icon.geometry().left()
        assert icon.geometry().right() < checklist.width()
        assert label.height() >= label.heightForWidth(label.width())
        app.sendEvent(icon, QEvent(QEvent.Enter))
        assert page.check_tip.isVisible() and page.check_tip.text() == icon.toolTip()
        bubble = page.check_tip.geometry()
        assert page.panel.viewport().rect().contains(bubble)
        point = icon.mapTo(page.panel.viewport(), QPoint(0, 0))
        assert bubble.top() == point.y()
        assert page.check_tip.tip_y == icon.height() // 2
        if width == 1280:
            assert not page.check_tip.flipped
        if page.check_tip.flipped:
            assert bubble.right() < point.x()
        else:
            assert bubble.left() == point.x() + icon.width() + page.check_tip.gap
        app.sendEvent(icon, QEvent(QEvent.Leave))
        assert not page.check_tip.isVisible()
    assert page.check_info[3].toolTip() == "BLE DFU requires at least 50% battery or external power."
    assert "Start DFU" in page.security_hint.text()

# A malformed state cannot enable either update path.
for invalid in (State.TRIAL_NO_POWER + 1, 255):
    keyboard.state = invalid
    page.refresh()
    assert not page.displayed and not page.usb.isEnabled()

# Exercise the live widget, including disabled controls on every mismatched route.
for typing in range(4):
    for config in range(4):
        for state in (State.READY, State.RECEIVING, State.RECEIVED, State.TESTING, State.TRIAL_NO_POWER):
            keyboard.typing, keyboard.config, keyboard.state = typing, config, state
            page.read_state()
            ready = typing == config and state != State.TRIAL_NO_POWER
            assert page.usb.isEnabled() == (ready and not config)
            assert page.ble.isEnabled() == (ready and bool(config))
            assert page.checks[2].passed == (typing == config)
keyboard.typing = keyboard.config = 1
for blocked in (State.NO_POWER, State.TRIAL_NO_POWER, State.UNKNOWN_LOADER, State.SMALL_MTU,
                State.NO_SERVICE, State.NO_PEER, State.BUSY, State.UNAVAILABLE):
    keyboard.state = blocked
    page.read_state()
    assert not page.ble.isEnabled()
keyboard.state = State.RECEIVING
keyboard.seconds = 0
assert page.read_state().transferring and not page.ble.isEnabled()
keyboard.seconds = 180
device.desc["web_bluetooth"] = False
page.read_state()
assert not page.ble.isEnabled()
device.desc["web_bluetooth"] = True
keyboard.state = State.READY
page.read_state()
keyboard.config = keyboard.typing = 2
page.start_ble()
assert not page.dialog and not keyboard.prepares
page.deactivate()
firmware.WEB = desktop
del firmware.vialglue
print("Firmware Upgrade UI, 80 routes, invalid states, link gates and ordinary Vial lock PASS")


class DfuKeyboard(Keyboard):
    """Model independent Vial and DFU authorization."""
    token = bytes(range(1, 17))
    grant = pending = receipt = blocked = False
    remaining = 0

    def usb_send(self, dev, request, retries=1):
        if request[0] == 0xfe:
            return super().usb_send(dev, request, retries)
        assert request[:5] == b"\x08AKT\x01"
        op, data = request[5], request[8:]
        reply = bytearray(32)
        reply[:7] = request[:7]
        if op == 16:
            if data == b"\x01":
                self.grant, self.pending = False, True
                reply[8:24] = self.token
                reply[24:26] = (5000).to_bytes(2, "little")
            elif data == b"\x02" + self.token:
                assert self.pending
                self.grant = not self.remaining
                self.pending = not self.grant
                reply[24:26] = self.remaining.to_bytes(2, "little")
                reply[26] = 2 if self.blocked else int(0 < self.remaining < 5000)
            else:
                assert data == b"\x03" + self.token
                self.pending = self.grant = False
            return reply
        if op == 8:
            assert self.grant and data == self.token and self.state == State.READY
            self.grant = False
            self.state = State.RECEIVING
            self.prepares += 1
        elif op == 11:
            assert self.state == State.RECEIVED and data == self.window
            self.trials += 1
            self.state = State.BUSY
            return reply
        elif op == 15:
            assert data[:8] == self.window
            if data[8:] == b"\x01":
                assert self.state == State.RECEIVED
                self.state = State.RECEIVING
                self.window = b"nextfile"
            else:
                assert data[8:] == b"\x02"
                if getattr(self, "connecting", False):
                    reply[7] = 1
                    return reply
                self.state = State.READY
            return reply
        elif op in (12, 14):
            assert self.state == State.TESTING and data[:8] == self.window
            if not self.receipt and len(data) == 8:
                reply[7] = 6
                return reply
            if not self.receipt:
                assert self.grant and data[8:] == self.token
            self.grant = False
            enabled = self.akt_profile.flags & (BLE_DFU if self.config else USB_DFU)
            self.state = (State.READY if enabled else State.UNAVAILABLE) if op == 12 else State.BUSY
            return reply
        else:
            assert op in (7, 9)
        reply = super().usb_send(dev, request[:5] + b"\x07" + request[6:]) if op == 8 else super().usb_send(dev, request)
        if op != 9:
            reply[:7] = request[:7]
            reply[12] = self.grant or self.state in (State.RECEIVING, State.RECEIVED)
        return reply


with patch.object(firmware, "WEB", True), patch.object(firmware, "vialglue", create=True) as glue, \
        patch.object(Unlocker, "unlock", side_effect=AssertionError("Unexpected Vial unlock")), \
        patch.object(firmware, "DecisionDialog", firmware.WebUpgradeDialog):
    for channel in (0, 1):
        for manual in (False, True):
            kb = device.keyboard = DfuKeyboard()
            kb.typing = kb.config = channel
            kb.unlocked = manual
            page.rebuild(device)
            if channel:
                kb.state = State.NO_SERVICE
                page.refresh()
                assert not page.ble.isEnabled()
                glue.dfu_prompt.assert_called_with("no_service", kb.seconds)
                kb.state = State.READY
            page.refresh()
            click = page.start_ble if channel else page.start_usb
            glue.unlock_cancelled.return_value = True
            click()
            glue.dfu_prompt.assert_called_with("dfu_unlock", 5)
            page.dialog.poll()
            assert not page.dialog and not kb.pending and not kb.grant
            # Close can race the last successful status response.
            glue.unlock_cancelled.side_effect = [False, True]
            click()
            page.dialog.poll()
            assert not page.dialog and not kb.grant
            glue.unlock_cancelled.side_effect = None
            glue.unlock_cancelled.return_value = False
            click()
            kb.remaining = 4179
            page.dialog.poll()
            glue.unlock_status.assert_called_with(4179, 1)
            kb.remaining, kb.blocked = 5000, True
            page.dialog.poll()
            glue.unlock_status.assert_called_with(5000, 2)
            assert not kb.grant and kb.pending
            kb.blocked = False
            page.dialog.poll()
            glue.unlock_status.assert_called_with(5000, 0)
            kb.remaining = 0
            page.dialog.poll()
            assert kb.grant and page.dialog.content["step"] == 1
            page.finish_decision(page.dialog.token, 0)
            assert not kb.grant and not page.dialog and kb.prepares == 0
            click()
            page.dialog.poll()
            assert "120 seconds" in page.dialog.content["detail"]
            kb.grant = False  # Expires while the warning is being entered.
            page.finish_decision(page.dialog.token, 1)
            assert not page.dialog and not kb.prepares and kb.unlocked == manual
            assert "authorization expired" in page.status.text()
            button = page.ble if channel else page.usb
            assert button.isEnabled() and button.text() in page.status.text()
            click()
            page.dialog.poll()
            page.finish_decision(page.dialog.token, 1)
            assert kb.prepares == 1 and kb.state == State.RECEIVING
            old = kb.window
            if channel:
                kb.connecting = True
                page.upload_event(old.hex(), "cancelled")
                assert page.displayed.window == old and page.ble.isEnabled()
                assert kb.state == State.RECEIVING and page.timer.isActive()
                kb.connecting = False
            kb.state = State.RECEIVED
            page.upload_event(old.hex(), "completed")
            assert "locks Vial" not in page.dialog.content["detail"]
            page.finish_decision(page.dialog.token, firmware.REPLACE)
            assert kb.window != old and kb.state == State.RECEIVING
            page.upload_event(old.hex(), "cancelled")
            assert kb.state == State.RECEIVING
            page.upload_event(kb.window.hex(), "cancelled")
            assert kb.state == State.READY and kb.unlocked == manual
            kb.state = State.RECEIVED
            page.refresh()
            click()
            page.finish_decision(page.dialog.token, firmware.DISCARD)
            assert kb.state == State.READY and not kb.trials and kb.unlocked == manual
            for choice in (1, firmware.ROLLBACK):
                kb.state = State.TESTING
                page.refresh()
                click()
                page.finish_decision(page.dialog.token, choice)
                assert isinstance(page.dialog, firmware.DfuUnlock)
                page.dialog.poll()
                assert kb.state == (State.READY if choice == 1 else State.BUSY)
                assert not kb.grant and kb.unlocked == manual
            kb.state, kb.receipt = State.TESTING, True
            page.refresh()
            click()
            page.finish_decision(page.dialog.token, 1)
            assert not page.dialog and kb.state == State.READY and kb.unlocked == manual
            kb.state = State.RECEIVED
            page.refresh()
            click()
            page.finish_decision(page.dialog.token, 1)
            assert kb.trials == 1 and kb.state == State.BUSY
            page.deactivate()

# A trial can disable its original upload channel, or both. Vial lock stays independent.
for flags, channel in ((TRIAL_MANAGEMENT, 0), (TRIAL_MANAGEMENT, 1),
                       (TRIAL_MANAGEMENT | USB_DFU, 1), (TRIAL_MANAGEMENT | BATTERY | BLE_DFU, 0)):
    kb = device.keyboard = DfuKeyboard()
    kb.config = kb.typing = channel
    kb.akt_profile = PROFILE._replace(flags=flags)
    kb.state = State.UNAVAILABLE
    page.rebuild(device)
    assert page.valid() == (flags != TRIAL_MANAGEMENT)
    assert page.lock_device(device)
    kb.state, kb.receipt = State.TRIAL_NO_POWER, True
    page.rebuild(device)
    assert page.valid()
    page.read_state()
    assert not page.ble.isEnabled() and not page.usb.isEnabled()
    if channel:
        assert "USB power" in page.ble_info.text() and not page.checks[3].passed
    kb.state = State.TESTING
    page.rebuild(device)
    state = page.read_state()
    assert page.ble.isEnabled() == bool(channel) and page.usb.isEnabled() != bool(channel)
    assert (page.usb if channel else page.ble).parentWidget().isHidden()
    assert not page.checks[-2].isHidden() and page.checks[-2].text() == "Trial confirmation"
    page.finish_trial(state, False)
    assert kb.state == State.UNAVAILABLE and "confirmed" in page.status.text()
    assert not kb.prepares and not page.ble.isEnabled() and not page.usb.isEnabled()
    page.rebuild(device)
    assert page.valid() == (flags != TRIAL_MANAGEMENT)
    kb.state = State.TESTING
    page.rebuild(device)
    page.finish_trial(page.read_state(), True)
    assert kb.state == State.BUSY and not kb.prepares
    page.deactivate()

# Native dialogs still enforce the exact statement and cancel the countdown.
kb = device.keyboard = DfuKeyboard()
kb.config = kb.typing = 1
page.rebuild(device)
page.refresh()
page.start_ble()
assert page.dialog.windowTitle() == "Unlock"
page.dialog.poll()
assert isinstance(page.dialog, firmware.UpgradeDialog)
check_step(page.dialog, 1)
page.dialog.warning.setText(firmware.UPLOAD_WARNING[:-1])
assert not page.dialog.proceed.isEnabled()
QTest.keyClick(page.dialog.warning, Qt.Key_Return)
assert not kb.prepares and page.dialog.isVisible()
page.dialog.warning.setText(firmware.UPLOAD_WARNING)
assert page.dialog.proceed.isEnabled()
QTest.keyClick(page.dialog.warning, Qt.Key_Enter)
assert kb.state == State.RECEIVING and kb.prepares == 1
kb.state = State.RECEIVED
page.refresh()
page.start_ble()
check_step(page.dialog, 3)
page.dialog.reject()
assert not kb.trials and kb.state == State.RECEIVED
kb.state = State.TESTING
page.refresh()
check_step(page.dialog, 4)
assert "deep sleep" in page.ble_info.text()
assert "deep sleep" in firmware.decision_content(page.displayed, page.version, False)["rollbackNote"]
assert "deep sleep" in firmware.REASONS[State.TRIAL_NO_POWER]
page.dialog.reject()
assert kb.state == State.TESTING
page.deactivate()
print("Dedicated unlock, cancellation, Replace/Discard, receipt fallback, restart and trial PASS")
