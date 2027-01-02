# SPDX-License-Identifier: GPL-2.0-or-later
import re
import struct
from typing import NamedTuple

# GetKeyboardId bytes 20..23, little endian. A tab is present when it has content.
SWAP, COMBOS, RGB, BATTERY = 1, 2, 4, 8
STATUS_INDICATORS, LAYER_INDICATORS = 1 << 8, 1 << 9
CONNECTIVITY, POWER = 1 << 10, 1 << 11
USB_INDICATOR, BLE_INDICATOR = 1 << 12, 1 << 13
OUTPUT_INDICATORS = USB_INDICATOR | BLE_INDICATOR
OS_DETECTION, CHANNEL_SEPARATION, DISCONNECT_INACTIVE = 1 << 16, 1 << 17, 1 << 18
USB_DFU, BLE_DFU = 1 << 24, 1 << 25
TRIAL_MANAGEMENT = 1 << 26
USB_UF2 = 1 << 27
UPLOADS = USB_DFU | BLE_DFU
DFU = UPLOADS | TRIAL_MANAGEMENT
CUSTOM = (STATUS_INDICATORS | LAYER_INDICATORS | CONNECTIVITY | POWER |
          OS_DETECTION | CHANNEL_SEPARATION | DISCONNECT_INACTIVE)
KNOWN_CAPABILITIES = CUSTOM | OUTPUT_INDICATORS | SWAP | COMBOS | RGB | BATTERY | DFU | USB_UF2
# Custom offsets are relative to report byte 8. Status rows keep HID values in .vil.
# The tuple index is the four-bit wire code. Keep each HID value with its Watch for label.
STATUS_SOURCE_TABLE = (
    (0, "Disabled"), (1, "NumLock"), (2, "CapsLock"),
    (4, "ScrollLock"), (8, "Compose"), (16, "Kana"),
)
STATUS_SOURCES = tuple(mask for mask, _ in STATUS_SOURCE_TABLE)
# (source byte, source mask, color byte), in profile call order.
STATUS_FIELDS = ((0, 0x0f, 2), (0, 0xf0, 3), (1, 0x0f, 4), (1, 0xf0, 5))
STATUS_SLOTS = len(STATUS_FIELDS)
STATUS_TIMEOUT = 2 + STATUS_SLOTS
LAYER_START = STATUS_TIMEOUT + 1
LAYER_SLOTS = 4
LAYER_STYLE_MASK = 0x3f  # Two layer bits and four color bits.
OVERLAY_BYTE = LAYER_START + 2  # Global Layer 3 behavior, independent of the indicator mapped here.
LAYER3_OUTPUT = 0x80
TIMEOUT_DISABLED = 0x80
AKT_HEADER = b"\x08AKT\x01"
OPTIONS = slice(8, 25)
HOST = slice(25, 28)
REVISION = slice(28, 32)
COMBO_DISABLED = 0x80  # High bit of each trigger byte, independent of its position.
COMBO_FIELDS = slice(8, 19)
COMBO_MAX_SECONDS = 10

# Every build uses the same bits, including when a feature is compiled out.
SLEEP, SWITCHES, IDLE = 14, 15, 16
AUTO_USB = 0x01
INDEPENDENT_VIAL = 0x02
DISCONNECT_ENABLED = 0x04
ANDROID_ONLY = 0x08
AUTO_SWAP = 0x10
HIDE_STATUS_INDICATORS_ON_APPLE = 0x20
HIDE_STATUS_INDICATORS = 0x40
HOLD_STATUS_INDICATORS_ON_LAYER = 0x80

COLOR_IDS = range(1, 15)
STATUS_TICKS = range(2, 31)
SLEEP_MINUTES = (5, 10, 15, 20, 30, 60)
IDLE_SECONDS = {3: 3, 5: 5, 10: 10, 15: 15, 30: 30, 60: 60, 120: 120, 121: 180, 122: 300, 123: 600}
IDLE_CODES = tuple(IDLE_SECONDS)
CUSTOM_CRC = 21  # Wire only. Editors, persistent settings and .vil fields never own this byte.

# Whole bytes and switch bits owned by each Reset button.
SECTION_FIELDS = {
    "Status indicators": (range(LAYER_START), HIDE_STATUS_INDICATORS | HOLD_STATUS_INDICATORS_ON_LAYER),
    "Layer indicators": (range(LAYER_START, LAYER_START + LAYER_SLOTS), 0),
    "Connectivity": ((), AUTO_USB),
    "Power": ((SLEEP, IDLE), 0),
    "Experimental": ((), INDEPENDENT_VIAL | DISCONNECT_ENABLED | ANDROID_ONLY | AUTO_SWAP | HIDE_STATUS_INDICATORS_ON_APPLE),
}


class CustomDataError(ValueError):
    """The Custom frame failed its wire or settings checks."""


def validate_custom(raw):
    # Check the entire logical snapshot, even for a status poll. CRC is cleared at the wire boundary.
    error = "Invalid Custom settings. Check the keyboard firmware."
    if (len(raw) != OPTIONS.stop - OPTIONS.start or any(raw[LAYER_START + LAYER_SLOTS:SLEEP])
            or raw[STATUS_TIMEOUT] not in STATUS_TICKS
            or (raw[SLEEP] & ~TIMEOUT_DISABLED) not in SLEEP_MINUTES
            or (raw[IDLE] & ~TIMEOUT_DISABLED) not in IDLE_CODES):
        raise CustomDataError(error)
    for index, bits, color in STATUS_FIELDS:
        code = (raw[index] & bits) // (bits & -bits)
        if code >= len(STATUS_SOURCES) or (raw[color] & 15) not in COLOR_IDS or (raw[color] >> 4) not in COLOR_IDS:
            raise CustomDataError(error)
    for i in range(LAYER_START, LAYER_START + LAYER_SLOTS):
        allowed = LAYER_STYLE_MASK | (LAYER3_OUTPUT if i == OVERLAY_BYTE else 0)
        if raw[i] & ~allowed or (raw[i] & 15) not in COLOR_IDS:
            raise CustomDataError(error)


def custom_mask(profile):
    """Only fields exposed by this device can be edited, including shared bytes."""
    mask = bytearray(OPTIONS.stop - OPTIONS.start)
    if profile is None:
        return bytes(mask)
    flags = profile.flags
    if flags & STATUS_INDICATORS:
        for index, bits, color in STATUS_FIELDS[:profile.status_indicator_count]:
            mask[index] |= bits
            mask[color] = 0xff
        mask[STATUS_TIMEOUT] = 0xff
        mask[SWITCHES] |= HIDE_STATUS_INDICATORS
        if flags & LAYER_INDICATORS:
            mask[SWITCHES] |= HOLD_STATUS_INDICATORS_ON_LAYER
    if flags & LAYER_INDICATORS:
        for index in range(LAYER_START, LAYER_START + profile.layer_indicator_count):
            mask[index] = LAYER_STYLE_MASK
        if flags & OUTPUT_INDICATORS:
            mask[OVERLAY_BYTE] |= LAYER3_OUTPUT
    if flags & POWER:
        mask[SLEEP] = mask[IDLE] = 0xff
    if flags & OS_DETECTION:
        if flags & SWAP:
            mask[SWITCHES] |= AUTO_SWAP
        if flags & STATUS_INDICATORS:
            mask[SWITCHES] |= HIDE_STATUS_INDICATORS_ON_APPLE
    if flags & CONNECTIVITY:
        mask[SWITCHES] |= AUTO_USB
    if flags & CHANNEL_SEPARATION:
        mask[SWITCHES] |= INDEPENDENT_VIAL
    if flags & DISCONNECT_INACTIVE:
        mask[SWITCHES] |= DISCONNECT_ENABLED
        if flags & OS_DETECTION:
            mask[SWITCHES] |= ANDROID_ONLY
    return bytes(mask)


def merge_options(base, values, mask):
    if len(base) != len(values) or len(values) != len(mask):
        raise ValueError("Unexpected AKT settings size.")
    return bytes((old & ~bits) | (new & bits) for old, new, bits in zip(base, values, mask))


# One bit per physical HID usage pair, in the firmware's report order.
ALT_GUI_LEFT, ALT_GUI_RIGHT = 1, 2
CTRL_GUI_LEFT, CTRL_GUI_RIGHT = 4, 8
CTRL_CAPS, GRAVE_ESC, BACKSLASH_BACKSPACE = 16, 32, 64
GUI_OFF = 0x80
ALT_GUI = ALT_GUI_LEFT | ALT_GUI_RIGHT
SWAP_PAIRS = {
    ALT_GUI_LEFT: (0xe2, 0xe3), ALT_GUI_RIGHT: (0xe6, 0xe7),
    CTRL_GUI_LEFT: (0xe0, 0xe3), CTRL_GUI_RIGHT: (0xe4, 0xe7),
    CTRL_CAPS: (0xe0, 0x39), GRAVE_ESC: (0x35, 0x29), BACKSLASH_BACKSPACE: (0x31, 0x2a),
}


def swap_usages(mask):
    result = {}
    for bit, (a, b) in SWAP_PAIRS.items():
        if mask & bit:
            if a in result or b in result:
                raise ValueError("Conflicting key swaps")
            result[a], result[b] = b, a
    if mask & GUI_OFF:
        # Swaps are symmetric. Block the source of each effective GUI usage.
        for gui in (0xe3, 0xe7):
            result[result.get(gui, gui)] = None
    return result


def host_label(channel, host):
    """The three-bit host code is scoped to the typing transport, even with a pinned Vial link."""
    labels = ("Unknown", "Apple (USB signature)", "Apple (device model)", "Apple (ANCS)",
              "Android (AIS)" if channel else "Windows (USB)",
              "Linux-like (BlueZ)" if channel else "Linux-like (USB)", "Detecting…", "Disconnected")
    return labels[host]


def decode_mapping(data):
    """Decode the three-byte typing status without an additional HID request."""
    applied, target, route = data
    # GUI Off applies to new presses immediately and never waits on a swap.
    if (applied ^ target) & GUI_OFF or route >> 5 > 4:
        raise ValueError("Unexpected keyboard mapping format")
    for mask in (applied, target):
        swap_usages(mask)  # Reject conflicting mappings before displaying either state.
    return route & 3, (route >> 2) & 7, route >> 5, applied, applied ^ target


def reset_section(draft, defaults, section):
    result = bytearray(draft)
    fields, mask = SECTION_FIELDS[section]
    for index in fields:
        result[index] = defaults[index]
    result[SWITCHES] = (draft[SWITCHES] & ~mask) | (defaults[SWITCHES] & mask)
    return bytes(result)


class AktProfile(NamedTuple):
    uid: int
    model: str
    manufacturer: str
    unlock: tuple
    flags: int
    keys: tuple
    modifiers: tuple
    triggers: tuple
    defaults: bytes
    pixel_count: int
    layer_masks: tuple
    status_masks: tuple

    @property
    def layer_indicator_count(self):
        return len(self.layer_masks)

    @property
    def status_indicator_count(self):
        return len(self.status_masks)


def route_error(report):
    # A negative GetKeyboardId reply must match in full, including the empty
    # UID and capability mask. Never infer the route from a name or timeout.
    prefix = bytes(16) + AKT_HEADER[1:] + bytes(4) + b"ROUTE" + bytes(2)
    if report == prefix + bytes([1]):
        return ("Vial follows the typing connection. Switch typing to this Bluetooth "
                "channel, then reload Vial.")
    if report == prefix + bytes([2]):
        return ("Vial is pinned to another connection. Use that connection or click "
                "Release in Custom there, then reconnect on the typing channel.")
    return None


def akt_capabilities(report):
    # Only inspect a real Vial GetKeyboardId response. The base fields are unchanged.
    if len(report) != 32 or not any(report[4:12]) or report[16:20] != AKT_HEADER[1:]:
        return 0
    flags = struct.unpack_from("<I", report, 20)[0]
    if flags & ~KNOWN_CAPABILITIES:
        return 0
    if flags & BLE_DFU and not flags & BATTERY:
        return 0
    if flags & USB_UF2 and not flags & USB_DFU:
        return 0
    if flags & (STATUS_INDICATORS | LAYER_INDICATORS | OUTPUT_INDICATORS) and not flags & RGB:
        return 0
    return flags


def parse_profile(report, definition):
    flags = akt_capabilities(report)
    info = definition.get("akatech")
    model = definition.get("name")
    if (not flags or not isinstance(info, dict) or info.get("protocol") != "AKT"
            or info.get("version") != 1 or type(info.get("capabilities")) is not int
            or info["capabilities"] != flags
            or not isinstance(model, str) or not re.fullmatch(r"[^<>\x00-\x1f]{1,64}", model)
            or bool(flags & RGB) != (definition.get("lighting") == "qmk_rgblight")):
        return None
    indicators = info.get("indicators", {})
    if not isinstance(indicators, dict):
        return None
    pixels = indicators.get("pixels", 0)
    if type(pixels) is not int or pixels not in (range(2, 33) if flags & RGB else (0,)):
        return None
    layers, status = indicators.get("layers", []), indicators.get("status", [])
    for rows, capability, limit in ((layers, LAYER_INDICATORS, LAYER_SLOTS),
                                    (status, STATUS_INDICATORS, STATUS_SLOTS)):
        if (not isinstance(rows, list) or len(rows) > limit or bool(rows) != bool(flags & capability)
                or any(type(mask) is not int or not 0 < mask < (1 << pixels) for mask in rows)):
            return None
    unlock = info.get("unlock")
    manufacturer = info.get("manufacturer", "")
    if (not isinstance(manufacturer, str) or not re.fullmatch(r"[^<>\x00-\x1f]{0,64}", manufacturer)
            or not isinstance(unlock, list) or len(unlock) != 2 or unlock[0] == unlock[1]
            or not all(isinstance(pair, list) and len(pair) == 2 and
                       all(type(i) is int and 0 <= i < 255 for i in pair) for pair in unlock)):
        return None
    keys, mods, triggers, defaults = (), (), (), b""
    if flags & COMBOS:
        names, positions = info.get("keys"), info.get("modifiers")
        values, reserved = info.get("defaults"), info.get("reserved")
        if (not isinstance(names, list) or not 1 <= len(names) <= 64
                or not all(isinstance(k, str) and 1 <= len(k) <= 32 for k in names)
                or not isinstance(positions, list) or not 2 <= len(positions) <= len(names)
                or not isinstance(values, list) or len(values) != 11
                or not all(type(v) is int for v in positions + values + [reserved])
                or not all(0 <= v < len(names) for v in positions + [reserved])
                or len(set(positions)) != len(positions) or reserved in positions):
            return None
        keys, mods = tuple(names), tuple(positions)
        triggers = tuple(i for i in range(len(keys)) if i not in mods and i != reserved)
        if (len(set(values[:7])) != 7 or not set(values[:2]) <= set(mods)
                or not set(values[2:7]) <= set(triggers)
                or not all(1 <= seconds <= COMBO_MAX_SECONDS for seconds in values[7:])):
            return None
        if not flags & BATTERY:
            values = values.copy()
            values[2] |= COMBO_DISABLED
        defaults = bytes(values)
    return AktProfile(int.from_bytes(report[4:12], "little"), model, manufacturer,
                      tuple(map(tuple, unlock)), flags, keys, mods, triggers, defaults,
                      pixels, tuple(layers), tuple(status))


def lighting_write(name, value):
    """Encode a reported VIA byte and predict the byte Suit will return.

    Both directions round down. Use the lowest input that reproduces the
    reported level, so editing a different channel doesn't dim the LEDs.
    """
    scale = {"brightness": 100, "saturation": 100, "hue": 359}.get(name, 255)
    level = (value * scale + 254) // 255
    wire = (level * 255 + scale - 1) // scale
    return wire, (wire * scale // 255) * 255 // scale


def supports_akt(device, feature=KNOWN_CAPABILITIES):
    """Match a verified device advertising any bit in the requested mask."""
    keyboard = getattr(device, "keyboard", None)
    profile = getattr(keyboard, "akt_profile", None)
    return (isinstance(profile, AktProfile) and not getattr(keyboard, "sideload", False)
            and profile.uid == getattr(keyboard, "keyboard_id", None) and bool(profile.flags & feature))


OPCODE = {"Read": 0, "Status": 0, "Defaults": 1, "Preview": 2, "Save": 3,
          "Toggle": 4, "ReadCombos": 5, "ApplyCombos": 6, "Firmware": 7, "PrepareDFU": 8,
          "FirmwareVersion": 9, "StartTrial": 11, "ConfirmTrial": 12, "RollbackTrial": 14,
          "ChangeUpload": 15, "DfuAuth": 16, "Uf2": 17, "ReleaseVial": 18, "ReadSaved": 19}

# The firmware checks its current disconnect policy at exit. No last-minute
# status request is possible once the browser starts tearing the page down.
RELEASE_ON_EXIT = 0xff


def exit_release_report(pin):
    if not pin:
        return b""
    return (AKT_HEADER + bytes((OPCODE["ReleaseVial"], 0, 0xff, pin, RELEASE_ON_EXIT))).ljust(32, b"\0")


def write_payload(values, revision, *, fields=None):
    # Both layouts pad up to the revision. Validate before their lengths become indistinguishable.
    layouts = (OPTIONS, COMBO_FIELDS) if fields is None else (fields,)
    if not any(layout.stop <= REVISION.start and len(values) == layout.stop - layout.start
               for layout in layouts):
        raise ValueError("Unexpected AKT settings size. No changes sent.")
    if len(revision) != REVISION.stop - REVISION.start:
        raise ValueError("Unexpected revision size. Read the settings again.")
    if len(values) == OPTIONS.stop - OPTIONS.start:
        validate_custom(values)
    return values.ljust(REVISION.start - OPTIONS.start, b"\0") + revision


# Firmware reports the physical phase even before the first 100 ms tick.
UNLOCK_READY, UNLOCK_HOLDING, UNLOCK_BLOCKED = range(3)


def valid_unlock_progress(left, maximum, phase):
    if phase == UNLOCK_HOLDING:
        return 0 < left <= maximum
    if phase == UNLOCK_BLOCKED:
        return left == maximum
    return phase == UNLOCK_READY and left in (0, maximum)


def valid_unlock_poll(data):
    """AKT reports tenths remaining and the physical hold phase in bytes 2 and 3."""
    if len(data) != 32:
        return False
    unlocked, pending, left, phase = data[:4]
    if pending == 0:
        return unlocked in (0, 1) and not left and phase == UNLOCK_READY
    return pending == 1 and not unlocked and left > 0 and valid_unlock_progress(left, 50, phase)


def unlock_flags(dev, send):
    from protocol.constants import CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS

    reply = send(dev, bytes((CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS)), retries=2)
    # Two flags and two key positions, followed by FF padding. Reject echoes and late polls.
    if (len(reply) != 32 or reply[0] > 1 or reply[1] > 1 or
            reply[6:] != bytes([0xff]) * 26):
        raise ValueError("Unexpected unlock status")
    return reply[:2]


def lock_and_verify(dev, send):
    from protocol.constants import CMD_VIA_VIAL_PREFIX, CMD_VIAL_LOCK

    try:
        send(dev, bytes((CMD_VIA_VIAL_PREFIX, CMD_VIAL_LOCK)))
    except (OSError, RuntimeError):
        # A lost acknowledgement does not tell us whether Lock took effect.
        # Read the flags without sending a second command that could revoke a new window.
        pass
    return unlock_flags(dev, send) == bytes((0, 0))


def cancel_interrupted_unlock(dev, send):
    """WebHID can reopen the same physical link after losing the unlock dialog."""
    return not unlock_flags(dev, send)[1] or lock_and_verify(dev, send)


def custom_crc(frame):
    """CRC-8/SAE-J1850, excluding the VIA command and B21 itself."""
    crc = 0xff
    for value in frame[1:CUSTOM_CRC] + frame[CUSTOM_CRC + 1:]:
        crc ^= value
        for _ in range(8):
            crc = ((crc << 1) ^ (0x1d if crc & 0x80 else 0)) & 255
    return crc ^ 0xff


class MiniMiProtocol:
    def __init__(self):
        self.sequence = 0

    def request(self, kb, action, payload=b""):
        opcode = OPCODE[action]
        self.sequence = (self.sequence + 1) % 256
        prefix = AKT_HEADER + bytes([opcode, self.sequence])
        # hid_send defaults to one attempt. Never replay a write after a timeout.
        frame = prefix + bytes([255]) + payload
        custom = opcode <= OPCODE["Toggle"] or opcode == OPCODE["ReadSaved"]
        if custom:
            frame = bytearray(frame.ljust(32, b"\0"))
            if len(frame) != 32 or frame[CUSTOM_CRC]:
                raise ValueError("Invalid Custom request. No changes sent.")
            frame[CUSTOM_CRC] = custom_crc(frame)
        reply = bytes(kb.usb_send(kb.dev, bytes(frame)))
        if len(reply) != 32 or reply[:7] != prefix or reply[7] == 255:
            raise ValueError("No reply. Check the active connection, unlock the keyboard and read again.")
        if custom:
            if reply[CUSTOM_CRC] != custom_crc(reply) or reply[7] == 7:
                raise CustomDataError("Custom data check failed. Read the settings again.")
            reply = reply[:CUSTOM_CRC] + b"\0" + reply[CUSTOM_CRC + 1:]
        if reply[7] == 2:
            raise ValueError("Settings changed elsewhere. Read again before editing.")
        if reply[7] == 3:
            raise ValueError("Flash write failed. Settings were not saved.")
        if custom and not reply[7]:
            validate_custom(reply[OPTIONS])
        return reply


class UnsupportedFirmware(ValueError):
    pass


def firmware_identity(reply):
    if len(reply) != 32 or reply[7] or not any(reply[8:]):
        raise UnsupportedFirmware("Invalid firmware identity response.")
    major, minor, revision, build = struct.unpack_from("<BBHI", reply, 8)
    return f"{major}.{minor}.{revision}+{build}", reply[16:].hex() if any(reply[16:]) else None


class FirmwareStatus:
    (UNAVAILABLE, READY, RECEIVING, RECEIVED, TESTING, BUSY, NO_POWER, NO_PEER,
     UNKNOWN_LOADER, SMALL_MTU, NO_SERVICE, TRIAL_NO_POWER) = range(12)

    def __init__(self, reply):
        if len(reply) != 32 or reply[7]:
            raise ValueError("Invalid firmware status.")
        self.typing, self.config, self.state, self.seconds, authorized = reply[8:13]
        self.unlocked = bool(authorized)
        self.transferring = self.state == self.RECEIVING and not self.seconds
        self.loader = reply[13:24].rstrip(b"\0").decode("ascii")
        self.window = reply[24:32]
        if (max(self.typing, self.config) > 3 or self.state > self.TRIAL_NO_POWER or authorized > 1
                or not re.fullmatch(r"[0-9A-Za-z.+-]*", self.loader)):
            raise ValueError("Invalid firmware status.")

    @property
    def trial(self):
        return self.state in (self.TESTING, self.TRIAL_NO_POWER)

    @property
    def bootloader(self):
        if not self.loader or self.state == self.UNKNOWN_LOADER:
            return "MCUboot (unverified)"
        return "MCUboot " + self.loader

    @property
    def usb(self):
        return self.typing == self.config == 0 and self.signed_ready

    @property
    def signed_ready(self):
        return (bool(self.loader) and not self.transferring
                and self.state in (self.READY, self.RECEIVING, self.RECEIVED, self.TESTING))

    @property
    def ble_power_ready(self):
        # Use the keyboard's gate, never a cached host battery percentage.
        # Loader and swap failures can precede the firmware's power check.
        if self.config == 0 or self.typing != self.config:
            return None
        if self.state in (self.NO_POWER, self.TRIAL_NO_POWER):
            return False
        if self.state in (self.READY, self.TESTING, self.RECEIVING, self.RECEIVED,
                          self.NO_PEER, self.SMALL_MTU, self.NO_SERVICE):
            return True
        return None

    @property
    def ble(self):
        return self.signed_ready and self.ble_power_ready is True
