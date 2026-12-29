"""Run with the installed Python GUI on PYTHONPATH and Qt offscreen."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import QEvent, QPoint
from PyQt5.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QWidget
from editor import minimi_firmware as firmware
from main_window import MainWindow
from vial_device import VialKeyboard
from themes import palettes
from editor.minimi_protocol import MINIMI_VIAL_UID, FirmwareStatus as State

app = QApplication([])
host = QWidget()
page = firmware.FirmwareUpgrade()
host.setLayout(page)
host.resize(780, 600)
host.show()
app.processEvents()


def check_step(dialog, step):
    heading = dialog.findChild(QLabel, "dfuHeading")
    assert heading.text() == dialog.windowTitle()
    assert dialog.steps.accessibleName() == f"Step {step} of 4"
    assert dialog.steps.step == step
    assert dialog.steps.geometry().right() < heading.x()
    assert abs(dialog.steps.geometry().center().y() - heading.geometry().center().y()) <= 1


class Keyboard:
    keyboard_id = MINIMI_VIAL_UID
    dev = None
    layout, typing, config, state = State.UF2, 0, 0, State.READY
    resets = prepares = version_reads = trials = confirms = rollbacks = replacements = 0
    window = b"12345678"
    schema = 2
    seconds = 30
    bad_version = False
    unlocked = False
    loader = b"2.0.0-rc1"

    def get_unlock_status(self):
        return int(self.unlocked)

    def lock(self):
        self.unlocked = False
        if self.state in (State.RECEIVING, State.RECEIVED):
            self.state = State.READY

    def reset(self):
        assert self.unlocked
        self.resets += 1

    def usb_send(self, dev, request, retries=1):
        if request == b"\xfe\x08":
            assert retries == 1
            self.lock()
            return request.ljust(32, b"\0")
        if request == b"\xfe\x05":
            return bytes((self.unlocked, 0, 3, 3, 3, 6)) + b"\xff" * 26
        assert request[5] in (5, 7, 8, 9, 11, 12, 14, 15)
        if request[5] in (11, 12, 14, 15):
            assert self.schema >= 4 and request[8:] == self.window
            if request[5] == 11:
                assert self.state == State.RECEIVED and self.unlocked
                self.trials += 1
                self.unlocked = False
                self.state = State.TESTING
            elif request[5] == 15:
                assert self.schema >= 7 and self.state == State.RECEIVED and self.unlocked
                self.state = State.RECEIVING
                self.seconds = 180
                self.window = bytes([self.window[0] + 1]) * 8
                self.replacements += 1
            elif request[5] == 14:
                assert self.schema >= 6 and self.state == State.TESTING
                self.rollbacks += 1
                self.state = State.BUSY
            else:
                assert self.state == State.TESTING and not self.unlocked
                self.confirms += 1
                self.state = State.READY
        if request[5] == 8:
            assert self.unlocked
            self.prepares += 1
            self.state = State.RECEIVING if self.schema >= 4 else State.ARMED
        reply = bytearray(32)
        reply[:7] = request[:7]
        if request[5] == 5:
            reply[8:10] = bytes((25, 43))
            return reply
        if request[5] == 9:
            self.version_reads += 1
            version = b"0.1.0+42" if self.layout == State.MCUBOOT else b"123456abcd"
            if self.bad_version:
                version = b"invalid"
            reply[8:] = version.ljust(24, b"\0")
            return reply
        reply[8:15] = bytes((self.schema, self.layout, self.typing, self.config, self.state, self.seconds, self.unlocked))
        if self.layout == State.MCUBOOT:
            reply[15:24] = self.loader.ljust(9, b"\0")
        if self.state == State.RECEIVING or (self.schema >= 4 and self.state in (State.RECEIVED, State.TESTING)):
            reply[24:] = self.window
        return reply


keyboard = Keyboard()
device = VialKeyboard({"vendor_id": 0xA1CA, "product_id": 0x323E, "web_bluetooth": True})
device.keyboard = keyboard
page.rebuild(SimpleNamespace(keyboard=None))
assert not page.valid()
page.rebuild(device)
page.activate()
assert page.valid() and page.usb.isEnabled() and not page.ble.isEnabled()


def marks():
    return "".join(firmware.CHECK_MARKS[field.passed] for field in page.checks if not field.isHidden())


assert marks() == "✓✓✓✓×✓"
assert [field.text() for field in page.details] == [
    "MiniMi++", "UF2 layout (version unknown)", "Build 123456abcd", "USB", "USB"]
page.refresh()
assert keyboard.version_reads == 1 and not keyboard.resets and not keyboard.prepares

# Read back the device after a Security menu operation, including cancellation.
window = SimpleNamespace(autorefresh=SimpleNamespace(current_device=device), minimi_upgrade=page)
assert page.ble.parentWidget().title() == "BLE DFU"
assert page.checks[-2].text().endswith("Keyboard unlocked")
assert page.checks[-1].text().endswith("DFU transport ready")
with patch.object(keyboard, "usb_send", wraps=keyboard.usb_send) as send:
    with patch.object(firmware.Unlocker, "unlock", return_value=False):
        MainWindow.unlock_keyboard(window)
    assert marks()[-2:] == "×✓" and send.call_count == 1
    with patch.object(firmware.Unlocker, "unlock", side_effect=lambda kb: setattr(kb, "unlocked", True) or True):
        MainWindow.unlock_keyboard(window)
    assert marks()[-2:] == "✓✓" and send.call_count == 2
    assert "Security → Lock" in page.security_hint.text()
    MainWindow.lock_keyboard(window)
    assert marks()[-2:] == "×✓" and send.call_count == 5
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
    assert keyboard.unlocked and marks()[-2:] == "✓✓"
MainWindow.lock_keyboard(window)

# Delayed BLE notifications must not cause another write or authorize stale state.
with patch.object(keyboard, "usb_send", side_effect=[RuntimeError("timeout"),
                  keyboard.usb_send(None, bytes((8, 0, 77, 80, 7, 7, (page.protocol.sequence + 2) % 256)))]) as send:
    page.refresh()
    assert send.call_count == 2 and marks() == "✓✓✓✓×✓"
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
assert marks() == "✓✓✓✓×✓"
keyboard.schema = 1
page.refresh()
assert marks() == "✓×————" and not page.usb.isEnabled() and not page.ble.isEnabled()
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
keyboard.schema = 2
keyboard.bad_version = True
page.refresh()
assert marks() == "✓×————" and not page.usb.isEnabled()
keyboard.bad_version = False
page.refresh()
assert marks() == "✓✓✓✓×✓"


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
    assert page.check_info[-2].toolTip() == "Choose Security → Unlock and follow the on-screen instructions."


assert "follow the unlock prompt" in page.security_hint.text() and "Esc" not in page.security_hint.text()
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
    # A route change before the dialog is accepted must not reopen Unlock.
    keyboard.typing = 1
    page.start_usb()
    assert not page.usb.isEnabled() and unlock.call_count == 1
    keyboard.typing = 0
    page.refresh()
    unlock.return_value = True
    confirm_usb()
    assert not keyboard.resets
    keyboard.unlocked = True
    confirm_usb()
    assert keyboard.resets == 1 and marks() == "✓—————"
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
                assert marks()[3] == ("✓" if config == 0 or (layout == State.MCUBOOT and typing == config) else "—")
                # The mock reports READY even on split routes. Transport capability
                # depends on the Vial link, while the buttons still require a match.
                supported_link = (layout == State.UF2) == (config == 0)
                assert marks()[-1] == ("✓" if supported_link else "×")
                assert page.checks[-1].text().endswith("DFU transport ready")
                assert marks()[-2] == "✓"

    assert [field.text() for field in page.details] == [
        "MiniMi++", "MCUboot 2.0.0-rc1", "0.1.0+42", "BLE CH3", "BLE CH3"]
    assert "Security → Lock" in page.security_hint.text()
    assert "30 seconds" in page.ble_info.text() and "180 seconds" in page.ble_info.text()
    assert ".uf2" not in page.usb_info.text()
    keyboard.loader = b""
    page.refresh()
    assert not page.ble.isEnabled() and marks() == "✓✓✓✓✓×"
    assert page.details[1].text() == "MCUboot (unverified)"
    keyboard.loader = b"2.0.0-rc1"
    keyboard.state = State.NO_SERVICE
    page.refresh()
    assert not page.ble.isEnabled() and "service did not start" in page.ble_info.text()
    for state in (State.UNKNOWN_LOADER, State.SMALL_MTU, State.BUSY, State.NO_POWER, State.NO_PEER, State.TESTING):
        keyboard.state = state
        page.refresh()
        assert not page.ble.isEnabled() and page.ble_info.text()
        assert marks()[-1] == ("—" if state in (State.NO_POWER, State.TESTING) else "×")
    assert "rollback" in page.ble_info.text() and "Trial firmware running" in page.status.text()
    keyboard.state = State.READY
    keyboard.unlocked = False
    page.start_ble()
    assert not keyboard.prepares
    page.refresh()
    assert marks() == "✓✓✓✓×✓"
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
    assert "Locking" in page.security_hint.text() and marks() == "✓✓✓✓✓✓"
    keyboard.state = State.RECEIVING
    page.refresh()
    assert "SMP client" in page.ble_info.text()
    with patch.object(firmware, "WEB", True), patch.object(firmware, "vialglue", create=True) as glue:
        device.desc["web_bluetooth"] = False
        page.start_ble()
        assert not glue.dfu_upload.called
        assert marks()[-1] == "×" and "Web Bluetooth" in page.check_info[-1].toolTip()
        device.desc["web_bluetooth"] = True
        page.start_ble()
        assert "Bluetooth picker" in page.ble_info.text()
        glue.dfu_upload.assert_called_once_with("3132333435363738", "0.1.0+42", False)
        glue.dfu_prompt.assert_called_with("upload", 30, "", "")
        keyboard.state = State.ARMED
        page.refresh()
        glue.dfu_prompt.assert_called_with("arm", 30, "Left-Shift", "Right-Alt")
        keyboard.state = State.RECEIVED
        page.refresh()
        glue.dfu_prompt.assert_called_with("trial", 30, "Left-Shift", "Right-Alt")
        assert not page.ble.isEnabled()
        assert "Upload complete" in page.ble_info.text() and "Image received" in page.status.text()
        assert marks()[-1] == "✓" and not page.ble.isEnabled()
        for width in (440, 780):
            host.resize(width, 640)
            for _ in range(4):
                app.processEvents()
            for label in (page.usb_info, page.ble_info, page.security_hint):
                assert label.height() >= label.heightForWidth(label.width())
        keyboard.state = State.TESTING
        page.refresh()
        glue.dfu_prompt.assert_called_with("confirm", 30, "Left-Shift", "Right-Alt")
        assert "not required" in page.checks[-2].text()
        assert marks()[-1] == "—" and "transfer is complete" in page.check_info[-1].toolTip()
        assert "not required" in page.check_info[-2].toolTip()
        assert page.ble.text() == "Confirm on the keyboard" and not page.ble.isEnabled()
        keyboard.state = State.NO_PEER
        page.refresh()
        assert "0.1.0+42 confirmed" in page.status.text()
        page.refresh()
        assert "confirmed" in page.status.text()
        keyboard.typing = keyboard.config = 0
        keyboard.state = State.READY
        device.desc["web_bluetooth"] = False
        page.refresh()
        assert not page.usb.isEnabled()  # The +21 layout can only receive BLE updates.
        assert page.checks[3].text() == "Enough battery level" and page.checks[3].passed
        assert marks()[-1] == "×" and "over BLE" in page.check_info[-1].toolTip()
        keyboard.typing = keyboard.config = 1
        page.refresh()
        assert "requires external power" in page.check_info[3].toolTip()
        keyboard.schema = 3
        device.desc["web_bluetooth"] = True
        page.refresh()
        assert page.ble.isEnabled() and not page.timer.isActive()
        assert page.checks[3].text() == "Enough battery level" and page.checks[3].passed
        assert "50%" in page.check_info[3].toolTip()
        # A drop after the last standby read must block even the unlock prompt.
        unlock.reset_mock()
        keyboard.state = State.NO_POWER
        page.start_ble()
        unlock.assert_not_called()
        assert not page.ble.isEnabled() and keyboard.prepares == 1
        assert marks()[-2:] == "✓—" and "Security → Lock" in page.check_info[-2].toolTip()
        keyboard.unlocked = False
        page.refresh()
        assert marks()[-2:] == "×—" and "Security → Unlock" in page.check_info[-2].toolTip()
        keyboard.unlocked = True
        # A drop during Unlock must not arm DFU or erase the failed checklist.
        keyboard.state = State.READY
        unlock.side_effect = lambda _: setattr(keyboard, "state", State.NO_POWER) or True
        page.start_ble()
        unlock.side_effect = None
        assert keyboard.prepares == 1 and page.checks[3].passed is False
        assert page.timer.isActive()
        page.timer.timeout.emit()
        assert not page.timer.isActive()
        for state in (State.NO_POWER, State.TRIAL_NO_POWER):
            keyboard.state = state
            page.refresh()
            assert not page.ble.isEnabled() and not page.usb.isEnabled()
            assert "50%" in page.ble_info.text() and marks()[3] == "×" and marks()[-1] == "—"
            assert "50%" in page.check_info[3].toolTip() and "50%" not in page.connection_hint.text()
            assert page.timer.isActive()
            page.refresh()
            assert not page.timer.isActive()
        assert "rollback" in page.ble_info.text()
        # A real firmware reply can use NO_PEER for pinned Vial on a different channel.
        keyboard.typing = 2
        keyboard.state = State.NO_PEER
        page.refresh()
        assert marks()[2:4] == "×—" and marks()[-1] == "—" and not page.ble.isEnabled()
        keyboard.state = State.NO_SERVICE
        page.refresh()
        assert marks()[-1] == "×" and "service" in page.check_info[-1].toolTip()
        keyboard.typing = keyboard.config
        for state in (State.ARMED, State.RECEIVING, State.RECEIVED, State.TESTING):
            keyboard.state = state
            page.refresh()
            assert page.timer.isActive() and page.checks[3].passed is True
            page.timer.timeout.emit()
            assert page.timer.isActive()
        page.deactivate()
        assert not page.timer.isActive()
        page.activate()
        assert page.timer.isActive()
        device.desc["web_bluetooth"] = False
        keyboard.state = State.READY
        for typing in range(4):
            for config in range(4):
                keyboard.typing, keyboard.config = typing, config
                page.refresh()
                assert not page.checks[3].isHidden()
                assert "50%" in page.check_info[3].toolTip()
                assert marks()[-1] == ("✓" if config == 0 else "×")
                if config == 0:
                    assert marks()[3] == "✓"
                    assert all("50%" not in label.text() for label in (
                        page.checks[3], page.connection_hint, page.usb_info, page.ble_info))
                assert page.usb.isEnabled() == (typing == config == 0)
                assert not page.ble.isEnabled()
        keyboard.typing = keyboard.config = 0
        page.refresh()
        assert not page.timer.isActive()
        page.start_usb()
        assert page.timer.isActive()
        assert keyboard.prepares == 2 and keyboard.resets == 1
        assert "30 s to complete" in page.usb_info.text()
        keyboard.state = State.RECEIVING
        page.start_usb()
        glue.dfu_upload.assert_called_with("3132333435363738", "0.1.0+42", True)
        assert "via this USB" in page.usb_info.text() and not page.ble.isEnabled()
        for state in (State.RECEIVED, State.TESTING, State.BUSY, State.UNKNOWN_LOADER):
            keyboard.state = state
            page.refresh()
            assert not page.usb.isEnabled() and not page.ble.isEnabled()
        keyboard.state = State.NO_POWER
        page.refresh()
        assert not page.timer.isActive() and "50%" not in page.usb_info.text()
        assert marks()[3] == "✓" and not page.usb.isEnabled()
        assert keyboard.resets == 1
        page.deactivate()
        glue.dfu_prompt.assert_called_with("idle", 0, "", "")
        keyboard.schema = 5
        device.desc["web_bluetooth"] = True
        for ch in (0, 1):
            keyboard.typing = keyboard.config = ch
            keyboard.state = State.READY
            keyboard.unlocked = False
            keyboard.window = b"12345678"
            page.refresh()
            assert page.usb.text() == "Start USB DFU" and page.ble.text() == "Start BLE DFU"
            connection = "Bluetooth" if ch else "USB"
            assert page.connection_hint.text() == (
                f"Keep the {connection} connection to this computer active for the entire update.")
            guidance = page.ble_info if ch else page.usb_info
            assert "180" not in guidance.text()
            assert "restarts in 10 seconds" in guidance.text() and "Keep firmware" in guidance.text()
            keyboard.schema = 4
            page.refresh()
            assert "180 seconds to upload and request a restart" in guidance.text()
            assert "timer stops" not in guidance.text()
            keyboard.schema = 6
            page.refresh()
            assert page.usb.size() == page.ble.size() and page.usb.height() >= 32
            click = page.start_ble if ch else page.start_usb
            unlock.reset_mock()
            unlock.side_effect = lambda kb: setattr(kb, "unlocked", True) or True
            count = keyboard.prepares
            click()
            dialog = page.dialog
            assert dialog.isVisible() and "upload" in dialog.windowTitle()
            assert "180" not in guidance.text()
            assert not firmware.decision_content(page.displayed, page.version, False)["detail"]
            check_step(dialog, 1)
            warning_bottom = dialog.warning.geometry().bottom()
            assert dialog.cancel.y() - warning_bottom - 1 == 24
            assert dialog.proceed.x() < dialog.cancel.x()
            size = dialog.size()
            assert size.width() == 480 and size.height() == 376
            assert not dialog.proceed.isEnabled()
            for text in ("", firmware.UPLOAD_WARNING[:-1], firmware.UPLOAD_WARNING.lower()):
                dialog.warning.setText(text)
                dialog.proceed.click()
                assert keyboard.prepares == count and not dialog.proceed.isEnabled()
            dialog.reject()
            assert not keyboard.unlocked and keyboard.prepares == count
            assert page.displayed and not page.displayed.unlocked

            # If the keyboard refuses Prepare, the unlock must not outlive the prompt.
            click()
            page.dialog.warning.setText(firmware.UPLOAD_WARNING)
            with patch.object(page, "query", side_effect=[page.query("Firmware"), RuntimeError("timeout")]):
                page.dialog.proceed.click()
            assert not keyboard.unlocked and keyboard.prepares == count
            page.refresh()

            if ch:
                def lose_power(kb):
                    kb.unlocked = True
                    kb.state = State.NO_POWER
                    return True

                with patch.object(firmware.Unlocker, "unlock", side_effect=lose_power):
                    click()
                assert not keyboard.unlocked and not page.dialog
                assert not page.displayed.unlocked and page.displayed.state == State.NO_POWER
                keyboard.state = State.READY
                page.refresh()

            def authorize():
                click()
                page.dialog.warning.setText(firmware.UPLOAD_WARNING)
                page.dialog.proceed.click()
                assert keyboard.unlocked and keyboard.state == State.RECEIVING

            authorize()
            page.upload_event("ffffffffffffffff", "cancelled")
            assert keyboard.unlocked
            page.upload_event(keyboard.window.hex(), "cancelled")
            assert not keyboard.unlocked and not page.displayed.unlocked
            assert page.displayed.state == State.READY and not page.timer.isActive()

            # An expired or revoked window ends only its own temporary unlock.
            for end in (State.READY, State.NO_POWER):
                authorize()
                page.refresh()
                assert keyboard.unlocked
                keyboard.state = end
                page.refresh()
                assert not keyboard.unlocked and not page.displayed.unlocked
                keyboard.state = State.READY
                page.refresh()

            # A re-read with no time left during transfer and a cancelled restart
            # are both resumable. A failed poll is not a report of expiration.
            authorize()
            page.upload_event(keyboard.window.hex(), "started")
            page.upload_event(keyboard.window.hex(), "cancelled")
            assert keyboard.unlocked
            keyboard.seconds = 0
            page.refresh()
            with patch.object(page, "query", side_effect=RuntimeError("timeout")):
                page.refresh()
            assert keyboard.unlocked
            keyboard.seconds = 30
            keyboard.state = State.RECEIVED
            page.refresh()
            click()
            page.dialog.reject()
            assert keyboard.unlocked and not page.dialog
            keyboard.state = State.READY
            page.refresh()
            assert keyboard.unlocked
            page.lock_device(device)

            # The same physical keyboard may now belong to a different channel.
            authorize()
            keyboard.typing = keyboard.config = 2
            keyboard.state = State.READY
            page.refresh()
            assert keyboard.unlocked
            keyboard.typing = keyboard.config = ch
            keyboard.unlocked = False
            page.refresh()

            # A replacement window cannot inherit the previous one's cleanup.
            authorize()
            keyboard.window = b"abcdefgh"
            page.refresh()
            keyboard.state = State.READY
            keyboard.window = b"12345678"
            page.refresh()
            assert keyboard.unlocked
            authorize()
            page.upload_event(keyboard.window.hex(), "cancelled")
            assert keyboard.unlocked
            keyboard.state = State.READY
            page.refresh()
            assert keyboard.unlocked
            count = keyboard.prepares
            # A prior manual unlock belongs to the user, even when DFU is cancelled.
            keyboard.unlocked = True
            click()
            page.dialog.reject()
            assert keyboard.unlocked and keyboard.prepares == count
            click()
            assert not page.dialog.warning.text()
            page.dialog.warning.setText(firmware.UPLOAD_WARNING)
            keyboard.config = 2
            page.dialog.proceed.click()
            assert keyboard.prepares == count
            keyboard.config = ch
            page.refresh()
            click()
            page.dialog.warning.setText(firmware.UPLOAD_WARNING)
            page.dialog.proceed.click()
            assert keyboard.prepares == count + 1 and page.dialog is None
            glue.dfu_upload.assert_called_with("3132333435363738", "0.1.0+42", not ch)
            keyboard.seconds = 0
            page.refresh()
            assert not (page.ble if ch else page.usb).isEnabled()
            assert "45 seconds without progress" in guidance.text()
            glue.dfu_prompt.assert_called_with("upload_select", 0, "", "")
            keyboard.seconds = 30
            keyboard.state = State.RECEIVED
            # A status read alone or an acknowledgement for a stale upload never arms a restart.
            page.timer.timeout.emit()
            page.upload_event("ffffffffffffffff", "completed")
            assert not page.dialog and keyboard.trials == ch
            page.upload_event(keyboard.window.hex(), "completed")
            assert page.dialog and keyboard.trials == ch
            glue.dfu_prompt.assert_called_with("uploaded", 30, "", "")
            unlock.reset_mock()
            assert "Restart" in page.dialog.windowTitle() and not hasattr(page.dialog, "warning")
            assert page.dialog.size() == size
            check_step(page.dialog, 3)
            assert not hasattr(page.dialog, "replace")
            assert [slot.text() for slot in page.dialog.versions] == ["0.1.0+42", "—"]
            assert page.dialog.progress.value() == 0 and page.dialog.proceed.text() == "Restart\u200310 s"
            assert page.dialog.cancel.text() == "Cancel"
            restart_bar = page.dialog.progress.geometry()
            assert restart_bar.bottom() == warning_bottom
            assert page.dialog.cancel.y() - restart_bar.bottom() - 1 == 24
            restart_width = page.dialog.proceed.width()
            assert restart_width == page.dialog.proceed.sizeHint().width()
            assert page.dialog.proceed.x() < page.dialog.cancel.x()
            assert page.dialog.focusWidget() == page.dialog.cancel
            with patch.object(firmware, "monotonic", return_value=page.dialog.deadline - 5):
                page.dialog.countdown()
                assert page.dialog.progress.value() == 5000 and keyboard.trials == ch
                assert page.dialog.proceed.text() == "Restart\u20035 s"
                page.dialog.layout().activate()
                assert page.dialog.proceed.width() == restart_width
            page.dialog.reject()
            page.timer.timeout.emit()
            assert page.dialog is None
            click()
            keyboard.window = b"87654321"
            assert not page.dialog.auto_restart
            page.dialog.proceed.click()
            assert keyboard.trials == ch
            page.refresh()
            click()
            if ch:
                page.dialog.reject()
                page.last_prompt = None
                page.upload_event(keyboard.window.hex(), "completed")
                page.dialog.deadline = 0
                page.dialog.countdown()
            else:
                page.dialog.proceed.click()
            assert keyboard.trials == ch + 1 and not keyboard.unlocked and not page.timer.isActive()
            page.rebuild(device)
            page.activate()
            assert "Keep this firmware" in page.dialog.windowTitle() and not hasattr(page.dialog, "warning")
            assert page.dialog.size() == size
            check_step(page.dialog, 4)
            notes = page.dialog.findChildren(QLabel)
            confirm = next(label for label in notes if label.text().startswith("You can come back"))
            rollback = next(label for label in notes if label.text().startswith("Rollback restarts"))
            assert rollback.y() - confirm.geometry().bottom() - 1 >= 8
            assert [slot.text() for slot in page.dialog.versions] == ["—", "0.1.0+42"]
            for slot in page.dialog.versions:
                assert slot.alignment() == firmware.Qt.AlignCenter
                assert slot.font() == page.dialog.font()
                assert slot.height() >= slot.fontMetrics().height() + 16
                assert slot.palette().windowText().color() == page.dialog.palette().windowText().color()
            assert page.dialog.versions[0].width() == page.dialog.versions[1].width()
            assert page.dialog.progress.value() == 0 and page.dialog.cancel.text() == "Cancel\u200310 s"
            assert page.dialog.progress.geometry() == restart_bar
            assert page.dialog.proceed.text() == "Keep firmware"
            assert page.dialog.rollback.x() == page.dialog.layout().contentsMargins().left()
            assert page.dialog.rollback.x() < page.dialog.proceed.x() < page.dialog.cancel.x()
            assert keyboard.rollbacks == ch
            assert page.dialog.cancel.width() == page.dialog.cancel.sizeHint().width()
            assert page.dialog.proceed.x() < page.dialog.cancel.x()
            assert page.dialog.focusWidget() == page.dialog.cancel
            with patch.object(firmware, "monotonic", return_value=page.dialog.deadline - 3):
                page.dialog.countdown()
                assert page.dialog.progress.value() == 7000
            page.dialog.deadline = 0
            page.dialog.countdown()
            page.refresh()
            assert page.dialog is None
            assert keyboard.confirms == ch and keyboard.state == State.TESTING
            assert "confirm the update anytime before the next restart" in guidance.text()
            click()
            page.dialog.proceed.click()
            assert keyboard.confirms == ch + 1 and "confirmed" in page.status.text()
            assert "Continue DFU" not in guidance.text() and "180" not in guidance.text()
            assert not page.timer.isActive() and not keyboard.unlocked and not unlock.called

            # A trial running schema 5 has no remote rollback command.
            keyboard.state = State.TESTING
            keyboard.schema = 5
            page.rebuild(device)
            page.activate()
            assert not hasattr(page.dialog, "rollback")
            page.dialog.reject()
            keyboard.schema = 6
            page.refresh()
            click()
            keyboard.window = b"87654322"
            page.dialog.rollback.click()
            assert keyboard.rollbacks == ch and "conditions changed" in page.status.text()
            page.refresh()
            click()
            page.dialog.rollback.click()
            assert keyboard.rollbacks == ch + 1 and keyboard.confirms == ch + 1
            assert "Rollback requested" in page.status.text() and not page.timer.isActive()

            # A replacement can start from the countdown or from Continue DFU.
            keyboard.schema = 7
            keyboard.state = State.READY
            keyboard.seconds = 180
            trials = keyboard.trials
            for manual in (False, True):
                keyboard.unlocked = manual
                page.refresh()
                authorize()
                old = keyboard.window
                page.upload_event(old.hex(), "started")
                keyboard.state = State.RECEIVED
                page.upload_event(old.hex(), "completed")
                assert page.dialog.auto_restart
                if manual:
                    page.dialog.reject()
                    click()
                    assert not page.dialog.auto_restart
                dialog = page.dialog
                assert dialog.discard.x() == dialog.layout().contentsMargins().left()
                assert dialog.discard.x() < dialog.replace.x() < dialog.proceed.x() < dialog.cancel.x()
                assert dialog.focusWidget() == dialog.cancel
                dialog.replace.click()
                assert page.dialog is None and keyboard.window != old and keyboard.unlocked
                assert keyboard.state == State.RECEIVING and keyboard.seconds == 180
                glue.dfu_upload.assert_called_with(keyboard.window.hex(), "0.1.0+42", not ch)
                if not manual:
                    assert not dialog.timer.isActive()
                page.upload_event(old.hex(), "completed")
                assert not page.dialog and keyboard.trials == trials
                page.upload_event(keyboard.window.hex(), "cancelled")
                assert keyboard.unlocked == manual
                keyboard.state = State.READY

            keyboard.state = State.RECEIVED
            page.refresh()
            click()
            keyboard.window = b"changed!"
            page.dialog.replace.click()
            assert keyboard.replacements == 2 * (ch + 1)
            assert keyboard.trials == trials and "conditions changed" in page.status.text()

            # Discard uses the standard Vial lock even after a manual unlock.
            for schema in (5, 7):
                keyboard.schema = schema
                keyboard.unlocked = True
                keyboard.state = State.RECEIVED
                keyboard.window = bytes([schema]) * 8
                page.refresh()
                page.upload_event(keyboard.window.hex(), "completed")
                assert page.dialog.auto_restart
                assert hasattr(page.dialog, "replace") == (schema == 7)
                if schema == 7:
                    page.dialog.cancel.click()
                    assert keyboard.unlocked and keyboard.state == State.RECEIVED
                    click()
                    assert not page.dialog.auto_restart
                page.dialog.discard.click()
                assert page.dialog is None and not page.timer.isActive()
                assert not keyboard.unlocked and keyboard.state == State.READY
                assert page.completed_window is None and "Update discarded" in page.status.text()
                assert keyboard.trials == trials and keyboard.rollbacks == ch + 1
                page.refresh()
                assert not page.dialog and (page.ble if ch else page.usb).text().startswith("Start ")
            keyboard.state = State.RECEIVED
            keyboard.unlocked = True
            page.refresh()
            click()
            keyboard.window = b"newimage"
            page.dialog.discard.click()
            assert keyboard.unlocked and "conditions changed" in page.status.text()
            page.refresh()
            click()
            with patch.object(keyboard, "lock", side_effect=lambda: setattr(keyboard, "unlocked", False)):
                page.dialog.discard.click()
            assert "Could not verify" in page.status.text() and keyboard.trials == trials
            keyboard.schema = 6
    keyboard.layout = 0
    page.refresh()
    assert not page.usb.isEnabled() and not page.ble.isEnabled()
page.rebuild(SimpleNamespace(keyboard=None))
assert not page.valid() and all(field.text() == "—" for field in page.details)
page.deactivate()
assert not page.timer.isActive()
print("Firmware Upgrade tab, 48 routes, verified relock, DFU expiry, loader and transfer gates PASS")


class DfuKeyboard(Keyboard):
    """Schema 8 keeps the ordinary Vial lock separate from one DFU operation."""
    schema = 8
    layout = State.MCUBOOT
    token = bytes(range(1, 17))
    grant = pending = receipt = blocked = False
    remaining = 0

    def usb_send(self, dev, request, retries=1):
        if request[0] == 11:
            assert self.layout == State.UF2 and request[1:] == self.token and self.grant
            self.grant = False
            self.resets += 1
            return bytes([11]) + bytes(31)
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
        elif op == 15:
            assert data[:8] == self.window
            if data[8:] == b"\x01":
                assert self.state == State.RECEIVED
                self.state = State.RECEIVING
                self.window = b"nextfile"
            else:
                assert data[8:] == b"\x02"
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
            self.state = State.READY if op == 12 else State.BUSY
            return reply
        else:
            assert op in (7, 9)
        reply = super().usb_send(dev, request[:5] + b"\x07" + request[6:]) if op == 8 else super().usb_send(dev, request)
        if op != 9:
            reply[:7] = request[:7]
            reply[14] = self.grant or self.state in (State.RECEIVING, State.RECEIVED)
        return reply


with patch.object(firmware, "WEB", True), patch.object(firmware, "vialglue", create=True) as glue, \
        patch.object(firmware.Unlocker, "unlock", side_effect=AssertionError("Unexpected Vial unlock")), \
        patch.object(firmware, "DecisionDialog", firmware.WebUpgradeDialog):
    for channel in (0, 1):
        for manual in (False, True):
            kb = device.keyboard = DfuKeyboard()
            kb.typing = kb.config = channel
            kb.unlocked = manual
            page.rebuild(device)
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
            page.finish_decision(page.dialog.token, 1)
            assert kb.prepares == 1 and kb.state == State.RECEIVING
            old = kb.window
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
    kb = device.keyboard = DfuKeyboard()
    kb.layout = State.UF2
    device.dev = kb.dev = Mock()
    page.rebuild(device)
    page.refresh()
    assert not page.displayed.usb_signed and not page.displayed.trial_controls
    page.perform(True, reboot=True)
    page.dialog.poll()
    assert kb.resets == 1 and not kb.unlocked
    device.dev.close.assert_called_once()
    page.deactivate()
print("DFU-only unlock, cancellation, Replace/Discard, receipt fallback and UF2 PASS")
