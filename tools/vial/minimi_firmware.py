# SPDX-License-Identifier: GPL-2.0-or-later
import json
import sys
from math import ceil
from time import monotonic

from PyQt5.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QPoint, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPalette
from PyQt5.QtWidgets import (
    QBoxLayout, QDialog, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QProgressBar, QPushButton, QVBoxLayout, QWidget,
)
from editor.minimi_panel import MiniMiPanel, note
from editor.akt_unlock import challenge_reference, is_akatech_model, reference_png
from editor.minimi_protocol import (
    BATTERY, BLE_DFU, CHANNEL_SEPARATION, DFU, TRIAL_MANAGEMENT, UPLOADS, USB_DFU, USB_UF2,
    supports_akt, firmware_identity,
    UNLOCK_BLOCKED, FirmwareStatus as State,
    UnsupportedFirmware, lock_and_verify, valid_unlock_progress,
)

WEB = sys.platform == "emscripten"
if WEB:
    import vialglue

CHANNELS = ("USB", "BLE CH1", "BLE CH2", "BLE CH3")
DFU_STAGES = {
    State.RECEIVING: "Upload window open",
    State.RECEIVED: "Image received",
    State.TESTING: "Trial firmware running",
    State.TRIAL_NO_POWER: "Trial awaiting power",
}
TRIAL_REVERT = ("Before confirmation, a restart or waking from deep sleep on battery "
                "restores the previous firmware.")
REASONS = {
    State.BUSY: "Another operation is in progress. Wait for it to finish.",
    State.NO_POWER: "Battery low or unavailable. Charge to at least 50% or connect power, then click Refresh.",
    State.TRIAL_NO_POWER: "Trial pending. Charge to at least 50% or connect power, then refresh to confirm. "
                          + TRIAL_REVERT,
    State.SMALL_MTU: "Reconnect or try another host. BLE DFU requires an ATT MTU of at least 165 bytes.",
    State.NO_SERVICE: "BLE update discovery is unavailable. Refresh and retry. If this persists, check the installed firmware.",
    State.NO_PEER: "Reconnect to a paired Bluetooth host with encryption enabled.",
    State.UNKNOWN_LOADER: "The installed MCUboot loader does not match this firmware.",
}


UPLOAD_WARNING = "I know the update could fail and leave my keyboard unusable."
STEPS = {
    State.READY: (1, "Authorize firmware upload", "Open upload window"),
    State.RECEIVED: (3, "Restart to test the update", "Restart"),
    State.TESTING: (4, "Keep this firmware version?", "Keep firmware"),
}


# Keep icons distinguishable without color, including pending or inapplicable checks.
PARTIAL = "partial"
CHECK_MARKS = {True: "✓", False: "×", None: "—", PARTIAL: "!"}


def check_colors(passed, dark):
    if passed == PARTIAL:
        return ("#ffd082", "#483b25") if dark else ("#895100", "#fff1d5")
    if passed is None:
        return ("#b4bac3", "#393e44") if dark else ("#5d626b", "#edf0f3")
    if passed:
        return ("#74df9f", "#203d34") if dark else ("#126840", "#e2f4ea")
    return ("#ff9090", "#492d32") if dark else ("#ac2530", "#fce5e6")


def draw_check(painter, circle, passed, dark):
    foreground, background = check_colors(passed, dark)
    painter.setPen(QColor(foreground))
    painter.setBrush(QColor(background))
    painter.drawEllipse(circle)
    font = painter.font()
    font.setPixelSize(12)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(circle, Qt.AlignCenter, CHECK_MARKS[passed])


class UpgradeSteps(QWidget):
    """Four linked steps beside the current dialog title, matching Vial Web."""

    def __init__(self, step, parent):
        super().__init__(parent)
        self.step = step
        self.skipped_step = None
        self.setAccessibleName(f"Step {step} of 4")
        self.setFixedSize(110, 20)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        font = self.font()
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        dark = self.palette().window().color().lightness() < 128
        done = QColor(check_colors(True, dark)[0])
        pending = QColor("#818992")
        for number in range(1, 5):
            x = (number - 1) * 30
            circle = QRectF(x + .5, .5, 19, 19)
            if number < 4:
                painter.fillRect(x + 20, 9, 10, 2, done if number < self.step else pending)
            if number < self.step:
                draw_check(painter, circle, None if number == self.skipped_step else True, dark)
            elif number == self.step:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor("#80cbff"))
                painter.drawEllipse(circle)
                painter.setPen(QColor("#142535"))
                painter.drawText(circle, Qt.AlignCenter, str(number))
            else:
                painter.setPen(pending)
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(circle)


DECISION_SECONDS = 10
GRANT_SECONDS = 120
UF2_CONFIRM = dict(
    title="Restart into the UF2 bootloader?",
    description="Release both keys. Restarting disconnects Vial and opens the UF2 drive.",
    detail=("Use only a recovery UF2 for this keyboard. A standard UF2 can overwrite MCUboot. "
            "For a signed .bin file, use Firmware Upgrade."),
    action="Restart into UF2",
)
DFU_AUTH_REQUIRED = 6
ROLLBACK, REPLACE, DISCARD = 2, 3, 4  # Distinct from QDialog.Accepted (1) and QDialog.Rejected (0).


def decision_content(state, version, auto_restart):
    step, title, action = STEPS[state.state]
    rollback_note = ""
    if step == 1:
        description = ("This is an experimental feature. "
                       "Be aware of the risk and input the statement below to continue.")
        detail = f"Open the upload window within {GRANT_SECONDS} seconds of authorization."
    elif step == 3:
        description = "MCUboot will verify the signature before trial boot."
        detail = "Cancel stops the countdown. " if auto_restart else ""
        detail += "Discard ends the update."
        if not WEB:
            detail += " Reconnect after the restart."
    else:
        description = "Test typing and connectivity before keeping this version."
        detail = "You can come back here and confirm the update anytime before the next restart."
        rollback_note = "Rollback restarts the keyboard. " + TRIAL_REVERT
    return dict(step=step, title=title, action=action, description=description, detail=detail,
                rollbackNote=rollback_note, version=version, windowId=state.window.hex(), rollback=step == 4,
                canReplace=step == 3 and state.unlocked,
                warning=UPLOAD_WARNING if step == 1 else "",
                seconds=DECISION_SECONDS if (step == 4 or (step == 3 and auto_restart)) else 0)


class DfuUnlock(QDialog):
    """The hold UI is shared. Update and recovery use distinct commands and grants."""
    START, POLL, CANCEL = b"\x01", b"\x02", b"\x03"

    def __init__(self, parent, request, keyboard, *, recovery=False):
        super().__init__(parent)
        self.request = request
        self.operation = "Uf2" if recovery else "DfuAuth"
        self.stage = "uf2_unlock" if recovery else "dfu_unlock"
        self.title = "Authorize USB bootloader access" if recovery else "Authorize this firmware update"
        self.reference = challenge_reference(keyboard)
        self.inline_uf2 = recovery and is_akatech_model(keyboard.akt_profile)
        self.decision = None
        self.token = None
        self.error = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.poll)
        self.finished.connect(self.stop)
        if not WEB:
            self.setModal(True)
            self.setWindowTitle(self.title)
            layout = QVBoxLayout(self)
            self.instructions = ("Hold the highlighted keys until the bar fills, then release." if self.reference
                                 else "Hold the two keys on either side of Space until the bar fills, then release.")
            self.hint = QLabel(self.instructions)
            layout.addWidget(self.hint)
            if self.reference:
                layout.addWidget(self.reference, alignment=Qt.AlignHCenter)
            self.bar = QProgressBar()
            self.bar.setTextVisible(False)
            layout.addWidget(self.bar)
            self.cancel = QPushButton("Close")
            self.cancel.clicked.connect(self.reject)
            if self.inline_uf2:
                layout.setContentsMargins(18, 18, 18, 18)
                layout.setSpacing(10)
                self.setMinimumWidth(440)
                self.hint.setWordWrap(True)
                self.detail = QLabel(UF2_CONFIRM["detail"])
                self.detail.setWordWrap(True)
                self.detail.hide()
                layout.insertWidget(layout.indexOf(self.bar), self.detail)
                actions = QHBoxLayout()
                actions.addStretch()
                self.restart = QPushButton(UF2_CONFIRM["action"])
                self.restart.setAutoDefault(False)
                self.restart.hide()
                actions.addWidget(self.restart)
                actions.addWidget(self.cancel)
                self.cancel.setDefault(True)
                layout.addLayout(actions)
            else:
                layout.addWidget(self.cancel)

    def present(self):
        reply = self.request(self.operation, self.START)
        self.duration = int.from_bytes(reply[24:26], "little")
        if reply[7] or self.duration < 1000 or self.duration % 1000 or not any(reply[8:24]):
            raise ValueError("Release all keys and check the active connection before trying again.")
        self.token = reply[8:24]
        if WEB:
            if self.reference:
                vialglue.dfu_prompt(self.stage, self.duration // 1000, reference_png(self.reference))
            else:
                vialglue.dfu_prompt(self.stage, self.duration // 1000)
        else:
            self.bar.setRange(0, self.duration)
            self.show()
        self.timer.start(100)

    def poll(self):
        if WEB and vialglue.unlock_cancelled():
            self.reject()
            return
        try:
            reply = self.request(self.operation, self.POLL + self.token)
            left = int.from_bytes(reply[24:26], "little")
            phase = reply[26]
            if reply[7] or not valid_unlock_progress(left, self.duration, phase):
                raise ValueError("Authorization expired. Release all keys and try again.")
        except (OSError, RuntimeError, ValueError) as error:
            self.error = error
            self.reject()
            return
        if WEB:
            if vialglue.unlock_cancelled():
                self.reject()
                return
            vialglue.unlock_status(left, phase)
        else:
            self.bar.setValue(self.duration - left)
            self.hint.setText("Release all keys before trying again." if phase == UNLOCK_BLOCKED else self.instructions)
        if left:
            self.timer.start(100)
        elif self.operation == "Uf2":
            self.confirm_restart()
        else:
            self.accept()

    def confirm_restart(self):
        # Stop polling immediately. A grant is single-use and must never auto-restart.
        self.timer.timeout.disconnect(self.poll)
        self.timer.timeout.connect(self.reject)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.deadline = monotonic() + GRANT_SECONDS
        self.timer.start(GRANT_SECONDS * 1000)
        if not self.inline_uf2:
            # Keep the standard confirmation for third-party AKT layouts.
            if WEB:
                vialglue.unlock_done()
            else:
                self.hide()
            box = self.decision = QMessageBox(
                QMessageBox.Warning, UF2_CONFIRM["title"], UF2_CONFIRM["description"],
                QMessageBox.Cancel, self.parentWidget())
            box.setInformativeText(UF2_CONFIRM["detail"])
            restart = box.addButton(UF2_CONFIRM["action"], QMessageBox.AcceptRole)
            box.setDefaultButton(QMessageBox.Cancel)
            box.finished.connect(lambda: self.accept() if box.clickedButton() is restart else self.reject())
            box.open()
        elif WEB:
            self.decision = WebUpgradeDialog(self, dict(UF2_CONFIRM, recovery=True, seconds=GRANT_SECONDS))
            self.decision.finished.connect(self.finish_restart)
            self.decision.present()
        else:
            self.setWindowTitle(UF2_CONFIRM["title"])
            self.hint.setText(UF2_CONFIRM["description"])
            self.detail.show()
            self.cancel.setText("Cancel")
            self.cancel.setFocus()
            self.restart.clicked.connect(lambda: self.finish_restart(QDialog.Accepted))
            self.restart.show()
            self.countdown = QLabel()
            self.countdown.setAlignment(Qt.AlignCenter)
            dark = self.palette().window().color().lightness() < 128
            green = check_colors(True, dark)[0]
            track = "#222529" if dark else "#dedede"
            self.countdown.setStyleSheet(f"color: {green}; font-size: 18px; font-weight: bold;")
            self.layout().insertWidget(self.layout().indexOf(self.bar), self.countdown)
            self.bar.setRange(0, GRANT_SECONDS * 1000)
            self.bar.setFixedHeight(8)
            self.bar.setAccessibleName("UF2 authorization time remaining")
            self.bar.setStyleSheet(
                f"QProgressBar {{background: {track}; border: 0; border-radius: 4px;}}"
                f"QProgressBar::chunk {{background: {green}; border-radius: 4px;}}")
            self.repaint_timer = QTimer(self)
            self.repaint_timer.timeout.connect(self.update_countdown)
            self.finished.connect(self.repaint_timer.stop)
            self.update_countdown()
            self.countdown.show()
            # The confirmation has more wrapped text than the hold prompt.
            self.layout().activate()
            self.setMinimumHeight(self.layout().totalHeightForWidth(self.width()))
            self.repaint_timer.start(100)

    def update_countdown(self):
        # Redrawing after a delayed tick must never extend authorization.
        left = max(0, self.deadline - monotonic())
        self.bar.setValue(round(left * 1000))
        self.countdown.setText(f"Authorized. Revoking in {ceil(left)} s")

    def finish_restart(self, result):
        # An overdue click can arrive before the timer's timeout signal.
        if result == QDialog.Accepted and monotonic() < self.deadline:
            self.accept()
        else:
            self.reject()

    def stop(self):
        self.timer.stop()
        if self.decision:
            self.decision.blockSignals(True)
            self.decision.reject()
            self.decision.deleteLater()
        elif WEB:
            vialglue.unlock_done()


class WebUpgradeDialog(QObject):
    """Native browser input supports paste. Browser timers run even before Qt's first input."""
    finished = pyqtSignal(int)
    sequence = 0

    def __init__(self, parent, content):
        super().__init__(parent)
        WebUpgradeDialog.sequence += 1
        self.token = WebUpgradeDialog.sequence
        self.content = content

    def present(self):
        vialglue.dfu_decision(json.dumps(dict(self.content, token=self.token)))

    def reject(self):
        vialglue.dfu_decision(json.dumps(dict(token=self.token, close=True)))
        self.finished.emit(QDialog.Rejected)


class UpgradeDialog(QDialog):
    """Desktop decision dialog. Only a button click can keep a trial."""

    def __init__(self, parent, content):
        super().__init__(parent)
        step, title, action = content["step"], content["title"], content["action"]
        self.setWindowTitle(title)
        self.setModal(True)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.setContentsMargins(20, 20, 20, 20)
        header = QHBoxLayout()
        header.setSpacing(12)
        self.steps = UpgradeSteps(step, self)
        header.addWidget(self.steps)
        heading = note(title)
        heading.setObjectName("dfuHeading")
        font = heading.font()
        font.setBold(True)
        font.setPointSize(max(11, font.pointSize() + 1))
        heading.setFont(font)
        header.addWidget(heading, 1)
        layout.addLayout(header)
        self.proceed = QPushButton(action)
        self.proceed.setObjectName("dfuAction")
        self.proceed.setAutoDefault(False)
        if step in (3, 4):
            # Desktop uses an external uploader. Only the running version is known.
            version = content["version"]
            previous, target = (version, "—") if step == 3 else ("—", version)
            self.versions = (QLabel(previous), QLabel(target))
            versions = QHBoxLayout()
            versions.setSpacing(10)
            background = "#464646" if self.palette().window().color().lightness() < 128 else "#dedede"
            for slot in self.versions:
                slot.setAlignment(Qt.AlignCenter)
                slot.setTextInteractionFlags(Qt.TextSelectableByMouse)
                slot.setMaximumWidth(154)
                slot.setStyleSheet(f"background: {background}; border: 2px dashed #8a9099;"
                                   "border-radius: 6px; padding: 7px;")
            versions.addStretch()
            versions.addWidget(self.versions[0], 1)
            versions.addWidget(QLabel("→"))
            versions.addWidget(self.versions[1], 1)
            versions.addStretch()
            layout.addLayout(versions)
        description = note(content["description"])
        detail = note(content["detail"]) if content["detail"] else None
        instruction = detail if step == 3 else description
        font = heading.font()
        font.setWeight(font.DemiBold)
        instruction.setFont(font)
        layout.addWidget(description)
        if detail is not None:
            layout.addWidget(detail)
        if content["rollbackNote"]:
            layout.addWidget(note(content["rollbackNote"]))
        layout.addStretch()
        if content["warning"]:
            statement = QLabel(UPLOAD_WARNING)
            statement.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
            statement.setStyleSheet("font-size: 18px; font-weight: bold;")
            statement.setWordWrap(True)
            layout.addWidget(statement)
            self.warning = QLineEdit()
            self.warning.setPlaceholderText("Enter the statement shown above.")
            self.warning.setAccessibleName("Risk acknowledgement")
            self.proceed.setEnabled(False)
            self.warning.textChanged.connect(lambda text: self.proceed.setEnabled(text == UPLOAD_WARNING))
            self.warning.returnPressed.connect(self.proceed.click)
            layout.addWidget(self.warning)
            self.warning.setFocus()
        self.auto_restart = step == 3 and bool(content["seconds"])
        if content["seconds"]:
            self.progress = QProgressBar()
            self.progress.setTextVisible(False)
            self.progress.setRange(0, DECISION_SECONDS * 1000)
            self.progress.setFixedHeight(8)
            self.progress.setAccessibleName("Restart countdown" if self.auto_restart else "Confirmation countdown")
            self.progress.setStyleSheet("QProgressBar {background: #222529; border: 0; border-radius: 4px;}"
                                        "QProgressBar::chunk {background: #70c7ff; border-radius: 4px;}")
            layout.addWidget(self.progress)
            self.timer = QTimer(self)
            self.timer.timeout.connect(self.countdown)
            self.finished.connect(lambda _: self.timer.stop())
        if content["warning"] or content["seconds"]:
            layout.addSpacing(16)
        row = QHBoxLayout()
        if step == 3:
            self.discard = QPushButton("Discard")
            self.discard.setAutoDefault(False)
            self.discard.clicked.connect(lambda: self.done(DISCARD))
            row.addWidget(self.discard)
        if content["canReplace"]:
            self.replace = QPushButton("Replace")
            self.replace.setAutoDefault(False)
            self.replace.clicked.connect(lambda: self.done(REPLACE))
            row.addWidget(self.replace)
        self.cancel = QPushButton("Cancel")
        if content["seconds"]:
            self.timed_button = self.proceed if self.auto_restart else self.cancel
            self.timed_label = self.timed_button.text()
        self.cancel.setAutoDefault(False)
        self.cancel.clicked.connect(self.reject)
        self.proceed.clicked.connect(self.accept)
        if content["rollback"]:
            self.rollback = QPushButton("Rollback")
            self.rollback.setAutoDefault(False)
            self.rollback.clicked.connect(lambda: self.done(ROLLBACK))
            row.addWidget(self.rollback)
        row.addStretch()
        row.addWidget(self.proceed)
        row.addWidget(self.cancel)
        layout.addLayout(row)
        # Match the native web upload dialog. Let wrapped text grow on narrow screens.
        width = min(480, max(300, parent.window().width() - 32))
        self.setFixedWidth(width)
        self.resize(width, max(376, layout.totalHeightForWidth(width)))

    def present(self):
        if hasattr(self, "timer"):
            self.deadline = monotonic() + DECISION_SECONDS
            self.timer.start(100)
            self.countdown()
            self.timed_button.setFixedWidth(self.timed_button.sizeHint().width())
        self.show()
        getattr(self, "warning", self.cancel).setFocus()

    def countdown(self):
        if not self.timer.isActive():
            return
        left = max(0, self.deadline - monotonic())
        self.progress.setValue(self.progress.maximum() - ceil(left * 1000))
        self.timed_button.setText(f"{self.timed_label}\u2003{ceil(left)} s")
        if not left:
            self.timer.stop()
            if self.auto_restart and self.isVisible():
                self.accept()
            else:
                self.reject()


DecisionDialog = WebUpgradeDialog if WEB else UpgradeDialog


def transport_check(state, browser_supported):
    """Report only what is known about the selected Vial transport."""
    if not state:
        return None, "Refresh to check the USB or Bluetooth connection."
    if state.trial:
        return None, "The transfer is complete. Trial confirmation requires no further upload."

    usb = state.config == 0
    if state.state == State.UNKNOWN_LOADER or not state.loader:
        return False, REASONS[State.UNKNOWN_LOADER]
    if usb and not WEB:
        return False, "Use Vial Web to upload a signed image over USB."
    if not usb and not browser_supported:
        return False, "Use a browser with Web Bluetooth over HTTPS or localhost."
    ready_tip = ("USB HID supports signed firmware uploads." if usb else
                 "The paired Bluetooth connection and update service are ready.")

    if state.state in (State.READY, State.RECEIVING, State.RECEIVED):
        return True, ready_tip
    if state.state == State.BUSY or (not usb and state.state in (State.NO_SERVICE, State.SMALL_MTU)):
        return False, REASONS[state.state]
    # Firmware checks power before the link. A routing mismatch can also
    # produce NO_PEER or UNAVAILABLE without testing the Vial connection.
    if state.state == State.NO_POWER or state.typing != state.config:
        return None, "The keyboard has not verified this connection. Resolve the other checks and refresh."
    if not usb and state.state == State.NO_PEER:
        return False, REASONS[State.NO_PEER]
    if usb:
        return False, "Reconnect the USB data cable and refresh."
    return False, "Reconnect the keyboard over Bluetooth and refresh."


def signed_guidance(state, transport):
    if state.typing != state.config:
        return "Select the same channel for typing and Vial. Independent routing can stay enabled."
    if state.state == State.TESTING:
        return "Choose Continue DFU to confirm the update. " + TRIAL_REVERT
    usb = state.config == 0
    if usb and state.state in (State.NO_POWER, State.TRIAL_NO_POWER):
        return "Check the USB data cable and click Refresh."
    if state.state == State.TRIAL_NO_POWER:
        return REASONS[state.state]
    if state.state == State.NO_POWER:
        return REASONS[state.state]
    ready, reason = transport
    if not ready:
        return reason
    if state.state == State.RECEIVING:
        if state.transferring:
            return ("Uploading firmware. Keep the keyboard connected. "
                    "The transfer stops after 45 seconds without progress.")
        method = ("Choose the newer signed .bin file and select this keyboard in the Bluetooth picker."
                  if WEB else "Send the newer signed .bin file using an SMP client.")
        if usb:
            method = "Choose the newer signed .bin file and upload via this USB connection."
        return f"{state.seconds} s left to start the transfer.\n{method}"
    if state.state == State.RECEIVED:
        return f"Upload complete. Choose Continue DFU within {state.seconds} s to restart, replace or discard the update."
    if state.ble or state.usb:
        if not WEB:
            return "Authorize the update, then send a newer signed .bin file using an SMP client."
        return ("Use a newer signed .bin file.\n"
                f"After upload, the keyboard restarts in {DECISION_SECONDS} seconds unless you cancel. "
                "Test it, then click Keep firmware.")
    return "DFU is unavailable. Click Refresh to check again."


class ChecklistLabel(QLabel):
    diameter = 20

    def __init__(self):
        super().__init__()
        self.running = False
        self.pending = False
        self.setWordWrap(True)
        self.setMinimumHeight(self.diameter)
        self.setContentsMargins(self.diameter + 8, 0, 0, 0)
        self.passed = None

    def set_result(self, label, passed, *, pending=False):
        self.running = False
        self.pending = pending
        self.passed = passed
        self.setText(label)
        result = {True: "Passed", False: "Failed", None: "Not evaluated", PARTIAL: "Partial"}[passed]
        self.setAccessibleName(f"{label}, Pending" if pending else f"{label}, {result}")
        self.update_color()

    def set_running(self, label):
        self.pending = False
        self.running = True
        self.setText(label)
        self.setAccessibleName(label)
        self.update_color()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        y = (self.height() - self.diameter) // 2
        circle = QRectF(.5, y + .5, self.diameter - 1, self.diameter - 1)
        if self.running or self.pending:
            painter.setPen(self.palette().windowText().color())
            painter.drawEllipse(circle)
            if self.running:
                painter.setBrush(self.palette().windowText())
                painter.drawEllipse(circle.adjusted(5, 5, -5, -5))
        else:
            draw_check(painter, circle, self.passed, self.palette().window().color().lightness() < 128)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange:
            self.update_color()

    def update_color(self):
        palette = self.palette()
        dark = palette.window().color().lightness() < 128
        color = QColor(("#80cbff" if dark else "#165c95") if self.running else check_colors(self.passed, dark)[0])
        if palette.windowText().color() != color:
            palette.setColor(QPalette.WindowText, color)
            self.setPalette(palette)

    def sizeHint(self):
        # Keep the info icon beside the text, wrapping only when space runs out.
        metrics = self.fontMetrics()
        width = self.contentsMargins().left() + metrics.horizontalAdvance(self.text()) + 1
        return QSize(width, max(metrics.height(), self.diameter))


class ChecklistTip(QLabel):
    """A speech bubble anchored to the icon, clipped to the Qt canvas."""
    arrow = 8
    gap = 4
    edge = 6

    def __init__(self, viewport):
        super().__init__(viewport)
        self.anchor = None
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setWordWrap(True)
        self.hide()

    def icon(self):
        icon = QLabel("i")
        icon.setAlignment(Qt.AlignCenter)
        icon.setFixedSize(16, 16)
        icon.setStyleSheet("QLabel { border: 1px solid palette(mid); border-radius: 8px; "
                           "font-size: 12px; font-weight: bold; }")
        icon.setCursor(Qt.WhatsThisCursor)
        icon.setMouseTracking(True)
        icon.installEventFilter(self)
        return icon

    def place(self, icon):
        viewport = self.parentWidget()
        pos = icon.mapTo(viewport, QPoint(0, 0))
        right = pos.x() + icon.width() + self.gap
        left = pos.x() - self.gap
        room = viewport.width() - right - self.edge
        # Keep short lines readable if the icon is near the right edge.
        self.flipped = room < 160 and left - self.edge > room
        if self.flipped:
            room = left - self.edge
        self.setText(icon.toolTip())
        self.setContentsMargins(10 if self.flipped else 10 + self.arrow, 8,
                                10 + self.arrow if self.flipped else 10, 8)
        width = max(1, min(288, room, self.fontMetrics().horizontalAdvance(self.text()) + 30))
        height = self.heightForWidth(width)
        x = left - width if self.flipped else right
        y = max(0, min(pos.y(), viewport.height() - height - self.edge))
        self.tip_y = min(height - 9, pos.y() - y + icon.height() // 2)
        self.setGeometry(x, y, width, height)
        self.raise_()
        self.show()
        self.update()

    def paintEvent(self, event):
        # Draw body and pointer as a single outline, with no seam at the base.
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.flipped:
            painter.translate(self.width(), 0)
            painter.scale(-1, 1)
        body = QPainterPath()
        body.addRoundedRect(QRectF(self.arrow + .5, .5, self.width() - self.arrow - 1,
                                   self.height() - 1), 5, 5)
        pointer = QPainterPath()
        pointer.moveTo(self.arrow + 2, self.tip_y - 6)
        pointer.lineTo(1, self.tip_y)
        pointer.lineTo(self.arrow + 2, self.tip_y + 6)
        pointer.closeSubpath()
        painter.setBrush(self.palette().brush(QPalette.Base))
        painter.setPen(self.palette().color(QPalette.Mid))
        painter.drawPath(body.united(pointer))
        painter.end()
        super().paintEvent(event)

    def eventFilter(self, icon, event):
        kind = event.type()
        if kind == QEvent.ToolTip:
            return True
        if kind in (QEvent.Leave, QEvent.Hide) and self.anchor is icon:
            self.anchor = None
            self.hide()
        elif kind == QEvent.Enter or (kind == QEvent.ToolTipChange and self.anchor is icon and self.isVisible()):
            self.anchor = icon
            self.place(icon)
        return False


class FirmwareUpgrade(MiniMiPanel):
    capability = DFU
    trial_only = False

    def valid(self):
        return (supports_akt(self.device, UPLOADS) or
                (self.trial_only and supports_akt(self.device, TRIAL_MANAGEMENT)))

    def __init__(self):
        super().__init__()
        self.busy = False
        self.dialog = self.displayed = self.last_prompt = None
        self.prompt_stage = "idle"
        self.timer = QTimer(self.panel)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.version = self.target = self.confirmed_version = None
        self.power_retry = False
        self.overview = QBoxLayout(QBoxLayout.TopToBottom)
        self.overview.setSpacing(self.sections.spacing())
        self.sections.addLayout(self.overview)
        self.panel.viewport().installEventFilter(self)

        device = QGroupBox("Device information")
        self.overview.addWidget(device, 1)
        grid = QGridLayout(device)
        grid.setHorizontalSpacing(16)
        grid.setColumnStretch(1, 1)
        self.details, self.detail_labels = [], []
        for row, title in enumerate(("Model", "Bootloader", "Firmware", "Typing", "Vial")):
            self.detail_labels.append(QLabel(title))
            grid.addWidget(self.detail_labels[-1], row, 0)
            value = note("")
            grid.addWidget(value, row, 1)
            self.details.append(value)

        readiness = QGroupBox("DFU checklist")
        self.overview.addWidget(readiness, 1)
        checklist = QVBoxLayout(readiness)
        checklist.setSpacing(6)
        self.checks = [ChecklistLabel() for _ in range(6)]
        self.check_info = []
        self.check_tip = ChecklistTip(self.panel.viewport())
        self.panel.verticalScrollBar().valueChanged.connect(self.check_tip.hide)
        for check in self.checks:
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(check)
            icon = self.check_tip.icon()
            row.addWidget(icon)
            row.addStretch()
            checklist.addLayout(row)
            self.check_info.append(icon)

        self.sections.setAlignment(Qt.AlignTop)
        precautions = QVBoxLayout(self.section("Update precautions"))
        self.connection_hint = note("")
        self.security_hint = note("")
        for number, hint in enumerate((
            note("Back up your settings. Use trusted firmware for this keyboard. "
                 "An incompatible image or power loss may require SWD recovery."),
            self.connection_hint,
            self.security_hint,
        ), start=1):
            item = QHBoxLayout()
            item.addWidget(QLabel(f"{number}."), 0, Qt.AlignTop)
            item.addWidget(hint, 1)
            precautions.addLayout(item)

        def block(title, label, callback):
            layout = QVBoxLayout(self.section(title))
            reason = note("")
            layout.addWidget(reason)
            button = QPushButton(label)
            button.clicked.connect(callback)
            button.setEnabled(False)
            button.setFixedSize(200, 34)
            layout.addWidget(button, 0, Qt.AlignLeft)
            return button, reason

        self.usb, self.usb_info = block("USB DFU", "Start USB DFU", self.start_usb)
        self.ble, self.ble_info = block("BLE DFU", "Start BLE DFU", self.start_ble)
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.clicked.connect(self.refresh)
        self.footer().addWidget(self.refresh_button)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize and obj is self.panel.viewport():
            self.check_tip.hide()
            direction = QBoxLayout.LeftToRight if event.size().width() >= 660 else QBoxLayout.TopToBottom
            self.overview.setDirection(direction)
        return super().eventFilter(obj, event)

    def rebuild(self, device):
        super().rebuild(device)
        # A new image can remove both upload transports. Probe only such images
        # on connect so a pending trial is still accessible without a receipt.
        self.trial_only = supports_akt(device, TRIAL_MANAGEMENT) and not supports_akt(device, UPLOADS)
        if self.trial_only:
            try:
                self.trial_only = State(self.query("Firmware")).trial
            except (OSError, RuntimeError, ValueError):
                pass  # Keep Refresh available after a transient read failure.
        self.check_tip.hide()
        self.completed_window = None
        if self.dialog:
            dialog, self.dialog = self.dialog, None
            dialog.reject()
        self.last_prompt = None
        self.timer.stop()
        self.disable("Select Firmware Upgrade to check availability.")

    def activate(self):
        # Let the tab finish painting before opening the trial dialog on reconnect.
        if sys.platform == "emscripten":
            QTimer.singleShot(0, self.refresh_visible)
        else:
            self.refresh()

    def refresh_visible(self):
        if self.panel.isVisible():
            self.refresh()

    def deactivate(self):
        self.timer.stop()
        self.update_prompt(None)

    def update_prompt(self, state):
        if not WEB:
            return
        stage = "idle"
        if state and state.typing == state.config and self.supports_channel(state.config):
            stage = {State.RECEIVING: "upload_select", State.RECEIVED: "uploaded",
                     State.NO_SERVICE: "no_service"}.get(state.state, "idle")
        if stage != "idle" or self.prompt_stage != "idle":
            vialglue.dfu_prompt(stage, 0 if stage == "idle" else state.seconds)
        self.prompt_stage = stage

    def disable(self, message):
        self.displayed = None
        self.timer.stop()
        self.power_retry = False
        self.update_prompt(None)
        self.usb.setEnabled(False)
        self.ble.setEnabled(False)
        self.version = self.target = self.confirmed_version = None
        self.show_device(None, transport_check(None, False), unsupported=isinstance(message, UnsupportedFirmware))
        self.usb.setText("Start USB DFU")
        self.ble.setText("Start BLE DFU")
        self.usb_info.clear()
        self.ble_info.clear()
        self.status.setText(str(message))

    def supports_channel(self, channel, state=None):
        if state and state.trial:
            return bool(channel) == bool(state.config) and supports_akt(self.device, TRIAL_MANAGEMENT)
        return supports_akt(self.device, BLE_DFU if channel else USB_DFU)

    def show_device(self, state, transport, *, unsupported=False):
        supported = self.valid()
        values = (self.device.keyboard.akt_profile.model if supported else "—", state.bootloader if state else "—",
                  self.version or "—", CHANNELS[state.typing] if state else "—",
                  CHANNELS[state.config] if state else "—")
        for field, value in zip(self.details, values):
            field.setText(value)

        testing = state is not None and state.trial
        usb, ble = self.supports_channel(0, state), self.supports_channel(1, state)
        self.usb.parentWidget().setVisible(usb)
        self.ble.parentWidget().setVisible(ble)
        # Always expose a real mismatch, even on a device that normally follows typing.
        separate = supports_akt(self.device, CHANNEL_SEPARATION) or bool(state and state.typing != state.config)
        self.detail_labels[3].setText("Typing" if separate else "Connection")
        self.detail_labels[4].setVisible(separate)
        self.details[4].setVisible(separate)
        connection = "USB or Bluetooth" if usb and ble else "USB" if usb else "Bluetooth"
        if state and self.supports_channel(state.config, state):
            connection = "Bluetooth" if state.config else "USB"
        self.connection_hint.setText(
            f"Keep the {connection} connection to this computer active for the entire update.")
        if state:
            hint = ("Use the original tab to finish the trial or follow the DFU unlock prompt."
                    if testing else "DFU authorization applies only to this update." if state.unlocked
                    else "Start DFU and follow the prompt. Your Vial lock setting stays unchanged.")
        else:
            hint = "Start DFU and follow the authorization prompt."
        self.security_hint.setText(hint)
        power_ok = state and (state.config == 0 or state.ble_power_ready)
        external_only = testing and not supports_akt(self.device, BATTERY)
        power_tip = ("Connect USB power to finish the trial." if external_only else
                     "BLE DFU requires at least 50% battery or external power.")
        checks = (
            ("Supported device", supported, ""),
            ("Supported firmware protocol", True if state else (False if unsupported else None), ""),
            ("Typing and Vial channels match", state and state.typing == state.config,
             "Connect Vial to the same USB or Bluetooth channel used for typing."),
            ("External power connected" if external_only else "Enough battery level", power_ok, power_tip),
            ("Trial confirmation", None, hint),
            ("DFU transport ready", *transport),
        )
        visible = (True, True, separate, ble, testing, True)
        for field, icon, show, (label, passed, tip) in zip(self.checks, self.check_info, visible, checks):
            field.setVisible(show)
            field.set_result(label, passed)
            icon.setVisible(show and bool(tip))
            icon.setAccessibleName(f"About {label}")
            icon.setToolTip(tip)

    def query(self, action):
        device = self.device
        try:
            return self.request(action)
        except (OSError, RuntimeError):
            # One new sequence for a lost read. Never replay Prepare or a write.
            if action not in ("Firmware", "FirmwareVersion") or self.device is not device:
                raise
            return self.request(action)

    def read_state(self, action="Firmware", payload=b""):
        state = State(self.request(action, payload) if payload else self.query(action))
        if self.version is None:
            self.version, self.target = firmware_identity(self.query("FirmwareVersion"))
        if not self.target and state.loader:
            raise UnsupportedFirmware("The keyboard did not report an update target.")
        self.status.setText("Uploading firmware" if state.transferring else DFU_STAGES.get(state.state, ""))
        browser_supported = not WEB or self.device.desc.get("web_bluetooth", False)
        self.usb.setEnabled(self.supports_channel(0, state) and state.usb and (WEB or state.trial))
        final_step = state.state in (State.RECEIVED, State.TESTING)
        self.ble.setEnabled(self.supports_channel(1, state) and state.ble and
                            (final_step or (browser_supported and (WEB or state.state == State.READY))))
        label = "Waiting for power…" if state.state == State.TRIAL_NO_POWER else None
        if state.state in (State.RECEIVING, State.RECEIVED, State.TESTING):
            label = "Uploading…" if state.transferring else "Continue DFU…"
        transport = transport_check(state, browser_supported)
        guidance = signed_guidance(state, transport)
        if state.state == State.TRIAL_NO_POWER and not supports_akt(self.device, BATTERY):
            guidance = "Connect USB power and refresh to finish the trial."
        self.ble.setText(label if state.config and label else "Start BLE DFU")
        self.usb.setText(label if not state.config and label else "Start USB DFU")
        usb = guidance if not state.config else "Switch both typing and Vial to USB to upload a signed image."
        if not state.config:
            guidance = "Switch both typing and Vial to the same paired Bluetooth channel."
        self.usb_info.setText(usb)
        if not self.supports_channel(state.config, state):
            transport = False, usb if state.config else guidance
        self.ble_info.setText(guidance)
        if self.confirmed_version == self.version and state.state not in DFU_STAGES:
            self.status.setText(f"Firmware {self.version} confirmed. You can now restart the keyboard.")
        self.show_device(state, transport)
        self.update_prompt(state)
        self.displayed = state
        # Standby reads count as BLE activity. Poll only during a live update.
        # An idle keyboard may need one extra read after it schedules an ADC sample.
        retry = (self.supports_channel(1, state) and supports_akt(self.device, BATTERY)
                 and state.ble_power_ready is False and not self.power_retry)
        self.power_retry = retry
        if retry or state.state in (State.RECEIVING, State.RECEIVED, State.TESTING):
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        return state

    def refresh_security(self, device):
        if device is self.device and self.panel.isVisible():
            self.refresh()

    def lock_device(self, device):
        # A cancelled Vial challenge also needs a verified lock on AKT keyboards
        # that do not offer firmware upgrades.
        if device is not self.device or not supports_akt(device):
            return False
        keyboard = device.keyboard
        try:
            verified = lock_and_verify(keyboard.dev, keyboard.usb_send)
        except (OSError, RuntimeError, ValueError):
            verified = False
        self.refresh_security(device)
        if not verified:
            warning = QMessageBox(QMessageBox.Warning, "Vial lock",
                                  "Could not verify the keyboard lock. Retry Security → Lock before closing Vial.",
                                  QMessageBox.Ok, self.panel.window())
            warning.setAttribute(Qt.WA_DeleteOnClose)
            warning.show()
        return verified

    def upload_event(self, window, event):
        if not self.valid():
            return
        state = self.displayed
        if (event == "cancelled" and state and state.state == State.RECEIVING
                and state.window.hex() == window and not state.transferring):
            try:
                self.discard_upload(state)
            except ValueError:
                # A different page or a previous chooser can already have
                # advanced this window. Read once without repeating Discard.
                self.refresh()
            except (OSError, RuntimeError) as error:
                self.disable(error)
            self.paint_status()
            return
        # Only the tab that received the last SMP acknowledgement may auto-restart.
        if event == "completed" and self.displayed and self.displayed.window.hex() == window:
            self.completed_window = self.displayed.window
            self.refresh()

    def refresh(self):
        if self.busy or self.dialog or not self.valid():
            return
        try:
            state = self.read_state()
            # Reopening the page or reading another tab's upload never arms a restart.
            restart = state.state == State.RECEIVED and self.completed_window == state.window
            if ((restart or state.state == State.TESTING)
                    and (self.ble if state.config else self.usb).isEnabled()
                    and self.last_prompt != (state.state, state.window)):
                self.ask(state, auto_restart=restart)
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)

    def start_usb(self):
        self.perform(True)

    def start_ble(self):
        self.perform(False)

    @staticmethod
    def same_step(previous, current):
        return (previous and previous.config == current.config and previous.typing == current.typing
                and previous.state == current.state and previous.window == current.window)

    def finish_decision(self, token, result):
        # Ignore stale replies after disconnect, cancel or a new dialog.
        decision = self.dialog.decision if isinstance(self.dialog, DfuUnlock) else self.dialog
        if isinstance(decision, WebUpgradeDialog) and decision.token == token:
            decision.finished.emit(result)
            # Native browser dialogs finish outside Qt's input loop. Paint the
            # new status even if confirmation stopped the last polling timer.
            self.paint_status()

    def paint_status(self):
        # Resolve new label widths and wrapped text before painting the canvas.
        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        self.panel.window().repaint()
        QCoreApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

    def cancel_auth(self, token, operation="DfuAuth"):
        # A lost session invalidates its token. Never fall back to a global Lock.
        try:
            self.request(operation, DfuUnlock.CANCEL + token)
        except (OSError, RuntimeError, ValueError):
            pass

    def authorize_dfu(self, state, continuation):
        device = self.device

        def authorized(token):
            fresh = self.read_state()
            if (device is not self.device or not self.same_step(state, fresh) or not fresh.unlocked
                    or not (self.ble if fresh.config else self.usb).isEnabled()):
                raise ValueError("Update conditions changed. Refresh and try again.")
            continuation(fresh, token)

        self.physical_challenge(authorized)

    def physical_challenge(self, continuation, *, recovery=False):
        device = self.device
        on_error = self.uf2_error if recovery else self.disable
        dialog = self.dialog = DfuUnlock(self.panel.window(), self.request, device.keyboard, recovery=recovery)

        def finished(result):
            dialog.deleteLater()
            if self.dialog is not dialog:
                return
            self.dialog = None
            if device is not self.device or not self.valid():
                return
            if result != QDialog.Accepted:
                self.cancel_auth(dialog.token, dialog.operation)
                if dialog.error:
                    on_error(dialog.error)
                elif not recovery:
                    self.refresh()
                return
            self.busy = True
            try:
                continuation(dialog.token)
            except (OSError, RuntimeError, ValueError) as error:
                if device is self.device:
                    self.cancel_auth(dialog.token, dialog.operation)
                    on_error(error)
            finally:
                self.busy = False

        dialog.finished.connect(finished)
        try:
            dialog.present()
        except (OSError, RuntimeError, ValueError):
            self.dialog = None
            dialog.deleteLater()
            raise

    def uf2_error(self, error):
        box = QMessageBox(QMessageBox.Warning, "USB bootloader", str(error),
                          QMessageBox.Ok, self.panel.window())
        box.setAttribute(Qt.WA_DeleteOnClose)
        box.show()

    def check_uf2(self, device):
        # Security is available before the user has visited Firmware Upgrade.
        state = State(self.query("Firmware"))
        if device is not self.device or not supports_akt(device, USB_UF2):
            raise ValueError("The keyboard changed. Select it again.")
        if state.typing or state.config:
            raise ValueError("Use USB for both typing and Vial to enter the UF2 bootloader.")
        if not state.usb or state.state != State.READY or state.unlocked:
            raise ValueError("UF2 is unavailable. Finish any pending update or trial first.")

    def start_uf2(self):
        if self.busy or self.dialog or not supports_akt(self.device, USB_UF2):
            return
        self.busy = True
        try:
            self.check_uf2(self.device)
            self.physical_challenge(self.restart_uf2, recovery=True)
        except (OSError, RuntimeError, ValueError) as error:
            self.uf2_error(error)
        finally:
            self.busy = False

    def restart_uf2(self, token):
        device = self.device
        self.check_uf2(device)
        if self.request("Uf2", b"\x04" + token)[7]:
            raise ValueError("Authorization expired or the keyboard is busy. Release all keys and retry.")
        self.timer.stop()
        if WEB:
            vialglue.close_device()
        else:
            device.keyboard.dev.close()

    def change_upload(self, current, *, replace):
        payload = current.window + (b"\x01" if replace else b"\x02")
        if self.request("ChangeUpload", payload)[7]:
            raise ValueError("Update window changed. Refresh and check the upload status.")
        self.completed_window = None
        return self.read_state()

    def open_upload(self, current, grant=b""):
        replacing = current.state == State.RECEIVED
        if replacing:
            opened = self.change_upload(current, replace=True)
        else:
            opened = self.read_state("PrepareDFU", grant)
        if (opened.state != State.RECEIVING or opened.config != current.config or not opened.unlocked
                or opened.typing != opened.config or opened.transferring
                or (replacing and opened.window == current.window)):
            raise ValueError("Upload window did not open. Refresh and try again.")
        if WEB:
            self.show_uploader(opened)

    def show_uploader(self, state):
        vialglue.dfu_upload(state.window.hex(), self.version, state.config == 0, self.target)

    def discard_upload(self, current):
        closed = self.change_upload(current, replace=False)
        if closed.unlocked or closed.state in DFU_STAGES or closed.state == State.BUSY:
            raise ValueError("Could not verify that the upload was discarded. Refresh and check the keyboard.")
        self.status.setText("Update discarded. The current firmware will keep running.")

    def finish_trial(self, current, rollback, grant=b""):
        action = "RollbackTrial" if rollback else "ConfirmTrial"
        status = self.request(action, current.window + grant)[7]
        # Missing receipt is an explicit refusal. Do not repeat an ambiguous write.
        if status == DFU_AUTH_REQUIRED and not grant:
            self.authorize_dfu(current, lambda state, token: self.finish_trial(state, rollback, token))
            return
        if status:
            hint = "Check power and the active connection."
            raise ValueError(("Rollback refused. " if rollback else "Firmware not confirmed. ") + hint)
        if rollback:
            self.disable("Rollback requested. Reconnect after the keyboard restarts to verify the firmware.")
            return
        confirmed = self.read_state()
        # A confirmed image with uploads disabled has no ready upload transport.
        disabled = confirmed.state == State.UNAVAILABLE and not self.supports_channel(confirmed.config)
        if not disabled and confirmed.state not in (
                State.READY, State.NO_PEER, State.NO_POWER, State.SMALL_MTU, State.NO_SERVICE):
            raise ValueError("Could not verify confirmation. Refresh before restarting.")
        self.confirmed_version = self.version
        self.status.setText(f"Firmware {self.version} confirmed. You can now restart the keyboard.")

    def ask(self, state, *, auto_restart=False, grant=b""):
        device = self.device
        self.last_prompt = (state.state, state.window)
        dialog = self.dialog = DecisionDialog(self.panel, decision_content(state, self.version, auto_restart))

        def finished(result):
            dialog.deleteLater()
            if self.dialog is not dialog:
                return
            self.dialog = None
            if device is not self.device or not self.valid():
                return
            rollback = result == ROLLBACK and state.state == State.TESTING
            replace = result == REPLACE and state.state == State.RECEIVED
            discard = result == DISCARD and state.state == State.RECEIVED
            if result != QDialog.Accepted and not (rollback or replace or discard):
                if grant:
                    self.cancel_auth(grant)
                self.refresh()
                return
            self.busy = True
            try:
                current = self.read_state()
                if (device is not self.device or not self.same_step(state, current)
                        or not (self.ble if current.config else self.usb).isEnabled()):
                    raise ValueError("Update conditions changed. Refresh and try again.")
                if current.state != State.TESTING and not current.unlocked:
                    if current.state == State.READY and grant:
                        # Use the keyboard's decision. Do not replay a grant or lock Vial.
                        method = "BLE" if current.config else "USB"
                        self.status.setText(f"DFU authorization expired or was cancelled. "
                                            f"Click Start {method} DFU to authorize again.")
                        return
                    raise ValueError("Update window closed. Refresh and try again.")
                if current.state == State.READY or replace:
                    self.open_upload(current, grant)
                elif discard:
                    self.discard_upload(current)
                elif current.state == State.RECEIVED:
                    if self.request("StartTrial", current.window)[7]:
                        raise ValueError("Trial boot refused. Check power and the active connection.")
                    self.disable("Restart requested. Waiting for the keyboard to reconnect…" if WEB else
                                 "Restart requested. Reconnect to test the new firmware.")
                else:
                    self.finish_trial(current, rollback)
            except (OSError, RuntimeError, ValueError) as error:
                if grant and device is self.device:
                    self.cancel_auth(grant)
                self.disable(error)
            finally:
                self.busy = False

        dialog.finished.connect(finished)
        if WEB:
            # Paint the updated status before the browser covers Qt.
            self.paint_status()
            if self.dialog is not dialog:
                return
        dialog.present()

    def perform(self, usb):
        if self.busy or self.dialog or not self.supports_channel(0 if usb else 1, self.displayed):
            return
        self.busy = True
        device, displayed = self.device, self.displayed
        try:
            before = self.read_state()
            # A delayed click must never restart a different session or confirm a trial.
            if (device is not self.device or not self.same_step(displayed, before)
                    or not (self.usb if usb else self.ble).isEnabled()):
                return
            if before.state in (State.RECEIVED, State.TESTING):
                self.ask(before)
            elif before.state == State.READY:
                self.authorize_dfu(before, lambda state, token: self.ask(state, grant=token))
            elif WEB and before.state == State.RECEIVING and before.unlocked:
                self.show_uploader(before)
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)
        finally:
            self.busy = False
