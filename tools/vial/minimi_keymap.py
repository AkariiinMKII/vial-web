# SPDX-License-Identifier: GPL-2.0-or-later
from functools import lru_cache

from PyQt5.QtCore import QSize, Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QToolButton, QWidget

from editor.keymap_editor import KeymapEditor
from editor.minimi_protocol import (
    ALT_GUI_LEFT, ALT_GUI_RIGHT, CTRL_GUI_LEFT, CTRL_GUI_RIGHT,
    CTRL_CAPS, GRAVE_ESC, BACKSLASH_BACKSPACE, GUI_OFF, SWAP, supports_akt, swap_usages,
)
from keycodes.keycodes import Keycode
from util import KeycodeDisplay


# Compound bindings use Vial's expression parser. Cache just the numeric code
# for this keyboard, so layout or language changes always get fresh legends.
decode_binding = lru_cache(maxsize=256)(Keycode.deserialize)


def usage_label(usage):
    if usage is None:
        return "Off"
    if usage == 0x39:
        return "Caps"
    return KeycodeDisplay.get_label(Keycode.serialize(usage)).split("\n")[-1]


def modifier_label(mods, mapping):
    """QMK packs four modifiers and a common side into five bits."""
    base = 0xe4 if mods & 16 else 0xe0
    mask = 0
    labels = []
    affected = False
    for i in range(4):
        if not mods & (1 << i):
            continue
        usage = base + i
        output = mapping.get(usage, usage)
        affected |= usage != output
        if output is None:
            continue
        if output == 0x39:  # Left Ctrl can become a regular key.
            labels.append("Caps")
        else:
            mask |= 1 << (output - base)
    if mask:
        side = "R" if base == 0xe4 else "L"
        name = {1: "Ctrl", 2: "Shift", 4: "Alt", 8: "Gui"}.get(mask)
        labels.append(side + (name or "".join(c for i, c in enumerate("CSAG") if mask & (1 << i))))
    return "+".join(labels), affected


def output_label(code, mapping):
    """Preview the effective HID output without editing the saved binding."""
    raw = decode_binding(code)
    if raw in (0x7c1c, 0x7c1d):  # Space Cadet Alt holds, shifted number taps
        hold, tap = (0xe2, "(") if raw == 0x7c1c else (0xe6, ")")
        return f"{usage_label(mapping[hold])}/{tap}" if hold in mapping else None
    if 0x52a0 <= raw < 0x52c0:  # One-shot modifier
        label, affected = modifier_label(raw & 31, mapping)
        return (label or "Off") if affected else None
    if not 0 <= raw < 0x5000:
        return None

    tap = raw & 0xff
    if raw < 0x100 or raw >= 0x4000:  # Basic or layer-tap
        return usage_label(mapping[tap]) if tap in mapping else None
    modifier, affected = modifier_label((raw >> 8) & 31, mapping)
    if not affected and tap not in mapping:
        return None
    output = mapping.get(tap, tap)
    if raw >= 0x2000:  # Mod-Tap has two independent outputs.
        return "/".join(part for part in (modifier or "Off", usage_label(output)) if part)
    label = usage_label(output) if output is not None else ""
    return "+".join(part for part in (modifier, label) if part) or "Off"


# Indicators without a side share one state across both lamps.
LAMP_SIZE = QSize(28, 14)
INDICATORS = (
    ("Alt / GUI", "Alt and GUI", (ALT_GUI_LEFT, ALT_GUI_RIGHT)),
    ("Ctrl / GUI", "Control and GUI", (CTRL_GUI_LEFT, CTRL_GUI_RIGHT)),
    ("Ctrl / Caps", "Left Control and Caps Lock", (CTRL_CAPS,)),
    ("Grv / Esc", "Grave and Escape", (GRAVE_ESC,)),
    ("Bsls / Bksp", "Backslash and Backspace", (BACKSLASH_BACKSPACE,)),
    ("Unknown", "Windows / Command keys", (GUI_OFF,)),
)


def lamp_state(applied, pending, bit):
    if applied is None:
        return "Unavailable"
    if bit == GUI_OFF:
        return "Disabled" if applied & bit else "Enabled"
    if pending & bit:
        return "Pending"
    return "Swapped" if applied & bit else "Unswapped"


def lamp_icon(left, right):
    pixmap = QPixmap(LAMP_SIZE * 2)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    for i, state in enumerate((left, right)):
        color = {"Swapped": "#14a879", "Enabled": "#14a879", "Pending": "#d99519"}.get(state, "#89939e")
        painter.setPen(QColor(color))
        painter.setBrush(Qt.NoBrush if state == "Unavailable" else QColor(color))
        painter.drawEllipse(2 + 14 * i, 2, 10, 10)
    painter.end()
    return QIcon(pixmap)


class MiniMiKeymap(KeymapEditor):
    def __init__(self, layout_editor):
        super().__init__(layout_editor)
        self.mapping = {}
        self.status = None
        self.indicator = QWidget()
        grid = QGridLayout(self.indicator)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(0)
        swap_heading = QLabel("Swap")
        swap_heading.setToolTip("Green means swapped. Gray means unswapped.\n"
                                "Amber means waiting for key release. Hollow means status unavailable.")
        gui_heading = QLabel("GUI")
        gui_heading.setToolTip("Green means Windows / Command keys are enabled. Gray means disabled.\n"
                               "Hollow means status unavailable.")
        grid.addWidget(swap_heading, 0, 0)
        grid.addWidget(gui_heading, 1, 0)
        swaps = QHBoxLayout()
        swaps.setSpacing(4)
        grid.addLayout(swaps, 0, 1)
        self.lamps = []
        for label, _, bits in INDICATORS:
            button = QToolButton()
            button.setAutoRaise(True)
            button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
            button.setIconSize(LAMP_SIZE)
            button.setText(label)
            if bits == (GUI_OFF,):
                grid.addWidget(button, 1, 1, Qt.AlignLeft)
            else:
                swaps.addWidget(button)
            self.lamps.append(button)
        self.indicator.hide()
        self.container.parentWidget().layout().insertWidget(1, self.indicator, 0, Qt.AlignLeft)

    def bind_status(self, custom):
        self.custom = custom
        for button in self.lamps:
            button.clicked.connect(custom.watch_host)
        custom.mapping_changed.connect(self.show_mapping)

    def rebuild(self, device):
        decode_binding.cache_clear()
        self.mapping = {}
        self.status = None
        self.indicator.setVisible(supports_akt(device, SWAP))
        if self.device is not device and self.custom.keymap_view is self.indicator:
            self.custom.set_keymap_view(None)
        super().rebuild(device)
        self.show_mapping(None, 0)

    def activate(self):
        if supports_akt(self.device, SWAP):
            self.custom.set_keymap_view(self.indicator)

    def deactivate(self):
        if supports_akt(self.device, SWAP):
            self.custom.set_keymap_view(None)

    def show_mapping(self, applied, pending):
        if not supports_akt(self.device, SWAP) or self.status == (applied, pending):
            return
        previous = self.status[0] if self.status else None
        self.status = applied, pending
        for button, (label, name, bits) in zip(self.lamps, INDICATORS):
            states = [lamp_state(applied, pending, bit) for bit in bits]
            if bits == (GUI_OFF,):
                button.setText({"Enabled": "On", "Disabled": "Off"}.get(states[0], label))
            detail = f"Left: {states[0]} · Right: {states[1]}" if len(bits) == 2 else states[0]
            tooltip = f"{name}\n{detail}"
            if "Pending" in states:
                tooltip += "\nRelease the affected keys to apply the swap."
            button.setAccessibleName(f"{name}. {detail}")
            button.setToolTip(tooltip + "\nClick to refresh.")
            button.setIcon(lamp_icon(states[0], states[-1]))
        if previous != applied:
            self.mapping = swap_usages(applied or 0)
            self.refresh_outputs()
            self.container.update()

    def refresh_layer_display(self):
        super().refresh_layer_display()
        if supports_akt(self.device, SWAP):
            self.refresh_outputs()

    def refresh_outputs(self):
        for key in self.container.widgets:
            if not self.mapping and not getattr(key, "output_label", None):
                key.output_label = None
                continue
            code = self.code_for_widget(key)
            label = output_label(code, self.mapping) if self.mapping and code != "KC_TRNS" else None
            if label or getattr(key, "output_label", None):
                tooltip = Keycode.tooltip(code) or code
                key.setToolTip(f"{tooltip}\nTyping output: {label}" if label else tooltip)
            key.output_label = label
