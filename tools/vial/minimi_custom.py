# SPDX-License-Identifier: GPL-2.0-or-later
import sys

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QToolButton,
    QVBoxLayout, QWidget,
)
from editor.minimi_panel import MiniMiPanel, PanelComboBox, PanelSlider, caption, indicator_grid, note
from editor.minimi_protocol import (
    ALT_GUI, ALT_GUI_LEFT, ALT_GUI_RIGHT, decode_mapping, host_label,
    AUTO_USB, HOST, INDEPENDENT_VIAL, OPTIONS, REVISION, TIMEOUT_DISABLED,
    BATTERY, CHANNEL_SEPARATION, CONNECTIVITY, LAYER_INDICATORS, STATUS_INDICATORS,
    DISCONNECT_INACTIVE, DISCONNECT_ENABLED, ANDROID_ONLY, AUTO_SWAP, HIDE_STATUS_INDICATORS_ON_APPLE,
    SWITCHES, RELEASE_ON_EXIT, exit_release_report,
    STATUS_SLOTS, STATUS_TIMEOUT, STATUS_FIELDS, STATUS_SOURCE_TABLE, STATUS_SOURCES,
    HIDE_STATUS_INDICATORS, HOLD_STATUS_INDICATORS_ON_LAYER, LAYER_SLOTS, validate_custom,
    IDLE_SECONDS, SLEEP_MINUTES, STATUS_TICKS,
    SLEEP, IDLE, LAYER_START, OVERLAY_BYTE, LAYER3_OUTPUT, USB_INDICATOR, BLE_INDICATOR, OUTPUT_INDICATORS,
    OS_DETECTION, POWER, RGB, SWAP, custom_mask, merge_options, supports_akt, reset_section, write_payload,
)

WEB = sys.platform == "emscripten"
if WEB:
    import vialglue

# BLE requests count as activity for automatic sleep. Never poll indefinitely.
STATUS_INTERVAL_MS = 2000
STATUS_FOLLOWUPS = 5

COLORS = ["Red", "Orange", "Yellow", "Lime", "Green", "Teal", "Cyan", "Azure",
          "Blue", "Purple", "Magenta", "Rose", "White", "Black (off)"]


def swap_icon(color):
    # Draw both arrows without depending on a system icon theme or a symbol font.
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(color, 1.5, Qt.SolidLine, Qt.RoundCap))
    for _ in range(2):
        painter.drawLine(2, 5, 14, 5)
        painter.drawLine(11, 2, 14, 5)
        painter.drawLine(11, 8, 14, 5)
        painter.translate(16, 16)
        painter.rotate(180)
    painter.end()
    return QIcon(pixmap)


def color_picker():
    picker = PanelComboBox()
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


def position_grid(group):
    grid = indicator_grid(group)
    margins = grid.contentsMargins()
    grid.setContentsMargins(6, margins.top(), 6, margins.bottom())
    grid.setHorizontalSpacing(6)
    grid.setColumnMinimumWidth(0, 82)
    grid.setColumnStretch(1, 0)
    grid.setColumnMinimumWidth(1, 64)
    grid.setColumnStretch(4, 1)
    return grid


def show_positions(label, count, mask):
    # One dot per logical LED, independent of electrical order and current brightness.
    columns = min(count, 8)
    pitch = min(13, 64 // columns)
    dots = QPixmap(2 * columns * pitch, 2 * ((count + columns - 1) // columns) * pitch)
    dots.setDevicePixelRatio(2)
    dots.fill(Qt.transparent)
    painter = QPainter(dots)
    painter.setRenderHint(QPainter.Antialiasing)
    selected = []
    for i in range(count):
        member = mask & (1 << i)
        if member:
            selected.append(str(i))
        color = QColor("#14a879" if member else "#89939e")
        painter.setPen(color)
        painter.setBrush(color if member else Qt.NoBrush)
        size = min(9, pitch - 2)
        inset = (pitch - size) // 2
        painter.drawEllipse(i % columns * pitch + inset, i // columns * pitch + inset, size, size)
    painter.end()
    label.setPixmap(dots)
    description = "Logical LEDs: " + ", ".join(selected)
    label.setAccessibleName(description)
    label.setToolTip(description + "\nRead left to right from LED 0, then continue on the next line.")


class MiniMi(MiniMiPanel):
    transport_changed = pyqtSignal(str)
    mapping_changed = pyqtSignal(object, int)

    def __init__(self, device_list=None):
        super().__init__()
        margins = self.sections.contentsMargins()
        self.sections.setContentsMargins(4, margins.top(), 4, margins.bottom())
        self.device_list = device_list
        self.transport = None
        self.release_routes = None
        self.exit_pin = 0
        self.loading = False
        self.status_rows = []
        self.layer_rows = []
        self.status_positions = [QLabel() for _ in range(STATUS_SLOTS)]
        self.layer_positions = [QLabel() for _ in range(LAYER_SLOTS)]
        self.reset_buttons = {}

        def reset(group):
            title = group.title()
            button = QPushButton("Reset")
            button.setAccessibleName(f"Reset {title}")
            button.setToolTip("Restore factory defaults for this section. Preview or save to apply.")
            button.clicked.connect(lambda checked: self.exchange("Defaults", title))
            self.reset_buttons[title] = button
            return button

        def first_row(group, widget):
            row = QHBoxLayout()
            row.addWidget(widget)
            row.addStretch()
            row.addWidget(reset(group))
            return row

        status_group = self.status_section = self.section("Status indicators")
        grid = position_grid(status_group)
        self.show_status_indicators = QCheckBox("Show status indicators")
        grid.addLayout(first_row(status_group, self.show_status_indicators), 0, 0, 1, 5)
        for col, title in enumerate(["Indicator", "Position", "Watch for", "When on", "When off"]):
            grid.addWidget(caption(title), 1, col, Qt.AlignCenter if col == 1 else Qt.AlignLeft)
        for i in range(STATUS_SLOTS):
            row = i + 2
            label = QLabel(f"Indicator {i + 1}")
            label.setToolTip("Use Preview and change the selected status to see its LEDs.\n"
                             "On shared LEDs, the higher-numbered active status indicator takes priority.")
            grid.addWidget(label, row, 0)
            grid.addWidget(self.status_positions[i], row, 1, Qt.AlignCenter)
            source = PanelComboBox()
            for value, name in STATUS_SOURCE_TABLE:
                source.addItem(name, value)
            source.setMinimumWidth(source.minimumSizeHint().width() + 2)
            off, on = color_picker(), color_picker()
            self.status_rows.append((label, source, off, on))
            for col, (field, name) in enumerate(((source, "source"), (on, "on color"), (off, "off color")), 2):
                field.setAccessibleName(f"Status indicator {i + 1} {name}")
                grid.addWidget(field, row, col)
        duration = PanelSlider(Qt.Horizontal)
        duration.setRange(STATUS_TICKS.start, STATUS_TICKS.stop - 1)  # Firmware units are 100 ms.
        duration.setPageStep(5)
        duration.setAccessibleName("Status indicator timeout")
        duration.setToolTip("Time before the layer color or RGB effect returns")
        self.status_timeout = duration
        self.status_timeout_label = QLabel()
        duration.valueChanged.connect(self.show_status_timeout)
        self.show_status_timeout(duration.value())
        timeout_row = STATUS_SLOTS + 2
        grid.addWidget(QLabel("Timeout"), timeout_row, 0)
        grid.addWidget(duration, timeout_row, 1, 1, 2)
        grid.addWidget(self.status_timeout_label, timeout_row, 3, Qt.AlignLeft | Qt.AlignVCenter)
        self.hold_status_indicators_on_layer = QCheckBox("Keep status indicators visible while a layer key is held")
        grid.addWidget(self.hold_status_indicators_on_layer, timeout_row + 1, 0, 1, 5)

        layers = self.layer_section = self.section("Layer indicators")
        grid = position_grid(layers)
        grid.addWidget(reset(layers), 0, 4, Qt.AlignRight)
        for col, title in enumerate(("Indicator", "Position", "Layer", "Color")):
            grid.addWidget(caption(title), 0, col, Qt.AlignCenter if col == 1 else Qt.AlignLeft)
        for i in range(LAYER_SLOTS):
            label = QLabel(f"Indicator {i + 1}")
            label.setToolTip("Use Preview and activate this layer to see its LEDs.\n"
                             "On shared LEDs, the higher-numbered active layer indicator takes priority.")
            target, picker = PanelComboBox(), color_picker()
            target.setAccessibleName(f"Layer indicator {i + 1} layer")
            picker.setAccessibleName(f"Layer indicator {i + 1} color")
            for layer in range(4):
                target.addItem(f"Layer {layer}", layer)
            target.setCurrentIndex((i + 1) % 4)
            target.setToolTip("Layer 0 is shown only when no other layer is active.")
            self.layer_rows.append((label, target, picker))
            grid.addWidget(label, i + 1, 0)
            grid.addWidget(self.layer_positions[i], i + 1, 1, Qt.AlignCenter)
            grid.addWidget(target, i + 1, 2)
            grid.addWidget(picker, i + 1, 3)

        self.layer3_output = QCheckBox()
        self.output_indicators = 0
        grid.addWidget(self.layer3_output, LAYER_SLOTS + 1, 0, 1, 5)

        connectivity = self.connectivity_section = self.section("Connectivity")
        layout = QVBoxLayout(connectivity)
        self.auto_switch_to_usb = QCheckBox("Automatically switch to USB")
        layout.addLayout(first_row(connectivity, self.auto_switch_to_usb))
        self.usb_note = note("")
        layout.addWidget(self.usb_note)

        power = self.power_section = self.section("Power")
        grid = QGridLayout(power)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(3, 1)
        grid.addWidget(reset(power), 0, 3, Qt.AlignTop | Qt.AlignRight)

        def timer(row, name, intervals):
            enabled = QCheckBox(f"Enable {name}")
            label = QLabel("After")
            interval = PanelComboBox()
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

        # AKT v1 stores seconds through 120 and reserves codes 121–123 for longer delays.
        self.idle_enabled, self.idle_interval = timer(0, "idle mode", [
            (code, f"{seconds} s" if seconds < 60 else f"{seconds // 60} min")
            for code, seconds in IDLE_SECONDS.items()])
        self.deep_sleep_enabled, self.deep_sleep_interval = timer(1, "deep sleep", [
            (n, "1 h" if n == 60 else f"{n} min") for n in SLEEP_MINUTES])
        self.power_note = note("")
        grid.addWidget(self.power_note, 2, 0, 1, 4)

        experimental = self.experimental_section = self.section("Experimental")
        layout = QVBoxLayout(experimental)
        self.auto_swap = QCheckBox("Auto-swap Alt and GUI on Apple devices")
        self.hide_status_indicators_on_apple = QCheckBox("Auto-disable status indicators on Apple devices")
        self.independent_vial = QCheckBox("Independent Vial connection")
        # Keep Reset aligned with the first supported option.
        choices = QVBoxLayout()
        choices.addWidget(self.auto_swap)
        choices.addWidget(self.hide_status_indicators_on_apple)
        self.disconnect_row = QWidget()
        disconnect = QHBoxLayout(self.disconnect_row)
        disconnect.setContentsMargins(0, 0, 0, 0)
        self.disconnect_inactive = QCheckBox("Disconnect from")
        self.disconnect_inactive.setAccessibleName("Disconnect inactive Bluetooth devices")
        self.disconnect_scope = PanelComboBox()
        self.disconnect_scope.setAccessibleName("Bluetooth devices to disconnect")
        self.disconnect_scope.addItem("all", 0)
        self.disconnect_scope.addItem("Android", ANDROID_ONLY)
        self.disconnect_suffix = QLabel("devices when inactive.")
        disconnect.addWidget(self.disconnect_inactive)
        disconnect.addWidget(self.disconnect_scope)
        disconnect.addWidget(self.disconnect_suffix)
        disconnect.addStretch()
        choices.addWidget(self.disconnect_row)
        self.disconnect_note = note("")
        choices.addWidget(self.disconnect_note)
        independent_row = QHBoxLayout()
        independent_row.addWidget(self.independent_vial)
        self.release_button = QPushButton("Release")
        self.release_button.setAccessibleName("Release the independent Vial connection")
        self.release_button.clicked.connect(self.release_connection)
        independent_row.addWidget(self.release_button)
        independent_row.addStretch()
        choices.addLayout(independent_row)
        row = QHBoxLayout()
        row.addLayout(choices, 1)
        row.addWidget(reset(experimental), 0, Qt.AlignTop)
        layout.addLayout(row)
        self.separation_hint = note("By default, Vial follows the typing output. Enable this to keep Vial on the current connection.")
        layout.addWidget(self.separation_hint)
        self.connection_note = note("")
        layout.addWidget(self.connection_note)
        self.independent_vial.toggled.connect(self.update_connection_notes)
        self.update_connection_notes()
        layout.setSpacing(8)
        self.status_panel = QWidget()
        layout.addWidget(self.status_panel)
        layout = QVBoxLayout(self.status_panel)
        layout.setContentsMargins(0, 0, 0, 0)
        self.divider = divider = QFrame()
        divider.setFrameShape(QFrame.HLine)
        divider.setFrameShadow(QFrame.Sunken)
        layout.addWidget(divider)

        self.summary = summary = QGridLayout()
        self.headings = []
        summary.setHorizontalSpacing(8)
        summary.setVerticalSpacing(4)
        self.configuration, self.output = QLabel(), QLabel()
        self.host, self.mapping = QLabel(), QLabel()
        mapping_row = QHBoxLayout()
        mapping_row.setSpacing(4)
        for col, (title, value) in enumerate([
            ("Configuration", self.configuration), ("Typing output", self.output),
            ("Detected host", self.host), ("Alt / GUI", self.mapping)
        ]):
            self.headings.append(caption(title))
            summary.addWidget(self.headings[-1], 0, col)
            font = value.font()
            font.setBold(True)
            value.setFont(font)
            value.setAccessibleName(title)
            if value is self.mapping:
                mapping_row.addWidget(value)
                summary.addLayout(mapping_row, 1, col)
            else:
                summary.addWidget(value, 1, col)
        self.toggle_swap = QToolButton()
        self.toggle_swap.setIcon(swap_icon(self.toggle_swap.palette().buttonText().color()))
        self.toggle_swap.setAccessibleName("Toggle Alt and GUI on the current output")
        self.toggle_swap.setToolTip("Toggle both sides based on the left Alt/GUI state.")
        self.toggle_swap.clicked.connect(lambda: self.exchange("Toggle"))
        mapping_row.addWidget(self.toggle_swap)
        mapping_row.addStretch()
        self.host_error = note("Host detection unavailable")
        summary.addWidget(self.host_error, 2, 0, 1, 4)
        layout.addLayout(summary)
        self.host_hint = hint = caption("")
        hint.setWordWrap(True)
        details = QHBoxLayout()
        details.addWidget(hint, 1)
        self.refresh_status = QPushButton("Refresh status")
        self.refresh_status.setToolTip("Check active settings for 10 seconds without replacing edits.")
        self.refresh_status.clicked.connect(self.watch_host)
        details.addWidget(self.refresh_status)
        layout.addLayout(details)
        self.custom_active = False
        self.keymap_view = None
        self.host_visible = False
        self.followups = 0
        if not WEB:
            self.host_timer = QTimer(experimental)
            self.host_timer.setSingleShot(True)
            self.host_timer.timeout.connect(self.poll_host)
        self.panel.verticalScrollBar().valueChanged.connect(self.check_host_visibility)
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
        self.indicators = [field for row in self.status_rows + self.layer_rows for field in row[1:]]
        for picker in (*self.indicators, self.idle_interval, self.deep_sleep_interval, self.disconnect_scope):
            picker.currentIndexChanged.connect(self.changed)
        for toggle in (self.show_status_indicators, self.hold_status_indicators_on_layer, self.layer3_output,
                       self.auto_swap, self.hide_status_indicators_on_apple, self.disconnect_inactive,
                       self.idle_enabled, self.deep_sleep_enabled, self.auto_switch_to_usb, self.independent_vial):
            toggle.toggled.connect(self.changed)
        self.status_timeout.valueChanged.connect(self.changed)
        self.neutral_options = self.widget_values()

    def show_status_timeout(self, ticks):
        self.status_timeout_label.setText(f"{ticks * 100} ms")
        self.status_timeout.setAccessibleDescription(self.status_timeout_label.text())

    def update_connection_notes(self):
        independent = supports_akt(self.device, CHANNEL_SEPARATION) and self.independent_vial.isChecked()
        self.release_button.setVisible(independent)
        self.release_button.setEnabled(independent and self.release_routes is not None)
        self.connection_note.setVisible(independent)
        if independent:
            if self.release_routes:
                source, target = self.configuration.text(), self.output.text()
                if self.separate_channels:
                    note = f"Release ends this session on {source}. Reconnect on {target} to continue."
                else:
                    note = f"Release ends this session. Typing stays on {source}."
                note += " Independent mode stays on."
            else:
                note = "Vial stays on this connection when you switch typing devices."
            self.connection_note.setText(note + "\nMatrix tester and updates require matching connections.")
        self.usb_note.setText(
            ("Plugging in a USB data cable switches typing to USB. Vial stays on its current connection. "
             if independent else "Plugging in a USB data cable switches both typing and Vial to USB. ")
            + "Turn this off to keep typing over Bluetooth when connected."
        )

    def update_controls(self):
        disconnect = self.disconnect_inactive.isChecked()
        self.disconnect_scope.setEnabled(disconnect and self.disconnect_scope.count() > 1)
        self.disconnect_suffix.setEnabled(disconnect)
        self.disconnect_note.setVisible(disconnect and supports_akt(self.device, DISCONNECT_INACTIVE))
        hint = "Bluetooth pairings are kept. Switching back may take a moment."
        if self.disconnect_scope.currentData() == ANDROID_ONLY:
            hint += " Only devices identified as Android will disconnect."
        if supports_akt(self.device, CHANNEL_SEPARATION) and self.independent_vial.isChecked():
            hint += (" This excludes the connection used by Vial. Closing or reloading Vial tries to "
                     "release it. Click Release before leaving to confirm the request.")
        self.disconnect_note.setText(hint)
        # A single configured output still needs a fallback color for the other transport.
        overlay = self.output_indicators == OUTPUT_INDICATORS and self.layer3_output.isChecked()
        for _, target, color in self.layer_rows:
            color.setEnabled(not overlay or target.currentData() != 3)
        enabled = self.show_status_indicators.isChecked()
        self.hide_status_indicators_on_apple.setEnabled(enabled)
        active = False
        for label, source, off, on in self.status_rows:
            source.setEnabled(enabled)
            watched = enabled and source.currentData() != 0
            off.setEnabled(watched)
            on.setEnabled(watched)
            active |= watched and not label.isHidden()
        for field in (self.status_timeout, self.status_timeout_label, self.hold_status_indicators_on_layer):
            field.setEnabled(active)

    def changed(self):
        if not self.loading:
            self.update_controls()
            self.status.setText("Unsaved changes. Preview to test or save to keep them.")

    def set_transport(self, transport):
        if self.transport != transport:
            self.transport = transport
            self.transport_changed.emit(transport)

    @staticmethod
    def dropdown_title(device, transport=None):
        # Keep the canonical device title for About and other Vial screens.
        if not supports_akt(device):
            return device.title()
        link = transport or device.desc.get("minimi_transport")
        return f"{device.title()} [{link}]" if link else device.title()

    def configure_sections(self, device):
        has_status = supports_akt(device, STATUS_INDICATORS)
        layers = supports_akt(device, LAYER_INDICATORS)
        detect = supports_akt(device, OS_DETECTION)
        separate = supports_akt(device, CHANNEL_SEPARATION)
        disconnect = supports_akt(device, DISCONNECT_INACTIVE)
        swap = supports_akt(device, SWAP)
        connectivity = supports_akt(device, CONNECTIVITY)
        profile = device.keyboard.akt_profile if self.valid() else None
        flags = profile.flags if profile else 0
        self.option_mask = custom_mask(profile)
        for rows, positions, masks in (
                (self.status_rows, self.status_positions, profile.status_masks if has_status else ()),
                (self.layer_rows, self.layer_positions, profile.layer_masks if layers else ())):
            for i, row in enumerate(rows):
                visible = i < len(masks)
                for field in (*row, positions[i]):
                    field.setVisible(visible)
                if visible:
                    show_positions(positions[i], profile.pixel_count, masks[i])
        self.output_indicators = flags & OUTPUT_INDICATORS
        self.layer3_output.setVisible(layers and bool(self.output_indicators))
        channel = {USB_INDICATOR: "USB output", BLE_INDICATOR: "the Bluetooth channel"}.get(
            self.output_indicators, "the typing channel"
        )
        self.layer3_output.setText(f"Show {channel} on Layer 3")
        hint = "The typing channel overrides both layer and status colors while Layer 3 is active."
        if self.output_indicators == USB_INDICATOR:
            hint += " Bluetooth keeps its usual layer and status colors."
        elif self.output_indicators == BLE_INDICATOR:
            hint += " USB keeps its usual layer and status colors."
        self.layer3_output.setToolTip(hint)
        self.raw_options = self.neutral_options
        self.status_section.setVisible(has_status)
        self.layer_section.setVisible(layers)
        self.hold_status_indicators_on_layer.setVisible(has_status and layers)
        self.auto_swap.setVisible(detect and swap)
        self.hide_status_indicators_on_apple.setVisible(detect and has_status)
        self.independent_vial.setVisible(separate)
        self.separation_hint.setVisible(separate)
        self.disconnect_row.setVisible(disconnect)
        self.disconnect_note.hide()
        if detect and self.disconnect_scope.count() == 1:
            self.disconnect_scope.addItem("Android", ANDROID_ONLY)
        elif not detect and self.disconnect_scope.count() == 2:
            self.disconnect_scope.removeItem(1)
        self.experimental_section.setVisible(detect or separate or disconnect)
        self.reset_buttons["Experimental"].setVisible(disconnect or separate or (detect and (swap or has_status)))
        self.connectivity_section.setVisible(connectivity)
        self.power_section.setVisible(supports_akt(device, POWER))
        paused = []
        if supports_akt(device, BATTERY):
            paused.append("battery updates")
        if supports_akt(device, RGB):
            paused.append("background lighting")
        idle = "Idle pauses " + " and ".join(paused) if paused else "Idle reduces power usage"
        self.power_note.setText(f"On battery, {idle}. USB power wakes Idle.\n"
                                "Deep sleep also requires battery power. Travel mode has its own 5 s timer.")
        self.status_panel.setVisible(detect)
        self.divider.setVisible(disconnect or separate or swap or has_status)
        values = (self.configuration, self.output, self.host, self.mapping)
        for i, available in enumerate((separate, True, True, swap)):
            visible = detect and available
            self.headings[i].setVisible(visible)
            values[i].setVisible(visible)
            self.summary.setColumnStretch(i, (3, 3, 4, 3)[i] if visible else 0)
        self.toggle_swap.setVisible(detect and swap)
        hint = "Host detection follows the typing output. Bluetooth detection is experimental."
        if swap:
            hint += " With Auto-swap on, switching outputs or reconnecting reapplies the Alt/GUI setting."
        self.host_hint.setText(hint)
        self.host_hint.setVisible(detect)
        self.update_connection_notes()

    def rebuild(self, device):
        super().rebuild(device)
        self.host_visible = False
        self.configure_sections(device)
        if self.followups:
            self.schedule_host_poll(0)
        self.revision = None
        self.clear_host()
        self.panel.setEnabled(False)
        for action in ("Preview", "Save"):
            self.buttons[action].setEnabled(False)
        # Re-evaluate menu visibility even when two keyboards use the same transport.
        self.transport = None
        self.set_transport(device.desc.get("minimi_transport", "unknown") if supports_akt(device) else "")
        if self.valid():
            self.exchange("Read")
        elif supports_akt(device, SWAP):
            # A keyboard may have Keymap indicators but no Custom tab.
            self.panel.setEnabled(True)
            self.exchange("Status")

    def encode(self):
        return merge_options(self.raw_options, self.widget_values(), self.option_mask)

    def widget_values(self):
        def timer(enabled, interval):
            return interval.currentData() | (0 if enabled.isChecked() else TIMEOUT_DISABLED)

        values = bytearray(OPTIONS.stop - OPTIONS.start)
        for (_, source, off, on), (index, bits, color) in zip(self.status_rows, STATUS_FIELDS):
            values[index] |= STATUS_SOURCES.index(source.currentData()) * (bits & -bits)
            values[color] = off.currentData() | (on.currentData() << 4)
        values[STATUS_TIMEOUT] = self.status_timeout.value()
        for index, (_, target, color) in enumerate(self.layer_rows, LAYER_START):
            values[index] = (target.currentData() << 4) | color.currentData()
        if self.layer3_output.isChecked():
            values[OVERLAY_BYTE] |= LAYER3_OUTPUT
        values[SLEEP] = timer(self.deep_sleep_enabled, self.deep_sleep_interval)
        values[IDLE] = timer(self.idle_enabled, self.idle_interval)
        values[SWITCHES] = (
            (HIDE_STATUS_INDICATORS if not self.show_status_indicators.isChecked() else 0)
            | (HOLD_STATUS_INDICATORS_ON_LAYER if self.hold_status_indicators_on_layer.isChecked() else 0)
            | (AUTO_SWAP if self.auto_swap.isChecked() else 0)
            | (HIDE_STATUS_INDICATORS_ON_APPLE if self.hide_status_indicators_on_apple.isChecked() else 0)
            | (AUTO_USB if self.auto_switch_to_usb.isChecked() else 0)
            | (INDEPENDENT_VIAL if self.independent_vial.isChecked() else 0)
            | (DISCONNECT_ENABLED if self.disconnect_inactive.isChecked() else 0)
            | self.disconnect_scope.currentData()
        )
        return bytes(values)

    def display(self, raw):
        validate_custom(raw)
        values = merge_options(self.neutral_options, raw, self.option_mask)
        layer3_output = bool(values[OVERLAY_BYTE] & LAYER3_OUTPUT)
        indicator_values = []
        for index, bits, color in STATUS_FIELDS:
            code = (values[index] & bits) // (bits & -bits)
            indicator_values.extend((STATUS_SOURCES[code], values[color] & 15, values[color] >> 4))
        for i in range(LAYER_START, LAYER_START + LAYER_SLOTS):
            style = values[i] & ~LAYER3_OUTPUT if i == OVERLAY_BYTE else values[i]
            indicator_values.extend((style >> 4, style & 15))
        status_timeout_ticks = values[STATUS_TIMEOUT]
        deep_sleep_setting, switches, idle_setting = values[SLEEP], values[SWITCHES], values[IDLE]
        indices = [field.findData(value) for field, value in zip(self.indicators, indicator_values)]
        idle_index = self.idle_interval.findData(idle_setting & ~TIMEOUT_DISABLED)
        deep_sleep_index = self.deep_sleep_interval.findData(deep_sleep_setting & ~TIMEOUT_DISABLED)
        if (len(indicator_values) != len(self.indicators) or -1 in indices or min(deep_sleep_index, idle_index) < 0
                or not self.status_timeout.minimum() <= status_timeout_ticks <= self.status_timeout.maximum()):
            raise ValueError("Invalid settings received. Check the keyboard firmware.")
        self.loading = True
        try:
            for field, index in zip(self.indicators, indices):
                field.setCurrentIndex(index)
            self.layer3_output.setChecked(layer3_output)
            self.status_timeout.setValue(status_timeout_ticks)
            self.hold_status_indicators_on_layer.setChecked(bool(switches & HOLD_STATUS_INDICATORS_ON_LAYER))
            self.show_status_indicators.setChecked(not (switches & HIDE_STATUS_INDICATORS))
            self.auto_swap.setChecked(bool(switches & AUTO_SWAP))
            self.hide_status_indicators_on_apple.setChecked(bool(switches & HIDE_STATUS_INDICATORS_ON_APPLE))
            self.auto_switch_to_usb.setChecked(bool(switches & AUTO_USB))
            self.independent_vial.setChecked(bool(switches & INDEPENDENT_VIAL))
            self.disconnect_inactive.setChecked(bool(switches & DISCONNECT_ENABLED))
            self.disconnect_scope.setCurrentIndex(self.disconnect_scope.findData(switches & ANDROID_ONLY))
            self.idle_enabled.setChecked(not (idle_setting & TIMEOUT_DISABLED))
            self.idle_interval.setCurrentIndex(idle_index)
            self.deep_sleep_enabled.setChecked(not (deep_sleep_setting & TIMEOUT_DISABLED))
            self.deep_sleep_interval.setCurrentIndex(deep_sleep_index)
        finally:
            self.loading = False
        self.panel.setEnabled(True)
        self.update_controls()
        for action in ("Preview", "Save"):
            self.buttons[action].setEnabled(True)

    def activate(self):
        self.custom_active = True
        self.check_host_visibility()

    def deactivate(self):
        self.custom_active = False
        self.check_host_visibility()

    def set_keymap_view(self, indicator):
        self.keymap_view = indicator
        if indicator is None:
            self.schedule_host_poll(0)
        elif self.host_in_view():
            self.watch_host()
        elif self.panel.isEnabled():
            # On initial connection Qt activates Keymap before showing the window.
            # Rebuild already read the mapping. Check visibility on the next tick.
            self.schedule_host_poll(STATUS_FOLLOWUPS)

    def host_in_view(self):
        if not self.panel.isEnabled():
            return False
        if self.keymap_view is not None:
            return (supports_akt(self.device, SWAP) and self.keymap_view.isVisible()
                    and self.keymap_view.isActiveWindow())
        return (self.custom_active and supports_akt(self.device, OS_DETECTION)
                and self.panel.isActiveWindow() and not self.output.visibleRegion().isEmpty())

    def check_host_visibility(self):
        if self.keymap_view is not None:
            return
        visible = self.host_in_view()
        if self.host_visible == visible:
            return
        self.host_visible = visible
        if visible:
            self.watch_host()
        else:
            self.schedule_host_poll(0)

    def schedule_host_poll(self, remaining):
        self.followups = remaining
        if WEB:
            # Qt timers can stall until the next browser input event.
            vialglue.host_poll(STATUS_INTERVAL_MS if remaining else 0)
        elif remaining:
            self.host_timer.start(STATUS_INTERVAL_MS)
        else:
            self.host_timer.stop()

    def watch_host(self):
        feature = SWAP if self.keymap_view is not None else OS_DETECTION
        if not supports_akt(self.device, feature) or not self.panel.isEnabled():
            return
        self.schedule_host_poll(STATUS_FOLLOWUPS)
        self.exchange("Status")

    def poll_host(self):
        if not self.followups or not self.host_in_view():
            self.followups = 0
            return
        self.schedule_host_poll(self.followups - 1)
        self.exchange("Status")

    def set_exit_pin(self, pin):
        if self.exit_pin == pin:
            return
        self.exit_pin = pin
        if WEB:
            vialglue.exit_release(exit_release_report(pin))

    def release_on_close(self):
        # Desktop only. Never block closing with a dialog or retry a lost reply.
        pin = self.exit_pin
        self.set_exit_pin(0)
        if pin and supports_akt(self.device, CHANNEL_SEPARATION):
            try:
                self.request("ReleaseVial", bytes((pin, RELEASE_ON_EXIT)))
            except (RuntimeError, OSError, ValueError, TypeError):
                pass

    def clear_host(self, message="Status unavailable"):
        self.set_exit_pin(0)
        for value in (self.configuration, self.output, self.host, self.mapping):
            value.setText("—")
        self.separate_channels = False
        self.release_routes = None
        self.update_connection_notes()
        self.mapping_changed.emit(None, 0)
        self.swap_channel = None
        self.toggle_swap.setEnabled(False)
        self.host_error.setText(message)
        self.host_error.show()

    def show_host(self, data):
        try:
            channel, host, pin, applied, pending = decode_mapping(data)
        except ValueError:
            self.clear_host("Status unavailable. Check the keyboard firmware.")
            return
        configuration = pin - 1 if pin else channel
        self.separate_channels = configuration != channel
        self.configuration.setText(f"Bluetooth CH{configuration}" if configuration else "USB")
        manual = supports_akt(self.device, OS_DETECTION) and supports_akt(self.device, SWAP)
        self.swap_channel = channel if manual and host != 7 and not pending else None
        self.toggle_swap.setEnabled(self.swap_channel is not None)
        self.host_error.setVisible(bool(pending) and supports_akt(self.device, SWAP))
        if pending:
            self.host_error.setText("Release the affected keys to apply the swap.")
        self.output.setText(f"Bluetooth CH{channel}" if channel else "USB")
        routes = bytes((pin, channel)) if pin else None
        if self.release_routes != routes:
            self.release_routes = routes
            self.update_connection_notes()
        self.set_transport("BLE" if configuration else "USB")
        if self.device_list is not None and self.device_list.currentIndex() >= 0:
            title = self.dropdown_title(self.device, self.transport)
            if self.device_list.currentText() != title:
                self.device_list.setItemText(self.device_list.currentIndex(), title)
        self.host.setText(host_label(channel, host))
        mapping = {0: "Unswapped", ALT_GUI_LEFT: "Left only", ALT_GUI_RIGHT: "Right only",
                   ALT_GUI: "Swapped"}[applied & ALT_GUI]
        self.mapping.setText("—" if host == 7 else mapping)
        if supports_akt(self.device, SWAP):
            self.mapping_changed.emit(None if host == 7 else applied, pending)
        return pending

    def release_connection(self):
        routes = self.release_routes
        if not routes or not supports_akt(self.device, CHANNEL_SEPARATION):
            return
        self.schedule_host_poll(0)
        self.release_button.setEnabled(False)
        try:
            reply = self.request("ReleaseVial", routes)
            if reply[7] or reply[8:10] != routes:
                self.clear_host("Release declined. Read the current connections before retrying.")
                self.status.setText("Release declined. Finish any update and click Read to check the connections.")
                return
        except (RuntimeError, OSError, ValueError):
            self.clear_host("Check the active connection.")
            self.status.setText("Release could not be verified. Check the typing device before reconnecting.")
            return
        self.end_connection("Connection released.")
        if WEB:
            vialglue.close_device()
        elif self.device_list is not None:
            self.device_list.setCurrentIndex(-1)

    def end_connection(self, message):
        target = self.output.text()
        self.schedule_host_poll(0)
        self.set_transport("unknown")
        self.clear_host(f"Vial now follows {target}. Reconnect to continue.")
        self.connection_note.hide()
        self.status.setText(f"{message} Reconnect Vial on {target}.")
        self.panel.setEnabled(False)
        self.buttons["Preview"].setEnabled(False)
        self.buttons["Save"].setEnabled(False)

    def exchange(self, action, section=None):
        writing = action in ("Preview", "Save")
        payload = b""
        if writing:
            try:
                if self.revision is None:
                    raise ValueError("Read the keyboard settings before applying changes.")
                payload = write_payload(self.encode(), self.revision, fields=OPTIONS)
            except (TypeError, ValueError) as error:
                self.status.setText(str(error))
                return
        try:
            if action == "Toggle":
                if not supports_akt(self.device, SWAP) or self.swap_channel is None:
                    return
                payload = bytes([self.swap_channel])
            if action == "Status" and supports_akt(self.device, SWAP):
                reply = self.protocol.request(self.device.keyboard, action)
            else:
                reply = self.request(action, payload)
            if reply[7] == 4:
                self.show_host(reply[HOST])
                self.host_error.setText("Output changed. Check the current output and try again.")
                self.host_error.show()
                return
            if reply[7] or (writing and reply[OPTIONS] != payload[:OPTIONS.stop - OPTIONS.start]):
                raise ValueError("Settings rejected. Read again to check current values.")
            pending = self.show_host(reply[HOST])
            if action != "Defaults":
                # Only live keyboard flags can arm exit release. Draft edits,
                # including a section reset, must not change close behavior.
                flags = reply[OPTIONS][SWITCHES]
                enabled = (self.release_routes and supports_akt(self.device, CHANNEL_SEPARATION)
                           and supports_akt(self.device, DISCONNECT_INACTIVE)
                           and flags & INDEPENDENT_VIAL and flags & DISCONNECT_ENABLED)
                self.set_exit_pin(self.release_routes[0] if enabled else 0)
            if action == "Toggle" and pending:
                self.schedule_host_poll(STATUS_FOLLOWUPS)
            if action in ("Status", "Toggle"):
                return
            values = reply[OPTIONS]
            if section is not None:
                self.display(reset_section(self.encode(), values, section))
                self.status.setText(f"{section} reset to defaults. Preview or save to apply.")
                return
            self.display(values)
            if action != "Defaults":
                self.raw_options = bytes(values)
                self.revision = reply[REVISION]
            if writing and not self.independent_vial.isChecked() and self.separate_channels:
                self.end_connection("Settings applied.")
                return
            if writing and self.independent_vial.isChecked() and not self.release_routes:
                # The first pin is established after the write reply is queued.
                self.exchange("Status")
            self.status.setText({
                "Read": "Settings loaded from the keyboard.",
                "Defaults": "Defaults loaded. Preview or save to update the keyboard.",
                "Preview": "Applied temporarily. Restarting the keyboard restores the last saved settings.",
                "Save": "Saved to keyboard. These settings will persist after restart.",
            }[action])
        except (RuntimeError, OSError, ValueError, TypeError) as error:
            self.schedule_host_poll(0)
            self.set_transport("unknown")
            self.clear_host("Check the Vial connection and reconnect to the configuration device.")
            if action != "Status":
                self.status.setText(str(error))
