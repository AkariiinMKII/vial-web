# SPDX-License-Identifier: GPL-2.0-or-later
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt5.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
    QPushButton, QScrollArea, QSizePolicy, QSlider, QVBoxLayout, QWidget,
)
from editor.basic_editor import BasicEditor
from editor.rgb_configurator import RGBConfigurator
from protocol.constants import CMD_VIA_LIGHTING_SAVE
from PyQt5.QtWidgets import QMessageBox

PANEL_WIDTH = 740
UID = 0x4AAC8091BFB987CF
LOCKS = [(0, "Disabled"), (1, "Num Lock"), (2, "Caps Lock"), (4, "Scroll Lock"),
         (8, "Compose"), (16, "Kana")]
COLORS = ["Red", "Orange", "Yellow", "Lime", "Green", "Teal", "Cyan", "Azure",
          "Blue", "Purple", "Magenta", "Rose", "White", "Black (off)"]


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


class MiniMi(BasicEditor):
    def __init__(self):
        super().__init__()
        self.sequence = 0
        self.loading = False
        self.inputs = [None] * 15  # Indexed by firmware field ID, independent of display order.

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

        def section(title):
            group = QGroupBox(title)
            sections.addWidget(group)
            return group

        locks = section("Lock indicators")
        grid = indicator_grid(locks)
        self.inputs[11] = QCheckBox("Show lock indicators")
        grid.addWidget(self.inputs[11], 0, 0, 1, 4)
        for col, title in enumerate(["LED pair", "Watch for", "When on", "When off"]):
            grid.addWidget(caption(title), 1, col)
        for row, base in [(2, 0), (3, 3)]:
            pair = "Left" if base == 0 else "Right"
            grid.addWidget(QLabel(pair), row, 0)
            source = QComboBox()
            for value, name in LOCKS:
                source.addItem(name, value)
            self.inputs[base:base + 3] = [source, color_picker(), color_picker()]
            for col, offset in enumerate([0, 2, 1], 1):
                field = self.inputs[base + offset]
                field.setAccessibleName(pair + " " + ["lock", "on color", "off color"][col - 1])
                grid.addWidget(field, row, col)
        duration = QSlider(Qt.Horizontal)
        duration.setRange(2, 30)  # Firmware units are 100 ms.
        duration.setPageStep(5)
        duration.setAccessibleName("Lock indicator timeout")
        duration.setToolTip("Time before the layer color or RGB effect returns")
        self.inputs[9] = duration
        self.duration_label = QLabel()
        duration.valueChanged.connect(self.show_duration)
        self.show_duration(duration.value())
        grid.addWidget(QLabel("Timeout"), 4, 0)
        grid.addWidget(duration, 4, 1)
        grid.addWidget(self.duration_label, 4, 2, Qt.AlignLeft | Qt.AlignVCenter)
        self.inputs[10] = QCheckBox("Keep lock indicators visible while a layer key is held")
        grid.addWidget(self.inputs[10], 5, 0, 1, 4)

        layers = section("Layer indicators")
        grid = indicator_grid(layers)
        grid.addWidget(QLabel("Color"), 1, 0)
        for index, title in enumerate(("Layer 1 · Left", "Layer 2 · Right", "Layer 3 · Both")):
            picker = color_picker()
            picker.setAccessibleName(title)
            self.inputs[6 + index] = picker
            grid.addWidget(caption(title), 0, index + 1)
            grid.addWidget(picker, 1, index + 1)

        automation = section("Automation")
        layout = QVBoxLayout(automation)
        self.inputs[12] = QCheckBox("Auto-swap Alt and GUI on Apple devices")
        self.inputs[13] = QCheckBox("Auto-disable lock indicators on Apple devices")
        layout.addWidget(self.inputs[12])
        layout.addWidget(self.inputs[13])
        layout.setSpacing(8)
        divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setFrameShadow(QFrame.Sunken)
        layout.addWidget(divider)

        summary = QGridLayout()
        summary.setHorizontalSpacing(14)
        summary.setVerticalSpacing(4)
        self.output, self.host, self.mapping = QLabel(), QLabel(), QLabel()
        for col, (title, value) in enumerate([
            ("Current output", self.output), ("Detected host", self.host), ("Alt / GUI", self.mapping)
        ]):
            summary.setColumnStretch(col, (3, 4, 2)[col])
            summary.addWidget(caption(title), 0, col)
            font = value.font()
            font.setBold(True)
            value.setFont(font)
            value.setAccessibleName(title)
            summary.addWidget(value, 1, col)
        self.host_error = note("Host detection unavailable")
        summary.addWidget(self.host_error, 2, 0, 1, 3)
        layout.addLayout(summary)
        hint = caption("Bluetooth detection is experimental. Unknown hosts keep the original layout.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.host_timer = QTimer(automation)
        self.host_timer.setInterval(2000)
        self.host_timer.timeout.connect(self.refresh_host)
        self.clear_host()

        layout = QVBoxLayout(section("Power"))
        layout.setSpacing(6)
        row = QHBoxLayout()
        row.addWidget(QLabel("Deep sleep after"))
        sleep = self.inputs[14] = QComboBox()
        sleep.setAccessibleName("Deep sleep after")
        for minutes in range(5, 31, 5):
            sleep.addItem(f"{minutes} min", minutes)
        sleep.setCurrentIndex(sleep.findData(15))
        row.addWidget(sleep)
        row.addStretch()
        layout.addLayout(row)
        layout.addWidget(note("Applies only in normal mode on battery power. Travel mode uses a separate 5-second timeout."))

        footer = QWidget()
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(8, 0, 8, 0)
        self.status = note("")
        footer_layout.addWidget(self.status)
        actions = QHBoxLayout()
        footer_layout.addLayout(actions)
        actions.addStretch()
        self.addWidget(footer)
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
        for field in self.inputs:
            if isinstance(field, QComboBox):
                field.currentIndexChanged.connect(self.changed)
            elif isinstance(field, QCheckBox):
                field.toggled.connect(self.changed)
            else:
                field.valueChanged.connect(self.changed)

    def show_duration(self, ticks):
        self.duration_label.setText(f"{ticks * 100} ms")
        self.inputs[9].setAccessibleDescription(self.duration_label.text())

    def update_controls(self):
        enabled = self.inputs[11].isChecked()
        for base in (0, 3):
            self.inputs[base].setEnabled(enabled)
            for index in (base + 1, base + 2):
                self.inputs[index].setEnabled(enabled and self.inputs[base].currentData() != 0)
        self.inputs[13].setEnabled(enabled)
        active = enabled and any(self.inputs[i].currentData() for i in (0, 3))
        for field in (self.inputs[9], self.duration_label, self.inputs[10]):
            field.setEnabled(active)

    def changed(self):
        if not self.loading:
            self.update_controls()
            self.status.setText("Unsaved changes. Preview to test or save to keep them.")

    def valid(self):
        return getattr(getattr(self.device, "keyboard", None), "keyboard_id", None) == UID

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
        values = [field.currentData() for field in self.inputs[:9]]
        values.extend([self.inputs[9].value(), self.inputs[10].isChecked(),
                       not self.inputs[11].isChecked(), self.inputs[12].isChecked(),
                       self.inputs[13].isChecked(), self.inputs[14].currentData()])
        return bytes(values)

    def display(self, values):
        indices = [field.findData(value) for field, value in zip(self.inputs[:9], values)]
        valid_timeout = self.inputs[9].minimum() <= values[9] <= self.inputs[9].maximum()
        sleep_index = self.inputs[14].findData(values[14])
        if -1 in indices or not valid_timeout or max(values[10:14]) > 1 or sleep_index < 0:
            raise ValueError("Invalid settings received. Check the keyboard firmware.")
        self.loading = True
        try:
            for field, index in zip(self.inputs[:9], indices):
                field.setCurrentIndex(index)
            self.inputs[9].setValue(values[9])
            self.inputs[10].setChecked(bool(values[10]))
            self.inputs[11].setChecked(not values[11])
            self.inputs[12].setChecked(bool(values[12]))
            self.inputs[13].setChecked(bool(values[13]))
            self.inputs[14].setCurrentIndex(sleep_index)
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
        self.host_error.setText(message)
        self.host_error.show()

    def show_host(self, data):
        hosts = ("Unknown", "Apple (USB signature)", "Apple (device model)",
                 "Apple (ANCS)", "Windows (USB)", "Linux-like (USB)", "Detecting…", "Disconnected")
        if len(data) != 4 or data[0] != 2 or data[2] >= len(hosts) or data[3] > 1:
            self.clear_host("Host detection unavailable. Check the keyboard firmware.")
            return
        _, channel, host, swapped = data
        self.host_error.hide()
        self.output.setText(f"Bluetooth CH{channel}" if channel else "USB")
        self.host.setText(hosts[host])
        self.mapping.setText("—" if host == 7 else "Swapped" if swapped else "Original")

    def exchange(self, action):
        writing = action in ("Preview", "Save")
        self.sequence = (self.sequence + 1) % 256
        opcode = {"Read": 0, "Status": 0, "Defaults": 1, "Preview": 2, "Save": 3}[action]
        prefix = bytes([8, 0, 77, 80, 5, opcode, self.sequence])
        try:
            request = prefix + bytes([255])
            if writing:
                if self.revision is None:
                    raise ValueError("Read the keyboard settings before applying changes.")
                request += self.encode() + bytes(4) + self.revision
            kb = self.device.keyboard
            reply = bytes(kb.usb_send(kb.dev, request))
            if len(reply) < 31 or reply[:7] != prefix or reply[7] == 255:
                raise ValueError("No acknowledgement. Finish unlocking, check firmware and read again.")
            if reply[7] == 2:
                raise ValueError("Settings changed elsewhere. Read again before editing.")
            if reply[7] == 3:
                raise ValueError("Flash write failed. Settings were not saved.")
            if reply[7] or (writing and reply[8:23] != request[8:23]):
                raise ValueError("Settings rejected. Read again to check current values.")
            self.show_host(reply[23:27])
            if action == "Status":
                return
            self.display(reply[8:23])
            if action != "Defaults":
                self.revision = reply[27:31]
            self.status.setText({
                "Read": "Settings loaded from the keyboard.",
                "Defaults": "Defaults loaded. Preview or save to update the keyboard.",
                "Preview": "Applied temporarily. Restarting the keyboard restores the last saved settings.",
                "Save": "Saved to keyboard. These settings will persist after restart.",
            }[action])
        except (RuntimeError, OSError, ValueError, TypeError) as error:
            self.clear_host()
            if action != "Status":
                self.status.setText(str(error))


class MiniMiLighting(RGBConfigurator):
    """Keep the standard Lighting tab in sync with hardware RGB keys."""

    def is_minimi(self):
        return getattr(getattr(self.device, "keyboard", None), "keyboard_id", None) == UID

    def activate(self):
        if not self.is_minimi():
            return super().activate()
        try:
            self.update_from_keyboard()
        except (OSError, RuntimeError, ValueError):
            QMessageBox.warning(None, "Lighting", "Unable to read lighting. Check the connection.")

    def on_save(self):
        if not self.is_minimi():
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
