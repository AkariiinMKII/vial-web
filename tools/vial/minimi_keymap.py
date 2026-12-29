# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import QToolButton

from editor.keymap_editor import KeymapEditor
from editor.minimi_protocol import is_minimi
from keycodes.keycodes import Keycode
from util import KeycodeDisplay


def output_label(code):
    """Decode MiniMi++ Vial v6 bindings without modifying the saved keycode."""
    raw = Keycode.deserialize(code)
    # Space Cadet uses dedicated keycodes for Alt holds with shifted taps.
    if raw == 0x7c1c:  # KC_LAPO
        return "LGui/("
    if raw == 0x7c1d:  # KC_RAPC
        return "RGui/)"
    if 0x52A0 <= raw < 0x52C0:  # One-shot modifier
        return modifier_label(raw & 31) if uses_alt_gui(raw) else None
    if not 0 <= raw < 0x5000:
        return None

    tap = raw & 0xff
    mods = (raw >> 8) & 31
    tap_changes = tap in (0xe2, 0xe3, 0xe6, 0xe7)
    if not tap_changes and not (raw < 0x4000 and uses_alt_gui(mods)):
        return None
    if tap_changes:
        tap ^= 1  # Left and right Alt/GUI usages are adjacent.
    label = KeycodeDisplay.get_label(Keycode.serialize(tap)).split("\n")[-1]
    if raw < 0x100 or raw >= 0x4000:  # Basic or layer-tap
        return label
    modifier = modifier_label(mods)
    if not label:
        return modifier
    if raw >= 0x2000:  # Mod-tap, hold first
        return f"{modifier}/{label}"
    return f"{modifier}+{label}"


def uses_alt_gui(mods):
    return bool(mods & 0x0c)


def modifier_label(mods):
    # QMK uses bit 4 for the side. Alt and GUI are bits 2 and 3.
    # Both bits set still participate, even though the resulting chord is identical.
    mods = (mods & ~0x0c) | ((mods & 4) << 1) | ((mods & 8) >> 1)
    side = "R" if mods & 16 else "L"
    mask = mods & 15
    names = {1: "Ctrl", 2: "Shift", 4: "Alt", 8: "Gui"}
    return side + (names.get(mask) or "".join(c for i, c in enumerate("CSAG") if mask & (1 << i)))


class MiniMiKeymap(KeymapEditor):
    def __init__(self, layout_editor):
        super().__init__(layout_editor)
        self.swapped = None
        self.indicator = QToolButton()
        self.indicator.setAutoRaise(True)
        self.indicator.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.indicator.setToolTip("Click to refresh the typing output. Highlighted labels show the applied mapping.")
        self.indicator.hide()
        self.container.parentWidget().layout().insertWidget(1, self.indicator, 0, Qt.AlignLeft)

    def bind_status(self, custom):
        self.custom = custom
        self.indicator.clicked.connect(custom.watch_host)
        custom.mapping_changed.connect(self.show_mapping)

    def rebuild(self, device):
        self.swapped = None
        self.indicator.setVisible(is_minimi(device))
        if self.device is not device and self.custom.keymap_view is self.indicator:
            self.custom.set_keymap_view(None)
        super().rebuild(device)

    def activate(self):
        if is_minimi(self.device):
            self.custom.set_keymap_view(self.indicator)

    def deactivate(self):
        if is_minimi(self.device):
            self.custom.set_keymap_view(None)

    def show_mapping(self, swapped, pending):
        if not is_minimi(self.device):
            return
        label = {None: "Unavailable", True: "Swapped", False: "Unswapped"}[swapped]
        color = "#d99519" if pending else "#14a879" if swapped else "#89939e"
        text = "Alt / GUI   " + label + (" · Release Alt and GUI" if pending else "")
        if self.indicator.text() != text:
            dot = QPixmap(32, 32)
            dot.setDevicePixelRatio(2)
            dot.fill(Qt.transparent)
            painter = QPainter(dot)
            painter.setRenderHint(QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(3, 3, 10, 10)
            painter.end()
            self.indicator.setIcon(QIcon(dot))
            self.indicator.setText(text)
        if swapped != self.swapped:
            self.swapped = swapped
            self.refresh_layer_display()

    def refresh_layer_display(self):
        super().refresh_layer_display()
        if not is_minimi(self.device):
            return
        for key in self.container.widgets:
            code = self.code_for_widget(key)
            key.output_label = output_label(code) if self.swapped else None
            if key.output_label:
                key.setToolTip(f"{key.tooltip or code}\nTyping output: {key.output_label}")
