# SPDX-License-Identifier: GPL-2.0-or-later
import sys

from PyQt5.QtCore import QEvent, Qt, QTimer
from PyQt5.QtWidgets import (
    QBoxLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout,
)
from editor.minimi_panel import MiniMiPanel, note
from editor.minimi_protocol import FirmwareStatus as State, UnsupportedFirmware
from unlocker import Unlocker

WEB = sys.platform == "emscripten"
if WEB:
    import vialglue

CHANNELS = ("USB", "BLE CH1", "BLE CH2", "BLE CH3")
DFU_STAGES = {
    State.ARMED: "Ready for key hold",
    State.RECEIVING: "Upload window open",
    State.RECEIVED: "Image received",
    State.TESTING: "Trial firmware running",
}
HOLD = ("Hold both modifiers from Mod Combos, then press the physical D key. "
        "Hold all three for 5 seconds and release.")
REASONS = {
    State.BUSY: "Another operation is in progress. Wait for it to finish.",
    State.NO_POWER: "Connect USB power, select the same Bluetooth channel for typing and Vial, then click Refresh.",
    State.SMALL_MTU: "Reconnect or try another host. BLE DFU requires an ATT MTU of at least 165 bytes.",
    State.NO_PEER: "Reconnect to a paired Bluetooth host with encryption enabled.",
    State.UNKNOWN_LOADER: "The installed MCUboot loader does not match this firmware.",
}


def ble_guidance(state, browser_supported):
    if state.layout != State.MCUBOOT:
        return "This keyboard uses the UF2 layout. BLE updates require MCUboot."
    if state.typing != state.config:
        channel = "channel" if state.state == State.TESTING else "Bluetooth channel"
        return f"Select the same {channel} for typing and Vial. Independent routing can stay enabled."
    if state.state == State.TESTING:
        return ("Test typing and connectivity. To confirm the trial, keep USB power connected.\n"
                + HOLD + " Restarting before confirmation requests a rollback.")
    if state.state in REASONS and (state.state != State.NO_PEER or state.config):
        return REASONS[state.state]
    if not state.loader:
        return "Vial could not verify the MCUboot loader."
    if not state.config:
        return "Switch both typing and Vial to the same paired Bluetooth channel."
    if not browser_supported:
        return "Use a browser with Web Bluetooth over HTTPS or localhost."
    if state.state == State.ARMED:
        return f"{state.seconds} s to complete the hold and open the upload window.\n{HOLD}"
    if state.state == State.RECEIVING:
        method = ("Choose the newer signed .bin file and select this keyboard in the Bluetooth picker."
                  if WEB else "Send the newer signed .bin file using an SMP client.")
        return (f"{state.seconds} s left to upload and request a trial boot.\n{method} "
                "Repeating the key hold before the upload finishes cancels it.")
    if state.state == State.RECEIVED:
        return (f"Upload complete. You have {state.seconds} s to request a trial boot.\n{HOLD} "
                "MCUboot checks the signature before starting the trial.")
    if state.ble:
        return ("1. Have a newer signed MiniMi++ .bin file ready and click Prepare BLE DFU.\n"
                f"2. Complete the key hold within 30 seconds. {HOLD}\n"
                "3. Upload the file and request a trial boot within 180 seconds.")
    return "BLE DFU is unavailable. Click Refresh to check again."


class FirmwareUpgrade(MiniMiPanel):
    def __init__(self):
        super().__init__()
        self.busy = False
        self.timer = QTimer(self.panel)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.version = None
        self.overview = QBoxLayout(QBoxLayout.TopToBottom)
        self.overview.setSpacing(self.sections.spacing())
        self.sections.addLayout(self.overview)
        self.panel.viewport().installEventFilter(self)

        device = QGroupBox("Device information")
        self.overview.addWidget(device, 1)
        grid = QGridLayout(device)
        grid.setHorizontalSpacing(16)
        grid.setColumnStretch(1, 1)
        self.details = []
        for row, title in enumerate(("Model", "Bootloader", "Firmware", "Typing", "Vial")):
            grid.addWidget(QLabel(title), row, 0)
            value = note("")
            grid.addWidget(value, row, 1)
            self.details.append(value)

        readiness = QGroupBox("DFU checklist")
        self.overview.addWidget(readiness, 1)
        checklist = QVBoxLayout(readiness)
        unlock_row = QHBoxLayout()
        self.checks = [note("") for _ in range(5)]
        for check in self.checks[:-1]:
            checklist.addWidget(check)
        checklist.addLayout(unlock_row)
        unlock_row.addWidget(self.checks[-1])
        self.unlock_button = QPushButton("Unlock")
        self.unlock_button.setEnabled(False)
        self.unlock_button.clicked.connect(self.unlock_keyboard)
        unlock_row.addWidget(self.unlock_button)
        unlock_row.addStretch()
        grid.setRowMinimumHeight(grid.rowCount() - 1, self.unlock_button.sizeHint().height())

        self.sections.setAlignment(Qt.AlignTop)
        precautions = QGridLayout(self.section("Update precautions"))
        precautions.setHorizontalSpacing(16)
        precautions.setColumnStretch(1, 1)
        self.security_hint = note("")
        for row, (title, hint) in enumerate((
            ("Firmware", note("Back up your settings. Use only trusted MiniMi++ firmware. "
                              "An incompatible image or power loss may require SWD recovery.")),
            ("Connection", note("Connect USB power before unlocking. Stay connected to the same host.")),
            ("Security", self.security_hint),
        )):
            precautions.addWidget(QLabel(title), row, 0, Qt.AlignTop)
            precautions.addWidget(hint, row, 1)

        def block(title, label, callback):
            layout = QVBoxLayout(self.section(title))
            reason = note("")
            layout.addWidget(reason)
            button = QPushButton(label)
            button.clicked.connect(callback)
            button.setEnabled(False)
            layout.addWidget(button)
            return button, reason

        self.usb, self.usb_info = block("USB DFU", "Reboot to bootloader", self.start_usb)
        self.ble, self.ble_info = block("BLE DFU (experimental)", "Prepare BLE DFU", self.start_ble)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.footer().addWidget(self.refresh_button)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.panel.viewport():
            direction = QBoxLayout.LeftToRight if event.size().width() >= 660 else QBoxLayout.TopToBottom
            self.overview.setDirection(direction)
        return super().eventFilter(obj, event)

    def rebuild(self, device):
        super().rebuild(device)
        self.timer.stop()
        self.disable("Select Firmware Upgrade to check availability.")

    def activate(self):
        self.refresh()

    def deactivate(self):
        self.timer.stop()

    def disable(self, message):
        self.usb.setEnabled(False)
        self.ble.setEnabled(False)
        self.version = None
        self.show_device(None, unsupported=isinstance(message, UnsupportedFirmware))
        self.ble.setText("Prepare BLE DFU")
        self.usb_info.clear()
        self.ble_info.clear()
        self.status.setText(str(message))

    def show_device(self, state, unsupported=False):
        supported = self.valid()
        values = ("MiniMi++" if supported else "—", state.bootloader if state else "—",
                  self.version or "—", CHANNELS[state.typing] if state else "—",
                  CHANNELS[state.config] if state else "—")
        for field, value in zip(self.details, values):
            field.setText(value)

        available = state and (self.usb.isEnabled() or self.ble.isEnabled())
        self.unlock_button.setEnabled(bool(available and not state.unlocked))
        if state and state.state in (State.ARMED, State.RECEIVING, State.RECEIVED):
            hint = "Keep Vial unlocked. Locking it now cancels the update."
        elif state and state.unlocked:
            hint = "When finished, choose Security → Lock to lock the keyboard again."
        elif available:
            hint = ("Click Unlock or use the update button. When prompted, hold only Esc and Q "
                    "until the bar fills, then release both keys.")
        else:
            hint = "Unlock is available when an update method is ready."
        self.security_hint.setText(hint)
        stage = DFU_STAGES.get(state.state) if state else None
        checks = (
            ("Supported device", supported),
            ("Supported firmware protocol", True if state else (False if unsupported else None)),
            ("Typing and Vial channels match", state and state.typing == state.config),
            (stage or "DFU action available", True if stage else available),
            ("Keyboard unlocked", state and state.unlocked),
        )
        for field, (label, passed) in zip(self.checks, checks):
            mark = "—" if passed is None else "✓" if passed else "×"
            field.setText(f"{mark}  {label}")

    def read_state(self, action="Firmware"):
        state = State(self.request(action))
        if self.version is None:
            self.version = state.version_label(self.request("FirmwareVersion"))
        self.status.clear()
        self.usb.setEnabled(state.usb)
        browser_supported = not WEB or self.device.desc.get("web_bluetooth", False)
        self.ble.setEnabled(state.ble and browser_supported and (WEB or state.state == State.READY))
        self.ble.setText({
            State.ARMED: "Waiting for key hold…",
            State.RECEIVING: "Upload signed image…" if WEB else "Waiting for SMP upload…",
            State.RECEIVED: "Waiting for trial boot request…",
            State.TESTING: "Waiting for confirmation…",
        }.get(state.state, "Prepare BLE DFU"))
        if state.layout == State.MCUBOOT:
            usb = "USB DFU is disabled. A standard UF2 image would overwrite MCUboot."
        elif not state.usb:
            usb = "Switch both typing and Vial to USB, then click Refresh."
        else:
            usb = ("Rebooting disconnects Vial. When the USB drive appears, copy the MiniMi++ .uf2 file "
                   "to the drive and wait for the keyboard to restart.")
        self.usb_info.setText(usb)
        self.ble_info.setText(ble_guidance(state, browser_supported))
        self.show_device(state)
        return state

    def refresh(self):
        if self.busy or not self.valid():
            return
        try:
            state = self.read_state()
            # Do not keep a battery-powered keyboard awake with HID polling.
            if state.state == State.NO_POWER or (state.layout == State.UF2 and state.config):
                self.timer.stop()
            elif not self.timer.isActive():
                self.timer.start()
        except (OSError, RuntimeError, ValueError) as error:
            self.timer.stop()
            self.disable(error)

    def unlock_keyboard(self):
        if self.busy or not self.valid():
            return
        device = self.device
        self.busy = True
        try:
            # Recheck the active route before asking the user to hold Esc and Q.
            self.read_state()
            if device is not self.device or not self.unlock_button.isEnabled():
                return
            Unlocker.unlock(device.keyboard)
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)
            return
        finally:
            self.busy = False
        if device is self.device:
            self.refresh()

    def start_usb(self):
        if self.busy or not self.valid():
            return
        device = self.device
        try:
            state = self.read_state()
            if not state.usb:
                return
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)
            return

        # Qt WebAssembly cannot run QMessageBox.question's nested event loop.
        dialog = QMessageBox(QMessageBox.Question, "USB DFU",
                             "Reboot into the USB bootloader? Vial will disconnect. Have your MiniMi++ .uf2 file ready.",
                             QMessageBox.Yes | QMessageBox.Cancel, self.panel)
        dialog.setDefaultButton(QMessageBox.Cancel)
        dialog.setModal(True)

        def confirmed(result):
            self.busy = False
            # Unlocker pumps Qt events. Keep the emitting dialog alive until it returns.
            if result == QMessageBox.Yes and device is self.device:
                self.perform(True)
            dialog.deleteLater()

        self.busy = True
        dialog.finished.connect(confirmed)
        dialog.show()

    def start_ble(self):
        self.perform(False)

    def perform(self, usb):
        if self.busy or not self.valid():
            return
        self.busy = True
        device = self.device
        keyboard = device.keyboard
        try:
            before = self.read_state()
            if not (self.usb if usb else self.ble).isEnabled():
                return
            if device is not self.device or not Unlocker.unlock(keyboard):
                return
            # The modal unlock dialog processes device-change and routing events.
            if device is not self.device or keyboard.get_unlock_status() != 1:
                raise ValueError("Keyboard changed or locked. Refresh and try again.")
            state = self.read_state()
            if (not state.unlocked or state.config != before.config or state.state != before.state
                    or state.window != before.window or not (state.usb if usb else state.ble)):
                raise ValueError("Upgrade conditions changed. Refresh and try again.")
            if usb:
                self.timer.stop()
                self.disable("Reboot requested. Copy the MiniMi++ .uf2 file to the USB drive when it appears.")
                if WEB:
                    device.dev.end_session_on_close = True
                try:
                    keyboard.reset()
                except RuntimeError:
                    # USB can disappear before the bootloader command is acknowledged.
                    device.dev.close()
            elif state.state == State.READY:
                self.read_state("PrepareBLE")
            elif WEB:
                vialglue.ble_upload(state.window.hex())
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)
        finally:
            self.busy = False
