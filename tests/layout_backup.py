"""Exercise both installed File flows and Vial's actual layout codec without a keyboard."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import QEvent, QTimer, Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QLabel, QMainWindow, QMessageBox
from akt_fixture import UID, PROFILE, identity, definition
from editor.keymap_editor import KeymapEditor
from editor import minimi_backup as backup
from editor import minimi_protocol as akt
from editor.minimi import MiniMiLighting
from editor.minimi_protocol import (
    AKT_HEADER, COMBO_FIELDS, COMBOS,
    DISCONNECT_INACTIVE, HOST, OPCODE, OPTIONS, POWER, REVISION, SWAP,
)
from keycodes.keycodes import recreate_keyboard_keycodes
from main_window import MainWindow
from protocol.keyboard_comm import Keyboard
from editor.minimi_firmware import ChecklistLabel, draw_check
from vial_device import VialKeyboard


QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
app = QApplication([])
# Qt may repaint another visible window when a dialog opens. Own each mock
# main window until its dialogs have closed, as the actual application does.
windows = []
DEFAULTS = bytes((2, 0, 0x51, 0x51, 0x51, 0x51, 15, 0x19, 0x29, 0x3d, 0x0d, 0, 0, 0, 15, 0x31, 30))
CUSTOM = bytes((0x53, 0, 0x83, 0x17, 0x51, 0x51, 30, 0x28, 0x04, 0x9e, 0x0d, 0, 0, 0, 188, 0xcf, 251))
LIGHTING = {128: [127], 129: [36], 130: [240], 131: [107, 178]}


class Board:
    def __init__(self):
        self.custom = CUSTOM
        self.preview = None
        self.unlocked = True
        self.pending = False
        self.chord = (3, 3, 3, 6)
        self.combos = bytes([36, 25, 30, 133, 19, 4, 8, 10, 1, 6, 3])
        self.rgb = deepcopy(LIGHTING)
        self.host = bytes((128, 128, 0x2e))
        self.revisions = {0: b"opt1", 5: b"cmb1"}
        self.writes = []
        self.calls = []
        self.reject = self.lost = None

    def send(self, dev, message, retries=1):
        self.calls.append(message)
        reply = bytearray(message.ljust(32, b"\0"))
        if message.startswith(AKT_HEADER):
            op = message[5]
            reply[7] = 0
            assert op in (0, 3, 5, 6, 19)
            read = 5 if op in (5, 6) else 0
            if not read:
                assert message[21] == akt.custom_crc(message)
                message = message[:21] + bytes(1) + message[22:]
            field, name = (COMBO_FIELDS, "combos") if read else (OPTIONS, "custom")
            if op in (3, 6):
                assert retries == 1 and len(message) == 32
                assert message[REVISION] == self.revisions[read]
                self.writes.append(name)
                if op == self.reject:
                    reply[7] = 2
                else:
                    setattr(self, name, bytes(message[field]))
                    if op == 3:
                        self.preview = None
                if op == self.lost:
                    raise OSError("Lost reply")
            elif op == self.reject:
                reply[7] = 1
            reply[field] = self.preview if op == 0 and self.preview is not None else getattr(self, name)
            reply[REVISION] = self.revisions[read]
            reply[HOST] = self.host
            if not read:
                reply[21] = akt.custom_crc(reply)
        elif message[:2] == bytes((254, 5)):
            return bytes((self.unlocked, self.pending, *self.chord)).ljust(32, bytes([255]))
        elif message[:2] == bytes((254, 6)):
            self.pending = True
        elif message[:2] == bytes((254, 7)):
            self.pending = False
            self.unlocked = True
            return bytes([1]).ljust(32, bytes(1))
        elif message[:2] == bytes((254, 8)):
            self.unlocked = self.pending = False
        elif message[0] == 8:
            field = message[1]
            reply[2:2 + len(self.rgb[field])] = self.rgb[field]
        elif message[0] == 7:
            field = message[1]
            self.writes.append(field)
            scale = {128: [100], 131: [359, 100]}.get(field, [255])
            self.rgb[field] = [v * s // 255 * 255 // s for v, s in zip(message[2:], scale)]
        elif message == b"\x09\xff":
            self.writes.append("flash")
            reply[1] = 0
        elif message[0] == 5:
            self.writes.append("keymap")
        elif message[:2] == b"\xfe\x0d":
            self.writes.append("dynamic")
        elif message[0] == 15:
            self.writes.append("macro")
        else:
            raise AssertionError(message)
        return bytes(reply)


def setup(profile=PROFILE):
    board = Board()
    kb = Keyboard(None, board.send)
    kb.keyboard_id, kb.akt_profile = UID, profile
    kb.vial_protocol, kb.via_protocol = 6, 9
    kb.layers = kb.rows = kb.cols = 1
    kb.layout = {(0, 0, 0): "KC_A"}
    kb.macro, kb.macro_count, kb.macro_memory = b"\0", 1, 1024
    kb.tap_dance_entries = kb.combo_entries = kb.key_override_entries = kb.alt_repeat_key_entries = []
    kb.tap_dance_count = kb.combo_count = kb.key_override_count = kb.alt_repeat_key_count = 0
    kb.settings, kb.supported_features = {}, []
    recreate_keyboard_keycodes(kb)
    device = SimpleNamespace(keyboard=kb)
    editor = SimpleNamespace(device=device, keyboard=kb, save_layout=kb.save_layout, refresh_layer_display=Mock())
    editor.restore_layout = lambda data: KeymapEditor.restore_layout(editor, data)
    window = QMainWindow()
    windows.append(window)
    window.keymap_editor = editor
    window.autorefresh = SimpleNamespace(current_device=device)
    window.combobox_devices = QComboBox(window)
    window.combobox_devices.addItems(["Current", "Other"])
    window.lock_ui, window.unlock_ui, window.rebuild, window.minimi = Mock(), Mock(), Mock(), Mock()
    def load(raw):
        MainWindow.on_layout_loaded(window, raw)
        dialog = getattr(window, "akt_restore", None)
        if dialog:
            if dialog.phase == "review":
                dialog.primary.click()
            assert dialog.phase == "select"
            dialog.primary.click()
            finish(dialog)
            app.sendPostedEvents(None, QEvent.DeferredDelete)
    window.on_layout_loaded = load
    return board, kb, window


def finish(dialog):
    for _ in range(10):
        if dialog.phase == "report":
            return
        assert dialog.timer.isActive()
        dialog.timer.stop()
        dialog.advance()
    raise AssertionError(dialog.phase)


def encode(data):
    return json.dumps(data).encode()


def snapshot(editor):
    plan = backup.BackupPlan(editor)
    for _ in plan.groups:
        raw = plan.read_next()
    assert raw
    return raw


def collect(window):
    MainWindow.on_layout_save(window)
    dialog = window.akt_backup
    for _ in range(4):
        if dialog.phase != "reading":
            break
        dialog.timer.stop()
        dialog.advance()
    assert dialog.phase != "reading"
    return dialog


def report(window):
    dialogs = [d for d in window.findChildren(QDialog, "aktRestoreReport") if d.isVisible()]
    assert len(dialogs) == 1 and not dialogs[0].isModal()
    return dialogs[0]


def check_unlock_indicator(dialog, expected):
    # Record only the marks. Keeping the QPainter alive past grab() can crash Qt.
    marks = []

    def record(painter, circle, passed, dark):
        marks.append(passed)
        draw_check(painter, circle, passed, dark)

    with patch("editor.minimi_firmware.draw_check", record):
        dialog.steps.grab()
    assert marks == [True, expected] + ([True] if dialog.steps.step == 4 else []), marks


def check_report(dialog):
    text = dialog.report_text
    assert text.startswith("Vial restore report\n") and text.endswith("\n")
    assert all(len(line) <= 80 and line == line.rstrip() for line in text.splitlines())
    entries = re.findall(r"^(.{20})(Applied|Skipped|Failed) +(-|\[\d+\])$", text, re.M)
    assert [name.strip() for name, _, _ in entries] == list(dialog.labels)
    statuses = [status for name, status, _ in entries if name.strip() not in ("Vial lock", "Refresh")]
    assert (f"{statuses.count('Applied')} applied, {statuses.count('Skipped')} skipped, "
            f"{statuses.count('Failed')} failed") in text
    assert ("Additional checks" in text) == (len(entries) != len(statuses))
    assert ("Reasons\n" in text) == ("[1]" in text)
    reasons = re.findall(r"^(\[\d+\]) (.+(?:\n +.+)*)$", text, re.M)
    assert [number for number, _ in reasons] == [f"[{i + 1}]" for i in range(len(reasons))]
    lookup = {number: " ".join(reason.split()) for number, reason in reasons}
    assert len(set(lookup.values())) == len(lookup)
    for name, status, number in entries:
        name = name.strip()
        assert status == dialog.details[name].text()
        assert (number == "-") == (status == "Applied")
        assert lookup.get(number, "") == dialog.info_icons[name].toolTip()
    if "\nNext steps\n" in text:
        actions = text.split("\nNext steps\n")[1].strip().removeprefix("- ").split("\n- ")
        assert len(actions) == len(set(actions))


def rows(window):
    dialog = report(window)
    assert dialog.cancel.text() == "Close" and dialog.download.isVisible()
    assert all(status.alignment() & Qt.AlignRight for status in dialog.details.values())
    assert list(dialog.labels) == list(dialog.plan.results)
    check_report(dialog)
    for name, value in dialog.plan.results.items():
        if value[0] is False or value == backup.INCOMPLETE:
            expected = False, "Failed"
        elif value == backup.APPLIED:
            expected = True, "Applied"
        else:
            expected = None, "Skipped"
        assert (dialog.labels[name].passed, dialog.details[name].text()) == expected
        assert not dialog.labels[name].pending and not dialog.labels[name].running
        assert dialog.info_icons[name].isHidden() == (value == backup.APPLIED)
        reason = dialog.info_icons[name].toolTip()
        assert bool(reason) == (value != backup.APPLIED)
    return dialog.plan.results


def hover_reason(dialog, name, reason):
    app.processEvents()
    icon = dialog.info_icons[name]
    assert icon.isEnabled() and icon.isVisible()
    QApplication.sendEvent(icon, QEvent(QEvent.Enter))
    tip = dialog.info_tip
    assert tip.isVisible() and reason in tip.text() == icon.accessibleDescription()
    assert dialog.rect().contains(tip.geometry())
    QApplication.sendEvent(icon, QEvent(QEvent.Leave))
    assert not tip.isVisible()


def message(window):
    return "\n".join(label.text() for label in report(window).findChildren(QLabel))


def exercise():
    board, kb, window = setup()
    native = kb.save_layout()
    raw = snapshot(window.keymap_editor)
    data = json.loads(raw)
    extra = data["akatech"]
    assert {k: v for k, v in data.items() if k != "akatech"} == json.loads(native)
    assert set(extra) == {"model", "version", "protocol", "custom", "mod_combos", "lighting"}
    assert extra["model"] == PROFILE.model and extra["version"] == 1 and extra["protocol"] == "AKT"
    assert extra["custom"]["layer_indicator_1_layer"] == 2
    assert extra["custom"]["layer_indicator_2_layer"] == 0
    assert extra["custom"]["layer_indicator_3_color"] == 14
    assert extra["custom"]["status_indicator_1_on"] == 8
    assert extra["custom"]["status_indicator_1_off"] == 3
    assert "status_indicator_3_source" not in extra["custom"]
    assert extra["custom"]["auto_swap"] == 0 and extra["custom"]["layer_3_output"] == 1
    assert extra["mod_combos"]["travel"] == {"enabled": False, "position": 5, "label": "5", "seconds": 10}
    assert len(board.calls) == 6 and not board.writes
    board.host = bytes(3)
    board.revisions = {0: b"new1", 5: b"new2"}
    assert raw == snapshot(window.keymap_editor)  # No host, pin, GUI state or revisions.
    combos = board.combos
    board.custom, board.combos = DEFAULTS, PROFILE.defaults
    board.rgb = {128: [0], 129: [0], 130: [1], 131: [0, 0]}
    kb.layout[0, 0, 0] = "KC_B"
    board.calls.clear()
    window.on_layout_loaded(raw)
    window.rebuild.assert_called_once()
    assert (board.custom, board.combos, board.rgb) == (CUSTOM, combos, LIGHTING)
    assert board.writes == ["keymap", "combos", 128, 131, 130, 129, "flash", "custom"]
    assert rows(window) == {"Keymap": backup.APPLIED, "Macros": backup.UNCHANGED,
                            "Tap Dance": backup.ABSENT, "Combos": backup.ABSENT,
                            "Mod Combos": backup.APPLIED, "Custom": backup.APPLIED, "Lighting": backup.APPLIED}
    assert len(board.calls) == 7 + len(board.writes) + 4  # preflight, writes, existing RGB verification
    window.unlock_ui.assert_called_once()
    assert not kb.restoring_akt_layout
    tick = Mock()
    QTimer.singleShot(0, tick)
    app.processEvents()
    tick.assert_called_once()
    assert report(window).isVisible() and len(board.calls) == 19
    dialog = report(window)
    text = dialog.report_text
    hover_reason(dialog, "Macros", "already match")
    assert "4 applied, 3 skipped, 0 failed" in text and "Unchanged" not in text
    assert "KC_A" not in text and "0x" not in text
    assert text.count("This backup has no data for this item.") == 1
    with TemporaryDirectory() as tmp, patch("editor.minimi_restore.QFileDialog.getSaveFileName") as picker:
        target = Path(tmp) / "report.txt"
        picker.return_value = ("", "")
        dialog.download.click()
        assert not target.exists()
        with patch.object(QMessageBox, "warning") as save_warning:
            original = Path(tmp) / "original.vil"
            original.write_bytes(raw)
            picker.return_value = (str(original), "")
            dialog.download.click()
            assert original.read_bytes() == raw and save_warning.called
            save_warning.reset_mock()
            picker.return_value = (str(Path(tmp) / "missing" / "report.txt"), "")
            dialog.download.click()
            assert save_warning.called
        picker.return_value = (str(target), "")
        dialog.download.click()
        assert target.read_bytes() == text.encode("utf-8")
    with patch.object(sys, "platform", "emscripten"), patch.dict(sys.modules, vialglue=Mock()) as modules:
        dialog.download.click()
        modules["vialglue"].save_restore_report.assert_called_once_with(text)
        modules["vialglue"].save_layout.assert_not_called()
    assert dialog.isVisible() and len(board.calls) == 19
    window.unlock_ui.assert_called_once()
    assert raw == snapshot(window.keymap_editor)
    board.writes.clear()
    board.calls.clear()
    window.on_layout_loaded(raw)
    assert board.writes == ["custom"]  # Save the requested snapshot, no RGB rewrite.
    assert report(window).heading.text() == "Results"
    assert "All settings are up to date" in report(window).hint.text()
    assert report(window).details["Tap Dance"].text() == "Skipped"
    assert rows(window)["Custom"] == backup.UNCHANGED
    report(window).cancel.click()
    app.sendPostedEvents(None, QEvent.DeferredDelete)
    assert not window.findChildren(QDialog) and len(board.calls) == 8
    assert not warning.called

    # A native section may update its cache before send fails. Never
    # infer success from that cache after failure, or run later sections.
    b, k, w = setup()
    k.tap_dance_count = k.combo_count = 1
    k.tap_dance_entries = [("KC_A",) * 4 + (300,)]
    k.combo_entries = [("KC_A",) * 5]
    k.macro = b"x\0"
    k.get_unlock_status = lambda: 1
    dynamic = deepcopy(data)
    dynamic["tap_dance"] = [["KC_B"] * 4 + [300]]
    dynamic["combo"] = [["KC_C"] * 5]
    w.on_layout_loaded(encode(dynamic))
    assert rows(w)["Macros"] == rows(w)["Tap Dance"] == rows(w)["Combos"] == backup.APPLIED
    dynamic["tap_dance"] *= 2
    w.on_layout_loaded(encode(dynamic))
    assert rows(w)["Tap Dance"] == backup.INCOMPLETE and rows(w)["Combos"] == backup.UNCHANGED
    assert "backup has 2 entries" in report(w).report_text
    hover_reason(report(w), "Tap Dance", "The backup has 2 entries. Only 1 slot is available.")
    assert "Only part" not in report(w).info_icons["Tap Dance"].toolTip()
    assert "1 failed" in report(w).report_text
    dynamic["combo"][0][1] = "KC_D"
    def fail_combo(dev, cmd, **kw):
        if cmd[0] == 254:
            raise OSError("timeout: PRIVATE_DRIVER_DATA")
        return b.send(dev, cmd, **kw)

    k.usb_send = fail_combo
    w.on_layout_loaded(encode(dynamic))
    assert rows(w)["Combos"][0] is False and "timed out" in message(w)
    assert "Stopped at Combos" in " ".join(report(w).report_text.split()) and "timed out" in report(w).report_text
    assert "PRIVATE_DRIVER_DATA" not in report(w).report_text
    assert "PRIVATE_DRIVER_DATA" not in message(w)
    hover_reason(report(w), "Combos", "The keyboard response timed out.")
    assert report(w).info_icons["Combos"].toolTip() == "The keyboard response timed out."
    assert "before retrying" in report(w).report_text
    assert "2 failed" in report(w).report_text  # Tap Dance was partial before Combos timed out.
    assert rows(w)["Custom"] == backup.PENDING and not k.restoring_akt_layout
    b, k, w = setup()
    w.rebuild.side_effect = OSError("offline")
    w.on_layout_loaded(raw)
    assert rows(w)["Refresh"][0] is False and "offline" not in message(w)
    hover_reason(report(w), "Refresh", "Vial could not refresh the keyboard settings.")
    assert "0 failed" in report(w).report_text and "Additional checks   1 failed" in report(w).report_text
    assert "Reconnect to check" in report(w).report_text
    w.on_layout_loaded(b"{}")
    assert not any(dialog.isVisible() for dialog in w.findChildren(QDialog))
    warning.reset_mock()

    # Neither an unverified keyboard nor a file can enable AKT requests.
    for profile in (None, PROFILE._replace(uid=1), PROFILE):
        b, k, w = setup(profile)
        k.sideload = profile is PROFILE
        with patch.object(sys, "platform", "emscripten"), patch.dict(sys.modules, vialglue=Mock()) as modules:
            MainWindow.on_layout_save(w)
            modules["vialglue"].save_layout.assert_called_once_with(native)
        assert not getattr(w, "akt_backup", None) and k.save_layout() == native
        w.on_layout_loaded(raw)
        assert not b.calls and w.rebuild.called and not w.findChildren(QDialog)
    for profile in (PROFILE._replace(flags=SWAP), PROFILE):
        b, k, w = setup(profile)
        w.on_layout_loaded(native)
        assert not b.calls and w.rebuild.called and rows(w)["Custom"] == backup.ABSENT
    for field, value in (("model", "S46r"), ("version", 2), ("uid", 33)):
        foreign = deepcopy(data)
        (foreign if field == "uid" else foreign["akatech"])[field] = value
        question.reset_mock()
        question.return_value = QMessageBox.No
        w.on_layout_loaded(encode(foreign))
        assert question.called and not b.calls
        question.return_value = QMessageBox.Yes
        w.keymap_editor.widget = Mock()
        w.keymap_editor.refresh_layer_display.reset_mock()
        w.on_layout_loaded(encode(foreign))
        assert rows(w)["Custom"] == backup.ABSENT
        assert not b.calls  # Opting into the standard layout cannot write AKT fields.
    for field, value in (("version", True), ("version", 0), ("model", None), ("protocol", "other")):
        invalid = deepcopy(data)
        invalid["akatech"][field] = value
        warning.reset_mock()
        w.on_layout_loaded(encode(invalid))
        assert warning.called and not b.calls
    b, k, w = setup()
    b.custom = DEFAULTS
    future = deepcopy(data)
    future["akatech"]["firmware"] = "99.1.0+901"
    future["akatech"]["custom"]["future_switch"] = {"value": 42}
    future["akatech"]["new_section"] = [1, 2, 3]
    w.on_layout_loaded(encode(future))
    assert b.custom == CUSTOM

    # Same-model partial backups, changed capabilities and future fields.
    b, k, w = setup(PROFILE._replace(flags=POWER | DISCONNECT_INACTIVE | COMBOS))
    b.custom, b.combos = DEFAULTS, PROFILE.defaults
    partial = deepcopy(data)
    opts = partial["akatech"]["custom"]
    del opts["sleep_minutes"]
    opts["next_option"] = 1
    partial["akatech"]["future"] = {"x": True}
    question.return_value = QMessageBox.No
    w.on_layout_loaded(encode(partial))
    assert not b.writes and not w.lock_ui.called and not w.findChildren(QDialog)
    question.return_value = QMessageBox.Yes
    w.on_layout_loaded(encode(partial))
    assert b.custom[:14] == DEFAULTS[:14] and b.custom[14:] == bytes([143, 0x31, 251])
    assert b.combos[2] == PROFILE.defaults[2] and b.combos[3:] == combos[3:]
    assert not any(command[1] >= 128 for command in b.calls)
    assert rows(w)["Lighting"] == backup.UNSUPPORTED
    assert rows(w)["Mod Combos"] == rows(w)["Custom"] == backup.INCOMPLETE
    assert "battery shortcut" in report(w).report_text and "independent Vial connection" in report(w).report_text
    hover_reason(report(w), "Custom", "Android-only disconnection requires OS detection.")
    assert "other options" in report(w).info_icons["Custom"].toolTip()
    assert "Layer indicator 3" in report(w).report_text
    assert "Unsupported Custom settings\n" in report(w).report_text
    assert "- Independent Vial connection\n" in report(w).report_text
    assert "Check which settings" not in report(w).info_icons["Custom"].toolTip()
    assert "Check which settings" in report(w).report_text
    assert "independent_vial" not in report(w).report_text and "next_option" not in report(w).report_text
    w.combobox_devices.setCurrentIndex(1)
    assert not any(dialog.isVisible() for dialog in w.findChildren(QDialog))
    reduced = json.loads(snapshot(w.keymap_editor))["akatech"]
    assert "lighting" not in reduced and "battery" not in reduced["mod_combos"]
    assert "independent_vial" not in reduced["custom"] and "layer_indicator_3_color" not in reduced["custom"]
    labels = list(PROFILE.keys)
    labels[36], labels[38] = labels[38], labels[36]
    b, k, w = setup(PROFILE._replace(keys=tuple(labels)))
    w.on_layout_loaded(raw)
    assert b.combos[0] == 38
    labels[38] = "Changed"
    b, k, w = setup(PROFILE._replace(keys=tuple(labels)))
    b.combos = PROFILE.defaults
    w.on_layout_loaded(raw)
    assert "combos" not in b.writes and b.combos == PROFILE.defaults
    assert rows(w)["Mod Combos"][0] == backup.PARTIAL and "physical keys" in report(w).report_text
    assert "physical keys" not in message(w)

    # Malformed supported data cannot reach even the native keymap writer.
    for section, key, value in (("custom", "status_indicator_1_source", 3), ("custom", "idle_code", 124),
                                ("custom", "auto_swap", True), ("lighting", "effect", 37),
                                ("lighting", "speed", -1), ("mod_combos", "travel", {}),
                                ("mod_combos", "sleep", extra["mod_combos"]["factory_reset"])):
        invalid = deepcopy(data)
        invalid["akatech"][section][key] = value
        b, k, w = setup()
        k.layout[0, 0, 0] = "KC_B"
        warning.reset_mock()
        w.on_layout_loaded(encode(invalid))
        assert warning.called and not b.writes and not w.lock_ui.called, (section, key)

    # Check every hardware level and repeated VIA conversions. Hue 358
    # has no exact SET representation. It maps to 359, then stays stable.
    for name, scale in (("brightness", 100), ("saturation", 100), ("hue", 359), ("speed", 255)):
        for level in range(scale + 1):
            value = level * 255 // scale
            wire, expected = backup.lighting_write(name, value)
            assert 0 <= wire <= 255 and expected == (wire * scale // 255) * 255 // scale
            assert abs(expected - value) <= (1 if name == "hue" else 0)
            assert backup.lighting_write(name, expected)[1] == expected
    b, k, w = setup()
    b.rgb[129] = [0]
    b.custom = DEFAULTS
    k.usb_send = lambda dev, cmd, **kw: cmd.ljust(32, b"\0") if cmd[0] == 9 else b.send(dev, cmd, **kw)
    warning.reset_mock()
    w.on_layout_loaded(raw)
    assert not warning.called and "lighting" in message(w) and b.writes == [129]
    assert rows(w)["Lighting"][0] is False and rows(w)["Custom"] == backup.PENDING
    hover_reason(report(w), "Lighting", "The keyboard did not confirm saving the lighting settings.")

    for fault in ("reject", "lost"):
        b, k, w = setup()
        b.custom, b.combos = DEFAULTS, PROFILE.defaults
        setattr(b, fault, OPCODE["ApplyCombos"])
        warning.reset_mock()
        w.on_layout_loaded(raw)
        assert b.writes == ["combos"] and b.custom == DEFAULTS and not warning.called
        assert rows(w)["Mod Combos"][0] is False and rows(w)["Custom"] == backup.PENDING
        w.unlock_ui.assert_called_once()
        assert not k.restoring_akt_layout
    b, k, w = setup()
    b.custom = CUSTOM
    removing_pin = deepcopy(data)
    removing_pin["akatech"]["custom"]["independent_vial"] = 0
    w.on_layout_loaded(encode(removing_pin))
    assert not w.rebuild.called and b.writes[-1] == "custom"
    assert not information.called and "Reconnect Vial on Bluetooth CH2" in message(w)
    assert "Reconnect Vial on Bluetooth CH2." in report(w).report_text
    assert b.calls[-1][5] == OPCODE["Save"]

    # Cancellation must happen before even the first ordinary key write.
    b, k, w = setup()
    k.macro = b"x\0"
    k.layout[0, 0, 0] = "KC_B"
    b.unlocked = False
    MainWindow.on_layout_loaded(w, raw)
    dialog = w.akt_restore
    assert dialog.phase == "review" and not b.writes
    dialog.primary.click()
    assert dialog.phase == "unlock" and b.pending
    dialog.cancel.click()
    assert not b.writes and not b.pending and not b.unlocked and w.akt_restore is None

    # The desktop must not truncate an existing backup when a read fails.
    b, k, w = setup()
    with TemporaryDirectory() as tmp:
        target = Path(tmp) / "test.vil"
        with patch("editor.minimi_restore.QFileDialog") as picker:
            picker.return_value.exec_.return_value = QDialog.Rejected
            picker.return_value.selectedFiles.return_value = [str(target)]
            save = collect(w)
            assert save.phase == "ready" and not target.exists()
            save.primary.click()
            assert save.phase == "ready" and not target.exists()
            picker.return_value.exec_.return_value = QDialog.Accepted
            picker.return_value.selectedFiles.return_value = [str(target) + ".bin"]
            save.primary.click()
            assert save.hint.text() == "Vial backups must be .vil files." and not Path(str(target) + ".bin").exists()
            picker.return_value.selectedFiles.return_value = [str(Path(tmp) / "missing" / "test.vil")]
            save.primary.click()
            assert save.hint.text() == "Vial could not save this backup file."
            picker.return_value.selectedFiles.return_value = [str(target)]
            save.primary.click()
            assert w.akt_backup is None and len(b.calls) == 6
            assert target.read_bytes() == raw
            assert save.phase == "complete" and save.hint.text() == "Backup saved."
            assert save.primary.isHidden() and save.cancel.text() == "Close"
            save.cancel.click()
        MainWindow.on_layout_load(w)
        dialog = w.akt_restore
        assert dialog.phase == "file" and not dialog.primary.isEnabled()
        assert dialog.steps.step == 1 and dialog.heading.text() == "File"
        with patch("editor.minimi_restore.QFileDialog.getOpenFileName", return_value=(str(target), "")):
            dialog.drop.choose.click()
        assert dialog.feedback.text() == "Ready to restore." and not b.writes
        dialog.primary.click()
        assert dialog.phase == "select" and not b.writes
        assert not dialog.plan.protected
        check_unlock_indicator(dialog, None)
        assert not dialog.choices["Tap Dance"].isEnabled() and dialog.details["Tap Dance"].text() == "Skipped"
        assert not dialog.download.isVisible()
        hover_reason(dialog, "Tap Dance", "no data")
        dialog.primary.click()
        assert not dialog.download.isVisible()
        assert dialog.details["Tap Dance"].text() == "Skipped"
        assert not dialog.labels["Tap Dance"].pending and dialog.info_icons["Tap Dance"].toolTip()
        check_unlock_indicator(dialog, None)
        finish(dialog)
        check_unlock_indicator(dialog, None)
        assert dialog.details["Tap Dance"].text() == "Skipped"
        w.rebuild.assert_called_once()
        k.usb_send = Mock(side_effect=OSError("unplugged"))
        save = collect(w)
        assert save.phase == "failed" and save.payload is None
        save.cancel.click()
        assert target.read_bytes() == raw
    with patch.object(sys, "platform", "emscripten"), patch.dict(sys.modules, vialglue=Mock()) as modules:
        save = collect(w)
        modules["vialglue"].save_layout.assert_not_called()
        k.usb_send = b.send
        save.primary.click()
        assert collect(w) is save and save.phase == "ready"
        save.primary.click()
        modules["vialglue"].save_layout.assert_called_once_with(raw, save.token)
        save.saved("download")
        assert save.hint.text() == "Backup download started." and save.phase == "complete"
        save.cancel.click()


def restore_reasons():
    from editor.minimi_restore import failure_details

    # Do not print API field names or unknown fields from the file.
    keys = [field for group in backup.CUSTOM_LABELS.values() for field in group]
    assert sorted(keys) == sorted(backup.OPTIONS_BY_NAME)
    _, _, source = setup()
    raw = snapshot(source.keymap_editor)
    data = json.loads(raw)
    data["akatech"]["custom"] = dict(independent_vial=1, layer_indicator_3_color=1, PRIVATE_BACKUP_FIELD=1)
    b, k, w = setup(PROFILE._replace(flags=POWER))
    w.on_layout_loaded(encode(data))
    assert rows(w)["Custom"] == backup.UNSUPPORTED and "custom" not in b.writes
    hover_reason(report(w), "Custom",
                 "This firmware does not support the independent Vial connection or layer indicator 3.")
    assert "PRIVATE_BACKUP_FIELD" not in report(w).report_text

    # An incomplete local buffer is not proof that the backup exceeded capacity.
    plan = backup.prepare_layout(k, raw)
    plan.native_section("Macros")
    k.macro = b"incomplete"
    plan.native_section(None)
    assert plan.results["Macros"] == backup.INCOMPLETE
    assert plan.explanation("Macros", backup.INCOMPLETE) == "The macro data is incomplete."

    # Verify each failure at its actual write or readback, with no extra attempts.
    for fault, reason in (
            ("update", "The keyboard did not acknowledge the lighting update."),
            ("read", "Vial could not read the lighting settings."),
            ("mismatch", "The saved lighting settings do not match the expected values.")):
        b, k, w = setup()
        b.rgb[129] = [0]

        def lighting_reply(dev, cmd, **kwargs):
            reply = b.send(dev, cmd, **kwargs)
            if fault == "update" and cmd[0] == 7:
                return bytes(32)
            if cmd[:2] == bytes((8, 129)) and "flash" in b.writes:
                return bytes(32) if fault == "read" else cmd.ljust(32, b"\0")
            return reply

        k.usb_send = lighting_reply
        w.on_layout_loaded(raw)
        assert rows(w)["Lighting"] == (False, reason)
        hover_reason(report(w), "Lighting", reason)
        assert b.writes == ([129] if fault == "update" else [129, "flash"])
        assert "Read the lighting settings again" in report(w).report_text

    b, k, w = setup()
    b.custom = DEFAULTS

    def flash_error(dev, cmd, **kwargs):
        if cmd.startswith(AKT_HEADER) and cmd[5] == OPCODE["Save"]:
            b.writes.append("flash failed")
            reply = bytearray((cmd[:7] + bytes((3,))).ljust(32, b"\0"))
            reply[21] = akt.custom_crc(reply)
            return bytes(reply)
        return b.send(dev, cmd, **kwargs)

    k.usb_send = flash_error
    w.on_layout_loaded(raw)
    assert b.writes == ["flash failed"] and b.custom == DEFAULTS
    hover_reason(report(w), "Custom", "The keyboard could not save this item to flash.")
    assert "already be saved" not in report(w).report_text and "not confirmed" not in report(w).report_text
    assert "before retrying" in report(w).report_text
    assert failure_details(OSError("failed to communicate with the device"))[0] == (
        "Vial could not communicate with the keyboard.")
    assert failure_details(akt.CustomDataError("PRIVATE_DRIVER_DATA")) == (
        "The Custom data failed validation.", "Read the keyboard settings again before retrying.")
    assert failure_details(OSError("PRIVATE_DRIVER_DATA"))[0] == "The restore failed for an unknown reason."
    print("AKT restore causes, Custom labels, macro integrity, lighting replies and flash errors PASS")


def indicator_changes():
    # Each bit belongs to at most one .vil field. Reset sections must partition the switch byte.
    owned = bytearray(len(CUSTOM))
    for name, (index, bits, _) in backup.OPTIONS_BY_NAME.items():
        assert bits and not (owned[index] & bits), name
        owned[index] |= bits
    full = PROFILE._replace(status_masks=(3, 12, 15, 12), layer_masks=(3, 12, 15, 3))
    assert owned == akt.custom_mask(full)
    # Invalid snapshots cannot enter a backup or become a partial restore baseline.
    for index, value in ((0, 0xf0), (2, 0x10), (1, 0x60), (5, 0x0f), (6, 31), (9, 0x41), (11, 1), (13, 1), (14, 0), (16, 124)):
        raw = bytearray(DEFAULTS)
        raw[index] = value
        for function, args in ((backup.export_custom, (full, raw)), (backup.import_custom, (full, {}, raw, set()))):
            try:
                function(*args)
            except akt.CustomDataError:
                pass
            else:
                raise AssertionError((function, index, value))
    assert owned[:7] == bytes([0xff] * 7) and not any(owned[11:14])
    assert owned[7:11] == bytes((0x3f, 0x3f, 0xbf, 0x3f))
    switches = 0
    for section, (_, bits) in akt.SECTION_FIELDS.items():
        assert not (switches & bits), section
        switches |= bits
    assert switches == owned[akt.SWITCHES] == 0xff

    # Deliberately vary every visible byte, including the overlay bit in a hidden row.
    values = bytearray(CUSTOM)
    values[1], values[4], values[5] = 0x24, 0xac, 0x6b
    values[10] = 0x35
    profiles = []
    for layers, status_count in product(range(5), repeat=2):
        flags = PROFILE.flags
        if not layers:
            flags &= ~akt.LAYER_INDICATORS
        if not status_count:
            flags &= ~akt.STATUS_INDICATORS
        desc = definition(flags)
        desc["akatech"]["indicators"] = dict(pixels=4, status=[3, 12, 15, 12][:status_count], layers=[3, 15, 12, 3][:layers])
        profile = akt.parse_profile(identity(flags=flags), desc)
        assert profile
        exported = backup.export_custom(profile, values)
        assert ("layer_3_output" in exported) == bool(layers)
        assert ("hold_status_indicators_on_layer" in exported) == bool(layers and status_count)
        for row in range(1, 5):
            for field in ("layer", "color"):
                assert (f"layer_indicator_{row}_{field}" in exported) == (row <= layers)
            for field in ("source", "off", "on"):
                assert (f"status_indicator_{row}_{field}" in exported) == (row <= status_count)
        profiles.append((profile, exported))
    for (src, exported), (dst, _) in product(profiles, repeat=2):
        restored = backup.import_custom(dst, exported, DEFAULTS, set())
        layers = min(src.layer_indicator_count, dst.layer_indicator_count)
        status_count = min(src.status_indicator_count, dst.status_indicator_count)
        for i in range(4):
            expected = values if i < status_count else DEFAULTS
            bits = 0xf0 if i % 2 else 0x0f
            assert restored[i//2] & bits == expected[i//2] & bits
            assert restored[2+i] == expected[2+i]
            if i < status_count:
                assert exported[f"status_indicator_{i+1}_source"] == (4, 16, 8, 2)[i]
        assert restored[11:14] == bytes(3)
        for i in range(4):
            assert restored[7+i] & 0x3f == (values if i < layers else DEFAULTS)[7+i] & 0x3f
        assert bool(restored[9] & 0x80) == bool(layers)
        assert restored[6] == (30 if status_count else 15)
        assert restored[15] & 0xc0 == (0xc0 if layers and status_count else 0x40 if status_count else 0)
    # A partial source restore owns just one nibble, even for a repeated watch target.
    for row, source, first in ((1, 16, 0x55), (2, 4, 0x33)):
        restored = backup.import_custom(PROFILE, {f"status_indicator_{row}_source": source}, CUSTOM, set())
        assert restored == bytes([first]) + CUSTOM[1:]
    for row, source, second in ((3, 1, 0x21), (4, 4, 0x34)):
        restored = backup.import_custom(full, {f"status_indicator_{row}_source": source}, values, set())
        assert restored == values[:1] + bytes([second]) + values[2:]
    for flags in range(256):
        current = bytearray(DEFAULTS)
        current[15] = flags
        exported = backup.export_custom(PROFILE, current)
        for name, bit in (("auto_usb", 1), ("independent_vial", 2), ("disconnect_inactive", 4),
                          ("android_only", 8), ("hide_status_indicators", 64), ("hold_status_indicators_on_layer", 128),
                          ("auto_swap", 16), ("hide_status_indicators_on_apple", 32)):
            assert exported[name] == bool(flags & bit)
            changed = backup.import_custom(PROFILE, {name: 1 - exported[name]}, current, set())
            assert changed[15] == flags ^ bit
    for key, value in (("layer_indicator_1_layer", 4), ("layer_indicator_2_color", 15),
                       ("status_indicator_1_source", 3), ("status_indicator_2_on", 0),
                       ("status_indicator_4_source", 32), ("status_indicator_4_off", 15)):
        try:
            backup.import_custom(full, {key: value}, DEFAULTS, set())
        except backup.BackupError:
            continue
        raise AssertionError(key)
    print("625 indicator layout transitions, per-row restores and malformed fields PASS")


def feature_changes():
    # Both directions, including restoring onto a build with more features
    # than the backup. Hidden fields share bytes with visible controls.
    variants = []
    for rgb, battery, host, separate, disconnect in product((False, True), repeat=5):
        flags = akt.SWAP | akt.COMBOS | akt.POWER | akt.CONNECTIVITY | akt.TRIAL_MANAGEMENT
        if rgb:
            flags |= akt.RGB | akt.LAYER_INDICATORS | akt.STATUS_INDICATORS | akt.OUTPUT_INDICATORS
        if battery:
            flags |= akt.BATTERY | akt.BLE_DFU
        if host:
            flags |= akt.OS_DETECTION
        if separate:
            flags |= akt.CHANNEL_SEPARATION
        if disconnect:
            flags |= akt.DISCONNECT_INACTIVE
        profile = akt.parse_profile(identity(flags=flags), definition(flags))
        b, k, w = setup(profile)
        if not host:
            form = bytearray(CUSTOM)
            form[15] &= ~akt.ANDROID_ONLY
            b.custom = bytes(form)
        variants.append((profile, snapshot(w.keymap_editor)))
    for target, _ in variants:
        b, k, w = setup(target)
        for source, raw in variants:
            b.custom, b.combos = DEFAULTS, target.defaults
            b.calls.clear()
            b.rgb = {128: [0], 129: [0], 130: [1], 131: [0, 0]}
            w.on_layout_loaded(raw)
            results = rows(w)
            assert all(state is not False for state, _ in results.values())
            assert not w.minimi.end_connection.called
            common = target.flags & source.flags
            expected = bytearray(akt.merge_options(DEFAULTS, CUSTOM, akt.custom_mask(target._replace(flags=common))))
            if source.flags & akt.OS_DETECTION and not target.flags & akt.OS_DETECTION:
                expected[15] &= ~akt.DISCONNECT_ENABLED  # No Android-only → all hosts.
            assert b.custom == expected, (source.flags, target.flags)
            assert (b.rgb == LIGHTING) == bool(common & akt.RGB)
            assert all(cmd.startswith(AKT_HEADER) for cmd in b.calls) == (not (common & akt.RGB))
            if not common & akt.BATTERY:
                assert b.combos[2] == target.defaults[2]
            assert not any(result == backup.PENDING for result in results.values())
    print("1,024 AKT v1 feature transitions, partial backups and shared flags PASS")


def preview_settings():
    b, k, w = setup()
    b.custom = DEFAULTS
    preview = DEFAULTS[:15] + bytes((0x33, 60))
    b.preview = preview
    raw = snapshot(w.keymap_editor)
    data = json.loads(raw)
    values = data["akatech"]["custom"]
    assert values["idle_code"] == 30 and values["independent_vial"] == 0
    assert b.preview == preview and not b.writes
    assert [cmd[5] for cmd in b.calls if cmd.startswith(AKT_HEADER)] == [19, 5]

    # Preserve omitted saved settings, but detect a pin release from live state.
    data["akatech"]["custom"] = {"auto_usb": 0}
    w.on_layout_loaded(encode(data))
    assert b.custom == DEFAULTS[:15] + bytes((0x30, 30)) and b.preview is None
    assert b.writes == ["custom"] and b.calls[-1][5] == OPCODE["Save"]
    assert "Reconnect Vial on Bluetooth CH2" in message(w) and not w.rebuild.called

    # Saving the same value as a preview still changes the stored profile.
    b, k, w = setup()
    b.preview = DEFAULTS
    w.on_layout_loaded(raw)
    assert b.custom == DEFAULTS and rows(w)["Custom"] == backup.APPLIED

    b, k, w = setup()
    k.layout[0, 0, 0] = "KC_B"
    def changed(dev, cmd, **kwargs):
        reply = b.send(dev, cmd, **kwargs)
        if cmd.startswith(AKT_HEADER) and cmd[5] == 19:
            b.revisions[0] = b"opt2"
        return reply

    k.usb_send = changed
    warning.reset_mock()
    w.on_layout_loaded(raw)
    assert warning.called and not b.writes and not w.lock_ui.called
    assert "Custom settings changed while Vial was checking the backup." in warning.call_args.args[2]

    b, k, w = setup()
    b.reject = 19
    warning.reset_mock()
    save = collect(w)
    assert save.phase == "failed" and not warning.called
    assert save.hint.isHidden() and not save.hint.text()
    hover_reason(save, "Custom", "The keyboard rejected the request for saved Custom settings.")
    save.cancel.click()
    warning.reset_mock()
    w.on_layout_loaded(raw)
    assert warning.called and not b.writes and all(cmd[5] == 19 for cmd in b.calls)
    print("AKT saved settings, live pin release and conflicting preview revisions PASS")


def backup_dialog():
    from editor.minimi_restore import save_event

    def check_feedback_position(dialog):
        app.processEvents()
        bottom = dialog.body.geometry().bottom()
        gap = dialog.layout().spacing()
        if "Custom" in dialog.labels:
            notice = next(label for label in dialog.findChildren(QLabel) if label.text().startswith("Unsaved Custom"))
            assert notice.y() - bottom - 1 == gap
            bottom = notice.geometry().bottom()
        assert dialog.hint.y() - bottom - 1 == gap
        assert dialog.progress.isHidden() and dialog.hint.geometry().bottom() < dialog.cancel.y()

    # The keyboard stays locked. Cancel between reads leaves the file picker untouched.
    b, k, w = setup()
    b.unlocked = False
    MainWindow.on_layout_save(w)
    d = w.akt_backup
    assert d.isModal() and d.isVisible() and d.steps.accessibleName() == "Step 1 of 2"
    assert d.heading.text() == "Read"
    assert d.hint.isHidden() and not d.hint.text()
    assert not d.primary.isEnabled() and d.cancel.text() == "Cancel" and not b.calls
    assert d.labels["Keymap"].running and d.labels["Custom"].pending
    MainWindow.on_layout_save(w)
    MainWindow.on_layout_load(w)
    assert w.akt_backup is d and not getattr(w, "akt_restore", None)
    w.lock_ui.assert_called_once()
    d.timer.stop()
    d.advance()
    assert d.labels["Keymap"].passed and d.details["Custom"].text() == "Reading"
    assert d.progress.value() == 2 and d.progress.maximum() == 5
    d.cancel.click()
    d.advance()
    assert not b.calls and w.akt_backup is None and d.plan is None
    w.unlock_ui.assert_called_once()

    # A close delivered from inside a HID read must not release the keyboard
    # until that call returns, or continue with the next group.
    def cancel_read(dev, cmd, **kwargs):
        w.akt_backup.reject()
        assert w.akt_backup is not None and w.unlock_ui.call_count == 1
        return b.send(dev, cmd, **kwargs)

    with patch.object(k, "usb_send", side_effect=cancel_read):
        assert collect(w).phase == "closed"
    assert w.akt_backup is None and len(b.calls) == 1 and w.unlock_ui.call_count == 2
    b.calls.clear()

    with patch.object(sys, "platform", "emscripten"), patch.dict(sys.modules, vialglue=Mock()) as modules:
        bridge = modules["vialglue"].save_layout
        d = collect(w)
        assert list(d.labels) == ["Keymap", "Macros", "Custom", "Mod Combos", "Lighting"]
        assert all(label.passed and d.details[name].text() == "Ready" for name, label in d.labels.items())
        assert d.steps.accessibleName() == "Step 2 of 2" and d.heading.text() == "Save"
        assert d.hint.isHidden() and not d.hint.text() and d.primary.text() == "Save"
        app.processEvents()
        positions = [label.parentWidget().y() for label in d.labels.values()]
        assert d.payload and not b.writes and len(b.calls) == 6 and not b.unlocked
        bridge.assert_not_called()
        raw = d.payload
        for count, result in enumerate(("cancel", "extension", "error", "cancel", "saved"), 1):
            d.primary.click()
            token = d.token
            bridge.assert_called_with(raw, token)
            d.primary.click()
            save_event(w, token - 1, "saved")
            assert d.phase == "saving" and not d.cancel.isEnabled() and bridge.call_count == count
            assert d.hint.isVisible() and d.hint.text() == "Saving the backup…"
            save_event(w, token, result)
            if result != "saved":
                assert d.phase == "ready" and d.cancel.isEnabled() and d.primary.isEnabled()
                app.processEvents()
                assert positions == [label.parentWidget().y() for label in d.labels.values()]
                if result == "cancel":
                    assert d.hint.isHidden() and not d.hint.text()
                else:
                    assert d.hint.isVisible() and d.hint.text()
                    check_feedback_position(d)
        assert w.akt_backup is None and d.payload is None and len(b.calls) == 6
        assert d.isVisible() and d.phase == "complete" and d.hint.text() == "Backup saved."
        assert d.primary.isHidden() and d.cancel.text() == "Close" and d.cancel.isEnabled()
        check_feedback_position(d)
        assert positions == [label.parentWidget().y() for label in d.labels.values()]
        save_event(w, token, "error")
        assert d.hint.text() == "Backup saved."
        d.cancel.click()
        assert not b.writes and not b.unlocked and w.unlock_ui.call_count == 3
        d = collect(w)
        w.autorefresh.current_device = None
        d.primary.click()
        assert d.phase == "unavailable" and not d.payload and d.primary.isHidden()
        assert d.cancel.text() == "Close" and bridge.call_count == 5
        assert d.hint.text() == "The keyboard disconnected." and d.hint.isVisible()
        check_feedback_position(d)
        d.cancel.click()

    # Hidden sections make no requests. A verified AKT device without any
    # additional backup fields can still save a plain Vial layout.
    for flags in (SWAP, POWER, PROFILE.flags & ~akt.RGB):
        b, k, w = setup(PROFILE._replace(flags=flags))
        d = collect(w)
        assert "Lighting" not in d.labels and all(c.startswith(AKT_HEADER) for c in b.calls)
        assert ("Custom" in d.labels) == bool(flags & akt.CUSTOM)
        if flags == SWAP:
            assert d.payload == k.save_layout() and not b.calls
            d.ready("error")
            check_feedback_position(d)
        d.cancel.click()
    print("AKT backup checklist, read-only snapshot, picker retries, capability and device isolation PASS")


def backup_errors():
    b, k, w = setup()
    editor = w.keymap_editor
    for error, expected in (
            (TimeoutError("PRIVATE_DRIVER_DATA"), "The keyboard response timed out."),
            (OSError("failed to communicate with the device /private"), "Vial could not communicate with the keyboard."),
            (akt.CustomDataError("PRIVATE_DRIVER_DATA"), "The Custom data failed validation."),
            (ValueError("No reply. PRIVATE_DRIVER_DATA"), "No valid reply from the keyboard."),
            (ValueError("Settings changed elsewhere."), "The keyboard settings changed during backup."),
            (ValueError("Flash write failed."), "Vial could not read the keyboard settings."),
            (OSError("PRIVATE_DRIVER_DATA"), "Vial could not create the backup.")):
        warning.reset_mock()
        with patch.object(k, "usb_send", side_effect=error):
            save = collect(w)
        assert save.phase == "failed" and save.payload is None
        assert save.primary.text() == "Retry" and not warning.called
        assert save.details["Custom"].text() == "Failed" and "PRIVATE" not in save.hint.text()
        hover_reason(save, "Custom", expected)
        save.cancel.click()
    with patch.object(editor.device, "keyboard", SimpleNamespace(akt_profile=PROFILE, keyboard_id=UID)):
        save = collect(w)
        assert save.phase == "unavailable" and save.hint.text() == "The selected keyboard changed."
        save.cancel.click()
    with patch.dict(b.rgb, {129: [42]}):
        save = collect(w)
        assert save.phase == "failed" and save.details["Lighting"].text() == "Failed"
        hover_reason(save, "Lighting", "The keyboard reported an invalid lighting effect.")
    save.primary.click()
    assert collect(w) is save and save.phase == "ready"
    assert all(icon.isHidden() and not icon.toolTip() for icon in save.info_icons.values())
    save.cancel.click()
    assert not b.writes and snapshot(editor)
    print("AKT backup errors, device changes, safe messages and retry PASS")


def conflicts():
    b, k, w = setup(PROFILE._replace(flags=PROFILE.flags & ~(akt.BATTERY | akt.BLE_DFU)))
    b.combos = bytes([36, 25, 158, 30, 19, 4, 8, 10, 1, 6, 3])
    raw = snapshot(w.keymap_editor)
    b, k, w = setup()
    b.custom, b.combos = DEFAULTS, PROFILE.defaults
    question.return_value = QMessageBox.No
    w.on_layout_loaded(raw)
    assert not b.writes and "battery shortcut conflict" in question.call_args.args[2]
    question.return_value = QMessageBox.Yes
    w.on_layout_loaded(raw)
    hover_reason(report(w), "Mod Combos", "A binding conflicts with the battery shortcut.")
    assert b.combos == PROFILE.defaults and b.custom == CUSTOM

    # Removing TD_USB_BLE moves TD_BT_CLR to its old slot. Never silently
    # assign a destructive action to the old transport key.
    b, k, w = setup()
    k.cols = 2
    names = [f"base_{i}" for i in range(11)] + ["TD_USB_BLE", "TD_BT_CLR"]
    k.custom_keycodes = [{"name": name} for name in names]
    recreate_keyboard_keycodes(k)
    k.layout = {(0, 0, 0): "USER11", (0, 0, 1): "USER12"}
    data = json.loads(snapshot(w.keymap_editor))
    assert data["akatech"]["user_keys"] == names
    data["macro"] = [[["tap", "USER11"]]]
    data["combo"] = [["KC_A", "KC_B", "KC_NO", "KC_NO", "USER11"]]
    data["tap_dance"] = [["USER11", "KC_NO", "KC_NO", "KC_NO", 300]]
    k.custom_keycodes.pop(11)
    recreate_keyboard_keycodes(k)
    k.layout = {(0, 0, 0): "KC_A", (0, 0, 1): "KC_B"}
    w.on_layout_loaded(encode(data))
    assert k.layout == {(0, 0, 0): "KC_A", (0, 0, 1): "USER11"}
    assert b.writes == ["keymap", "custom"]
    assert all(rows(w)[name][0] == backup.PARTIAL for name in ("Keymap", "Macros", "Combos", "Tap Dance"))
    hover_reason(report(w), "Keymap", "Some User keys could not be matched.")
    hover_reason(report(w), "Macros", "A required User key could not be matched on this keyboard.")
    assert report(w).report_text.count("each affected group unchanged") == 1
    data["macro"] = [[["text", "USER11"]]]
    k.get_unlock_status = lambda: 1
    w.on_layout_loaded(encode(data))
    assert k.macro == b"USER11\0" and rows(w)["Macros"] == backup.APPLIED
    print("AKT battery shortcut conflict, User key remapping and missing presets PASS")


def user_key_metadata():
    def keyboard(names):
        b, k, w = setup()
        k.custom_keycodes = [{"name": name} for name in names]
        recreate_keyboard_keycodes(k)
        k.encoder_count = 1
        k.encoder_layout = {(0, 0, 0): "KC_B", (0, 0, 1): "KC_C"}
        return b, k, w

    # The same slot can be harmless on one build and destructive on another.
    names = ["TD_USB_BLE", "TD_BT_CLR"]
    missing = object()
    for source in (None, [], names[:1], ["", ""], ["TD_BT_CLR"] * 2, ["A", "UNKNOWN"], missing):
        b, k, w = keyboard(names)
        data = json.loads(snapshot(w.keymap_editor))
        if source is missing:
            del data["akatech"]["user_keys"]
        else:
            data["akatech"]["user_keys"] = source
        data["layout"][0][0][0] = "USER01"
        data["encoder_layout"][0][0][0] = "USER01"
        data["macro"] = [[["down", "KC_A", "USER01"], ["up", "USER01", "KC_A"]]]
        data["tap_dance"] = [["USER01", "KC_NO", "KC_NO", "KC_NO", 300]]
        data["combo"] = [["KC_A", "KC_B", "KC_NO", "KC_NO", "USER01"]]
        b.custom = DEFAULTS
        question.reset_mock()
        question.return_value = QMessageBox.No
        w.on_layout_loaded(encode(data))
        assert question.called and not b.writes and not w.lock_ui.called, source
        assert question.call_args.args[-1] == QMessageBox.No
        question.return_value = QMessageBox.Yes
        w.on_layout_loaded(encode(data))
        assert k.layout[0, 0, 0] == "KC_A" and k.encoder_layout[0, 0, 0] == "KC_B"
        assert b.writes == ["custom"] and b.custom == CUSTOM
        assert all(rows(w)[name][0] == backup.PARTIAL for name in ("Keymap", "Macros", "Tap Dance", "Combos"))

    # Equal name lists do not prove that all referenced slots exist or are unique.
    for target, key in ((names, "USER02"), (names, "USER63"), (names, 0x7e02),
                        (names, "0x7e02"), (["A", "A"], "USER01"), (["A", ""], "USER01")):
        b, k, w = keyboard(target)
        data = json.loads(snapshot(w.keymap_editor))
        data["layout"][0][0][0] = key
        w.on_layout_loaded(encode(data))
        assert rows(w)["Keymap"][0] == backup.PARTIAL and k.layout[0, 0, 0] == "KC_A", key

    # Translate by name, even for raw keycodes accepted by Vial. A delay is not a key.
    b, k, w = keyboard(names)
    data = json.loads(snapshot(w.keymap_editor))
    data["akatech"]["user_keys"] = names[::-1]
    data["layout"][0][0][0] = "USER01"
    data["tap_dance"] = [[0x7e00, "0x7e01", "USER00", "TD_USB_BLE", 0x7e00]]
    k.tap_dance_count = 1
    k.tap_dance_entries = [("KC_A",) * 4 + (300,)]
    question.reset_mock()
    w.on_layout_loaded(encode(data))
    assert not question.called and k.layout[0, 0, 0] == "USER00"
    assert list(k.tap_dance_entries[0]) == ["USER01", "USER00", "USER01", "USER00", 0x7e00]

    for invalid in ("TD_BT_CLR", [1], ["A"] * 65):
        data["akatech"]["user_keys"] = invalid
        b.writes.clear()
        warning.reset_mock()
        w.on_layout_loaded(encode(data))
        assert warning.called and not b.writes and not question.called
    print("AKT missing, truncated, ambiguous and malformed User key tables PASS")


def excluded_user_keys():
    # The two keyboards define the same User keys in different slots.
    # Even a matching name in an excluded extension is not a trusted mapping.
    for mismatch in ("model", "uid", "version"):
        b, k, w = setup()
        k.cols = 2
        k.encoder_count = 1
        k.encoder_layout = {(0, 0, 0): "KC_B", (0, 0, 1): "KC_C"}
        k.layout = {(0, 0, 0): "KC_A", (0, 0, 1): "KC_B"}
        k.custom_keycodes = [{"name": "TD_BT_CLR"}, {"name": "TD_USB_BLE"}]
        recreate_keyboard_keycodes(k)
        data = json.loads(snapshot(w.keymap_editor))
        data["akatech"]["user_keys"].reverse()
        if mismatch == "uid":
            data["uid"] += 1
        elif mismatch == "model":
            data["akatech"]["model"] = "Another"
        else:
            data["akatech"]["version"] += 1
        data["layout"][0][0] = ["USER00", "KC_Z"]
        data["encoder_layout"][0][0][0] = 0x7e00
        data["macro"] = [[["down", "KC_A", "USER00"], ["up", "USER00", "KC_A"]]]
        data["tap_dance"] = [["0x7e00", "KC_NO", "KC_NO", "KC_NO", 300]]
        data["combo"] = [["KC_A", "KC_B", "KC_NO", "KC_NO", "TD_USB_BLE"]]
        plan = backup.prepare_layout(k, encode(data))
        assert plan.akt_excluded and "akatech" not in plan.data
        assert plan.data["layout"][0][0] == ["KC_A", "KC_Z"]
        assert not plan.protected and not b.writes
        w.on_layout_loaded(encode(data))
        assert b.writes == ["keymap"] and k.layout == {(0, 0, 0): "KC_A", (0, 0, 1): "KC_Z"}
        assert k.encoder_layout[0, 0, 0] == "KC_B"
        dialog = report(w)
        check_report(dialog)
        for name in ("Macros", "Tap Dance", "Combos"):
            assert dialog.plan.results[name] == backup.MISSING_USER_KEY
        for name in ("Keymap", "Macros", "Tap Dance", "Combos"):
            hover_reason(dialog, name, "Standard layout restore skips device-specific User keys.")
        assert dialog.report_text.count("Standard layout restore skips") == 1

    # Literal macro text is unrelated to a keycode. The timeout is not a key either.
    data["macro"] = [[["text", "USER00"]]]
    data["tap_dance"] = [["KC_A", "KC_NO", "KC_NO", "KC_NO", 0x7e00]]
    k.tap_dance_count = 1
    plan = backup.prepare_layout(k, encode(data))
    assert plan.data["macro"] == data["macro"] and plan.data["tap_dance"] == data["tap_dance"]

    # A native Vial file has no AKT name table. Keep its usual slot semantics.
    del data["akatech"]
    plain = backup.prepare_layout(k, encode(data))
    assert not plain.akt_excluded and plain.data["layout"][0][0][0] == "USER00"
    assert plain.data["encoder_layout"][0][0][0] == 0x7e00
    print("AKT excluded User keys, mixed layouts, grouped actions and native files PASS")


def file_picker():
    from editor.minimi_restore import file_event, MAX_BACKUP
    from PyQt5.QtCore import QMimeData, QUrl

    b, k, w = setup()
    data = json.loads(snapshot(w.keymap_editor))
    data["layout"][0][0][0] = "QK_BOOT"
    b.unlocked = False
    raw = encode(data)
    MainWindow.on_layout_load(w)
    d = w.akt_restore
    assert d.phase == "file" and d.steps.step == 1 and d.cancel.text() == "Cancel"
    assert not d.primary.isEnabled()
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "backup.vil"
        path.write_bytes(raw)
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        event = Mock()
        event.mimeData.return_value = mime
        d.drop.dropEvent(event)
        event.acceptProposedAction.assert_called_once()
        assert d.primary.isEnabled() and d.drop.filename.text() == path.name
        d.drop.load(str(path) + ".bin")
        assert d.feedback.text() == "Vial backups must be .vil files."
        d.drop.load(str(path.parent / "private-filename.vil"))
        assert d.feedback.text() == "Vial could not open this backup file."
        assert not d.primary.isEnabled() and d.plan is None

    for bad in (b"", b"{", b"[]", b"x" * (MAX_BACKUP + 1), encode(dict(data, layout=[[]])),
                encode(dict(data, layout=[[["NOT_A_VALID_KEY"]]])),
                encode(dict(data, encoder_layout=[[["KC_A", "KC_B"]]])),
                encode(dict(data, encoder_layout=[[["KC_A"]]])),
                encode(dict(data, layout_options=True)), encode(dict(data, combo=[["KC_A"]]))):
        d.validate_file(bad)
        assert d.feedback.text() and d.plan is None and not d.primary.isEnabled()
    # Device and file errors must explain what failed without exposing raw field names or exceptions.
    for bad, reason in (
            (b"", "The backup file is empty."),
            (b"{", "The backup is damaged or uses an unrecognized format."),
            (encode(dict(data, version=2)), "Vial does not support this backup version."),
            (encode(dict(data, encoder_layout=None)), "The encoder layout is missing or invalid."),
            (encode(dict(data, combo=[[]])), "The Combos section contains an invalid entry."),
            (encode(dict(data, tap_dance=[[]])), "The Tap Dance section contains an invalid entry."),
            (encode(dict(data, akatech=dict(data["akatech"], custom={"auto_usb": 2}))),
             "The setting for automatic USB switching is invalid.")):
        d.validate_file(bad)
        assert d.feedback.text() == reason, d.feedback.text()
        assert not d.primary.isEnabled() and d.cancel.isEnabled() and d.plan is None
    b.reject = OPCODE["ReadSaved"]
    d.validate_file(raw)
    assert d.feedback.text() == "The keyboard rejected the request for saved Custom settings."
    b.reject = None
    with patch.object(k, "usb_send", side_effect=TimeoutError("PRIVATE_DRIVER_DATA")):
        d.validate_file(raw)
        assert d.feedback.text() == "The keyboard response timed out."
    assert not b.writes and not d.primary.isEnabled() and d.cancel.isEnabled()
    for field, value in (("model", "Another"), ("version", 2)):
        foreign = deepcopy(data)
        foreign["akatech"][field] = value
        d.validate_file(encode(foreign))
        assert d.primary.text() == "Use standard layout only"
        assert "akatech" not in d.plan.data and "skipped" in d.feedback.text()
        expected = ("This backup belongs to a different keyboard." if field == "model" else
                    "This backup requires a newer AKT interface.")
        assert d.plan.explanation("Custom", backup.ABSENT) == expected
    plain = {key: value for key, value in data.items() if key != "akatech"}
    d.validate_file(encode(dict(plain, uid=UID + 1)))
    assert d.primary.text() == "Use standard layout only"
    assert d.feedback.text() == "This backup belongs to a different keyboard."
    assert d.plan.explanation("Custom", backup.ABSENT) == "This backup has no data for this item."
    assert "akatech" not in d.plan.data and set(d.plan.protected) == {"Keymap"}
    d.validate_file(encode(dict(plain, uid=UID + 1, settings={"1": 1})))
    assert d.feedback.text() == ("This backup belongs to a different keyboard. "
                                 "Some settings cannot be restored (QMK Settings).")
    with patch.object(k, "akt_profile", PROFILE._replace(flags=PROFILE.flags & ~(akt.RGB | akt.COMBOS))):
        d.validate_file(raw)
        assert d.feedback.text() == "Some settings cannot be restored (Mod Combos, Lighting)."
        assert d.plan.skipped == {"Mod Combos", "Lighting"}
        assert d.primary.text() == "Next"
    d.validate_file(encode(dict(data, settings={"1": 1})))
    assert "QMK Settings" in d.feedback.text() and "settings" not in d.plan.data
    assert d.plan.results["QMK Settings"] == backup.UNSUPPORTED
    # Extra slots, an unsupported table and a disabled section used to
    # mask each other. Match the checklist order, even for combined limits.
    mixed = dict(data, settings={"1": 1}, macro=[[], []], tap_dance=[["KC_A"] * 4 + [300]])
    summary = "Some settings cannot be restored (Macros, Tap Dance, QMK Settings)."
    d.validate_file(encode(mixed))
    assert d.feedback.text() == summary and d.primary.isEnabled()
    assert d.plan.results["Macros"] == backup.PENDING
    assert d.plan.results["Tap Dance"] == backup.UNSUPPORTED
    mixed["macro"][0] = [["text", "x" * 1024]]
    d.validate_file(encode(mixed))
    assert d.feedback.text() == summary and "macro" not in d.plan.data
    assert set(d.plan.protected) == {"Keymap"}
    mixed["macro"][0] = [["text", "a\0b"]]
    d.validate_file(encode(mixed))
    assert d.feedback.text() == summary and "macro" not in d.plan.data
    assert set(d.plan.protected) == {"Keymap"}
    d.validate_file(encode(dict(mixed, uid=UID + 1)))
    assert d.feedback.text() == ("This backup belongs to a different keyboard. "
                                 "AKT settings will be skipped. " + summary)
    assert d.primary.text() == "Use standard layout only" and "akatech" not in d.plan.data
    assert not b.pending and not b.writes
    d.validate_file(encode(dict(data, layout_options=-1)))
    assert d.plan.data["layout_options"] == k.layout_options
    d.validate_file(encode(plain))
    assert d.feedback.text() == "Ready to restore. No AKT settings included."
    d.validate_file(raw)
    assert d.primary.text() == "Next"
    d.primary.click()
    assert d.phase == "review" and d.steps.step == 2 and not b.pending and not b.writes
    d.cancel.click()
    assert w.akt_restore is None and not b.unlocked
    w.unlock_ui.assert_called_once()

    for lost in (True, False):
        _, _, picker = setup()
        MainWindow.on_layout_load(picker)
        opened = picker.akt_restore
        opened.validate_file(raw)
        assert opened.primary.isEnabled()
        original = picker.autorefresh.current_device
        picker.autorefresh.current_device = None if lost else object()
        if lost:
            opened.primary.click()  # Disconnect without a combobox event.
        else:
            picker.combobox_devices.setCurrentIndex(1)
        assert opened.phase == "unavailable" and opened.plan is None
        assert opened.drop.isHidden() and opened.primary.isHidden()
        assert opened.cancel.text() == "Close" and opened.cancel.isEnabled()
        picker.autorefresh.current_device = original
        opened.validate_file(raw)
        opened.advance()
        assert opened.plan is None and opened.phase == "unavailable"
        opened.cancel.click()
        picker.unlock_ui.assert_called_once()

    with patch.object(sys, "platform", "emscripten"), patch.dict(sys.modules, vialglue=Mock()) as modules:
        bridge = modules["vialglue"].load_layout
        def latest():
            return json.loads(bridge.call_args.args[0])
        MainWindow.on_layout_load(w)
        token = latest()["token"]
        assert latest()["mode"] == "open" and not w.akt_restore.isVisible()
        file_event(w, token, 1, "check", encode(mixed).hex())
        assert latest()["state"] == "partial" and latest()["message"] == summary
        file_event(w, token, 2, "check", raw.hex())
        assert latest()["state"] == "ready" and latest()["button"] == "Next"
        assert latest()["message"] == "Ready to restore."
        file_event(w, token, 3, "check", "ff")
        file_event(w, token, 2, "check", raw.hex())
        file_event(w, token, 2, "next")
        assert latest()["state"] == "error" and w.akt_restore.phase == "file"
        file_event(w, token, 3, "cancel")
        assert w.akt_restore is None and latest()["mode"] == "close"
        MainWindow.on_layout_load(w)
        session = latest()["token"]
        assert session != token
        file_event(w, token, 3, "cancel")
        file_event(w, session, 1, "check", raw.hex())
        file_event(w, session, 1, "next")
        assert latest()["mode"] == "close" and w.akt_restore.phase == "review"
        assert not b.writes and not b.unlocked and not b.pending
        w.akt_restore.skip.click()
        assert w.akt_restore.phase == "select" and not w.akt_restore.choices["Keymap"].isEnabled()
        w.akt_restore.cancel.click()
        assert w.akt_restore is None and not b.writes
        MainWindow.on_layout_load(w)
        session = latest()["token"]
        file_event(w, session, 1, "check", raw.hex())
        w.autorefresh.current_device = None
        file_event(w, session, 1, "next")
        assert latest()["mode"] == "unavailable" and latest()["message"] == "The keyboard disconnected."
        file_event(w, session, 2, "check", raw.hex())
        file_event(w, session, 2, "next")
        assert w.akt_restore.plan is None and not b.writes and not b.pending
        file_event(w, session, 2, "cancel")
        assert w.akt_restore is None and latest()["mode"] == "close"
        # Native Vial still requests the unmodified system picker.
        b, k, w = setup(None)
        MainWindow.on_layout_load(w)
        bridge.assert_called_with()
        assert not b.calls and not getattr(w, "akt_restore", None)
    print("AKT desktop and browser picker, validation, stale events, cancellation and native bypass PASS")


def macro_boundaries():
    b, k, w = setup()
    b.unlocked = False
    k.macro_count = 3
    k.macro = original = b"A\0B\0C\0"
    data = json.loads(snapshot(w.keymap_editor))
    data["layout"][0][0][0] = "KC_B"
    MainWindow.on_layout_load(w)
    d = w.akt_restore

    def check_skipped(macros, why):
        d.validate_file(encode(dict(data, macro=macros)))
        assert d.feedback.text() == "Some settings cannot be restored (Macros).", d.feedback.text()
        assert d.primary.isEnabled() and not d.plan.protected and not b.writes
        assert "macro" not in d.plan.data
        assert d.plan.explanation("Macros", d.plan.results["Macros"]) == why, d.plan.results["Macros"]

    check_skipped({}, "The Macros section has an invalid format.")
    check_skipped([None], "M0 has an invalid format.")
    with patch.object(k, "layout_macro_bytes", return_value=b"A\0B\0EXTRA\0C\0"):
        check_skipped(data["macro"], "The macro data has invalid slot boundaries.")
    for act in ([], ["bad"], ["delay", True], ["text", 0], ["tap", {}], ["down", False]):
        check_skipped([[], [act]], "M1 contains an invalid action.")
    for delay in (-256, -255, -1, 65025):
        check_skipped([[], [["delay", delay]]], "M1 has a delay outside the range of 0–65,024 ms.")
    for tag in ("tap", "down", "up"):
        for code in (0, "KC_NO", "0x0000"):
            check_skipped([[], [[tag, "KC_A", code]]], "M1 contains a key action with no assigned key.")
        for code in (-1, 65536, "NOT_A_VALID_KEY"):
            check_skipped([[], [[tag, code]]], "M1 contains an invalid keycode.")
    check_skipped([[], [["text", chr(0xd800)]]], "M1 contains text that Vial cannot encode.")
    valid = [["text", "é\t\n"], ["delay", 0], ["delay", 65024], ["tap", "0x0200"],
             ["down", "KC_A"], ["up", "KC_A"]]
    for macros in ([], [valid]):
        d.validate_file(encode(dict(data, macro=macros)))
        assert d.feedback.text() == "Ready to restore." and set(d.plan.protected) == {"Macros"}
        assert k.layout_macro_bytes(d.plan.data["macro"]).count(b"\0") == 3

    why = "M1 contains a reserved control character."
    for char in ("\x01", "\0"):
        check_skipped([[["text", "first"]], [["text", "PRIVATE" + char + "input"]], [["text", "last"]]], why)
    d.primary.click()
    assert d.phase == "select" and not d.choices["Macros"].isEnabled()
    hover_reason(d, "Macros", why)
    d.primary.click()
    finish(d)
    assert rows(w)["Keymap"] == backup.APPLIED and k.layout[0, 0, 0] == "KC_B"
    assert d.details["Macros"].text() == "Skipped" and why in d.report_text and "PRIVATE" not in d.report_text
    assert k.macro == original and "macro" not in b.writes
    assert not any(cmd[:2] == bytes((254, 6)) for cmd in b.calls)
    d.cancel.click()
    print("AKT invalid macro isolation, slot boundaries, shared reasons and no unnecessary unlock PASS")


def macro_capacity():
    b, k, w = setup()
    k.macro_count = 16
    k.macro = original = b"old" + bytes(16)
    b.unlocked = False
    data = json.loads(snapshot(w.keymap_editor))
    data["layout"][0][0][0] = "KC_B"
    # Include UTF-8 text, a key action, a delay and all sixteen terminators.
    actions = [["text", "é" * 500 + "ab"], ["tap", "KC_A"], ["delay", 300]]
    data["macro"] = [actions]
    MainWindow.on_layout_load(w)
    d = w.akt_restore
    d.validate_file(encode(data))
    why = "Macros require 1,025 bytes. This keyboard supports 1,024 bytes."
    assert d.primary.isEnabled() and "Macros" in d.feedback.text()
    assert "macro" not in d.plan.data and not d.plan.protected and not b.writes
    d.primary.click()
    assert d.phase == "select" and not d.choices["Macros"].isEnabled()
    assert d.details["Macros"].text() == "Skipped" and "Macros" not in d.checked()
    hover_reason(d, "Macros", why)
    assert d.info_icons["Macros"].toolTip() == why
    d.primary.click()
    finish(d)
    assert rows(w)["Keymap"] == backup.APPLIED and k.layout[0, 0, 0] == "KC_B"
    assert d.details["Macros"].text() == "Skipped" and why in d.report_text
    assert k.macro == original and "macro" not in b.writes
    assert not any(cmd[:2] == bytes((254, 6)) for cmd in b.calls)
    d.cancel.click()

    # Exactly full is valid. Leave the final bounds check to set_macro if
    # the capacity changes after validation, without ever clipping the data.
    actions[0][1] = actions[0][1][:-1]
    for shrink in (True, False):
        b.writes.clear()
        MainWindow.on_layout_load(w)
        d = w.akt_restore
        d.validate_file(encode(data))
        assert d.feedback.text() == "Ready to restore."
        assert set(d.plan.protected) == {"Macros"}
        d.primary.click()
        assert d.phase == "review"
        d.primary.click()
        d.timer.stop()
        d.advance()
        assert d.phase == "select" and b.unlocked
        if shrink:
            k.macro_memory -= 1
        d.primary.click()
        finish(d)
        assert not b.unlocked
        if shrink:
            assert "macro" not in b.writes and k.macro == original
            assert rows(w)["Macros"][0] is False
            k.macro_memory += 1
        else:
            assert rows(w)["Macros"] == backup.APPLIED and "macro" in b.writes
            assert len(k.macro) == 1024 and k.macro.endswith(bytes(16))
        d.cancel.click()

    # Native Vial keeps its upstream slicing and comparison behavior.
    b, k, w = setup(None)
    k.macro_memory = 4
    k.restore_macros([[["text", "abcdef"]]])
    k.restore_macros([[["text", "abcdXY"]]])
    assert k.macro == b"abcd" and b.writes == ["macro"]
    print("AKT macro capacity, exact fit, write guard, unlock scope and native slicing PASS")


def restore_flow():
    def protected(profile=PROFILE):
        b, k, w = setup(profile)
        data = json.loads(snapshot(w.keymap_editor))
        b.unlocked = False
        b.custom, b.combos = DEFAULTS, profile.defaults
        b.rgb[128] = [0]
        k.macro = b"x\0"
        k.tap_dance_count = k.combo_count = 1
        k.tap_dance_entries = [("KC_A",) * 4 + (300,)]
        k.combo_entries = [("KC_A",) * 5]
        data["layout"][0][0][0] = "QK_BOOT"
        data["tap_dance"] = [["QK_BOOT", "KC_A", "KC_A", "KC_A", 300]]
        data["combo"] = [["KC_A", "KC_B", "KC_NO", "KC_NO", "QK_BOOT"]]
        return b, k, w, data

    def open_dialog(w, data):
        MainWindow.on_layout_loaded(w, encode(data))
        return w.akt_restore

    def authorize(dialog):
        assert dialog.phase == "review"
        assert dialog.steps.step == 2 and dialog.heading.text() == "Unlock"
        dialog.primary.click()
        assert dialog.phase == "unlock"
        assert dialog.steps.step == 2 and dialog.heading.text() == "Unlock"
        dialog.timer.stop()
        dialog.advance()
        assert dialog.phase == "select" and not dialog.timer.isActive()
        assert dialog.steps.step == 3 and dialog.heading.text() == "Restore"
        assert all(not dialog.details[name].text() for name in dialog.plan.protected)
        check_unlock_indicator(dialog, True)

    sections = ["Keymap", "Macros", "Tap Dance", "Combos", "Mod Combos", "Lighting", "Custom"]
    for index, name in enumerate(sections):
        b, k, w, data = protected()
        dialog = open_dialog(w, data)
        assert list(dialog.details) == sections[:4] and not dialog.findChildren(QCheckBox)
        assert dialog.primary.text() == "Unlock" and dialog.skip.text() == "Skip"
        authorize(dialog)
        assert not b.writes and b.unlocked
        assert dialog.primary.text() == "Start" and dialog.cancel.text() == "Cancel"
        assert dialog.primary.isVisible() and dialog.cancel.isVisible()
        assert dialog.select_all.isEnabled() and dialog.select_none.isEnabled()
        assert dialog.checked() == set(sections)
        dialog.select_none.click()
        assert dialog.select_all.isEnabled() and dialog.select_none.isEnabled()
        dialog.select_none.click()
        assert not dialog.primary.isEnabled() and not dialog.checked()
        assert dialog.primary.isVisible() and dialog.cancel.text() == "Cancel"
        dialog.select_all.click()
        assert dialog.primary.isVisible() and dialog.primary.isEnabled()
        assert dialog.checked() == set(sections) and dialog.select_all.isEnabled()
        dialog.select_none.click()
        dialog.choices[name].click()
        assert dialog.primary.isVisible()
        dialog.primary.click()
        assert dialog.phase == "running" and dialog.labels[name].running
        assert dialog.cancel.text() == "Cancel"
        assert dialog.steps.step == 3 and dialog.heading.text() == "Restore"
        assert not b.writes and dialog.progress.maximum() == 1
        finish(dialog)
        assert list(rows(w)) == sections and rows(w)[name] == backup.APPLIED
        assert all(rows(w)[other] == backup.DESELECTED for other in sections if other != name)
        assert dialog.report_text.count("Not selected for restore.") == 1
        assert "1 applied, 6 skipped, 0 failed" in dialog.report_text
        assert b.writes == (["keymap"], ["macro"], ["dynamic"], ["dynamic"], ["combos"],
                            [128, "flash"], ["custom"])[index], (name, b.writes)
        assert not b.unlocked and not b.pending and not k.restoring_akt_layout
        assert w.akt_restore is None and not dialog.isModal()
        dialog.cancel.click()

    b, k, w, data = protected()
    dialog = open_dialog(w, data)
    dialog.skip.click()
    assert dialog.phase == "select" and not b.pending and not b.unlocked
    check_unlock_indicator(dialog, None)
    dialog.select_none.click()
    assert dialog.select_all.isEnabled() and dialog.select_none.isEnabled() and not dialog.checked()
    assert dialog.primary.isVisible() and not dialog.primary.isEnabled() and dialog.cancel.isVisible()
    dialog.select_all.click()
    assert dialog.checked() == set(sections[4:]) and dialog.select_all.isEnabled()
    for name in sections[:4]:
        assert not dialog.choices[name].isEnabled() and dialog.details[name].text() == "Skipped"
        assert not dialog.details[name].isEnabled()
        reason = ("Changing macros requires unlock." if name == "Macros" else
                  "Changing a bootloader binding requires unlock.")
        hover_reason(dialog, name, reason)
        assert dialog.info_icons[name].toolTip() == reason
    dialog.primary.click()
    check_unlock_indicator(dialog, None)
    finish(dialog)
    check_unlock_indicator(dialog, None)
    assert b.writes == ["combos", 128, "flash", "custom"]
    assert not any(cmd[:2] in (bytes((254, 6)), bytes((254, 8))) for cmd in b.calls)
    assert all(rows(w)[label] == backup.SKIPPED for label in sections[:4])
    assert dialog.report_text.count("Unlock the keyboard") == 1

    # All available sections require unlock. Skipping leaves nothing selectable.
    b, k, w, data = protected()
    del data["akatech"]
    dialog = open_dialog(w, data)
    dialog.skip.click()
    assert not any(box.isEnabled() for box in dialog.choices.values())
    assert not dialog.select_all.isEnabled() and not dialog.select_none.isEnabled()
    assert dialog.primary.isHidden() and not dialog.primary.isEnabled()
    assert dialog.cancel.text() == "Close" and dialog.cancel.isVisible() and dialog.cancel.isEnabled()
    dialog.cancel.click()
    assert w.akt_restore is None and not b.writes and not b.unlocked

    # Unlock can restore a hidden Start or enable a visible Start after Select none.
    for protected_only in (True, False):
        b, k, w, data = protected()
        if protected_only:
            del data["akatech"]
        dialog = open_dialog(w, data)
        dialog.skip.click()
        if not protected_only:
            dialog.select_none.click()
        assert dialog.primary.isHidden() == protected_only
        assert not dialog.primary.isEnabled() and not dialog.checked()
        assert dialog.cancel.text() == ("Close" if protected_only else "Cancel")
        assert dialog.unlock_items.isVisible() and dialog.unlock_items.isEnabled()
        dialog.unlock_items.click()
        assert dialog.phase == "unlock" and b.pending and dialog.primary.isHidden()
        assert dialog.cancel.text() == "Cancel" and dialog.cancel.isVisible() and dialog.cancel.isEnabled()
        dialog.timer.stop()
        dialog.advance()
        assert dialog.phase == "select" and b.unlocked and not b.writes
        assert dialog.cancel.text() == "Cancel" and dialog.cancel.isVisible() and dialog.cancel.isEnabled()
        assert dialog.checked() == set(sections[:4])
        assert dialog.select_all.isEnabled() and dialog.select_none.isEnabled()
        assert dialog.primary.text() == "Start" and dialog.primary.isVisible() and dialog.primary.isEnabled()
        dialog.primary.click()
        assert dialog.phase == "running" and dialog.progress.maximum() == 4
        assert dialog.cancel.text() == "Cancel"
        finish(dialog)
        assert all(rows(w)[name] == backup.APPLIED for name in sections[:4])
        assert b.writes == ["keymap", "macro", "dynamic", "dynamic"] and not b.unlocked
        dialog.cancel.click()

    # Revisit the same unlock step without resetting the user's other choices.
    b, k, w, data = protected()
    dialog = open_dialog(w, data)
    dialog.skip.click()
    assert dialog.unlock_items.isVisible()
    dialog.select_none.click()
    dialog.choices["Lighting"].click()
    dialog.unlock_items.click()
    assert dialog.phase == "unlock" and dialog.heading.text() == "Unlock" and b.pending
    dialog.timer.stop()
    dialog.advance()
    assert dialog.phase == "select" and not dialog.unlock_items.isVisible()
    check_unlock_indicator(dialog, True)
    assert not dialog.info_icons and not dialog.info_tip.isVisible()
    assert dialog.checked() == set(sections[:4] + ["Lighting"])
    assert dialog.primary.isVisible() and dialog.primary.isEnabled()
    assert dialog.cancel.text() == "Cancel"
    assert not b.writes and b.unlocked
    dialog.cancel.click()
    assert not b.writes and not b.unlocked

    b, k, w, data = protected()
    dialog = open_dialog(w, data)
    authorize(dialog)
    dialog.choices["Macros"].click()
    assert dialog.choices["Macros"].isEnabled()
    dialog.primary.click()
    order = []
    while dialog.phase == "running":
        order.append(dialog.plan.active)
        dialog.timer.stop()
        dialog.advance()
    assert order == [name for name in sections if name != "Macros"]
    assert "macro" not in b.writes and rows(w)["Macros"] == backup.DESELECTED
    assert not b.unlocked and not b.pending

    # Stop on a section boundary. Do not undo a completed write or start the next one.
    b, k, w, data = protected()
    dialog = open_dialog(w, data)
    authorize(dialog)
    dialog.primary.click()
    dialog.timer.stop()
    dialog.advance()
    assert b.writes == ["keymap"] and dialog.labels["Macros"].running
    assert dialog.details["Macros"].text() == "Restoring" and dialog.details["Custom"].text() == "Pending"
    assert dialog.labels["Custom"].pending and not dialog.labels["Macros"].pending
    assert not dialog.labels["Keymap"].pending and not dialog.labels["Keymap"].running
    assert dialog.info_icons["Custom"].isHidden() and dialog.info_icons["Macros"].isHidden()
    dialog.cancel.click()
    finish(dialog)
    assert dialog.heading.text() == "Results" and "Restore cancelled" in dialog.hint.text()
    assert b.writes == ["keymap"] and not b.unlocked
    assert rows(w)["Keymap"] == backup.APPLIED and rows(w)["Macros"] == backup.PENDING
    assert dialog.report_text.count("Restore stopped before this item was processed.") == 1
    assert "Completed changes remain on the keyboard." in dialog.report_text

    # Cancel before Start, relock during the wait, and an interrupted write.
    for mode in ("close", "lost", "error", "switched", "pre_unlocked", "release"):
        b, k, w, data = protected()
        if mode == "release":
            b.custom = CUSTOM
            data["akatech"]["custom"]["independent_vial"] = 0
        if mode == "pre_unlocked":
            b.unlocked = True
        dialog = open_dialog(w, data)
        if not b.unlocked:
            authorize(dialog)
        assert dialog.phase == "select" and not b.writes
        check_unlock_indicator(dialog, True)
        if mode == "close":
            dialog.cancel.click()
            assert not b.writes and not b.unlocked
        elif mode == "switched":
            count = len(b.calls)
            w.autorefresh.current_device = None
            dialog.primary.click()
            assert not b.writes and len(b.calls) == count and "Vial lock" in rows(w)
            assert "Security → Lock" in dialog.report_text and "Security → Lock" in dialog.hint.text()
        else:
            if mode == "lost":
                b.unlocked = False
            if mode == "error":
                b.lost = OPCODE["ApplyCombos"]
            dialog.primary.click()
            finish(dialog)
            if mode == "lost":
                assert not b.writes and "keyboard was locked" in message(w)
                check_report(dialog)
                assert "No changes were sent." in dialog.report_text and "0 applied" in dialog.report_text
                assert "Before the first write  [1]" in dialog.report_text
                assert "The keyboard was locked during restore." in dialog.report_text
            if mode == "error":
                assert rows(w)["Mod Combos"][0] is False and rows(w)["Custom"] == backup.PENDING
            if mode == "release":
                assert b.calls[-1][5] == OPCODE["Save"] and not w.rebuild.called
                assert "Reconnect Vial" in message(w)
            assert b.unlocked == (mode == "pre_unlocked")
        assert w.akt_restore is None
        w.unlock_ui.assert_called_once()

    # Exercise the live unlock guard inside the native macro writer. A second
    # failure verifying the lock must not replace the original item error.
    b, k, w, data = protected()
    dialog = open_dialog(w, data)
    authorize(dialog)
    dialog.select_none.click()
    dialog.choices["Macros"].click()
    dialog.primary.click()
    assert dialog.labels["Macros"].running
    b.unlocked = False
    with patch("editor.minimi_restore.lock_and_verify", return_value=False):
        finish(dialog)
    assert not b.writes and rows(w)["Macros"] == (False, "The keyboard was locked during restore.")
    hover_reason(dialog, "Vial lock", "Vial could not verify that the keyboard was locked.")
    assert "Stopped at Macros" in " ".join(dialog.report_text.split()) and "Reopen the backup" in dialog.report_text
    assert "0 applied, 6 skipped, 1 failed" in dialog.report_text and "Additional checks   1 failed" in dialog.report_text
    assert dialog.report_text.index("Check Security → Lock") < dialog.report_text.index("Reopen the backup")
    assert "Security → Lock" in dialog.report_text and "Security → Lock" in dialog.hint.text()

    # Relocking before the configuration link is released can fail before Save.
    b, k, w, data = protected()
    b.custom = CUSTOM
    data["akatech"]["custom"]["independent_vial"] = 0
    dialog = open_dialog(w, data)
    authorize(dialog)
    with patch("editor.minimi_restore.lock_and_verify", return_value=False) as lock:
        dialog.primary.click()
        finish(dialog)
        lock.assert_called_once()
    assert "custom" not in b.writes and rows(w)["Custom"] == backup.PENDING
    assert "Stopped at Vial lock" in " ".join(dialog.report_text.split()) and "Security → Lock" in dialog.hint.text()
    assert dialog.report_text.count("Check Security → Lock") == 1
    hover_reason(dialog, "Vial lock", "Vial could not verify that the keyboard was locked.")

    # A section with fewer slots is still selectable. Its warning is available before Start.
    b, k, w, data = protected()
    data["tap_dance"] *= 2
    dialog = open_dialog(w, data)
    authorize(dialog)
    assert dialog.choices["Tap Dance"].isChecked() and not dialog.details["Tap Dance"].text()
    hover_reason(dialog, "Tap Dance", "Only 1 slot")
    dialog.cancel.click()
    assert not b.writes and not b.unlocked

    # Existing Bootloader bindings are not protected changes.
    b, k, w, data = protected()
    k.layout[0, 0, 0] = "QK_BOOT"
    k.tap_dance_entries = [tuple(data["tap_dance"][0])]
    k.combo_entries = [tuple(data["combo"][0])]
    k.macro = b"\0"
    dialog = open_dialog(w, data)
    assert dialog.phase == "select" and not b.writes
    dialog.primary.click()
    finish(dialog)
    assert b.writes == ["combos", 128, "flash", "custom"]
    assert not b.pending and not b.unlocked
    print("AKT staged restore, seven isolated choices, Skip, cancellation and verified relock PASS")


def lighting():
    b, k, _ = setup()
    device = VialKeyboard({"vendor_id": 1, "product_id": 2})
    device.keyboard = k
    k.lighting_qmk_rgblight = True
    panel = MiniMiLighting()
    panel.rebuild(device)
    picker = panel.handler_rgblight

    def choose(color=None, cancel=False):
        picker.on_underglow_color()
        dialog = picker.dlg_color
        if color is not None:
            dialog.setCurrentColor(color)
        dialog.reject() if cancel else dialog.accept()
        return dialog.selectedColor()

    def load(s, v):
        b.rgb[131], b.rgb[128] = [107, s], [v]
        panel.update_from_keyboard()
        b.writes.clear()
        b.calls.clear()

    # Exercise Qt's real picker and the actual SET and reload path. Unedited
    # bytes must survive hue changes, even near black or at fractional levels.
    for level in range(101):
        byte = level * 255 // 100
        for s, v in ((byte, 127), (178, byte)):
            load(s, v)
            choose()
            assert not b.writes
            for hue in (30, 260):
                choose(QColor.fromHsv(hue, s, v))
                assert (k.underglow_color[1], k.underglow_brightness) == (s, v), (hue, s, v, b.rgb)
    load(178, 127)
    choose(QColor.fromHsv(270, 195, 88), cancel=True)
    assert not b.calls
    choose(QColor.fromHsv(270, 255, 255))
    assert k.underglow_color[1] == k.underglow_brightness == 255
    choose(QColor.fromHsv(80, 0, 127))
    assert k.underglow_color[1] == 0 and k.underglow_brightness == 124
    load(66, 2)
    picker.on_underglow_color()
    h, s, _, _ = picker.dlg_color.currentColor().getHsv()
    picker.dlg_color.setCurrentColor(QColor.fromHsv(h, s, 127))
    picker.dlg_color.accept()
    assert k.underglow_color[1] == 66 and k.underglow_brightness == 124
    load(178, 127)
    picker.on_underglow_color()
    picker.dlg_color.setCurrentColor(QColor("red"))
    device.keyboard = Keyboard(None, b.send)
    picker.dlg_color.accept()
    assert not b.calls
    device.keyboard = k
    for profile, sideload in ((None, False), (PROFILE, True), (PROFILE._replace(uid=0), False)):
        k.akt_profile, k.sideload = profile, sideload
        load(178, 127)
        color = choose(QColor.fromHsv(45, 178, 127))
        h, s, v, _ = color.getHsvF()
        assert b.calls[:2] == [bytes((7, 128, int(v * 255))), bytes((7, 131, int(h * 255), int(s * 255)))]
    print("AKT Lighting picker, 101 brightness and saturation levels, native isolation PASS")


if __name__ == "__main__":
    with patch.object(QMessageBox, "warning") as warning, patch.object(QMessageBox, "information") as information, \
            patch.object(QMessageBox, "question") as question:
        for scenario in (exercise, restore_reasons, indicator_changes, feature_changes, preview_settings,
                         file_picker, macro_capacity,
                         macro_boundaries, backup_dialog, backup_errors, restore_flow, conflicts, user_key_metadata,
                         excluded_user_keys):
            question.return_value = QMessageBox.Yes
            scenario()
            for window in windows:
                window.close()
                window.deleteLater()
            app.sendPostedEvents(None, QEvent.DeferredDelete)
            windows.clear()
    print("AKT .vil layouts, version/model gates, native isolation and interrupted restores PASS")
    lighting()
