"""Vial identification and layout fixtures, independent of the device VID/PID."""
from editor.minimi_protocol import KNOWN_CAPABILITIES, LAYER_INDICATORS, STATUS_INDICATORS, RGB, parse_profile

UID = 0x4AAC8091BFB987CF


def identity(uid=UID, flags=KNOWN_CAPABILITIES):
    return (b"\x06\0\0\0" + uid.to_bytes(8, "little") + bytes(4) + b"AKT\x01" + flags.to_bytes(4, "little")).ljust(32, b"\0")


def definition(flags=KNOWN_CAPABILITIES, model="MiniMi++", shift=36):
    names = [str(i) for i in range(47)]
    names[25], names[shift] = "Left-Shift", "Right-Shift"
    return {"name": model, "lighting": "qmk_rgblight" if flags & RGB else "none",
            "akatech": dict(protocol="AKT", version=1, capabilities=flags, keys=names,
                             indicators=dict(pixels=4 if flags & RGB else 0,
                                             status=[3, 12] if flags & STATUS_INDICATORS else [],
                                             layers=[3, 12, 15] if flags & LAYER_INDICATORS else []),
                             unlock=[[3, 3], [3, 6]], modifiers=[25, shift, 37, 38, 39, 43], reserved=28,
                             defaults=[25, shift, 30, 5, 19, 4, 8, 3, 3, 5, 5])}


PROFILE = parse_profile(identity(), definition())
