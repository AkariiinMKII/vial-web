"""Run with the installed MiniMi++ GUI on PYTHONPATH and Qt offscreen."""
from types import SimpleNamespace
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication, QWidget

from editor.layout_editor import LayoutEditor
from editor.minimi_custom import MiniMi
from editor.minimi_keymap import MiniMiKeymap, decode_binding, output_label
from akt_fixture import PROFILE, UID
from editor.minimi_protocol import ALT_GUI, POWER, SWAP, decode_mapping, swap_usages
from keycodes.keycodes import KEYCODES_MODIFIERS, Keycode, recreate_keyboard_keycodes
from kle_serial import Key
from tabbed_keycodes import TabbedKeycodes
from vial_device import VialKeyboard

app = QApplication([])
codes = [
    "KC_LALT", "KC_LGUI", "KC_RALT", "KC_RGUI", "LALT(KC_C)", "OSM(MOD_RGUI)",
    "LGUI_T(KC_B)", "KC_A", "LT1(KC_RALT)", "LCA(KC_C)", "LAG(KC_D)", "AG_TOGG",
    "KC_LAPO", "KC_RAPC",
]
keys = []
for i in range(len(codes)):
    key = Key()
    key.col = key.x = i
    key.row = 0
    key.layout_index = -1
    keys.append(key)

device = VialKeyboard({"vendor_id": 0xa1ca, "product_id": 0x323e})
keyboard = device.keyboard = SimpleNamespace(
    keyboard_id=UID, akt_profile=PROFILE, keys=keys, encoders=[], layers=4, macro_count=0,
    tap_dance_count=0, custom_keycodes=None, midi=None, supported_features=[],
    vial_protocol=6, set_layout_options=lambda opts: None,
    layout={(layer, 0, i): code if layer == 0 else "KC_A"
            for i, code in enumerate(codes) for layer in range(4)},
)
recreate_keyboard_keycodes(keyboard)

# Verify the Quantum entries as Vial serializes them, independently of the firmware tests.
for first, aliases in (
    (0x7000, "CL_SWAP CL_NORM"),
    (0x7005, "LAG_SWP LAG_NRM RAG_SWP RAG_NRM"),
    (0x700c, "GE_SWAP GE_NORM BS_SWAP BS_NORM"),
    (0x7014, "AG_SWAP AG_NORM AG_TOGG LCG_SWP LCG_NRM RCG_SWP RCG_NRM CG_SWAP CG_NORM CG_TOGG"),
):
    for raw, alias in enumerate(aliases.split(), first):
        canonical = Keycode.serialize(raw)
        assert canonical.startswith("MAGIC_") and alias in Keycode.find(canonical).alias, (alias, canonical)
        assert Keycode.deserialize(canonical) == raw

both = swap_usages(ALT_GUI)
for raw, code in ((0x7c1c, "KC_LAPO"), (0x7c1d, "KC_RAPC")):
    assert Keycode.serialize(raw) == code and Keycode.deserialize(code) == raw
for code in ("KC_LSPO", "KC_RSPC", "KC_LCPO", "KC_RCPC"):
    assert output_label(code, both) is None

# Check all the Vial Mod palette wrappers, including unchanged Alt+GUI chords.
for entry in KEYCODES_MODIFIERS:
    if not (entry.masked or entry.qmk_id.startswith("OSM(")):
        continue
    code = entry.qmk_id.replace("(kc)", "(KC_A)")
    raw = Keycode.deserialize(code)
    assert raw, code
    mods = (raw >> 8 if entry.masked else raw) & 31
    assert bool(output_label(code, both)) == bool(mods & 12), code

for code, expected in {
    "OSM(MOD_LALT|MOD_LGUI)": "LAG",
    "OSM(MOD_RSFT|MOD_RALT|MOD_RGUI)": "RSAG",
    "OSM(MOD_MEH)": "LCSG",
    "OSM(MOD_HYPR)": "LCSAG",
    "LCAG(KC_C)": "LCAG+C",
    "HYPR(KC_X)": "LCSAG+X",
    "RCAG_T(KC_A)": "RCAG/A",
    "ALL_T(KC_A)": "LCSAG/A",
    "LALT_T(KC_RGUI)": "LGui/RAlt",
    "LALT(KC_NO)": "LGui",
    "LT4(KC_A)": None,
    "AG_TOGG": None,
}.items():
    assert output_label(code, both) == expected, code

window = QWidget()
custom = MiniMi()
editor = MiniMiKeymap(LayoutEditor())
editor.bind_status(custom)
TabbedKeycodes.set_tray(editor.tabbed_keycodes)
window.setLayout(editor)
with patch.object(custom, "exchange"):
    custom.rebuild(device)
editor.rebuild(device)
window.show()
app.processEvents()
before = keyboard.layout.copy()
original = [(key.text, key.mask_text) for key in editor.container.widgets]
assert editor.indicator.isVisible()
heading = editor.indicator.layout().itemAt(0).widget()
assert heading.text() == "Swap" and heading.isVisible()
assert editor.lamps[0].geometry().left() - heading.geometry().right() > 12
assert len(editor.lamps) == 5
assert all(" / " in button.text() for button in editor.lamps)


def lamp_colors(button):
    image = button.icon().pixmap(button.iconSize()).toImage()
    assert image.width() == image.height() * 2
    return tuple(image.pixelColor(image.width() * x // 4, image.height() // 2).getRgb()
                 for x in (1, 3))


def show(applied, target=None):
    custom.show_host(bytes((applied, applied if target is None else target, 0x2e)))


# Configured on USB, typing on CH2. Pending swaps keep the applied labels.
show(3, 0)
assert "Release" in editor.lamps[0].toolTip() and "Pending" not in editor.lamps[1].toolTip()
assert [key.output_label for key in editor.container.widgets] == [
    "LGui", "LAlt", "RGui", "RAlt", "LGui+C", "RAlt", "LAlt/B", None, "RGui", "LCG+C", "LAG+D", None,
    "LGui/(", "RGui/)",
]
assert [(key.text, key.mask_text) for key in editor.container.widgets] == original
editor.container.grab()
editor.switch_layer(1)
assert not any(key.output_label for key in editor.container.widgets)
editor.switch_layer(0)
assert editor.container.widgets[0].output_label == "LGui"
show(0)
assert all("Unswapped" in button.toolTip() for button in editor.lamps)
assert "Typing output" not in editor.container.widgets[0].tooltip
assert not any(key.output_label for key in editor.container.widgets)
show(3)
custom.clear_host()
assert all("Unavailable" in button.toolTip() for button in editor.lamps)
assert not any(key.output_label for key in editor.container.widgets)
assert keyboard.layout == before
assert decode_binding.cache_info().hits > 0

# A single-side action must leave the opposite hand untouched.
show(1 | 8)
assert custom.mapping.text() == "Left only"
on, off = lamp_colors(editor.lamps[0])
assert on != off and on[3] == off[3] == 255
assert lamp_colors(editor.lamps[1]) == (off, on)
assert all(lamp_colors(b) == (off, off) for b in editor.lamps[2:])
assert "Left: Swapped · Right: Unswapped" in editor.lamps[0].toolTip()
assert "Left: Unswapped · Right: Swapped" in editor.lamps[1].toolTip()
assert [k.output_label for k in editor.container.widgets[:4]] == ["LGui", "LAlt", None, "RCtrl"]
show(2 | 4)
assert custom.mapping.text() == "Right only"
assert [k.output_label for k in editor.container.widgets[:4]] == [None, "LCtrl", "RGui", "RAlt"]
assert output_label("LCTL_T(KC_RGUI)", editor.mapping) == "LGui/RAlt"
assert output_label("KC_RCTRL", editor.mapping) is None
assert output_label("KC_RCTRL", swap_usages(12)) == "RGui"

# Three swaps with mirrored lamps. Ctrl/Caps crosses the HID modifier and key fields.
show(16 | 32 | 64)
assert all("Swapped" in b.toolTip() and "Right:" not in b.toolTip() for b in editor.lamps[2:])
assert all(lamp_colors(b) == (on, on) for b in editor.lamps[2:])
for code, expected in {
    "KC_LCTRL": "Caps", "KC_CAPSLOCK": "LCtrl", "KC_RCTRL": None,
    "KC_ESCAPE": chr(96), "KC_GRAVE": "Esc", "KC_BSLASH": "Bksp", "KC_BSPACE": chr(92),
    "OSM(MOD_LCTL)": "Caps", "LCTL_T(KC_A)": "Caps/A", "LCTL(KC_ESC)": "Caps+" + chr(96),
    "LT1(KC_CAPS)": "LCtrl", "KC_NONUS_BSLASH": None, "KC_LAPO": None,
}.items():
    assert output_label(code, editor.mapping) == expected, code

# Only mapping changes need to recalculate previews. An amber light keeps the old output.
with patch.object(editor, "refresh_outputs", wraps=editor.refresh_outputs) as refresh:
    show(112)
    show(112, 96)
    show(112, 96)
    assert "Pending" in editor.lamps[2].toolTip()
    left, right = lamp_colors(editor.lamps[2])
    assert left == right and left not in (on, off)
    refresh.assert_not_called()
    show(96)
    refresh.assert_called_once()

# A transparent key inherits Base on a momentary layer, then 2/1/0 on the function layer.
for layer in (1, 3):
    keyboard.layout[layer, 0, 0] = "KC_TRNS"
keyboard.layout[2, 0, 0] = "KC_GRAVE"
show(1 | 32)
editor.switch_layer(1)
assert editor.container.widgets[0].output_label == "LGui"
editor.switch_layer(3)
assert editor.container.widgets[0].output_label == "Esc"
assert keyboard.layout[3, 0, 0] == "KC_TRNS"

# Reject conflicting or unknown swap bits and invalid configuration pins.
for data in ((5, 0, 0), (0, 10, 0), (0, 20, 0), (0, 0, 160), (0xff, 0, 0), (0, 0xff, 0)):
    show(1)
    custom.show_host(bytes(data))
    assert not editor.mapping and not custom.toggle_swap.isEnabled()

for pin in range(5):
    for channel in range(4):
        for host in range(8):
            data = bytes((9, 6, (pin << 5) | (host << 2) | channel))
            assert decode_mapping(data) == (channel, host, pin, 9, 15)

# Keymap indicators follow SWAP even if there is no Custom preview or OS detection.
keyboard.akt_profile = PROFILE._replace(flags=SWAP)
with patch.object(custom, "exchange") as read:
    custom.rebuild(device)
    read.assert_called_once_with("Status")
editor.rebuild(device)
show(3)
assert editor.indicator.isVisible() and editor.mapping and not custom.valid()
assert custom.status_panel.isHidden() and not custom.toggle_swap.isEnabled()
keyboard.akt_profile = PROFILE._replace(flags=POWER)
editor.rebuild(device)
assert not editor.indicator.isVisible() and not editor.mapping
assert not any(getattr(key, "output_label", None) for key in editor.container.widgets)

keyboard.akt_profile = None
editor.rebuild(device)
assert decode_binding.cache_info().currsize == 0
assert not editor.indicator.isVisible()
assert not any(hasattr(key, "output_label") for key in editor.container.widgets)
keyboard.akt_profile = PROFILE
keyboard.keyboard_id = 1
editor.rebuild(device)
assert not editor.indicator.isVisible()
assert not any(hasattr(key, "output_label") for key in editor.container.widgets)
print("Keymap: applied labels, held modifiers, layers, disconnect and unrelated keyboard PASS")
