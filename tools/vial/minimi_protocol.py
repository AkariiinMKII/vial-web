# SPDX-License-Identifier: GPL-2.0-or-later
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


def is_minimi(device):
    return getattr(getattr(device, "keyboard", None), "keyboard_id", None) == MINIMI_VIAL_UID


OPCODE = {"Read": 0, "Status": 0, "Defaults": 1, "Preview": 2, "Save": 3,
          "Toggle": 4, "ReadCombos": 5, "ApplyCombos": 6, "Firmware": 7, "PrepareBLE": 8}


def write_payload(values, revision):
    return values.ljust(REVISION.start - OPTIONS.start, b"\0") + revision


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


class FirmwareStatus:
    UF2, MCUBOOT = 1, 2
    (UNAVAILABLE, READY, ARMED, RECEIVING, RECEIVED, TESTING, BUSY,
     NO_POWER, NO_PEER, UNKNOWN_LOADER, SMALL_MTU) = range(11)

    def __init__(self, reply):
        if len(reply) != 32 or reply[7] or reply[8] != 1 or reply[9] not in (self.UF2, self.MCUBOOT):
            raise ValueError("Firmware upgrade support could not be verified.")
        self.layout, self.typing, self.config, self.state, self.seconds = reply[9:14]
        self.loader = reply[14:24].rstrip(b"\0").decode("ascii")
        self.window = reply[24:32]
        if max(self.typing, self.config) > 3 or self.state > self.SMALL_MTU:
            raise ValueError("Invalid firmware status.")

    @property
    def usb(self):
        return self.layout == self.UF2 and self.state == self.READY and self.typing == self.config == 0

    @property
    def ble(self):
        return (self.layout == self.MCUBOOT and self.config == self.typing != 0
                and bool(self.loader) and self.state in (self.READY, self.RECEIVING))
