# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton
from editor.minimi_panel import MiniMiPanel, PanelComboBox, PanelSlider, indicator_grid, note
from editor.minimi_protocol import (
    BATTERY, COMBOS, RGB, COMBO_DISABLED, COMBO_FIELDS, COMBO_MAX_SECONDS,
    REVISION, supports_akt, write_payload,
)

COMBO_LABELS = (
    ("Battery level", "Shows the charge immediately. Hold to keep it visible."),
    ("Travel mode", "Locks input and turns off Bluetooth. Use the same combo to exit. "
                    "Release all keys when the LEDs breathe green."),
    ("Deep sleep", "Sleeps on battery power. Release all keys when the LEDs breathe green."),
    ("Bootloader", "Enters UF2 mode for a firmware update. Keeps your settings."),
    ("Factory reset", "Restores defaults, clears all Bluetooth pairings and restarts on CH1."),
)


class ModCombos(MiniMiPanel):
    capability = COMBOS

    def __init__(self):
        super().__init__()
        self.revision = None
        self.key_pickers = []
        self.hold_time_sliders = []
        self.enable_checkboxes = []
        self.reset_buttons = []
        self.loading = False

        self.descriptions = []

        def picker(title):
            field = PanelComboBox()
            field.setAccessibleName(title)
            field.currentIndexChanged.connect(self.changed)
            self.key_pickers.append(field)
            return field

        def block(title, description, enable=None):
            grid = indicator_grid(self.section(title))
            if enable is not None:
                grid.addWidget(enable, 0, 0, Qt.AlignTop)
            row = QHBoxLayout()
            row.setSpacing(14)
            label = note(description)
            if enable is not None:
                self.descriptions.append(label)
            row.addWidget(label, 1, Qt.AlignTop)
            button = QPushButton("Reset")
            row.addWidget(button, 0, Qt.AlignTop)
            first = 1 if enable is not None else 0
            grid.addLayout(row, 0, first, 1, 4 - first)
            button.setAccessibleName(f"Reset {title}")
            button.setToolTip("Restore factory defaults for this section. Click Apply to save.")
            button.clicked.connect(lambda checked, i=len(self.reset_buttons): self.reset_section(i))
            self.reset_buttons.append(button)
            return grid

        grid = block("Global modifiers", "Hold both modifiers in either order, then press the trigger last. "
                     "Use only these three keys. Pressing another key or releasing one early cancels the timer. "
                     "To retry, press the trigger again with only the modifiers held.")
        grid.addWidget(note("Combos use the original key positions. Each enabled combo needs a unique trigger."),
                       2, 0, 1, 4)
        for i, title in enumerate(("Modifier 1", "Modifier 2")):
            grid.addWidget(QLabel(title), 1, i * 2)
            grid.addWidget(picker(title), 1, i * 2 + 1)

        for i, (title, description) in enumerate(COMBO_LABELS):
            enable = QCheckBox("Enable")
            enable.setAccessibleName(f"Enable {title}")
            enable.setChecked(True)
            enable.toggled.connect(self.changed)
            self.enable_checkboxes.append(enable)
            grid = block(title, description, enable)
            key_label = QLabel("Trigger key")
            trigger = picker(f"{title} trigger key")
            enable.toggled.connect(key_label.setEnabled)
            enable.toggled.connect(trigger.setEnabled)
            grid.addWidget(key_label, 1, 0)
            grid.addWidget(trigger, 1, 1)
            if i == 0:
                self.battery_section = grid.parentWidget()
                continue
            slider = PanelSlider(Qt.Horizontal)
            slider.setRange(1, COMBO_MAX_SECONDS)
            slider.setPageStep(1)
            slider.setSingleStep(1)
            slider.setAccessibleName(f"{title} timeout")
            self.hold_time_sliders.append(slider)
            label = QLabel(f"Timeout   {COMBO_MAX_SECONDS} s")
            label.setMinimumWidth(label.sizeHint().width())
            label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            slider.valueChanged.connect(lambda seconds, field=label: field.setText(f"Timeout   {seconds} s"))
            slider.valueChanged.connect(self.changed)
            label.setText("Timeout   1 s")
            enable.toggled.connect(label.setEnabled)
            enable.toggled.connect(slider.setEnabled)
            grid.addWidget(label, 1, 2, Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(slider, 1, 3)

        actions = self.footer()
        self.read = QPushButton("Read")
        self.read.clicked.connect(lambda: self.exchange(False))
        actions.addWidget(self.read)
        self.apply = QPushButton("Apply")
        self.apply.setToolTip("Save all Mod Combos to the keyboard and cancel active combo timers.")
        self.apply.clicked.connect(lambda: self.exchange(True))
        actions.addWidget(self.apply)
        self.apply.setEnabled(False)

    def rebuild(self, device):
        super().rebuild(device)
        self.revision = None
        self.panel.setEnabled(False)
        self.apply.setEnabled(False)
        if self.valid():
            profile = device.keyboard.akt_profile
            self.battery_section.setVisible(supports_akt(device, BATTERY))
            self.defaults = profile.defaults
            self.loading = True
            try:
                for i, field in enumerate(self.key_pickers):
                    field.clear()
                    for pos in (profile.modifiers if i < 2 else profile.triggers):
                        field.addItem(profile.keys[pos].replace("-", " "), pos)
                for label, (_, text) in zip(self.descriptions, COMBO_LABELS):
                    if not supports_akt(device, RGB):
                        text = text.replace("the LEDs breathe green", "the indicator stays on")
                    label.setText(text)
            finally:
                self.loading = False
            self.exchange(False)

    def reset_section(self, section):
        indices = (0, 1) if section == 0 else (section + 1,)
        for index in indices:
            picker = self.key_pickers[index]
            picker.setCurrentIndex(picker.findData(self.defaults[index] & ~COMBO_DISABLED))
        if section:
            self.enable_checkboxes[section - 1].setChecked(not self.defaults[section + 1] & COMBO_DISABLED)
        if section >= 2:
            self.hold_time_sliders[section - 2].setValue(self.defaults[section + 5])
        self.changed()

    def encode(self):
        positions = bytearray(p.currentData() for p in self.key_pickers)
        for i, enable in enumerate(self.enable_checkboxes, 2):
            if not enable.isChecked():
                positions[i] |= COMBO_DISABLED
        return bytes(positions) + bytes(s.value() for s in self.hold_time_sliders)

    @staticmethod
    def unique_keys(values):
        triggers = [v for v in values[2:7] if not v & COMBO_DISABLED]
        return values[0] != values[1] and len(set(triggers)) == len(triggers)

    def changed(self):
        if self.loading:
            return
        values = self.encode()
        valid = self.unique_keys(values)
        self.apply.setEnabled(valid and self.revision is not None)
        self.status.setText("Apply saves all sections and cancels active combo timers." if valid else
                            "Choose two different modifiers and a unique trigger for each enabled combo.")

    def display(self, values):
        positions = values[:2] + bytes(v & ~COMBO_DISABLED for v in values[2:7])
        indices = [p.findData(v) for p, v in zip(self.key_pickers, positions)]
        if (len(values) != len(self.defaults) or -1 in indices or not self.unique_keys(values)
                or any(not 1 <= seconds <= COMBO_MAX_SECONDS for seconds in values[7:])):
            raise ValueError("Invalid combo settings. Check the keyboard firmware.")
        self.loading = True
        try:
            for picker, index in zip(self.key_pickers, indices):
                picker.setCurrentIndex(index)
            for enable, value in zip(self.enable_checkboxes, values[2:7]):
                enable.setChecked(not (value & COMBO_DISABLED))
            for slider, seconds in zip(self.hold_time_sliders, values[7:]):
                slider.setValue(seconds)
        finally:
            self.loading = False

    def exchange(self, writing):
        try:
            payload = b""
            if writing:
                if not self.apply.isEnabled():
                    return
                payload = write_payload(self.encode(), self.revision, fields=COMBO_FIELDS)
            reply = self.request("ApplyCombos" if writing else "ReadCombos", payload)
            if reply[7] or (writing and reply[COMBO_FIELDS] != payload[:len(self.defaults)]):
                raise ValueError("Combo settings rejected. Read again to check the keyboard.")
            self.display(reply[COMBO_FIELDS])
            self.revision = reply[REVISION]
            self.panel.setEnabled(True)
            self.apply.setEnabled(True)
            self.status.setText("Saved to keyboard. Active combo timers canceled." if writing else
                                "Apply saves all sections and cancels active combo timers.")
        except (RuntimeError, OSError, ValueError, TypeError) as error:
            self.revision = None
            self.apply.setEnabled(False)
            self.status.setText(str(error))
