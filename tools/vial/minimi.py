# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QMessageBox,
    QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)
from editor.basic_editor import BasicEditor
from editor.rgb_configurator import RGBConfigurator
from protocol.constants import CMD_VIA_LIGHTING_SAVE

PANEL_WIDTH = 740
UID = 0x4AAC8091BFB987CF
TIMEOUT_DISABLED = 0x80
MP_VERSION = 7
OPTIONS = slice(8, 25)
HOST = slice(25, 28)
REVISION = slice(28, 32)
LOCKS = [(0, "Disabled"), (1, "Num Lock"), (2, "Caps Lock"), (4, "Scroll Lock"),
         (8, "Compose"), (16, "Kana")]
COLORS = ["Red", "Orange", "Yellow", "Lime", "Green", "Teal", "Cyan", "Azure",
          "Blue", "Purple", "Magenta", "Rose", "White", "Black (off)"]


def is_minimi(device):
    return getattr(getattr(device, "keyboard", None), "keyboard_id", None) == UID


def color_picker():
    picker = QComboBox()
    for i, name in enumerate(COLORS):
        color = QColor.fromHsv(i * 30, 255, 255) if i < 12 else QColor(name.split()[0])
        swatch = QPixmap(16, 16)
        swatch.fill(Qt.transparent)
        painter = QPainter(swatch)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(color)
        painter.setPen(QColor(128, 128, 128, 160))
        painter.drawRoundedRect(1, 1, 14, 14, 4, 4)
        painter.end()
        picker.addItem(QIcon(swatch), name, i + 1)
    return picker


def note(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def caption(text):
    label = QLabel(text)
    font = label.font()
    if font.pointSizeF() > 0:
        font.setPointSizeF(max(10, font.pointSizeF() - 1))
    label.setFont(font)
    return label


def indicator_grid(group):
    grid = QGridLayout(group)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(6)
    grid.setColumnMinimumWidth(0, 86)
    for col in range(1, 4):
        grid.setColumnStretch(col, 1)
    return grid


class MiniMiPanel(BasicEditor):
    def __init__(self):
        super().__init__()
        self.sequence = 0
        self.panel = QScrollArea()
        self.panel.setFrameShape(QFrame.NoFrame)
        self.panel.setWidgetResizable(True)
        self.panel.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.addWidget(self.panel, 1)
        content = QWidget()
        content.setMaximumWidth(PANEL_WIDTH)
        content.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        sections = QVBoxLayout(content)
        sections.setSpacing(12)
        self.panel.setWidget(content)

        self.sections = sections

    def section(self, title):
        group = QGroupBox(title)
        self.sections.addWidget(group)
        return group

    def footer(self):
        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(8, 0, 8, 0)
        self.status = note("")
        footer_layout.addWidget(self.status)
        actions = QHBoxLayout()
        footer_layout.addLayout(actions)
        actions.addStretch()
        self.addWidget(footer)
        return actions

    def valid(self):
        return is_minimi(self.device)

    def request(self, opcode, payload=b""):
        self.sequence = (self.sequence + 1) % 256
        prefix = bytes([8, 0, 77, 80, MP_VERSION, opcode, self.sequence])
        kb = self.device.keyboard
        # Do not replay a toggle or Apply after a timeout.
        reply = bytes(kb.usb_send(kb.dev, prefix + bytes([255]) + payload))
        if len(reply) != 32 or reply[:7] != prefix or reply[7] == 255:
            raise ValueError("No reply. Check the active connection, unlock the keyboard and read again.")
        if reply[7] == 2:
            raise ValueError("Settings changed elsewhere. Read again before editing.")
        if reply[7] == 3:
            raise ValueError("Flash write failed. Settings were not saved.")
        return reply


# MP option offsets owned by each section. Together they cover the complete form.
SECTION_FIELDS = {
    "Lock indicators": (0, 1, 2, 3, 4, 5, 9, 10, 11),
    "Layer indicators": (6, 7, 8),
    "Connectivity": (15,),
    "Power": (14, 16),
    "Experimental": (12, 13),
}


class MiniMi(MiniMiPanel):
    def __init__(self, device_list=None):
        super().__init__()
        self.device_list = device_list
        self.loading = False
        self.lock_pairs = []
        self.layer_colors = []
        self.resets = {}

        def reset(group):
            title = group.title()
            button = QPushButton("Reset")
            button.setAccessibleName(f"Reset {title}")
            button.setToolTip("Restore factory defaults for this section. Preview or save to apply.")
            button.clicked.connect(lambda checked: self.exchange("Defaults", title))
            self.resets[title] = button
            return button

        def first_row(group, widget):
            row = QHBoxLayout()
            row.addWidget(widget)
            row.addStretch()
            row.addWidget(reset(group))
            return row

        locks = self.section("Lock indicators")
        grid = indicator_grid(locks)
        self.show_locks = QCheckBox("Show lock indicators")
        grid.addLayout(first_row(locks, self.show_locks), 0, 0, 1, 4)
        for col, title in enumerate(["LED pair", "Watch for", "When on", "When off"]):
            grid.addWidget(caption(title), 1, col)
        for row, pair in enumerate(("Left", "Right"), 2):
            grid.addWidget(QLabel(pair), row, 0)
            source = QComboBox()
            for value, name in LOCKS:
                source.addItem(name, value)
            off, on = color_picker(), color_picker()
            self.lock_pairs.append((source, off, on))
            for col, (field, label) in enumerate(((source, "lock"), (on, "on color"), (off, "off color")), 1):
                field.setAccessibleName(f"{pair} {label}")
                grid.addWidget(field, row, col)
        duration = QSlider(Qt.Horizontal)
        duration.setRange(2, 30)  # Firmware units are 100 ms.
        duration.setPageStep(5)
        duration.setAccessibleName("Lock indicator timeout")
        duration.setToolTip("Time before the layer color or RGB effect returns")
        self.timeout = duration
        self.duration_label = QLabel()
        duration.valueChanged.connect(self.show_duration)
        self.show_duration(duration.value())
        grid.addWidget(QLabel("Timeout"), 4, 0)
        grid.addWidget(duration, 4, 1)
        grid.addWidget(self.duration_label, 4, 2, Qt.AlignLeft | Qt.AlignVCenter)
        self.hold_locks = QCheckBox("Keep lock indicators visible while a layer key is held")
        grid.addWidget(self.hold_locks, 5, 0, 1, 4)

        layers = self.section("Layer indicators")
        grid = QGridLayout(layers)
        grid.setHorizontalSpacing(14)
        grid.addWidget(reset(layers), 0, 3, 2, 1, Qt.AlignTop | Qt.AlignRight)
        for index, title in enumerate(("Layer 1 · Left", "Layer 2 · Right", "Layer 3 · Both")):
            picker = color_picker()
            picker.setAccessibleName(title)
            self.layer_colors.append(picker)
            grid.setColumnStretch(index, 1)
            grid.addWidget(caption(title), 0, index)
            grid.addWidget(picker, 1, index)

        connectivity = self.section("Connectivity")
        layout = QVBoxLayout(connectivity)
        self.auto_usb = QCheckBox("Automatically switch to USB")
        layout.addLayout(first_row(connectivity, self.auto_usb))
        layout.addWidget(note("When you plug in a USB data cable, typing and Vial switch to USB together. "
                              "Turn this off to stay on Bluetooth when connected."))

        power = self.section("Power")
        grid = QGridLayout(power)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(3, 1)
        grid.addWidget(reset(power), 0, 3, Qt.AlignTop | Qt.AlignRight)

        def timer(row, name, intervals):
            enabled = QCheckBox(f"Enable {name}")
            label = QLabel("After")
            interval = QComboBox()
            interval.setAccessibleName(f"{name.capitalize()} after")
            for value, text in intervals:
                interval.addItem(text, value)
            enabled.toggled.connect(interval.setEnabled)
            enabled.toggled.connect(label.setEnabled)
            enabled.setChecked(True)
            grid.addWidget(enabled, row, 0)
            grid.addWidget(label, row, 1)
            grid.addWidget(interval, row, 2)
            return enabled, interval

        # MP v7 stores seconds through 120 and reserves codes 121–123 for longer delays.
        self.idle_enabled, self.idle_interval = timer(0, "idle mode", [
            (3, "3 s"), (5, "5 s"), (10, "10 s"), (15, "15 s"), (30, "30 s"),
            (60, "1 min"), (120, "2 min"), (121, "3 min"), (122, "5 min"), (123, "10 min")])
        self.sleep_enabled, self.sleep_interval = timer(1, "deep sleep", [
            (n, "1 h" if n == 60 else f"{n} min") for n in (5, 10, 15, 20, 30, 60)])
        grid.addWidget(note("Idle pauses background RGB and battery updates on USB and Bluetooth. "
                            "Deep sleep applies on battery power only. Travel mode has its own 5-second timeout."),
                       2, 0, 1, 4)

        experimental = self.section("Experimental")
        layout = QVBoxLayout(experimental)
        self.auto_swap = QCheckBox("Auto-swap Alt and GUI on Apple devices")
        self.auto_disable = QCheckBox("Auto-disable lock indicators on Apple devices")
        layout.addLayout(first_row(experimental, self.auto_swap))
        layout.addWidget(self.auto_disable)
        layout.setSpacing(8)
        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setFrameShadow(QFrame.Sunken)
        layout.addWidget(divider)

        summary = QGridLayout()
        summary.setHorizontalSpacing(8)
        summary.setVerticalSpacing(4)
        self.output, self.host, self.mapping = QLabel(), QLabel(), QLabel()
        for col, (title, value) in enumerate([
            ("Connection", self.output), ("Detected host", self.host), ("Alt / GUI", self.mapping)
        ]):
            summary.setColumnStretch(col, (3, 4, 3)[col])
            summary.addWidget(caption(title), 0, col)
            font = value.font()
            font.setBold(True)
            value.setFont(font)
            value.setAccessibleName(title)
            summary.addWidget(value, 1, col)
        self.toggle_swap = QPushButton("Toggle")
        self.toggle_swap.setAccessibleName("Toggle Alt and GUI on the current output")
        self.toggle_swap.setToolTip("Toggle Alt and GUI without applying other edits.")
        self.toggle_swap.clicked.connect(lambda: self.exchange("Toggle"))
        summary.addWidget(self.toggle_swap, 1, 3)
        self.host_error = note("Host detection unavailable")
        summary.addWidget(self.host_error, 2, 0, 1, 4)
        layout.addLayout(summary)
        hint = caption("With Auto-swap on, switching outputs or reconnecting resets manual changes. "
                       "With it off, manual changes carry across outputs until restart. "
                       "Bluetooth detection is experimental.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.host_timer = QTimer(experimental)
        self.host_timer.setInterval(2000)
        self.host_timer.timeout.connect(self.refresh_host)
        self.clear_host()

        actions = self.footer()
        self.buttons = {}
        for action, title, hint in [
            ("Read", "Read", "Replace the form with the current settings, including temporary changes."),
            ("Defaults", "Load defaults", "Load factory values into the form only."),
            ("Preview", "Preview", "Apply all settings until the keyboard restarts."),
            ("Save", "Save to keyboard", "Keep all settings after the keyboard restarts."),
        ]:
            button = QPushButton(title)
            button.setToolTip(hint)
            button.clicked.connect(lambda checked, a=action: self.exchange(a))
            actions.addWidget(button)
            self.buttons[action] = button
        # Each LED pair sends off before on.
        self.indicators = [field for pair in self.lock_pairs for field in pair] + self.layer_colors
        for picker in (*self.indicators, self.idle_interval, self.sleep_interval):
            picker.currentIndexChanged.connect(self.changed)
        for toggle in (self.show_locks, self.hold_locks, self.auto_swap, self.auto_disable,
                       self.idle_enabled, self.sleep_enabled, self.auto_usb):
            toggle.toggled.connect(self.changed)
        self.timeout.valueChanged.connect(self.changed)

    def show_duration(self, ticks):
        self.duration_label.setText(f"{ticks * 100} ms")
        self.timeout.setAccessibleDescription(self.duration_label.text())

    def update_controls(self):
        enabled = self.show_locks.isChecked()
        self.auto_disable.setEnabled(enabled)
        active = False
        for source, off, on in self.lock_pairs:
            source.setEnabled(enabled)
            watched = enabled and source.currentData() != 0
            off.setEnabled(watched)
            on.setEnabled(watched)
            active |= watched
        for field in (self.timeout, self.duration_label, self.hold_locks):
            field.setEnabled(active)

    def changed(self):
        if not self.loading:
            self.update_controls()
            self.status.setText("Unsaved changes. Preview to test or save to keep them.")

    @staticmethod
    def dropdown_title(device, transport=None):
        # Keep the canonical device title for About and other Vial screens.
        link = transport or device.desc.get("minimi_transport")
        return f"{device.title()} [{link}]" if link else device.title()

    def rebuild(self, device):
        super().rebuild(device)
        self.revision = None
        self.clear_host()
        self.panel.setEnabled(False)
        for action in ("Preview", "Save"):
            self.buttons[action].setEnabled(False)
        if self.valid():
            self.exchange("Read")

    def encode(self):
        def timer(enabled, interval):
            return interval.currentData() | (0 if enabled.isChecked() else TIMEOUT_DISABLED)

        indicators = bytes(field.currentData() for field in self.indicators)
        return indicators + bytes((
            self.timeout.value(), self.hold_locks.isChecked(), not self.show_locks.isChecked(),
            self.auto_swap.isChecked(), self.auto_disable.isChecked(),
            timer(self.sleep_enabled, self.sleep_interval), self.auto_usb.isChecked(),
            timer(self.idle_enabled, self.idle_interval),
        ))

    def display(self, values):
        colors, flags = values[:9], values[9:]
        timeout, hold, hide, swap, disable, sleep, auto_usb, idle = flags
        indices = [field.findData(value) for field, value in zip(self.indicators, colors)]
        idle_index = self.idle_interval.findData(idle & ~TIMEOUT_DISABLED)
        sleep_index = self.sleep_interval.findData(sleep & ~TIMEOUT_DISABLED)
        if (len(colors) != len(self.indicators) or -1 in indices or min(sleep_index, idle_index) < 0
                or not self.timeout.minimum() <= timeout <= self.timeout.maximum()
                or max(hold, hide, swap, disable, auto_usb) > 1):
            raise ValueError("Invalid settings received. Check the keyboard firmware.")
        self.loading = True
        try:
            for field, index in zip(self.indicators, indices):
                field.setCurrentIndex(index)
            self.timeout.setValue(timeout)
            self.hold_locks.setChecked(bool(hold))
            self.show_locks.setChecked(not hide)
            self.auto_swap.setChecked(bool(swap))
            self.auto_disable.setChecked(bool(disable))
            self.auto_usb.setChecked(bool(auto_usb))
            self.idle_enabled.setChecked(not (idle & TIMEOUT_DISABLED))
            self.idle_interval.setCurrentIndex(idle_index)
            self.sleep_enabled.setChecked(not (sleep & TIMEOUT_DISABLED))
            self.sleep_interval.setCurrentIndex(sleep_index)
        finally:
            self.loading = False
        self.panel.setEnabled(True)
        self.update_controls()
        for action in ("Preview", "Save"):
            self.buttons[action].setEnabled(True)

    def activate(self):
        self.refresh_host()
        self.host_timer.start()

    def deactivate(self):
        self.host_timer.stop()

    def refresh_host(self):
        if (self.valid() and self.panel.isEnabled()
                and self.panel.isActiveWindow() and not self.host.visibleRegion().isEmpty()):
            self.exchange("Status")

    def clear_host(self, message="Host detection unavailable"):
        for value in (self.output, self.host, self.mapping):
            value.setText("—")
        self.swap_channel = None
        self.toggle_swap.setEnabled(False)
        self.host_error.setText(message)
        self.host_error.show()

    def show_host(self, data):
        hosts = ("Unknown", "Apple (USB signature)", "Apple (device model)",
                 "Apple (ANCS)", "Windows (USB)", "Linux-like (USB)", "Detecting…", "Disconnected")
        if len(data) != 3 or data[1] >= len(hosts) or data[2] > 3:
            self.clear_host("Host detection unavailable. Check the keyboard firmware.")
            return
        channel, host, flags = data
        swapped = bool(flags & 1)
        pending = bool(flags & 2)
        self.swap_channel = channel if host != 7 and not pending else None
        self.toggle_swap.setEnabled(self.swap_channel is not None)
        self.host_error.setVisible(pending)
        if pending:
            self.host_error.setText("Release Alt and GUI to finish switching.")
        self.output.setText(f"Bluetooth CH{channel}" if channel else "USB")
        if self.device_list is not None and self.device_list.currentIndex() >= 0:
            title = self.dropdown_title(self.device, "BLE" if channel else "USB")
            if self.device_list.currentText() != title:
                self.device_list.setItemText(self.device_list.currentIndex(), title)
        self.host.setText(hosts[host])
        self.mapping.setText("—" if host == 7 else "Swapped" if swapped else "Original")

    def exchange(self, action, section=None):
        writing = action in ("Preview", "Save")
        opcode = {"Read": 0, "Status": 0, "Defaults": 1, "Preview": 2, "Save": 3, "Toggle": 4}[action]
        try:
            payload = b""
            if action == "Toggle":
                if self.swap_channel is None:
                    return
                payload = bytes([self.swap_channel])
            elif writing:
                if self.revision is None:
                    raise ValueError("Read the keyboard settings before applying changes.")
                payload = self.encode().ljust(20, b"\0") + self.revision
            reply = self.request(opcode, payload)
            if reply[7] == 4:
                self.show_host(reply[HOST])
                self.host_error.setText("Output changed. Check the current output and try again.")
                self.host_error.show()
                return
            if reply[7] or (writing and reply[OPTIONS] != payload[:OPTIONS.stop - OPTIONS.start]):
                raise ValueError("Settings rejected. Read again to check current values.")
            self.show_host(reply[HOST])
            if action in ("Status", "Toggle"):
                return
            values = reply[OPTIONS]
            if section is not None:
                draft = bytearray(self.encode())
                for index in SECTION_FIELDS[section]:
                    draft[index] = values[index]
                self.display(draft)
                self.status.setText(f"{section} reset to defaults. Preview or save to apply.")
                return
            self.display(values)
            if action != "Defaults":
                self.revision = reply[REVISION]
            self.status.setText({
                "Read": "Settings loaded from the keyboard.",
                "Defaults": "Defaults loaded. Preview or save to update the keyboard.",
                "Preview": "Applied temporarily. Restarting the keyboard restores the last saved settings.",
                "Save": "Saved to keyboard. These settings will persist after restart.",
            }[action])
        except (RuntimeError, OSError, ValueError, TypeError) as error:
            self.clear_host("Check the keyboard output and reconnect Vial on the same connection.")
            if action != "Status":
                self.status.setText(str(error))


# Indices follow the 47-key firmware transform. These are the printed positions,
# so editing a Vial layer cannot make the travel exit chord unreachable.
KEY_NAMES = (
    "Esc Q W E R T Y U I O P Backspace Delete "
    "Tab A S D F G H J K L ; Enter "
    "Left-Shift Z X C V B N M , . Up Right-Shift "
    "Left-Ctrl Left-GUI Left-Alt Lower Space Raise Right-Alt Left Down Right"
).split()
MOD_POSITIONS = (25, 36, 37, 38, 39, 43)
TRIGGERS = [i for i in range(len(KEY_NAMES)) if i not in MOD_POSITIONS and i != 28]
COMBO_DISABLED = 0x80  # High bit of each trigger byte, independent of its position.
COMBO_DEFAULTS = bytes((25, 36, 30, 5, 19, 4, 8, 3, 3, 5, 5))
COMBO_FIELDS = slice(8, 8 + len(COMBO_DEFAULTS))
COMBO_LABELS = (
    ("Battery level", "Shows the charge immediately. Hold to keep it visible."),
    ("Travel mode", "Locks input and turns off Bluetooth. Use the same combo to exit. "
                    "Release all keys when the LEDs breathe green."),
    ("Deep sleep", "Sleeps on battery power. Release all keys when the LEDs breathe green."),
    ("Bootloader", "Enters UF2 mode for a firmware update. Keeps your settings."),
    ("Factory reset", "Resets settings and restarts. Keeps Bluetooth pairings."),
)


class ModCombos(MiniMiPanel):
    def __init__(self):
        super().__init__()
        self.revision = None
        self.pickers = []
        self.sliders = []
        self.enables = []
        self.resets = []
        self.loading = False

        def picker(title, positions):
            field = QComboBox()
            field.setAccessibleName(title)
            for pos in positions:
                field.addItem(KEY_NAMES[pos].replace("-", " "), pos)
            field.currentIndexChanged.connect(self.changed)
            self.pickers.append(field)
            return field

        def block(title, description, enable=None):
            grid = indicator_grid(self.section(title))
            if enable is not None:
                grid.addWidget(enable, 0, 0, Qt.AlignTop)
            row = QHBoxLayout()
            row.setSpacing(14)
            row.addWidget(note(description), 1, Qt.AlignTop)
            button = QPushButton("Reset")
            row.addWidget(button, 0, Qt.AlignTop)
            first = 1 if enable is not None else 0
            grid.addLayout(row, 0, first, 1, 4 - first)
            button.setAccessibleName(f"Reset {title}")
            button.setToolTip("Restore factory defaults for this section. Click Apply to save.")
            button.clicked.connect(lambda checked, i=len(self.resets): self.reset_section(i))
            self.resets.append(button)
            return grid

        grid = block("Global modifiers", "Hold both modifiers in either order, then press the trigger last. "
                     "Use only these three keys. Pressing another key or releasing one early cancels the timer. "
                     "To retry, press the trigger again with only the modifiers held.")
        grid.addWidget(note("Combos use the original key positions. Each enabled combo needs a unique trigger."),
                       2, 0, 1, 4)
        for i, title in enumerate(("Modifier 1", "Modifier 2")):
            grid.addWidget(QLabel(title), 1, i * 2)
            grid.addWidget(picker(title, MOD_POSITIONS), 1, i * 2 + 1)

        for i, (title, description) in enumerate(COMBO_LABELS):
            enable = QCheckBox("Enable")
            enable.setAccessibleName(f"Enable {title}")
            enable.setChecked(True)
            enable.toggled.connect(self.changed)
            self.enables.append(enable)
            grid = block(title, description, enable)
            key_label = QLabel("Trigger key")
            trigger = picker(f"{title} trigger key", TRIGGERS)
            enable.toggled.connect(key_label.setEnabled)
            enable.toggled.connect(trigger.setEnabled)
            grid.addWidget(key_label, 1, 0)
            grid.addWidget(trigger, 1, 1)
            if i == 0:
                continue
            slider = QSlider(Qt.Horizontal)
            slider.setRange(1, 5)
            slider.setPageStep(1)
            slider.setSingleStep(1)
            slider.setAccessibleName(f"{title} timeout")
            self.sliders.append(slider)
            label = QLabel()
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
            self.exchange(False)

    def reset_section(self, section):
        indices = (0, 1) if section == 0 else (section + 1,)
        for index in indices:
            picker = self.pickers[index]
            picker.setCurrentIndex(picker.findData(COMBO_DEFAULTS[index]))
        if section:
            self.enables[section - 1].setChecked(True)
        if section >= 2:
            self.sliders[section - 2].setValue(COMBO_DEFAULTS[section + 5])
        self.changed()

    def encode(self):
        positions = bytearray(p.currentData() for p in self.pickers)
        for i, enable in enumerate(self.enables, 2):
            if not enable.isChecked():
                positions[i] |= COMBO_DISABLED
        return bytes(positions) + bytes(s.value() for s in self.sliders)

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
        indices = [p.findData(v) for p, v in zip(self.pickers, positions)]
        if (len(values) != len(COMBO_DEFAULTS) or -1 in indices or not self.unique_keys(values)
                or any(not 1 <= seconds <= 5 for seconds in values[7:])):
            raise ValueError("Invalid combo settings. Check the keyboard firmware.")
        self.loading = True
        try:
            for picker, index in zip(self.pickers, indices):
                picker.setCurrentIndex(index)
            for enable, value in zip(self.enables, values[2:7]):
                enable.setChecked(not (value & COMBO_DISABLED))
            for slider, seconds in zip(self.sliders, values[7:]):
                slider.setValue(seconds)
        finally:
            self.loading = False

    def exchange(self, writing):
        try:
            payload = b""
            if writing:
                if not self.apply.isEnabled():
                    return
                payload = self.encode().ljust(20, b"\0") + self.revision
            reply = self.request(6 if writing else 5, payload)
            if reply[7] or (writing and reply[COMBO_FIELDS] != payload[:len(COMBO_DEFAULTS)]):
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


class MiniMiLighting(RGBConfigurator):
    """Keep the standard Lighting tab in sync with hardware RGB keys."""

    def activate(self):
        if not is_minimi(self.device):
            return super().activate()
        try:
            self.update_from_keyboard()
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(None, "Lighting", "Unable to read lighting. Check the connection.")

    def on_save(self):
        if not is_minimi(self.device):
            return super().on_save()
        kb = self.device.keyboard
        # An untouched report during Vial unlock must not count as a flash acknowledgement.
        try:
            reply = kb.usb_send(kb.dev, bytes([CMD_VIA_LIGHTING_SAVE, 255]), retries=20)
            if reply and bytes(reply[:2]) == bytes([CMD_VIA_LIGHTING_SAVE, 0]):
                return
        except (OSError, RuntimeError, ValueError):
            pass
        QMessageBox.warning(None, "Lighting", "Save not confirmed. Check the connection and firmware, then retry.")
