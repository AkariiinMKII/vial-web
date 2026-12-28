# SPDX-License-Identifier: GPL-2.0-or-later
import sys

from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QMessageBox, QPushButton, QVBoxLayout
from editor.minimi_panel import MiniMiPanel, note
from editor.minimi_protocol import FirmwareStatus as State
from unlocker import Unlocker

WEB = sys.platform == "emscripten"
if WEB:
    import vialglue

CHANNELS = ("USB", "BLE CH1", "BLE CH2", "BLE CH3")
HOLD = "Hold both configured modifiers first, then physical D for 5 seconds. Release all keys."
REASONS = {
    State.TESTING: "Trial boot. Verify typing and connectivity, then repeat the hold with USB power "
                   "to confirm. Restarting before confirmation requests rollback.",
    State.BUSY: "Another operation is pending. Wait for it to finish.",
    State.NO_POWER: "Connect USB power, then select the Bluetooth typing host.",
    State.SMALL_MTU: "This connection needs a Bluetooth ATT MTU of at least 165 bytes. Reconnect or try another host.",
    State.NO_PEER: "Connect an encrypted, bonded Bluetooth host.",
    State.UNKNOWN_LOADER: "The installed MCUboot image does not match this firmware.",
}


class FirmwareUpgrade(MiniMiPanel):
    def __init__(self):
        super().__init__()
        self.busy = False
        self.timer = QTimer(self.panel)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.sections.addWidget(note(
            "Back up your settings. Use only trusted MiniMi++ firmware. A wrong image or power loss "
            "can require SWD recovery. Keep USB power connected and stay on the same host."))
        self.sections.addWidget(note(
            "Connect USB before unlocking. When prompted, hold only the two keys shown (Esc and Q), "
            "then release both before using a combo. Use Security → Lock when finished."))
        self.connection = note("")
        self.sections.addWidget(self.connection)

        def block(title, description, label, callback):
            layout = QVBoxLayout(self.section(title))
            layout.addWidget(note(description))
            reason = note("")
            layout.addWidget(reason)
            button = QPushButton(label)
            button.clicked.connect(callback)
            button.setEnabled(False)
            layout.addWidget(button)
            return button, reason

        self.usb, self.usb_info = block(
            "USB DFU", "Restart into the USB bootloader, then copy a compatible .uf2 file to the "
            "mounted drive. Vial will disconnect.", "Reboot to bootloader", self.start_usb)
        self.ble, self.ble_info = block(
            "BLE DFU", "Experimental · Requires the matching MCUboot loader and a newer signed .bin. "
            "After preparation, complete the hold within 30 seconds. Upload and request a trial "
            "within the next 180 seconds. " + HOLD, "Prepare BLE DFU", self.start_ble)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.footer().addWidget(self.refresh_button)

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
        self.connection.clear()
        self.usb_info.clear()
        self.ble_info.clear()
        self.status.setText(message)

    def display(self, state):
        self.status.clear()
        links = f"Typing   {CHANNELS[state.typing]}     ·     Vial   {CHANNELS[state.config]}"
        if state.loader:
            links += f"     ·     MCUboot {state.loader}"
        self.connection.setText(links)
        self.usb.setEnabled(state.usb)
        browser_supported = not WEB or self.device.desc.get("web_bluetooth", False)
        self.ble.setEnabled(state.ble and browser_supported and (WEB or state.state == State.READY))
        self.ble.setText("Upload signed image…" if state.state == State.RECEIVING else "Prepare BLE DFU")
        split = state.typing != state.config
        if state.layout == State.MCUBOOT:
            usb = "Disabled. A standard UF2 would overwrite MCUboot."
        elif not state.usb:
            usb = "Select USB for both typing and Vial."
        else:
            usb = "Ready over USB."
        self.usb_info.setText(usb)
        if state.layout != State.MCUBOOT:
            ble = "This firmware uses the UF2 layout. BLE updates require MCUboot."
        elif split:
            ble = "Typing and Vial must use the same Bluetooth channel. You can leave independent routing enabled."
        elif state.state in REASONS and (state.state != State.NO_PEER or state.config):
            ble = REASONS[state.state]
        elif not state.loader:
            ble = "No verified loader was reported."
        elif not state.config:
            ble = "Select the same Bluetooth channel for typing and Vial."
        elif not browser_supported:
            ble = "This browser does not support Web Bluetooth. Use a supported browser over HTTPS or localhost."
        elif state.state == State.ARMED:
            ble = f"{state.seconds} s to complete the hold. " + HOLD
        elif state.state == State.RECEIVING:
            method = "Select the same keyboard in the Bluetooth picker." if WEB else "Use an SMP upload client."
            ble = f"{state.seconds} s remaining. {method} Repeat the hold before upload finishes to cancel."
        elif state.state == State.RECEIVED:
            ble = f"Image received. Repeat the hold within {state.seconds} s for a trial boot. MCUboot verifies the signature."
        else:
            ble = "Ready to prepare." if state.ble else "BLE upgrade unavailable."
        self.ble_info.setText(ble)

    def refresh(self):
        if self.busy or not self.valid():
            return
        try:
            state = State(self.request("Firmware"))
            self.display(state)
            # Do not keep a battery-powered keyboard awake with HID polling.
            if state.state == State.NO_POWER or (state.layout == State.UF2 and state.config):
                self.timer.stop()
            elif not self.timer.isActive():
                self.timer.start()
        except (OSError, RuntimeError, ValueError) as error:
            self.timer.stop()
            self.disable(str(error))

    def start_usb(self):
        if self.busy or not self.valid():
            return
        device = self.device
        try:
            state = State(self.request("Firmware"))
            self.display(state)
            if not state.usb:
                return
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(str(error))
            return

        # Qt WebAssembly cannot run QMessageBox.question's nested event loop.
        dialog = QMessageBox(QMessageBox.Question, "USB DFU",
                             "Disconnect Vial and reboot into the USB bootloader?",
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
            before = State(self.request("Firmware"))
            self.display(before)
            if not (self.usb if usb else self.ble).isEnabled():
                return
            if device is not self.device or not Unlocker.unlock(keyboard):
                return
            # The modal unlock dialog processes device-change and routing events.
            if device is not self.device or keyboard.get_unlock_status() != 1:
                raise ValueError("Keyboard changed or locked. Refresh and try again.")
            state = State(self.request("Firmware"))
            if (state.config != before.config or state.state != before.state or state.window != before.window
                    or not (state.usb if usb else state.ble)):
                raise ValueError("Upgrade conditions changed. Refresh and try again.")
            if usb:
                self.timer.stop()
                self.disable("Reboot requested. Check for the USB drive.")
                if WEB:
                    device.dev.end_session_on_close = True
                try:
                    keyboard.reset()
                except RuntimeError:
                    # USB can disappear before the bootloader command is acknowledged.
                    device.dev.close()
            elif state.state == State.READY:
                self.display(State(self.request("PrepareBLE")))
            elif WEB:
                vialglue.ble_upload(state.window.hex())
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(str(error))
        finally:
            self.busy = False
