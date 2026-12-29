# SPDX-License-Identifier: GPL-2.0-or-later
import re

MINIMI_VID = 0xA1CA
MINIMI_PID = 0x323E
MINIMI_VIAL_UID = 0x4AAC8091BFB987CF
# Physical keys flanking Space. The two prompts grant separate permissions.
UNLOCK_POSITIONS = ((3, 3), (3, 6))
TIMEOUT_DISABLED = 0x80
MP_VERSION = 7
OPTIONS = slice(8, 25)
HOST = slice(25, 28)
REVISION = slice(28, 32)
COMBO_DISABLED = 0x80  # High bit of each trigger byte, independent of its position.
COMBO_DEFAULTS = bytes((25, 36, 30, 5, 19, 4, 8, 3, 3, 5, 5))
COMBO_FIELDS = slice(8, 8 + len(COMBO_DEFAULTS))

# MP option offsets owned by each section. Together they cover the complete form.
SECTION_FIELDS = {
    "Lock indicators": (0, 1, 2, 3, 4, 5, 9, 10, 11),
    "Layer indicators": (6, 7, 8),
    "Connectivity": (),
    "Power": (14, 16),
    "Experimental": (12, 13),
}


# Connectivity and Experimental each own one bit in the connection byte.
CONNECTION_FLAGS = 15
AUTO_USB = 1
INDEPENDENT_VIAL = 2


# One bit per physical HID usage pair, in the firmware's report order.
ALT_GUI_LEFT, ALT_GUI_RIGHT = 1, 2
CTRL_GUI_LEFT, CTRL_GUI_RIGHT = 4, 8
CTRL_CAPS, GRAVE_ESC, BACKSLASH_BACKSPACE = 16, 32, 64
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
    if not applied & 0x80 or target & 0x80 or route >> 5 > 4:
        raise ValueError("Unexpected keyboard mapping format")
    applied &= 0x7f
    for mask in (applied, target):
        swap_usages(mask)  # Reject conflicting mappings before displaying either state.
    return route & 3, (route >> 2) & 7, route >> 5, applied, applied ^ target


def reset_section(draft, defaults, section):
    result = bytearray(draft)
    for index in SECTION_FIELDS[section]:
        result[index] = defaults[index]
    mask = {"Connectivity": AUTO_USB, "Experimental": INDEPENDENT_VIAL}.get(section, 0)
    result[CONNECTION_FLAGS] = (draft[CONNECTION_FLAGS] & ~mask) | (defaults[CONNECTION_FLAGS] & mask)
    return bytes(result)


def is_minimi_candidate(desc):
    """Enumeration can only narrow down candidates before Vial opens the device."""
    return (isinstance(desc, dict) and desc.get("vendor_id") == MINIMI_VID
            and desc.get("product_id") == MINIMI_PID)


def matches_minimi(desc, uid):
    return is_minimi_candidate(desc) and uid == MINIMI_VIAL_UID


def is_minimi(device):
    keyboard = getattr(device, "keyboard", None)
    return matches_minimi(getattr(device, "desc", None), getattr(keyboard, "keyboard_id", None))


OPCODE = {"Read": 0, "Status": 0, "Defaults": 1, "Preview": 2, "Save": 3,
          "Toggle": 4, "ReadCombos": 5, "ApplyCombos": 6, "Firmware": 7, "PrepareDFU": 8,
          "FirmwareVersion": 9, "StartTrial": 11, "ConfirmTrial": 12, "RollbackTrial": 14,
          "ChangeUpload": 15, "DfuAuth": 16}


def write_payload(values, revision):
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
    """MiniMi++ reports tenths remaining and the physical hold phase in bytes 2 and 3."""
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


class MiniMiProtocol:
    def __init__(self):
        self.sequence = 0

    def request(self, kb, action, payload=b""):
        opcode = OPCODE[action]
        self.sequence = (self.sequence + 1) % 256
        prefix = bytes([8, 0, 77, 80, MP_VERSION, opcode, self.sequence])
        # Do not replay a toggle or Apply after a timeout.
        reply = bytes(kb.usb_send(kb.dev, prefix + bytes([255]) + payload))
        if len(reply) != 32 or reply[:7] != prefix or reply[7] == 255:
            raise ValueError("No reply. Check the active connection, unlock the keyboard and read again.")
        if reply[7] == 2:
            raise ValueError("Settings changed elsewhere. Read again before editing.")
        if reply[7] == 3:
            raise ValueError("Flash write failed. Settings were not saved.")
        return reply


class UnsupportedFirmware(ValueError):
    pass


class FirmwareStatus:
    UF2, MCUBOOT = 1, 2
    (UNAVAILABLE, READY, ARMED, RECEIVING, RECEIVED, TESTING, BUSY,
     NO_POWER, NO_PEER, UNKNOWN_LOADER, SMALL_MTU, NO_SERVICE, TRIAL_NO_POWER) = range(13)

    def __init__(self, reply):
        if len(reply) != 32 or reply[7] or (reply[8], reply[9]) not in (
                (2, self.UF2), (2, self.MCUBOOT), (3, self.MCUBOOT), (4, self.MCUBOOT),
                (5, self.MCUBOOT), (6, self.MCUBOOT), (7, self.MCUBOOT),
                (8, self.UF2), (8, self.MCUBOOT)):
            raise UnsupportedFirmware("Unsupported DFU protocol. Install compatible firmware for this keyboard.")
        self.independent_unlock = reply[8] == 8
        self.usb_signed = reply[9] == self.MCUBOOT and reply[8] >= 3
        self.trial_controls = self.usb_signed and reply[8] >= 4
        self.separate_deadlines = self.usb_signed and reply[8] >= 5
        self.trial_rollback = self.usb_signed and reply[8] >= 6
        self.can_replace = self.usb_signed and reply[8] >= 7
        self.layout, self.typing, self.config, self.state, self.seconds = reply[9:14]
        self.unlocked = reply[14] == 1
        self.transferring = self.separate_deadlines and self.state == self.RECEIVING and not self.seconds
        self.loader = reply[15:24].rstrip(b"\0").decode("ascii")
        self.window = reply[24:32]
        if ((self.trial_controls and self.state == self.ARMED)
                or max(self.typing, self.config) > 3 or self.state > self.TRIAL_NO_POWER or reply[14] > 1
                or not re.fullmatch(r"[0-9A-Za-z.+-]*", self.loader)):
            raise ValueError("Invalid firmware status.")

    def version_label(self, reply):
        # The version is informational. DFU capability comes from the status schema.
        if len(reply) == 32 and reply[7] == 0:
            label = reply[8:].rstrip(b"\0")
            if not label:
                return "Not reported"
            if self.layout == self.UF2 and re.fullmatch(b"[0-9a-f]+(-dirty)?", label):
                return "Build " + label.decode("ascii")
            if self.layout == self.MCUBOOT and re.fullmatch(rb"[0-9]+\.[0-9]+\.[0-9]+\+[0-9]+", label):
                return label.decode("ascii")
        raise UnsupportedFirmware("Invalid firmware version response.")

    @property
    def bootloader(self):
        if self.layout == self.UF2:
            return "UF2 layout (version unknown)"
        if not self.loader or self.state == self.UNKNOWN_LOADER:
            return "MCUboot (unverified)"
        return "MCUboot " + self.loader

    @property
    def usb(self):
        if self.typing != 0 or self.config != 0:
            return False
        if self.layout == self.UF2:
            return self.state == self.READY
        return self.usb_signed and self.signed_ready

    @property
    def signed_ready(self):
        return (self.layout == self.MCUBOOT and bool(self.loader) and not self.transferring
                and (self.state in (self.READY, self.RECEIVING)
                     or (self.trial_controls and self.state in (self.RECEIVED, self.TESTING))))

    @property
    def ble_power_ready(self):
        # Use the keyboard's gate, never a cached host battery percentage.
        # Loader and swap failures can precede the firmware's power check.
        if self.layout != self.MCUBOOT or self.config == 0 or self.typing != self.config:
            return None
        if self.state in (self.NO_POWER, self.TRIAL_NO_POWER):
            return False
        if self.state in (self.READY, self.ARMED, self.RECEIVING, self.RECEIVED,
                          self.NO_PEER, self.SMALL_MTU, self.NO_SERVICE):
            return True
        if self.state == self.TESTING and self.usb_signed:
            return True
        return None

    @property
    def ble(self):
        return self.signed_ready and self.ble_power_ready is True
