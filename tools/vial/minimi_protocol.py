# SPDX-License-Identifier: GPL-2.0-or-later
import re

MINIMI_VID = 0xA1CA
MINIMI_PID = 0x323E
MINIMI_VIAL_UID = 0x4AAC8091BFB987CF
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
          "Toggle": 4, "ReadCombos": 5, "ApplyCombos": 6, "Firmware": 7, "PrepareBLE": 8,
          "FirmwareVersion": 9}


def write_payload(values, revision):
    return values.ljust(REVISION.start - OPTIONS.start, b"\0") + revision


def cancel_interrupted_unlock(dev, send):
    """WebHID can reopen the same physical link after losing the unlock dialog."""
    from protocol.constants import CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS, CMD_VIAL_LOCK

    def status():
        reply = send(dev, bytes((CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS)), retries=2)
        # Status contains two flags and two key positions, followed by FF padding.
        # An echoed command or a late unlock poll must not authorize a Lock.
        if (len(reply) != 32 or reply[0] > 1 or reply[1] > 1 or
                reply[6:] != bytes([0xff]) * 26):
            raise ValueError("Unexpected unlock status")
        return reply[:2]

    if not status()[1]:
        return True
    send(dev, bytes((CMD_VIA_VIAL_PREFIX, CMD_VIAL_LOCK)))
    # A dispatcher that ignores Lock echoes it just like a successful one.
    return status() == bytes((0, 0))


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
     NO_POWER, NO_PEER, UNKNOWN_LOADER, SMALL_MTU) = range(11)

    def __init__(self, reply):
        if len(reply) != 32 or reply[7] or reply[8] != 2 or reply[9] not in (self.UF2, self.MCUBOOT):
            raise UnsupportedFirmware("Unsupported DFU protocol. Install matching MiniMi++ firmware.")
        self.layout, self.typing, self.config, self.state, self.seconds = reply[9:14]
        self.unlocked = reply[14] == 1
        self.loader = reply[15:24].rstrip(b"\0").decode("ascii")
        self.window = reply[24:32]
        if (max(self.typing, self.config) > 3 or self.state > self.SMALL_MTU or reply[14] > 1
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
        return self.layout == self.UF2 and self.state == self.READY and self.typing == self.config == 0

    @property
    def ble(self):
        return (self.layout == self.MCUBOOT and self.config == self.typing != 0
                and bool(self.loader) and self.state in (self.READY, self.RECEIVING))
