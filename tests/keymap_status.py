"""Run with the installed MiniMi++ GUI on PYTHONPATH and Qt offscreen."""
from types import SimpleNamespace

from PyQt5.QtWidgets import QApplication, QWidget

from editor.layout_editor import LayoutEditor
from editor.minimi_custom import MiniMi
from editor.minimi_keymap import MiniMiKeymap, output_label
from editor.minimi_protocol import MINIMI_VIAL_UID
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
    keyboard_id=MINIMI_VIAL_UID, keys=keys, encoders=[], layers=4, macro_count=0,
    tap_dance_count=0, custom_keycodes=None, midi=None, supported_features=[],
    vial_protocol=6, set_layout_options=lambda opts: None,
    layout={(layer, 0, i): code if layer == 0 else "KC_A"
            for i, code in enumerate(codes) for layer in range(4)},
)
recreate_keyboard_keycodes(keyboard)

for raw, code in ((0x7c1c, "KC_LAPO"), (0x7c1d, "KC_RAPC")):
    assert Keycode.serialize(raw) == code and Keycode.deserialize(code) == raw
for code in ("KC_LSPO", "KC_RSPC", "KC_LCPO", "KC_RCPC"):
    assert output_label(code) is None

# Check all the Vial Mod palette wrappers, including unchanged Alt+GUI chords.
for entry in KEYCODES_MODIFIERS:
    if not (entry.masked or entry.qmk_id.startswith("OSM(")):
        continue
    code = entry.qmk_id.replace("(kc)", "(KC_A)")
    raw = Keycode.deserialize(code)
    assert raw, code
    mods = (raw >> 8 if entry.masked else raw) & 31
    assert bool(output_label(code)) == bool(mods & 12), code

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
    assert output_label(code) == expected, code

window = QWidget()
custom = MiniMi()
editor = MiniMiKeymap(LayoutEditor())
editor.bind_status(custom)
TabbedKeycodes.set_tray(editor.tabbed_keycodes)
window.setLayout(editor)
editor.rebuild(device)
window.show()
app.processEvents()
before = keyboard.layout.copy()
original = [(key.text, key.mask_text) for key in editor.container.widgets]
assert editor.indicator.isVisible()

# Configured on USB, typing on CH2. Pending swaps keep the applied labels.
custom.show_host(bytes((2, 3, 7)))
assert "Release" in editor.indicator.text()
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
custom.show_host(bytes((2, 3, 4)))
assert "Unswapped" in editor.indicator.text()
assert not any(key.output_label for key in editor.container.widgets)
custom.show_host(bytes((2, 3, 5)))
custom.clear_host()
assert "Unavailable" in editor.indicator.text()
assert not any(key.output_label for key in editor.container.widgets)
assert keyboard.layout == before

device.desc["product_id"] = 0xFFFF
editor.rebuild(device)
assert not editor.indicator.isVisible()
assert not any(hasattr(key, "output_label") for key in editor.container.widgets)
device.desc["product_id"] = 0x323E
keyboard.keyboard_id = 1
editor.rebuild(device)
assert not editor.indicator.isVisible()
assert not any(hasattr(key, "output_label") for key in editor.container.widgets)
print("Keymap: applied labels, held modifiers, layers, disconnect and unrelated keyboard PASS")
