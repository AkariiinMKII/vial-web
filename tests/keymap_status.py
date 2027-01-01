"""Run with the installed MiniMi++ GUI on PYTHONPATH and Qt offscreen."""
from types import SimpleNamespace
from unittest.mock import patch

from PyQt5.QtWidgets import QApplication, QWidget

from about_keyboard import AboutKeyboard
from editor.layout_editor import LayoutEditor
from editor.minimi_custom import MiniMi
from editor.minimi_keymap import MiniMiKeymap, decode_binding, output_label
from akt_fixture import PROFILE, UID
from editor.minimi_protocol import ALT_GUI, GUI_OFF, POWER, SWAP, decode_mapping, swap_usages
from keycodes.keycodes import KEYCODES_MODIFIERS, Keycode, recreate_keyboard_keycodes
from kle_serial import Key
from protocol.dynamic import ProtocolDynamic
from tabbed_keycodes import TabbedKeycodes
from vial_device import VialKeyboard

app = QApplication([])
# Rebuild the shared palette after each device change. Only a validated AKT
# identity can advertise basic Repeat with no Alt Repeat entries.
probe = ProtocolDynamic()
probe.vial_protocol, probe.via_protocol, probe.layers = 6, 9, 4
probe.custom_keycodes, probe.midi, probe.supported_settings = None, None, []
for profile, uid, sideload, extra, slots, basic, alt in (
    (PROFILE, UID, False, 0x81, 0, True, False),
    (None, UID, False, 0x81, 0, False, False),
    (PROFILE, UID, False, 0x01, 0, False, False),
    (PROFILE, UID, True, 0x81, 0, False, False),
    (PROFILE, UID + 1, False, 0x81, 0, False, False),
    (None, UID, False, 0, 4, True, True),
):
    probe.akt_profile, probe.keyboard_id, probe.sideload = profile, uid, sideload
    probe.usb_send = lambda *args, **kwargs: bytes([8, 8, 0, slots]) + bytes(27) + bytes([extra])
    probe.reload_dynamic()
    recreate_keyboard_keycodes(probe)
    assert probe.alt_repeat_key_count == slots
    for name, visible in (("QK_REPEAT_KEY", basic), ("QK_ALT_REPEAT_KEY", alt),
                          ("QK_CAPS_WORD_TOGGLE", bool(extra & 1))):
        assert Keycode.qmk_id_to_keycode[name].hidden == (not visible)
    if basic and not alt:
        assert Keycode.deserialize("QK_REPEAT_KEY") == 0x7c79
        desc = dict(manufacturer_string="AKT", product_string="Keyboard", vendor_id=1, product_id=2, path="hid")
        about = AboutKeyboard(SimpleNamespace(keyboard=probe, desc=desc, title=lambda: "Keyboard"))
        assert "Repeat Key: yes" in about.textarea.toPlainText().splitlines()
        assert "Alt Repeat Key entries: unsupported" in about.textarea.toPlainText()
        about.close()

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
    (0x7009, "GUI_ON GUI_OFF GUI_TOGG"),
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
grid = editor.indicator.layout()
swap_heading = grid.itemAtPosition(0, 0).widget()
gui_heading = grid.itemAtPosition(1, 0).widget()
assert swap_heading.text() == "Swap" and gui_heading.text() == "GUI"
assert swap_heading.isVisible() and gui_heading.isVisible()
assert len(editor.lamps) == 6
swaps, gui = editor.lamps[:-1], editor.lamps[-1]
assert all(" / " in button.text() for button in swaps)
assert gui.text() == "Unknown" and gui.isVisible()
assert swaps[0].geometry().left() - swap_heading.geometry().right() > 12
assert gui.geometry().left() == swaps[0].geometry().left()
assert all(button.geometry().bottom() < gui.geometry().top() for button in swaps)
assert swaps[-1].geometry().right() < editor.indicator.width()
assert gui.geometry().bottom() < editor.indicator.height()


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
assert all("Unswapped" in button.toolTip() for button in swaps)
assert gui.text() == "On" and "Enabled" in gui.toolTip()
assert "Typing output" not in editor.container.widgets[0].tooltip
assert not any(key.output_label for key in editor.container.widgets)
show(3)
custom.clear_host()
assert all("Unavailable" in button.toolTip() for button in editor.lamps)
assert gui.text() == "Unknown" and all(color[3] == 0 for color in lamp_colors(gui))
assert not any(key.output_label for key in editor.container.widgets)
assert keyboard.layout == before
assert decode_binding.cache_info().hits > 0

# A single-side action must leave the opposite hand untouched.
show(1 | 8)
assert custom.mapping.text() == "Left only"
on, off = lamp_colors(editor.lamps[0])
assert on != off and on[3] == off[3] == 255
assert lamp_colors(editor.lamps[1]) == (off, on)
assert all(lamp_colors(b) == (off, off) for b in swaps[2:])
assert lamp_colors(gui) == (on, on)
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
assert all("Swapped" in b.toolTip() and "Right:" not in b.toolTip() for b in swaps[2:])
assert all(lamp_colors(b) == (on, on) for b in swaps[2:])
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

# GUI Off follows the effective output, even during a deferred swap.
show(GUI_OFF)
assert lamp_colors(gui) == (off, off) and "Disabled" in gui.toolTip()
assert gui.text() == "Off" and "Disabled" in gui.accessibleName()
assert all(lamp_colors(b) == (off, off) for b in swaps)
assert custom.swap_channel == 2 and custom.mapping.text() == "Unswapped"
assert [key.output_label for key in editor.container.widgets[:7]] == [
    None, "Off", None, "Off", None, "Off", "Off/B"]
assert output_label("LGUI(KC_C)", editor.mapping) == "C"
assert output_label("LAG(KC_D)", editor.mapping) == "LAlt+D"
assert output_label("LCTL_T(KC_RGUI)", editor.mapping) == "LCtrl/Off"
assert output_label("MAGIC_NO_GUI", editor.mapping) is None
show(GUI_OFF | ALT_GUI, GUI_OFF)
assert lamp_colors(gui) == (off, off) and "Pending" in swaps[0].toolTip()
assert [key.output_label for key in editor.container.widgets[:7]] == [
    "Off", "LAlt", "Off", "RAlt", "C", "RAlt", "LAlt/B"]
assert output_label("KC_LAPO", editor.mapping) == "Off/("
show(GUI_OFF | 4)
assert output_label("KC_LCTRL", editor.mapping) == "Off"
assert output_label("KC_LGUI", editor.mapping) == "LCtrl"
show(0)
assert lamp_colors(gui) == (on, on) and gui.text() == "On"
assert "Enabled" in gui.accessibleName()
assert not any(key.output_label for key in editor.container.widgets)
assert keyboard.layout == before

# Transparent bindings keep Vial's own legend and tooltip, even above a swapped or blocked key.
for layer in (1, 3):
    keyboard.layout[layer, 0, 0] = "KC_TRNS"
keyboard.layout[2, 0, 0] = "KC_GRAVE"
show(1 | 32)
for layer, explicit in ((1, 0), (3, 2)):
    editor.switch_layer(explicit)
    assert editor.container.widgets[0].output_label == ("LGui" if explicit == 0 else "Esc")
    editor.switch_layer(layer)
    key = editor.container.widgets[0]
    for flags in (1 | 32, GUI_OFF | 1 | 32, 0, 1 | 32):
        show(flags)
        assert key.text == Keycode.find("KC_TRNS").label and key.output_label is None
        assert "Typing output" not in key.tooltip
    assert keyboard.layout[layer, 0, 0] == "KC_TRNS"
editor.switch_layer(0)
assert editor.container.widgets[0].output_label == "LGui"

# Reject conflicting swaps, inconsistent GUI status and invalid configuration pins.
for data in ((5, 0, 0), (0, 10, 0), (0, 20, 0), (0, 0, 160), (GUI_OFF, 0, 0), (0, GUI_OFF, 0)):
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
print("Keymap: basic and alternate Repeat visibility, applied labels, held modifiers, layers, disconnect and unrelated keyboard PASS")
