# SPDX-License-Identifier: GPL-2.0-or-later
"""File menu support for the optional AKT section of a standard Vial layout."""
import json
import struct

from PyQt5.QtWidgets import QDialog, QMessageBox
from editor.minimi_firmware import PARTIAL
from editor.minimi_protocol import (
    AKT_HEADER, ANDROID_ONLY, AUTO_USB, BATTERY, COMBOS, COMBO_DISABLED, COMBO_FIELDS,
    COMBO_MAX_SECONDS, SWITCHES, CUSTOM, DISCONNECT_ENABLED, HOST, INDEPENDENT_VIAL,
    STATUS_FIELDS, STATUS_SOURCES, STATUS_TIMEOUT, HIDE_STATUS_INDICATORS, HOLD_STATUS_INDICATORS_ON_LAYER, LAYER_SLOTS,
    AUTO_SWAP, HIDE_STATUS_INDICATORS_ON_APPLE, SLEEP, IDLE,
    COLOR_IDS, STATUS_TICKS, SLEEP_MINUTES, IDLE_CODES, CustomDataError, validate_custom,
    LAYER_START, OVERLAY_BYTE, LAYER3_OUTPUT, OPTIONS, REVISION, RGB, TIMEOUT_DISABLED, MiniMiProtocol,
    custom_mask, decode_mapping, lighting_write, supports_akt, write_payload,
)
from keycodes.keycodes import Keycode, RESET_KEYCODE
from protocol.constants import (
    CMD_VIA_LIGHTING_GET_VALUE, CMD_VIA_LIGHTING_SAVE, CMD_VIA_LIGHTING_SET_VALUE,
    QMK_RGBLIGHT_BRIGHTNESS, QMK_RGBLIGHT_COLOR, QMK_RGBLIGHT_EFFECT, QMK_RGBLIGHT_EFFECT_SPEED,
)

# Only user settings have file keys. Never serialize a complete report or the
# keyboard definition. In particular HOST, revisions and grants are session data.
FEATURES = CUSTOM | COMBOS | RGB
VERSION = AKT_HEADER[-1]
USER_SLOTS = 64
FLAG = (0, 1)
# (byte offset, bits owned, valid values before shifting)
OPTIONS_BY_NAME = {
    "layer_3_output": (OVERLAY_BYTE, LAYER3_OUTPUT, FLAG),
    "status_timeout_ticks": (STATUS_TIMEOUT, 255, STATUS_TICKS),
    "hold_status_indicators_on_layer": (SWITCHES, HOLD_STATUS_INDICATORS_ON_LAYER, FLAG),
    "hide_status_indicators": (SWITCHES, HIDE_STATUS_INDICATORS, FLAG),
    "auto_swap": (SWITCHES, AUTO_SWAP, FLAG),
    "hide_status_indicators_on_apple": (SWITCHES, HIDE_STATUS_INDICATORS_ON_APPLE, FLAG),
    "sleep_minutes": (SLEEP, 127, SLEEP_MINUTES), "sleep_disabled": (SLEEP, TIMEOUT_DISABLED, FLAG),
    "auto_usb": (SWITCHES, AUTO_USB, FLAG),
    "independent_vial": (SWITCHES, INDEPENDENT_VIAL, FLAG),
    "disconnect_inactive": (SWITCHES, DISCONNECT_ENABLED, FLAG),
    "android_only": (SWITCHES, ANDROID_ONLY, FLAG),
    "idle_code": (IDLE, 127, IDLE_CODES),
    "idle_disabled": (IDLE, TIMEOUT_DISABLED, FLAG),
}
# A single control can cover several saved fields. Only show known labels,
# never a field name supplied by the file.
CUSTOM_LABELS = {
    "the independent Vial connection": {"independent_vial"},
    "status indicators": {"status_timeout_ticks", "hide_status_indicators"},
    "keeping status indicators on layers": {"hold_status_indicators_on_layer"},
    "channel indicators on Layer 3": {"layer_3_output"},
    "automatic Alt/GUI swap": {"auto_swap"},
    "hiding status indicators on Apple devices": {"hide_status_indicators_on_apple"},
    "deep sleep": {"sleep_minutes", "sleep_disabled"},
    "idle mode": {"idle_code", "idle_disabled"},
    "automatic USB switching": {"auto_usb"},
    "disconnecting inactive devices": {"disconnect_inactive"},
    "Android-only disconnection": {"android_only"},
}
SOURCE_KEYS = set()
for i, (index, bits, color) in enumerate(STATUS_FIELDS):
    indicator = f"status_indicator_{i + 1}"
    SOURCE_KEYS.add(f"{indicator}_source")
    OPTIONS_BY_NAME.update({
        f"{indicator}_source": (index, bits, STATUS_SOURCES),
        f"{indicator}_off": (color, 0x0f, COLOR_IDS),
        f"{indicator}_on": (color, 0xf0, COLOR_IDS),
    })
    CUSTOM_LABELS[f"status indicator {i + 1}"] = {f"{indicator}_{k}" for k in ("source", "off", "on")}
for i in range(LAYER_SLOTS):
    layer = f"layer_indicator_{i + 1}"
    OPTIONS_BY_NAME.update({
        f"{layer}_layer": (LAYER_START + i, 0x30, range(4)),
        f"{layer}_color": (LAYER_START + i, 0x0f, COLOR_IDS),
    })
    CUSTOM_LABELS[f"layer indicator {i + 1}"] = {f"{layer}_layer", f"{layer}_color"}

COMBO_NAMES = ("modifier_1", "modifier_2", "battery", "travel", "sleep", "bootloader", "factory_reset")
COMBO_CONFLICTS = {
    "different physical keys": "The required physical keys could not be matched.",
    "battery shortcut conflict": "A binding conflicts with the battery shortcut.",
}
RGB_FIELDS = {
    QMK_RGBLIGHT_BRIGHTNESS: ("brightness",), QMK_RGBLIGHT_COLOR: ("hue", "saturation"),
    QMK_RGBLIGHT_EFFECT_SPEED: ("speed",), QMK_RGBLIGHT_EFFECT: ("effect",),
}


class BackupError(ValueError):
    """A message safe to display without exposing file contents or driver errors."""


def check(condition, field):
    if condition:
        return
    # Use the same names as the restore checklist and its info popups.
    for label, fields in CUSTOM_LABELS.items():
        if field in fields:
            raise BackupError(f"The setting for {label} is invalid.")
    if field in COMBO_NAMES:
        label = {"modifier_1": "first modifier", "modifier_2": "second modifier",
                 "battery": "battery shortcut", "travel": "travel mode shortcut",
                 "sleep": "deep sleep shortcut", "bootloader": "bootloader shortcut",
                 "factory_reset": "factory reset shortcut"}[field]
        raise BackupError(f"The {label} in Mod Combos is invalid.")
    if any(field in names for names in RGB_FIELDS.values()):
        raise BackupError(f"The lighting {field} value is invalid.")
    label = {"protocol": "AKT protocol", "model": "keyboard model", "version": "AKT version",
             "custom": "Custom section", "mod_combos": "Mod Combos section", "lighting": "Lighting section",
             "User keys": "User key list", "Vial keyboard ID": "Vial keyboard ID"}[field]
    raise BackupError(f"The {label} is missing or invalid.")


def number(value, allowed, field):
    check(type(value) is int and value in allowed, field)
    return value


def custom_fields(profile):
    mask = custom_mask(profile)
    for name, (index, bits, allowed) in OPTIONS_BY_NAME.items():
        if mask[index] & bits == bits:
            yield name, index, bits, bits & -bits, allowed


def export_custom(profile, raw):
    validate_custom(raw)
    result = {}
    for name, i, bits, unit, allowed in custom_fields(profile):
        value = (raw[i] & bits) // unit
        if name in SOURCE_KEYS:
            value = STATUS_SOURCES[number(value, range(len(STATUS_SOURCES)), name)]
        result[name] = number(value, allowed, name)
    return result


def import_custom(profile, values, current, skipped):
    result = bytearray(current)
    supports_scope = custom_mask(profile)[SWITCHES] & ANDROID_ONLY
    for name, i, bits, unit, allowed in custom_fields(profile):
        if name not in values:
            continue
        # Do not silently widen an Android-only policy on a build without OS detection.
        value = number(values[name], allowed, name)
        if name in SOURCE_KEYS:
            value = STATUS_SOURCES.index(value)
        if name == "disconnect_inactive" and value and values.get("android_only") and not supports_scope:
            skipped.add("Android-only disconnect")
            continue
        result[i] = (result[i] & ~bits) | (value * unit)
    validate_custom(result)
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
    if result[0] == result[1]:
        raise BackupError("Mod Combos requires two different modifier keys.")
    if ("battery" not in values and result[2] in enabled and result[2] in result[3:7]
            and len(set(enabled[1:])) == len(enabled) - 1):
        return None, "battery shortcut conflict"
    if len(set(enabled)) != len(enabled):
        raise BackupError("Two or more enabled Mod Combos use the same trigger key.")
    return bytes(result), None


class LightingError(BackupError):
    """A fixed, user-readable reason from a lighting response check."""


def read_lighting(kb):
    values = {}
    for field, names in RGB_FIELDS.items():
        command = bytes((CMD_VIA_LIGHTING_GET_VALUE, field))
        reply = kb.usb_send(kb.dev, command)
        if len(reply) != 32 or reply[:2] != command:
            raise LightingError("Vial could not read the lighting settings.")
        values.update(zip(names, reply[2:]))
    if type(values["effect"]) is not int or values["effect"] not in range(37):
        raise LightingError("The keyboard reported an invalid lighting effect.")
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
            raise LightingError("The keyboard did not acknowledge the lighting update.")
    if commands:
        reply = kb.usb_send(kb.dev, bytes((CMD_VIA_LIGHTING_SAVE, 255)))
        if len(reply) != 32 or reply[:2] != bytes((CMD_VIA_LIGHTING_SAVE, 0)):
            raise LightingError("The keyboard did not confirm saving the lighting settings.")
        if read_lighting(kb) != expected:
            raise LightingError("The saved lighting settings do not match the expected values.")


def request(protocol, kb, action, payload=b""):
    reply = protocol.request(kb, action, payload)
    if reply[7]:
        reads = {"Read": "current Custom settings", "ReadSaved": "saved Custom settings",
                 "ReadCombos": "Mod Combos"}
        if action in reads:
            raise BackupError(f"The keyboard rejected the request for {reads[action]}.")
        raise ValueError(f"Keyboard rejected {action}.")
    return reply


def user_key_names(kb):
    return [entry.get("name") or "" for entry in (kb.custom_keycodes or [])[:USER_SLOTS]]


def communication_problem(error):
    """Use the same device messages for backup, file checks and restore."""
    message = str(error).lower()
    if isinstance(error, CustomDataError):
        return "The Custom data failed validation."
    if isinstance(error, TimeoutError) or "timeout" in message or "timed out" in message:
        return "The keyboard response timed out."
    if "no reply" in message:
        return "No valid reply from the keyboard."
    if "lost reply" in message:
        return "The keyboard reply was lost."
    if "failed to communicate" in message:
        return "Vial could not communicate with the keyboard."
    return None


def save_problem(error):
    if isinstance(error, BackupError):
        return str(error)
    cause = communication_problem(error)
    if cause:
        return cause
    message = str(error).lower()
    if "changed elsewhere" in message:
        return "The keyboard settings changed during backup."
    if "flash write" in message or "unexpected akt settings size" in message:
        return "Vial could not read the keyboard settings."
    return "Vial could not create the backup."


class BackupPlan:
    """Read the native snapshot once, then one supported AKT section per step."""

    def __init__(self, editor):
        self.editor = editor
        self.kb = kb = editor.keyboard
        self.profile = kb.akt_profile
        self.protocol = MiniMiProtocol()
        # The native editor serializes these cached sections together.
        native = ["Keymap"]
        for name, count in (("Macros", kb.macro_count), ("Tap Dance", kb.tap_dance_count),
                            ("Combos", kb.combo_count)):
            if count:
                native.append(name)
        self.groups = [native]
        for label, feature in (("Custom", CUSTOM), ("Mod Combos", COMBOS), ("Lighting", RGB)):
            if self.profile.flags & feature:
                self.groups.append([label])
        self.index = 0
        self.extra = {}

    def read_next(self):
        kb, profile = self.kb, self.profile
        if kb is not self.editor.device.keyboard or kb is not self.editor.keyboard or kb.akt_profile != profile:
            raise BackupError("The selected keyboard changed.")
        name = self.groups[self.index][0]
        if name == "Keymap":
            self.raw = self.editor.save_layout()
            if profile.flags & FEATURES:
                self.extra = {"protocol": "AKT", "version": VERSION, "model": profile.model}
                if kb.custom_keycodes:
                    self.extra["user_keys"] = user_key_names(kb)
        elif name == "Mod Combos":
            reply = request(self.protocol, kb, "ReadCombos")
            self.extra["mod_combos"] = export_combos(profile, reply[COMBO_FIELDS])
        elif name == "Lighting":
            self.extra["lighting"] = read_lighting(kb)
        elif name == "Custom":
            reply = request(self.protocol, kb, "ReadSaved")
            self.extra["custom"] = export_custom(profile, reply[OPTIONS])
        self.index += 1
        if self.index == len(self.groups):
            if not self.extra:
                return self.raw
            data = json.loads(self.raw)
            data["akatech"] = self.extra
            return json.dumps(data).encode("utf-8")


def show_backup(window):
    from editor.minimi_restore import BackupDialog
    if not getattr(window, "akt_backup", None) and not getattr(window, "akt_restore", None):
        BackupDialog(window).present()


APPLIED = (True, "Applied")
UNCHANGED = (None, "Unchanged")
ABSENT = (None, "Skipped")
UNSUPPORTED = (None, "Not supported")
PENDING = (None, "Not attempted")
INCOMPLETE = (PARTIAL, "Some settings skipped")


SKIPPED = (PARTIAL, "Skipped · not authorized")
DESELECTED = (None, "Skipped · not selected")
MISSING_USER_KEY = (PARTIAL, "Skipped · missing User key")
EXCLUDED_USER_KEYS = "Standard layout restore skips device-specific User keys."
ERRORS = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError,
          struct.error, RuntimeError, OSError)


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
        self.partial = {}
        self.releasing = False
        profile = kb.akt_profile

        def section(name, label, flag):
            if name not in extra or extra[name] == {}:
                self.results[label] = ABSENT
                return {}
            if not profile.flags & flag:
                self.skipped.add(label)
                self.results[label] = UNSUPPORTED
                return {}
            check(isinstance(extra[name], dict), name)
            return extra[name]

        values = section("custom", "Custom", CUSTOM)
        available = {key for key, *_ in custom_fields(profile)}
        unavailable = (values.keys() & OPTIONS_BY_NAME.keys()) - available
        if unavailable:
            self.skipped.add("some Custom settings")
        if available.intersection(values):
            # Merge missing fields into the saved profile. Only the live
            # connection determines whether Save will release the Vial pin.
            saved = request(self.protocol, kb, "ReadSaved")
            live = request(self.protocol, kb, "Read")
            if saved[REVISION] != live[REVISION]:
                raise BackupError("Custom settings changed while Vial was checking the backup.")
            updated = import_custom(profile, values, saved[OPTIONS], self.skipped)
            self.custom = updated, saved[REVISION]
            self.custom_changed = updated != saved[OPTIONS] or updated != live[OPTIONS]
            self.releasing = (live[OPTIONS][SWITCHES] & INDEPENDENT_VIAL and
                              not updated[SWITCHES] & INDEPENDENT_VIAL)
            if "Android-only disconnect" in self.skipped:
                unavailable.discard("android_only")
                self.mark_partial("Custom", "Android-only disconnection requires OS detection.")
        elif values:
            self.results["Custom"] = UNSUPPORTED
        options = [label for label, fields in CUSTOM_LABELS.items() if fields & unavailable]
        self.unsupported_options = options
        if options:
            names = " or ".join(options)
            if len(options) > 2:
                others = "one other option" if len(options) == 3 else f"{len(options) - 2} other options"
                names = f"{options[0]}, {options[1]}, or {others}"
            self.mark_partial("Custom", f"This firmware does not support {names}.")

        values = section("mod_combos", "Mod Combos", COMBOS)
        if "battery" in values and not profile.flags & BATTERY:
            self.skipped.add("battery shortcut")
            self.mark_partial("Mod Combos", "The battery shortcut is unavailable on this firmware.")
        if any(COMBO_NAMES[i] in values for i in combo_indices(profile)):
            reply = request(self.protocol, kb, "ReadCombos")
            current = reply[COMBO_FIELDS]
            updated, conflict = import_combos(profile, values, current)
            if conflict:
                self.skipped.add(f"Mod Combos ({conflict})")
                self.results["Mod Combos"] = (PARTIAL, COMBO_CONFLICTS[conflict])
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

    def mark_partial(self, name, reason):
        self.partial.setdefault(name, set()).add(reason)

    def complete(self, name, changed):
        self.results[name] = INCOMPLETE if name in self.partial else (APPLIED if changed else UNCHANGED)
        self.active = None

    def prepare_user_keys(self, data):
        # An excluded extension cannot identify User keys, even if the slot numbers match.
        source = None if self.akt_excluded else data["akatech"].get("user_keys")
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
                            reason = EXCLUDED_USER_KEYS if self.akt_excluded else "Some User keys could not be matched."
                            self.mark_partial("Keymap", reason)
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
                    self.results[label] = MISSING_USER_KEY
                    del data[field]
                    break

    def native_section(self, name):
        # Compare the local Vial cache only after each section returned.
        # A failed write may already have changed the cache.
        kb = self.kb
        if self.active:
            if self.active == "Macros" and kb.macro.count(b"\0") < kb.macro_count:
                self.mark_partial("Macros", "The macro data is incomplete.")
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

    def skip_macros(self, data, reason):
        # The native writer visits skipped sections. An empty list would
        # clear every slot, so omit the field and keep the real reason.
        del data["macro"]
        self.skipped.add("Macros")
        self.results["Macros"] = (PARTIAL, reason)

    def prepare_macros(self, data, checked_key):
        kb = self.kb
        for slot, macro in enumerate(data["macro"][:kb.macro_count]):
            for action in macro:
                if action[0] in ("down", "up", "tap"):
                    for code in action[1:]:
                        try:
                            key = checked_key(code)
                        except BackupError:
                            return self.skip_macros(data, f"M{slot} contains an invalid keycode.")
                        if key == "KC_NO":
                            return self.skip_macros(data, f"M{slot} contains a key action with no assigned key.")
        encoded = kb.layout_macro_bytes(data["macro"])
        required = len(encoded)
        if encoded.count(b"\0") != kb.macro_count:
            self.skip_macros(data, "The macro data has invalid slot boundaries.")
        elif required > kb.macro_memory:
            self.skip_macros(data, f"Macros require {required:,} bytes. This keyboard supports {kb.macro_memory:,} bytes.")
        elif encoded != kb.macro:
            self.protected["Macros"] = "Macro contents will change"

    def prepare_native(self, data):
        for name, field, count in (("Macros", "macro", self.kb.macro_count),
                                   ("Tap Dance", "tap_dance", self.kb.tap_dance_count),
                                   ("Combos", "combo", self.kb.combo_count)):
            if self.results[name] != PENDING:
                continue
            items = data.get(field)
            if items is None or (field != "macro" and not items):
                self.results[name] = ABSENT
                data.pop(field, None)
            elif not count:
                self.results[name] = UNSUPPORTED
                data.pop(field, None)
            elif len(items) > count:
                capacity = "1 slot is" if count == 1 else f"{count} slots are"
                self.mark_partial(name, f"The backup has {len(items)} entries. Only {capacity} available.")
        # AKT restore only writes sections the user can inspect and select.
        for field, name in (("key_override", "Key Overrides"), ("alt_repeat_key", "Alt Repeat"),
                            ("settings", "QMK Settings")):
            if data.pop(field, None):
                self.skipped.add(name)
                self.results[name] = UNSUPPORTED
        kb = self.kb
        self.data = data
        self.protected = {}

        def checked_key(code):
            # Vial normally maps unknown names to KC_NO. A malformed backup
            # must not silently erase working bindings before an error appears.
            try:
                value = Keycode.deserialize(code, reraise=True)
            except Exception as error:
                raise BackupError("Vial does not recognize a keycode in this backup.") from error
            if type(value) is not int or not 0 <= value <= 65535:
                raise BackupError("A keycode is outside the supported range.")
            return Keycode.serialize(value)

        for field, current in (("layout", kb.layout), ("encoder_layout", kb.encoder_layout)):
            for layer, rows in enumerate(data[field]):
                for row, keys in enumerate(rows):
                    for col, code in enumerate(keys):
                        pos = layer, row, col
                        if pos not in current:
                            if field == "encoder_layout":
                                raise BackupError("The backup uses an encoder position this keyboard does not have.")
                            if code != -1:
                                self.mark_partial("Keymap", "Some key positions do not exist on this keyboard.")
                            continue
                        if code == -1:
                            keys[col] = current[pos]
                            continue
                        if checked_key(code) == RESET_KEYCODE and current[pos] != RESET_KEYCODE:
                            self.protected["Keymap"] = "Bootloader binding"
        if self.results["Macros"] == PENDING:
            self.prepare_macros(data, checked_key)

        # Inspect only entries that the target can accept. Decode aliases
        # before Vial compares them with its canonical Bootloader keycode.
        for field, label, entries, outputs in (
                ("tap_dance", "Tap Dance", kb.tap_dance_entries, range(4)),
                ("combo", "Combos", kb.combo_entries, (4,))):
            for row, current in zip(data.get(field, []), entries):
                for index in range(4 if field == "tap_dance" else 5):
                    if checked_key(row[index]) == RESET_KEYCODE and index in outputs:
                        row[index] = RESET_KEYCODE
                        if tuple(row) != tuple(current):
                            self.protected[label] = "Bootloader binding"

    def explanation(self, name, result):
        """Use the same reasons before and after restore. Never include backup contents."""
        if result == ABSENT:
            if self.akt_excluded and name in ("Custom", "Mod Combos", "Lighting"):
                return self.standard_only
            return "This backup has no data for this item."
        if result in (INCOMPLETE, UNSUPPORTED) and name in self.partial:
            return " ".join(sorted(self.partial[name]))
        if result == UNSUPPORTED:
            if name in ("Key Overrides", "Alt Repeat", "QMK Settings"):
                return "Vial does not restore this item on AKT keyboards."
            return "This firmware does not support the settings in this item."
        if result == UNCHANGED:
            return "The settings already match."
        if result == DESELECTED:
            return "Not selected for restore."
        if result == SKIPPED:
            return ("Changing macros requires unlock." if name == "Macros" else
                    "Changing a bootloader binding requires unlock.")
        if result == MISSING_USER_KEY:
            if self.akt_excluded:
                return EXCLUDED_USER_KEYS
            return "A required User key could not be matched on this keyboard."
        if result[0] == PARTIAL:
            return result[1]
        return ""

    def select(self, selected, denied):
        for name, status in self.results.items():
            if status != PENDING or name in selected:
                continue
            if name == "Keymap":
                self.data.update(layout=[], encoder_layout=[], layout_options=self.kb.layout_options,
                                 key_override=[], alt_repeat_key=[], settings={})
            elif name == "Mod Combos":
                self.combos = None
            elif name == "Lighting":
                self.lighting = None
            elif name == "Custom":
                self.custom = None
            else:
                del self.data[{"Macros": "macro", "Tap Dance": "tap_dance", "Combos": "combo"}[name]]
            self.results[name] = SKIPPED if name in denied else DESELECTED

    def write(self, action, form, fields):
        values, revision = form
        payload = write_payload(values, revision, fields=fields)
        reply = request(self.protocol, self.kb, action, payload)
        if reply[fields] != values:
            raise ValueError(f"Keyboard did not confirm {action}.")
        return reply

    def restore_steps(self, before_release):
        # Each yield precedes a section. The next Qt tick executes it.
        raw = json.dumps(self.data).encode("utf-8")
        for name in self.kb.restore_layout_steps(raw):
            self.native_section(name)
            if self.active:
                yield self.active
        if self.combos:
            self.active = "Mod Combos"
            yield self.active
            self.write("ApplyCombos", self.combos, COMBO_FIELDS)
            self.complete("Mod Combos", True)
        if self.lighting and self.lighting[0]:
            self.active = "Lighting"
            yield self.active
            apply_lighting(self.kb, *self.lighting)
            self.complete("Lighting", True)
        if self.custom:
            # Changing the independent link can invalidate this session as
            # soon as the acknowledgement is delivered. Do not probe it again.
            self.active = "Custom"
            yield self.active
            if self.releasing:
                self.active = "Vial lock"
                before_release()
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


def validate_native(data):
    """Check the structure before allowing writes to any section."""
    def key(value):
        return (type(value) is int and -1 <= value <= 65535 or
                isinstance(value, str) and bool(value.strip()))

    if not isinstance(data, dict) or type(data.get("version")) is not int:
        raise BackupError("This file does not contain a valid Vial backup.")
    if data["version"] != 1:
        raise BackupError("Vial does not support this backup version.")
    if type(data.get("uid")) is not int:
        raise BackupError("The backup has no valid keyboard ID.")
    if type(data.get("layout_options")) is not int or not -1 <= data["layout_options"] <= 0xffffffff:
        raise BackupError("The layout options are missing or invalid.")
    for field, label in (("layout", "keymap"), ("encoder_layout", "encoder layout")):
        layers = data.get(field)
        if not isinstance(layers, list) or (field == "layout" and not layers):
            raise BackupError(f"The {label} is missing or invalid.")
        for layer in layers:
            if not isinstance(layer, list) or (field == "layout" and not layer):
                raise BackupError(f"The {label} contains an invalid layer.")
            for row in layer:
                if not (isinstance(row, list) and row and all(map(key, row)) and
                        (field == "layout" or len(row) == 2)):
                    raise BackupError(f"The {label} contains an invalid key assignment.")
    sections = {"tap_dance": "Tap Dance", "combo": "Combos",
                "key_override": "Key Overrides", "alt_repeat_key": "Alt Repeat"}
    for field, label in sections.items():
        if not isinstance(data.get(field, []), list):
            raise BackupError(f"The {label} section has an invalid format.")
    for field in ("tap_dance", "combo"):
        for row in data.get(field, []):
            if not (isinstance(row, list) and len(row) == 5 and all(map(key, row[:4])) and
                    (key(row[4]) if field == "combo" else type(row[4]) is int and 0 <= row[4] <= 65535)):
                raise BackupError(f"The {sections[field]} section contains an invalid entry.")
    settings = data.get("settings", {})
    if not isinstance(settings, dict) or not all(key.isdecimal() for key in settings):
        raise BackupError("The QMK Settings section has an invalid format.")


def macro_problem(macros):
    """Check action structure before User key remapping inspects any actions."""
    if not isinstance(macros, list):
        return "The Macros section has an invalid format."
    for slot, macro in enumerate(macros):
        if not isinstance(macro, list):
            return f"M{slot} has an invalid format."
        for act in macro:
            if not isinstance(act, list) or len(act) < 2:
                return f"M{slot} contains an invalid action."
            if act[0] == "text" and len(act) == 2 and isinstance(act[1], str):
                # NUL terminates a slot. The prefix introduces a Vial action.
                if "\0" in act[1] or "\x01" in act[1]:
                    return f"M{slot} contains a reserved control character."
                try:
                    act[1].encode("utf-8")
                except UnicodeEncodeError:
                    return f"M{slot} contains text that Vial cannot encode."
            elif act[0] == "delay" and len(act) == 2 and type(act[1]) is int:
                # Vial stores two nonzero base-255 digits.
                if not 0 <= act[1] < 255 * 255:
                    return f"M{slot} has a delay outside the range of 0–65,024 ms."
            elif act[0] not in ("tap", "down", "up") or not all(type(k) in (int, str) for k in act[1:]):
                return f"M{slot} contains an invalid action."
    return None


def prepare_layout(kb, raw):
    if not raw:
        raise BackupError("The backup file is empty.")
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        raise BackupError("The backup is damaged or uses an unrecognized format.") from None
    validate_native(data)
    if data["layout_options"] == -1:  # Vial uses -1 when layout options are absent.
        data["layout_options"] = kb.layout_options
    has_akt = "akatech" in data
    reason = incompatibility(kb.akt_profile, data) if has_akt else None
    if data["uid"] != kb.keyboard_id:
        reason = "This backup belongs to a different keyboard."
    if reason:
        data.pop("akatech", None)
    plan = RestorePlan(kb, data.get("akatech", {}))
    plan.standard_only = reason
    plan.akt_excluded = has_akt and reason is not None
    if "macro" in data:
        problem = macro_problem(data["macro"])
        if problem:
            plan.skip_macros(data, problem)
    if has_akt:
        plan.prepare_user_keys(data)
    plan.prepare_native(data)
    return plan


def load_layout(window, raw=None):
    editor = window.keymap_editor
    if not supports_akt(editor.device):
        editor.restore_layout(raw)
        window.rebuild()
        return

    from editor.minimi_restore import RestoreDialog, file_problem

    if getattr(window, "akt_restore", None) is not None or getattr(window, "akt_backup", None) is not None:
        return
    for previous in window.findChildren(QDialog, "aktRestoreReport"):
        previous.close()
    try:
        plan = None
        if raw is not None:
            plan = prepare_layout(editor.keyboard, raw)
            if plan.standard_only or plan.skipped:
                message = ((plan.standard_only + " Load only the standard Vial layout?") if plan.standard_only
                           else "Cannot restore " + ", ".join(sorted(plan.skipped)) +
                           ". Continue with the other settings?")
                if QMessageBox.question(window, "Load layout", message, QMessageBox.Yes | QMessageBox.No,
                                        QMessageBox.No) != QMessageBox.Yes:
                    return
        dialog = RestoreDialog(window, plan)
        try:
            dialog.present()
        except ERRORS:
            dialog.reject()
            raise
    except ERRORS as error:
        QMessageBox.warning(window, "Could not restore layout", f"{file_problem(error)}\nNo changes were sent.")
