# SPDX-License-Identifier: GPL-2.0-or-later
"""File menu support for the optional AKT section of a standard Vial layout."""
import json
import struct

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QDialogButtonBox, QGroupBox, QLabel, QMessageBox, QVBoxLayout
from editor.minimi_firmware import ChecklistLabel, PARTIAL
from editor.minimi_protocol import (
    AKT_HEADER, ANDROID_ONLY, AUTO_USB, BATTERY, COMBOS, COMBO_DISABLED, COMBO_FIELDS,
    COMBO_MAX_SECONDS, CONNECTION_FLAGS, CUSTOM, DISCONNECT_ENABLED, HOST, INDEPENDENT_VIAL,
    LAYER3_COLOR, LAYER3_OUTPUT, OPTIONS, REVISION, RGB, TIMEOUT_DISABLED, MiniMiProtocol,
    custom_mask, decode_mapping, lighting_write, supports_akt, write_payload,
)
from keycodes.keycodes import Keycode
from protocol.constants import (
    CMD_VIA_LIGHTING_GET_VALUE, CMD_VIA_LIGHTING_SAVE, CMD_VIA_LIGHTING_SET_VALUE,
    QMK_RGBLIGHT_BRIGHTNESS, QMK_RGBLIGHT_COLOR, QMK_RGBLIGHT_EFFECT, QMK_RGBLIGHT_EFFECT_SPEED,
)

# Only user settings have file keys. Never serialize a complete report or the
# keyboard definition. In particular HOST, revisions and grants are session data.
FEATURES = CUSTOM | COMBOS | RGB
VERSION = AKT_HEADER[-1]
USER_SLOTS = 64
COLOR = range(1, 15)
LOCK = (0, 1, 2, 4, 8, 16)
FLAG = (0, 1)
# (byte offset, bits owned, valid values before shifting)
OPTIONS_BY_NAME = {
    "left_lock": (0, 255, LOCK), "left_off": (1, 255, COLOR), "left_on": (2, 255, COLOR),
    "right_lock": (3, 255, LOCK), "right_off": (4, 255, COLOR), "right_on": (5, 255, COLOR),
    "layer_1": (6, 255, COLOR), "layer_2": (7, 255, COLOR),
    "layer_3": (LAYER3_COLOR, 127, COLOR), "layer_3_output": (LAYER3_COLOR, LAYER3_OUTPUT, FLAG),
    "lock_timeout_ticks": (9, 255, range(2, 31)), "hold_locks_on_layer": (10, 255, FLAG),
    "hide_locks": (11, 255, FLAG), "auto_swap": (12, 255, FLAG), "hide_locks_on_apple": (13, 255, FLAG),
    "sleep_minutes": (14, 127, (5, 10, 15, 20, 30, 60)), "sleep_disabled": (14, TIMEOUT_DISABLED, FLAG),
    "auto_usb": (CONNECTION_FLAGS, AUTO_USB, FLAG),
    "independent_vial": (CONNECTION_FLAGS, INDEPENDENT_VIAL, FLAG),
    "disconnect_inactive": (CONNECTION_FLAGS, DISCONNECT_ENABLED, FLAG),
    "android_only": (CONNECTION_FLAGS, ANDROID_ONLY, FLAG),
    "idle_code": (16, 127, (3, 5, 10, 15, 30, 60, 120, 121, 122, 123)),
    "idle_disabled": (16, TIMEOUT_DISABLED, FLAG),
}
COMBO_NAMES = ("modifier_1", "modifier_2", "battery", "travel", "sleep", "bootloader", "factory_reset")
RGB_FIELDS = {
    QMK_RGBLIGHT_BRIGHTNESS: ("brightness",), QMK_RGBLIGHT_COLOR: ("hue", "saturation"),
    QMK_RGBLIGHT_EFFECT_SPEED: ("speed",), QMK_RGBLIGHT_EFFECT: ("effect",),
}


def check(condition, field):
    if not condition:
        raise ValueError(f"Invalid {field} in AKT settings.")


def number(value, allowed, field):
    check(type(value) is int and value in allowed, field)
    return value


def custom_fields(profile):
    mask = custom_mask(profile.flags)
    for name, (index, bits, allowed) in OPTIONS_BY_NAME.items():
        if mask[index] & bits == bits:
            yield name, index, bits, bits & -bits, allowed


def export_custom(profile, raw):
    return {name: number((raw[i] & bits) // unit, allowed, name)
            for name, i, bits, unit, allowed in custom_fields(profile)}


def import_custom(profile, values, current, skipped):
    result = bytearray(current)
    supports_scope = custom_mask(profile.flags)[CONNECTION_FLAGS] & ANDROID_ONLY
    for name, i, bits, unit, allowed in custom_fields(profile):
        if name not in values:
            continue
        # Do not silently widen an Android-only policy on a build without OS detection.
        value = number(values[name], allowed, name)
        if name == "disconnect_inactive" and value and values.get("android_only") and not supports_scope:
            skipped.add("Android-only disconnect")
            continue
        result[i] = (result[i] & ~bits) | (value * unit)
    return bytes(result)


def combo_indices(profile):
    return (i for i in range(len(COMBO_NAMES)) if i != 2 or profile.flags & BATTERY)


def export_combos(profile, raw):
    result = {}
    for i in combo_indices(profile):
        key = raw[i] if i < 2 else raw[i] & ~COMBO_DISABLED
        check(key in (profile.modifiers if i < 2 else profile.triggers), COMBO_NAMES[i])
        entry = {"position": key, "label": profile.keys[key]}
        if i >= 2:
            entry["enabled"] = not raw[i] & COMBO_DISABLED
        if i >= 3:
            entry["seconds"] = number(raw[i + 4], range(1, COMBO_MAX_SECONDS + 1), COMBO_NAMES[i])
        result[COMBO_NAMES[i]] = entry
    return result


def import_combos(profile, values, current):
    result = bytearray(current)
    for i in combo_indices(profile):
        name = COMBO_NAMES[i]
        if name not in values:
            continue
        entry = values[name]
        check(isinstance(entry, dict) and isinstance(entry.get("label"), str), name)
        key = number(entry.get("position"), range(64), name)
        label = entry["label"]
        allowed = profile.modifiers if i < 2 else profile.triggers
        if key not in allowed or profile.keys[key] != label:
            # Physical indices can move between profiles. Never guess a destructive trigger.
            matches = [p for p in allowed if profile.keys[p] == label]
            if len(matches) != 1:
                return None, "different physical keys"
            key = matches[0]
        if i >= 2:
            enabled = entry.get("enabled", not current[i] & COMBO_DISABLED)
            check(type(enabled) is bool, name)
            if not enabled:
                key |= COMBO_DISABLED
        result[i] = key
        if i >= 3 and "seconds" in entry:
            result[i + 4] = number(entry["seconds"], range(1, COMBO_MAX_SECONDS + 1), name)
    enabled = [key for key in result[2:7] if not key & COMBO_DISABLED]
    # A build without battery reporting can reuse the battery shortcut.
    # Keep the destination's group intact instead of disabling either action.
    check(result[0] != result[1], "Mod Combos")
    if ("battery" not in values and result[2] in enabled and result[2] in result[3:7]
            and len(set(enabled[1:])) == len(enabled) - 1):
        return None, "battery shortcut conflict"
    check(len(set(enabled)) == len(enabled), "Mod Combos")
    return bytes(result), None


def read_lighting(kb):
    values = {}
    for field, names in RGB_FIELDS.items():
        command = bytes((CMD_VIA_LIGHTING_GET_VALUE, field))
        reply = kb.usb_send(kb.dev, command)
        if len(reply) != 32 or reply[:2] != command:
            raise ValueError("Could not read lighting.")
        values.update(zip(names, reply[2:]))
    number(values["effect"], range(37), "lighting effect")
    return values


def prepare_lighting(kb, values):
    current = read_lighting(kb)
    for name in current.keys() & values.keys():
        number(values[name], range(37 if name == "effect" else 256), name)
    expected = current.copy()
    commands = []
    for field, names in RGB_FIELDS.items():
        if not any(key in values and values[key] != current[key] for key in names):
            continue
        command = bytearray((CMD_VIA_LIGHTING_SET_VALUE, field))
        for name in names:
            value = values.get(name, current[name])
            wire, expected[name] = lighting_write(name, value)
            command.append(wire)
        if any(expected[key] != current[key] for key in names):
            commands.append(bytes(command))
    return commands, expected


def apply_lighting(kb, commands, expected):
    for command in commands:
        reply = kb.usb_send(kb.dev, command)
        if len(reply) != 32 or reply[:len(command)] != command:
            raise ValueError("Lighting update was not acknowledged.")
    if commands:
        reply = kb.usb_send(kb.dev, bytes((CMD_VIA_LIGHTING_SAVE, 255)))
        if (len(reply) != 32 or reply[:2] != bytes((CMD_VIA_LIGHTING_SAVE, 0))
                or read_lighting(kb) != expected):
            raise ValueError("Could not verify saved lighting.")


def request(protocol, kb, action, payload=b""):
    reply = protocol.request(kb, action, payload)
    if reply[7]:
        raise ValueError(f"Keyboard rejected {action}.")
    return reply


def user_key_names(kb):
    return [entry.get("name") or "" for entry in (kb.custom_keycodes or [])[:USER_SLOTS]]


def save_layout(editor):
    if not supports_akt(editor.device, FEATURES):
        return editor.save_layout()
    kb = editor.keyboard
    protocol = MiniMiProtocol()
    try:
        if kb is not editor.device.keyboard:
            raise ValueError("Keyboard changed. Reconnect and try again.")
        profile = kb.akt_profile
        data = json.loads(editor.save_layout())
        extra = {"protocol": "AKT", "version": VERSION, "model": profile.model}
        if kb.custom_keycodes:
            # Vial serializes USER11, etc. The function at that index can
            # change if a Profile removes or reorders an optional preset.
            extra["user_keys"] = user_key_names(kb)
        if profile.flags & CUSTOM:
            extra["custom"] = export_custom(profile, request(protocol, kb, "ReadSaved")[OPTIONS])
        if profile.flags & COMBOS:
            extra["mod_combos"] = export_combos(profile, request(protocol, kb, "ReadCombos")[COMBO_FIELDS])
        if profile.flags & RGB:
            extra["lighting"] = read_lighting(kb)
        data["akatech"] = extra
        return json.dumps(data).encode("utf-8")
    except (ValueError, RuntimeError, OSError, TypeError, IndexError, KeyError) as error:
        QMessageBox.warning(None, "Save layout", f"No backup was saved. {error}")
        return None


APPLIED = (True, "Applied")
UNCHANGED = (None, "Unchanged")
ABSENT = (None, "Not included")
UNSUPPORTED = (None, "Not supported")
PENDING = (None, "Not attempted")
INCOMPLETE = (PARTIAL, "Some settings skipped")


def show_report(window, model, results, reconnect=None, error=None):
    """Display a detached result. Never wait for dismissal or access the keyboard."""
    dialog = QDialog(window)
    dialog.setObjectName("aktRestoreReport")
    dialog.setAttribute(Qt.WA_DeleteOnClose)
    dialog.setWindowTitle(f"Restore report · {model}")
    layout = QVBoxLayout(dialog)
    if "Refresh" in results:
        title = "Could not refresh Vial"
    elif error:
        title = "Restore interrupted"
    elif any(result[0] == PARTIAL or result == UNSUPPORTED for result in results.values()):
        title = "Some settings were skipped"
    elif APPLIED in results.values():
        title = "Layout restored"
    else:
        title = "All settings are up to date"
    group = QGroupBox(title)
    checks = QVBoxLayout(group)
    for name, (state, text) in results.items():
        label = ChecklistLabel()
        label.set_result(f"{name} · {text}", state)
        label.setAccessibleName(label.text())
        checks.addWidget(label)
    layout.addWidget(group)
    notes = []
    if error:
        notes.append(error)
    if reconnect:
        notes.append(f"Reconnect Vial on {reconnect}.")
    notes.append("Keep the keyboard powered on for a few seconds to finish saving.")
    note = QLabel()
    note.setTextFormat(Qt.PlainText)
    note.setWordWrap(True)
    note.setMinimumWidth(320)
    note.setText("\n".join(notes))
    layout.addWidget(note)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok)
    buttons.accepted.connect(dialog.accept)
    layout.addWidget(buttons)
    window.combobox_devices.currentIndexChanged.connect(dialog.close)
    dialog.show()


class RestorePlan:
    """Read both revisions and validate all supported fields before the first write."""

    def __init__(self, kb, extra):
        self.kb = kb
        self.protocol = MiniMiProtocol()
        self.combos = self.custom = self.lighting = None
        self.skipped = set()
        self.active = None
        self.results = dict.fromkeys(("Keymap", "Macros", "Tap Dance", "Combos",
                                     "Mod Combos", "Lighting", "Custom"), PENDING)
        self.partial = set()
        self.releasing = False
        profile = kb.akt_profile

        def section(name, label, flag):
            if name not in extra or extra[name] == {}:
                self.results[label] = ABSENT
                return {}
            if not profile.flags & flag:
                self.skipped.add(name.replace("_", " "))
                self.results[label] = UNSUPPORTED
                return {}
            check(isinstance(extra[name], dict), name)
            return extra[name]

        values = section("custom", "Custom", CUSTOM)
        available = {key for key, *_ in custom_fields(profile)}
        if (values.keys() & OPTIONS_BY_NAME.keys()) - available:
            self.skipped.add("some Custom settings")
        if available.intersection(values):
            # Merge missing fields into the saved profile. Only the live
            # connection determines whether Save will release the Vial pin.
            saved = request(self.protocol, kb, "ReadSaved")
            live = request(self.protocol, kb, "Read")
            if saved[REVISION] != live[REVISION]:
                raise ValueError("Custom settings changed during restore. Try again.")
            updated = import_custom(profile, values, saved[OPTIONS], self.skipped)
            self.custom = updated, saved[REVISION]
            self.custom_changed = updated != saved[OPTIONS] or updated != live[OPTIONS]
            self.releasing = (live[OPTIONS][CONNECTION_FLAGS] & INDEPENDENT_VIAL and
                              not updated[CONNECTION_FLAGS] & INDEPENDENT_VIAL)
            if self.skipped:
                self.partial.add("Custom")
        elif values:
            self.results["Custom"] = UNSUPPORTED

        values = section("mod_combos", "Mod Combos", COMBOS)
        if "battery" in values and not profile.flags & BATTERY:
            self.skipped.add("battery shortcut")
            self.partial.add("Mod Combos")
        if any(COMBO_NAMES[i] in values for i in combo_indices(profile)):
            reply = request(self.protocol, kb, "ReadCombos")
            current = reply[COMBO_FIELDS]
            updated, conflict = import_combos(profile, values, current)
            if conflict:
                self.skipped.add(f"Mod Combos ({conflict})")
                self.results["Mod Combos"] = (PARTIAL, f"Skipped · {conflict}")
            elif current != updated:  # ApplyCombos also cancels active holds.
                self.combos = updated, reply[REVISION]
            else:
                self.complete("Mod Combos", False)
        elif values:
            self.results["Mod Combos"] = UNSUPPORTED

        values = section("lighting", "Lighting", RGB)
        if values:
            self.lighting = prepare_lighting(kb, values)
            if not self.lighting[0]:
                self.complete("Lighting", False)

    def complete(self, name, changed):
        self.results[name] = INCOMPLETE if name in self.partial else (APPLIED if changed else UNCHANGED)
        self.active = None

    def prepare_user_keys(self, data):
        source = data["akatech"].get("user_keys")
        target = user_key_names(self.kb)
        if source is None:
            source = []
        check(isinstance(source, list) and len(source) <= USER_SLOTS
              and all(isinstance(key, str) for key in source), "User keys")
        # Equal tables can still be incomplete or ambiguous. Only a unique
        # name in both definitions identifies a function across builds.
        by_name = {name: f"USER{slot:02}" for slot, name in enumerate(target)
                   if name.strip() and source.count(name) == target.count(name) == 1}
        mapping = {f"USER{slot:02}": by_name.get(name) for slot, name in enumerate(source)}
        first_user_code = Keycode.resolve("USER00")

        def remap(key):
            if isinstance(key, str) and key.startswith("USER") and key[4:].isdigit():
                return mapping.get(key)
            # Vial can also store raw codes when a slot has no display name.
            code = Keycode.deserialize(key)
            if type(code) is int and first_user_code <= code < first_user_code + USER_SLOTS:
                if key in target:
                    return by_name.get(key)
                return mapping.get(f"USER{code - first_user_code:02}")
            return key

        # Preserve individual keys when a preset is missing. Do not reassign
        # their old slot to a different action, e.g. clearing a Bluetooth bond.
        for field, current in (("layout", self.kb.layout), ("encoder_layout", self.kb.encoder_layout)):
            for layer, rows in enumerate(data[field]):
                for row, keys in enumerate(rows):
                    for col, key in enumerate(keys):
                        replacement = remap(key)
                        if replacement is None:
                            self.partial.add("Keymap")
                            self.skipped.add("unavailable User keys")
                            replacement = current.get((layer, row, col), -1)
                        keys[col] = replacement

        # A missing key in a sequence can split a press/release pair. Skip
        # that table as a unit. Never interpret literal macro text as a key.
        # Exclude the macro action tag and the Tap Dance timeout.
        for field, label, keys in (("macro", "Macros", slice(1, None)),
                                   ("tap_dance", "Tap Dance", slice(4)),
                                   ("combo", "Combos", slice(5))):
            rows = data.get(field, [])
            if field == "macro":
                rows = (act for macro in rows for act in macro if act[0] in ("tap", "down", "up"))
            for row in rows:
                row[keys] = [remap(key) for key in row[keys]]
                if None in row[keys]:
                    self.skipped.add(label + " (unavailable User keys)")
                    self.results[label] = (PARTIAL, "Skipped · missing User key")
                    del data[field]
                    break
        return json.dumps(data).encode("utf-8")

    def native_section(self, name):
        # Compare the local Vial cache only after each section returned.
        # A failed write may already have changed the cache.
        kb = self.kb
        if self.active:
            if self.active == "Macros" and kb.macro.count(b"\0") < kb.macro_count:
                self.partial.add("Macros")  # Native Vial clips at the macro buffer limit.
            self.complete(self.active, self.snapshot() != self.before)
        if name is None or self.results[name] != PENDING:
            return
        self.active = name
        self.snapshot = {
            "Keymap": lambda: (kb.layout.copy(), kb.encoder_layout.copy(), kb.layout_options),
            "Macros": lambda: kb.macro,
            "Tap Dance": kb.save_tap_dance,
            "Combos": kb.save_combo,
        }[name]
        self.before = self.snapshot()

    def restore_native(self, raw, data):
        for name, field, count in (("Macros", "macro", self.kb.macro_count),
                                   ("Tap Dance", "tap_dance", self.kb.tap_dance_count),
                                   ("Combos", "combo", self.kb.combo_count)):
            if self.results[name] != PENDING:
                continue
            items = data.get(field)
            if items is None or (field != "macro" and not items):
                self.results[name] = ABSENT
            elif not count:
                self.results[name] = UNSUPPORTED
            elif len(items) > count:
                self.partial.add(name)
        self.kb.restore_layout(raw, on_section=self.native_section)

    def write(self, action, form, fields):
        values, revision = form
        payload = write_payload(values, revision, fields=fields)
        reply = request(self.protocol, self.kb, action, payload)
        if reply[fields] != values:
            raise ValueError(f"Keyboard did not confirm {action}.")
        return reply

    def apply(self):
        if self.combos:
            self.active = "Mod Combos"
            self.write("ApplyCombos", self.combos, COMBO_FIELDS)
            self.complete("Mod Combos", True)
        if self.lighting and self.lighting[0]:
            self.active = "Lighting"
            apply_lighting(self.kb, *self.lighting)
            self.complete("Lighting", True)
        if self.custom:
            # Changing the independent link can invalidate this session as
            # soon as the acknowledgement is delivered. Do not probe it again.
            self.active = "Custom"
            reply = self.write("Save", self.custom, OPTIONS)
            self.complete("Custom", self.custom_changed)
            channel, _, pin, _, _ = decode_mapping(reply[HOST])
            if self.releasing and pin and pin != channel + 1:
                return "USB" if not channel else f"Bluetooth CH{channel}"
        return None


def incompatibility(profile, data):
    extra = data["akatech"]
    check(isinstance(extra, dict) and extra.get("protocol") == "AKT", "protocol")
    check(isinstance(extra.get("model"), str) and extra["model"], "model")
    check(type(extra.get("version")) is int and extra["version"] > 0, "version")
    check(type(data.get("uid")) is int, "Vial keyboard ID")
    if extra["model"] != profile.model or data["uid"] != profile.uid:
        return "This backup belongs to a different keyboard."
    if extra["version"] > VERSION:
        return "This backup requires a newer AKT interface."
    return None


def load_layout(window, raw):
    editor = window.keymap_editor
    if not supports_akt(editor.device, FEATURES):
        editor.restore_layout(raw)
        window.rebuild()
        return

    kb = editor.keyboard
    for previous in window.findChildren(QDialog, "aktRestoreReport"):
        previous.close()
    started = False
    plan = None
    reconnect = failure = None
    try:
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("layout"), list):
            raise ValueError("Invalid Vial layout.")
        reason = incompatibility(kb.akt_profile, data) if "akatech" in data else None
        if reason:
            message = reason + " No AKT settings will be applied. Load only the standard Vial layout?"
            if QMessageBox.question(window, "Load layout", message, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return
        if reason or "akatech" not in data:
            # Preserve Vial's UID check for the standard layout.
            started = True
            editor.restore_layout(raw)
            window.rebuild()
            return

        check(isinstance(data.get("encoder_layout"), list) and
              type(data.get("layout_options")) is int, "Vial layout")

        plan = RestorePlan(kb, data["akatech"])
        raw = plan.prepare_user_keys(data)
        if plan.skipped:
            message = "Cannot restore " + ", ".join(sorted(plan.skipped)) + ". Continue with the other settings?"
            if QMessageBox.question(window, "Load layout", message, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return
        if editor.device is not window.autorefresh.current_device or editor.device.keyboard is not kb:
            raise ValueError("Keyboard changed. Reconnect and try again.")
        window.lock_ui()
        try:
            started = True
            kb.restoring_akt_layout = True
            plan.restore_native(raw, data)
            reconnect = plan.apply()
        finally:
            kb.restoring_akt_layout = False
            window.unlock_ui()
        if reconnect:
            window.minimi.end_connection("Layout restored.")
        else:
            window.rebuild()
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError,
            struct.error, RuntimeError, OSError) as error:
        warning = ("Some settings may already have changed. Reconnect and check the keyboard."
                   if started else "No changes were sent.")
        failure = f"{error}\n{warning}"
        if not started or plan is None:
            QMessageBox.warning(window, "Could not restore layout", failure)
            return
        if plan.active:
            plan.results[plan.active] = (False, "Not confirmed")
        elif PENDING not in plan.results.values():
            plan.results["Refresh"] = (False, "Reconnect to check the keyboard")
            failure = str(error)
    show_report(window, data["akatech"]["model"], plan.results, reconnect, failure)
