"""Exercise both installed File flows and Vial's actual layout codec without a keyboard."""
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import QEvent, QTimer, Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QApplication, QComboBox, QDialog, QDialogButtonBox, QGroupBox, QLabel, QMainWindow, QMessageBox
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
from unlocker import Unlocker
from vial_device import VialKeyboard


QApplication.setAttribute(Qt.AA_DontUseNativeDialogs)
app = QApplication([])
DEFAULTS = bytes((2, 1, 5, 0, 1, 5, 9, 9, 13, 15, 0, 0, 1, 1, 15, 1, 30))
CUSTOM = bytes((4, 3, 8, 16, 7, 1, 8, 4, 142, 30, 1, 1, 0, 0, 188, 15, 251))
LIGHTING = {128: [127], 129: [36], 130: [240], 131: [107, 178]}


class Board:
    def __init__(self):
        self.custom = CUSTOM
        self.preview = None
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
    window.keymap_editor = editor
    window.autorefresh = SimpleNamespace(current_device=device)
    window.combobox_devices = QComboBox(window)
    window.combobox_devices.addItems(["Current", "Other"])
    window.lock_ui, window.unlock_ui, window.rebuild, window.minimi = Mock(), Mock(), Mock(), Mock()
    window.on_layout_loaded = lambda raw: MainWindow.on_layout_loaded(window, raw)
    return board, kb, window


def encode(data):
    return json.dumps(data).encode()


def report(window):
    dialogs = [d for d in window.findChildren(QDialog, "aktRestoreReport") if d.isVisible()]
    assert len(dialogs) == 1 and not dialogs[0].isModal()
    return dialogs[0]


def rows(window):
    return {label.text().split(" · ", 1)[0]: (label.passed, label.text().split(" · ", 1)[1])
            for label in report(window).findChildren(backup.ChecklistLabel)}


def message(window):
    return "\n".join(label.text() for label in report(window).findChildren(QLabel))


def exercise():
    board, kb, window = setup()
    native = kb.save_layout()
    raw = backup.save_layout(window.keymap_editor)
    data = json.loads(raw)
    extra = data["akatech"]
    assert {k: v for k, v in data.items() if k != "akatech"} == json.loads(native)
    assert set(extra) == {"model", "version", "protocol", "custom", "mod_combos", "lighting"}
    assert extra["model"] == PROFILE.model and extra["version"] == 1 and extra["protocol"] == "AKT"
    assert extra["custom"]["auto_swap"] == 0 and extra["custom"]["layer_3_output"] == 1
    assert extra["mod_combos"]["travel"] == {"enabled": False, "position": 5, "label": "5", "seconds": 10}
    assert len(board.calls) == 6 and not board.writes
    board.host = bytes(3)
    board.revisions = {0: b"new1", 5: b"new2"}
    assert raw == backup.save_layout(window.keymap_editor)  # No host, pin, GUI state or revisions.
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
    assert raw == backup.save_layout(window.keymap_editor)
    board.writes.clear()
    board.calls.clear()
    window.on_layout_loaded(raw)
    assert board.writes == ["custom"]  # Save the requested snapshot, no RGB rewrite.
    assert report(window).findChild(QGroupBox).title() == "All settings are up to date"
    assert rows(window)["Custom"] == backup.UNCHANGED
    report(window).findChild(QDialogButtonBox).button(QDialogButtonBox.Ok).click()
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
    dynamic["combo"][0][1] = "KC_D"
    def fail_combo(dev, cmd, **kw):
        if cmd[0] == 254:
            raise OSError("timeout")
        return b.send(dev, cmd, **kw)

    k.usb_send = fail_combo
    w.on_layout_loaded(encode(dynamic))
    assert rows(w)["Combos"][0] is False and "timeout" in message(w)
    assert rows(w)["Custom"] == backup.PENDING and not k.restoring_akt_layout
    b, k, w = setup()
    w.rebuild.side_effect = OSError("offline")
    w.on_layout_loaded(raw)
    assert rows(w)["Refresh"][0] is False and "offline" in message(w)
    w.on_layout_loaded(b"{}")
    assert not any(dialog.isVisible() for dialog in w.findChildren(QDialog))
    warning.reset_mock()

    # Neither an unverified keyboard nor a file can enable AKT requests.
    for profile in (None, PROFILE._replace(uid=1), PROFILE._replace(flags=SWAP), PROFILE):
        b, k, w = setup(profile)
        k.sideload = profile is PROFILE
        assert backup.save_layout(w.keymap_editor) == k.save_layout() == native
        w.on_layout_loaded(raw)
        assert not b.calls and w.rebuild.called and not w.findChildren(QDialog)
    b, k, w = setup()
    w.on_layout_loaded(native)
    assert not b.calls and w.rebuild.called and not w.findChildren(QDialog)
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
        w.keymap_editor.refresh_layer_display.assert_called_once()
        assert not w.findChildren(QDialog)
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
    assert b.custom[:14] == DEFAULTS[:14] and b.custom[14:] == bytes([143, 1, 251])
    assert b.combos[2] == PROFILE.defaults[2] and b.combos[3:] == combos[3:]
    assert not any(command[1] >= 128 for command in b.calls)
    assert rows(w)["Lighting"] == backup.UNSUPPORTED
    assert rows(w)["Mod Combos"] == rows(w)["Custom"] == backup.INCOMPLETE
    w.combobox_devices.setCurrentIndex(1)
    assert not any(dialog.isVisible() for dialog in w.findChildren(QDialog))
    reduced = json.loads(backup.save_layout(w.keymap_editor))["akatech"]
    assert "lighting" not in reduced and "battery" not in reduced["mod_combos"]
    assert "independent_vial" not in reduced["custom"] and "layer_3" not in reduced["custom"]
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
    assert rows(w)["Mod Combos"][0] == backup.PARTIAL and "physical keys" in message(w)

    # Malformed supported data cannot reach even the native keymap writer.
    for section, key, value in (("custom", "left_lock", 3), ("custom", "idle_code", 124),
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
    assert b.calls[-1][5] == OPCODE["Save"]

    # Native unlock cancellation stops the entire AKT import, even when
    # some native keys have already been restored.
    b, k, w = setup()
    k.macro = b"x\0"
    warning.reset_mock()
    k.get_unlock_status = lambda: 0
    with patch("editor.akt_unlock.unlock_dialog", return_value=Unlocker), \
            patch.object(Unlocker, "global_main_window", w, create=True), \
            patch.object(Unlocker, "global_layout_editor", None, create=True), \
            patch.object(Unlocker, "__new__", return_value=Mock()) as create:
        create.return_value.show.side_effect = lambda: Unlocker.on_dialog_finished(0)
        w.on_layout_loaded(raw)
    assert not warning.called and "cancelled" in message(w) and not b.writes
    assert rows(w)["Macros"][0] is False and rows(w)["Custom"] == backup.PENDING
    assert not k.restoring_akt_layout

    # The desktop must not truncate an existing backup when a read fails.
    b, k, w = setup()
    with TemporaryDirectory() as tmp, patch("main_window.QFileDialog") as picker:
        target = Path(tmp) / "test.vil"
        picker.return_value.exec_.return_value = QDialog.Accepted
        picker.return_value.selectedFiles.return_value = [str(target)]
        MainWindow.on_layout_save(w)
        assert target.read_bytes() == raw
        MainWindow.on_layout_load(w)
        w.rebuild.assert_called_once()
        k.usb_send = Mock(side_effect=OSError("unplugged"))
        MainWindow.on_layout_save(w)
        assert target.read_bytes() == raw
    with patch.object(sys, "platform", "emscripten"), patch.dict(sys.modules, vialglue=Mock()) as modules:
        MainWindow.on_layout_save(w)
        modules["vialglue"].save_layout.assert_not_called()
        k.usb_send = b.send
        MainWindow.on_layout_save(w)
        modules["vialglue"].save_layout.assert_called_once_with(raw)


def feature_changes():
    # Both directions, including restoring onto a build with more features
    # than the backup. Hidden fields share bytes with visible controls.
    variants = []
    for rgb, battery, host, separate, disconnect in product((False, True), repeat=5):
        flags = akt.SWAP | akt.COMBOS | akt.POWER | akt.CONNECTIVITY | akt.TRIAL_MANAGEMENT
        if rgb:
            flags |= akt.RGB | akt.LAYER_INDICATORS | akt.LOCK_INDICATORS | akt.OUTPUT_INDICATORS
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
        variants.append((profile, backup.save_layout(w.keymap_editor)))
    with patch.object(backup, "show_report") as shown:
        for target, _ in variants:
            b, k, w = setup(target)
            for source, raw in variants:
                b.custom, b.combos = DEFAULTS, target.defaults
                b.calls.clear()
                b.rgb = {128: [0], 129: [0], 130: [1], 131: [0, 0]}
                shown.reset_mock()
                w.on_layout_loaded(raw)
                shown.assert_called_once()
                _, _, results, reconnect, error = shown.call_args.args
                assert not error and not reconnect
                common = target.flags & source.flags
                expected = bytearray(akt.merge_options(DEFAULTS, CUSTOM, akt.custom_mask(common)))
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
    preview = DEFAULTS[:15] + bytes((3, 60))
    b.preview = preview
    raw = backup.save_layout(w.keymap_editor)
    data = json.loads(raw)
    values = data["akatech"]["custom"]
    assert values["idle_code"] == 30 and values["independent_vial"] == 0
    assert b.preview == preview and not b.writes
    assert [cmd[5] for cmd in b.calls if cmd.startswith(AKT_HEADER)] == [19, 5]

    # Preserve omitted saved settings, but detect a pin release from live state.
    data["akatech"]["custom"] = {"auto_usb": 0}
    w.on_layout_loaded(encode(data))
    assert b.custom == DEFAULTS[:15] + bytes((0, 30)) and b.preview is None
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
    assert "changed during restore" in warning.call_args.args[2]

    b, k, w = setup()
    b.reject = 19
    warning.reset_mock()
    assert backup.save_layout(w.keymap_editor) is None and warning.called
    warning.reset_mock()
    w.on_layout_loaded(raw)
    assert warning.called and not b.writes and all(cmd[5] == 19 for cmd in b.calls)
    print("AKT saved settings, live pin release and conflicting preview revisions PASS")


def conflicts():
    b, k, w = setup(PROFILE._replace(flags=PROFILE.flags & ~(akt.BATTERY | akt.BLE_DFU)))
    b.combos = bytes([36, 25, 158, 30, 19, 4, 8, 10, 1, 6, 3])
    raw = backup.save_layout(w.keymap_editor)
    b, k, w = setup()
    b.custom, b.combos = DEFAULTS, PROFILE.defaults
    question.return_value = QMessageBox.No
    w.on_layout_loaded(raw)
    assert not b.writes and "battery shortcut conflict" in question.call_args.args[2]
    question.return_value = QMessageBox.Yes
    w.on_layout_loaded(raw)
    assert "battery shortcut conflict" in message(w) and b.combos == PROFILE.defaults and b.custom == CUSTOM

    # Removing TD_USB_BLE moves TD_BT_CLR to its old slot. Never silently
    # assign a destructive action to the old transport key.
    b, k, w = setup()
    k.cols = 2
    names = [f"base_{i}" for i in range(11)] + ["TD_USB_BLE", "TD_BT_CLR"]
    k.custom_keycodes = [{"name": name} for name in names]
    recreate_keyboard_keycodes(k)
    k.layout = {(0, 0, 0): "USER11", (0, 0, 1): "USER12"}
    data = json.loads(backup.save_layout(w.keymap_editor))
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
        data = json.loads(backup.save_layout(w.keymap_editor))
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
        data = json.loads(backup.save_layout(w.keymap_editor))
        data["layout"][0][0][0] = key
        w.on_layout_loaded(encode(data))
        assert rows(w)["Keymap"][0] == backup.PARTIAL and k.layout[0, 0, 0] == "KC_A", key

    # Translate by name, even for raw keycodes accepted by Vial. A delay is not a key.
    b, k, w = keyboard(names)
    data = json.loads(backup.save_layout(w.keymap_editor))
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
        exercise()
        question.return_value = QMessageBox.Yes
        feature_changes()
        preview_settings()
        conflicts()
        user_key_metadata()
    print("AKT .vil layouts, version/model gates, native isolation and interrupted restores PASS")
    lighting()
