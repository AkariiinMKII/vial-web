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
from editor.minimi_combos import KEY_NAMES, MOD_POSITIONS
from editor.minimi_protocol import (
    COMBO_FIELDS, UNLOCK_BLOCKED, FirmwareStatus as State,
    UnsupportedFirmware, lock_and_verify, valid_unlock_progress,
)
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
    State.TRIAL_NO_POWER: "Trial awaiting power",
}
HOLD = ("Hold both modifiers from Mod Combos, then press the physical D key. "
        "Hold all three for 5 seconds and release.")
UNLOCK_TIP = "Choose Security → Unlock and follow the on-screen instructions."
REASONS = {
    State.BUSY: "Another operation is in progress. Wait for it to finish.",
    State.NO_POWER: "Battery low or unavailable. Charge to at least 50% or connect power, then click Refresh.",
    State.TRIAL_NO_POWER: "Trial pending. Charge to at least 50% or connect power, then refresh to confirm. "
                          "Restarting before confirmation requests a rollback.",
    State.SMALL_MTU: "Reconnect or try another host. BLE DFU requires an ATT MTU of at least 165 bytes.",
    State.NO_SERVICE: "The BLE update service did not start. Check the installed firmware before retrying.",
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
CHECK_MARKS = {True: "✓", False: "×", None: "—"}


def check_colors(passed, dark):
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
                draw_check(painter, circle, True, dark)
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
DFU_AUTH_REQUIRED = 6
ROLLBACK, REPLACE, DISCARD = 2, 3, 4  # Distinct from QDialog.Accepted (1) and QDialog.Rejected (0).
SHARED_DEADLINE_NOTICE = "This firmware allows 180 seconds to upload and request a restart."


def decision_content(state, version, auto_restart):
    step, title, action = STEPS[state.state]
    rollback_note = ""
    if step == 1:
        description = ("This is an experimental feature. "
                       "Be aware of the risk and input the statement below to continue.")
        detail = "" if state.separate_deadlines else SHARED_DEADLINE_NOTICE
    elif step == 3:
        description = "MCUboot will verify the signature before trial boot."
        detail = "Cancel stops the countdown. " if auto_restart else ""
        detail += "Discard ends the update." if state.independent_unlock else "Discard ends the update and locks Vial."
        if not WEB:
            detail += " Reconnect after the restart."
    else:
        description = "Test typing and connectivity before keeping this version."
        detail = "You can come back here and confirm the update anytime before the next restart."
        rollback_note = ("Rollback restarts the keyboard and restores the previous firmware." if state.trial_rollback
                         else "Restarting without confirmation restores the previous firmware.")
    return dict(step=step, title=title, action=action, description=description, detail=detail,
                rollbackNote=rollback_note, version=version, windowId=state.window.hex(), rollback=step == 4 and state.trial_rollback,
                canReplace=step == 3 and state.can_replace and state.unlocked,
                warning=UPLOAD_WARNING if step == 1 else "",
                seconds=DECISION_SECONDS if (step == 4 or (step == 3 and auto_restart)) else 0)


class DfuUnlock(QDialog):
    """A single physical DFU challenge, independent of Security → Unlock."""
    START, POLL, CANCEL = b"\x01", b"\x02", b"\x03"

    def __init__(self, parent, request):
        super().__init__(parent)
        self.request = request
        self.token = None
        self.error = None
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.poll)
        self.finished.connect(self.stop)
        if not WEB:
            self.setModal(True)
            self.setWindowTitle("Authorize this firmware update")
            layout = QVBoxLayout(self)
            self.instructions = "Hold the two keys on either side of Space until the bar fills, then release."
            self.hint = QLabel(self.instructions)
            layout.addWidget(self.hint)
            self.bar = QProgressBar()
            self.bar.setTextVisible(False)
            layout.addWidget(self.bar)
            close = QPushButton("Close")
            close.clicked.connect(self.reject)
            layout.addWidget(close)

    def present(self):
        reply = self.request("DfuAuth", self.START)
        self.duration = int.from_bytes(reply[24:26], "little")
        if reply[7] or self.duration < 1000 or self.duration % 1000 or not any(reply[8:24]):
            raise ValueError("Release all keys and check the active connection before starting DFU.")
        self.token = reply[8:24]
        if WEB:
            vialglue.dfu_prompt("dfu_unlock", self.duration // 1000)
        else:
            self.bar.setRange(0, self.duration)
            self.show()
        self.timer.start(100)

    def poll(self):
        if WEB and vialglue.unlock_cancelled():
            self.reject()
            return
        try:
            reply = self.request("DfuAuth", self.POLL + self.token)
            left = int.from_bytes(reply[24:26], "little")
            phase = reply[26]
            if reply[7] or not valid_unlock_progress(left, self.duration, phase):
                raise ValueError("DFU authorization expired. Release all keys and try again.")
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
        else:
            self.accept()

    def stop(self):
        self.timer.stop()
        if WEB:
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
    if state.state in (State.TESTING, State.TRIAL_NO_POWER):
        return None, "The transfer is complete. Trial confirmation requires no further upload."

    usb = state.config == 0
    if state.layout == State.UF2:
        if not usb:
            return False, "This keyboard uses the UF2 layout. Connect Vial over USB."
        ready_tip = "The USB bootloader can receive a .uf2 file."
    else:
        if state.state == State.UNKNOWN_LOADER or not state.loader:
            return False, REASONS[State.UNKNOWN_LOADER]
        if usb and not state.usb_signed:
            return False, "This firmware only accepts signed updates over BLE. Do not copy a standard UF2 over MCUboot."
        if usb and not WEB:
            return False, "Use Vial Web to upload a signed image over USB."
        if not usb and not browser_supported:
            return False, "Use a browser with Web Bluetooth over HTTPS or localhost."
        ready_tip = ("USB HID supports signed firmware uploads." if usb else
                     "The paired Bluetooth connection and update service are ready.")

    if state.state in (State.READY, State.ARMED, State.RECEIVING, State.RECEIVED):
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
    if state.layout != State.MCUBOOT:
        return "This keyboard uses the UF2 layout. BLE updates require MCUboot."
    if state.typing != state.config:
        return "Select the same channel for typing and Vial. Independent routing can stay enabled."
    if state.state == State.TESTING and state.trial_controls:
        return ("Choose Continue DFU to confirm the update anytime before the next restart. "
                "Restarting without confirmation restores the previous firmware.")
    if state.state == State.TESTING:
        return ("Check typing and connectivity before confirming the trial.\n"
                + HOLD + " Restarting before confirmation requests a rollback.")
    usb = state.config == 0
    if usb and state.state in (State.NO_POWER, State.TRIAL_NO_POWER):
        return "Check the USB data cable and click Refresh."
    if state.state == State.TRIAL_NO_POWER:
        return REASONS[state.state]
    if state.state == State.NO_POWER and not state.usb_signed:
        return "This firmware requires external power. Connect a charger, then click Refresh."
    if state.state == State.NO_POWER:
        return REASONS[state.state]
    ready, reason = transport
    if not ready:
        return reason
    if state.state == State.ARMED:
        return f"{state.seconds} s to complete the hold and open the upload window.\n{HOLD}"
    if state.state == State.RECEIVING:
        if state.transferring:
            return ("Uploading firmware. Keep the keyboard connected. "
                    "The transfer stops after 45 seconds without progress.")
        method = ("Choose the newer signed .bin file and select this keyboard in the Bluetooth picker."
                  if WEB else "Send the newer signed .bin file using an SMP client.")
        if usb:
            method = "Choose the newer signed .bin file and upload via this USB connection."
        if state.separate_deadlines:
            return f"{state.seconds} s left to start the transfer.\n{method}"
        if state.trial_controls:
            return f"{state.seconds} s left to upload and request a trial boot.\n{method}"
        return (f"{state.seconds} s left to upload and request a trial boot.\n{method} "
                "Repeating the key hold before the upload finishes cancels it.")
    if state.state == State.RECEIVED:
        if state.trial_controls:
            actions = "restart, replace or discard" if state.can_replace else "restart or discard"
            return f"Upload complete. Choose Continue DFU within {state.seconds} s to {actions} the update."
        return (f"Upload complete. You have {state.seconds} s to request a trial boot.\n{HOLD} "
                "MCUboot checks the signature before starting the trial.")
    if state.ble or state.usb:
        channel = "USB" if usb else "BLE"
        if state.trial_controls:
            if not WEB:
                return "Authorize the update, then send a newer signed .bin file using an SMP client."
            message = "Use a newer signed .bin file."
            if not state.separate_deadlines:
                message += " " + SHARED_DEADLINE_NOTICE
            return (f"{message}\n"
                    f"After upload, the keyboard restarts in {DECISION_SECONDS} seconds unless you cancel. "
                    "Test it, then click Keep firmware.")
        return (f"1. Have a newer signed .bin file ready and click Start {channel} DFU.\n"
                f"2. Complete the key hold within 30 seconds. {HOLD}\n"
                "3. Upload the file and request a trial boot within 180 seconds.")
    return "DFU is unavailable. Click Refresh to check again."


class ChecklistLabel(QLabel):
    diameter = 20

    def __init__(self):
        super().__init__()
        self.setWordWrap(True)
        self.setMinimumHeight(self.diameter)
        self.setContentsMargins(self.diameter + 8, 0, 0, 0)
        self.passed = None

    def set_result(self, label, passed):
        self.passed = passed
        self.setText(label)
        result = "Not evaluated" if passed is None else ("Passed" if passed else "Failed")
        self.setAccessibleName(f"{label}, {result}")
        self.update_color()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        y = (self.height() - self.diameter) // 2
        circle = QRectF(.5, y + .5, self.diameter - 1, self.diameter - 1)
        draw_check(painter, circle, self.passed, self.palette().window().color().lightness() < 128)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange:
            self.update_color()

    def update_color(self):
        palette = self.palette()
        dark = palette.window().color().lightness() < 128
        color = QColor(check_colors(self.passed, dark)[0])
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
    def __init__(self):
        super().__init__()
        self.busy = False
        self.dialog = self.displayed = self.last_prompt = None
        self.prompt_stage = "idle"
        self.modifiers = ("", "")
        self.timer = QTimer(self.panel)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self.refresh)
        self.version = self.confirmed_version = None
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
        self.details = []
        for row, title in enumerate(("Model", "Bootloader", "Firmware", "Typing", "Vial")):
            grid.addWidget(QLabel(title), row, 0)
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
            icon = QLabel("i")
            icon.setAlignment(Qt.AlignCenter)
            icon.setFixedSize(16, 16)
            icon.setStyleSheet("QLabel { border: 1px solid palette(mid); border-radius: 8px; "
                               "font-size: 12px; font-weight: bold; }")
            icon.setCursor(Qt.WhatsThisCursor)
            icon.setMouseTracking(True)
            icon.installEventFilter(self.check_tip)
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
        self.completed_window = None
        self.temporary_upload = None
        self.selecting = False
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
        if state and state.layout == State.MCUBOOT and state.typing == state.config:
            if state.trial_controls:
                upload = "upload_select" if state.separate_deadlines else "upload_step"
                stage = {State.RECEIVING: upload, State.RECEIVED: "uploaded"}.get(state.state, "idle")
            else:
                stage = {State.ARMED: "arm", State.RECEIVING: "upload",
                         State.RECEIVED: "trial", State.TESTING: "confirm"}.get(state.state, "idle")
        if stage != self.prompt_stage:
            self.modifiers = ("", "")
            if stage in ("arm", "trial", "confirm"):
                # Use physical positions even when the user has remapped the base layer.
                reply = self.query("ReadCombos")
                left, right = reply[COMBO_FIELDS][:2]
                if reply[7] or left == right or left not in MOD_POSITIONS or right not in MOD_POSITIONS:
                    raise ValueError("Cannot identify the DFU modifiers. Check Mod Combos and refresh.")
                self.modifiers = (KEY_NAMES[left], KEY_NAMES[right])
        if stage != "idle" or self.prompt_stage != "idle":
            vialglue.dfu_prompt(stage, 0 if stage == "idle" else state.seconds, *self.modifiers)
        self.prompt_stage = stage

    def disable(self, message):
        self.displayed = None
        self.timer.stop()
        self.power_retry = False
        self.update_prompt(None)
        self.usb.setEnabled(False)
        self.ble.setEnabled(False)
        self.version = self.confirmed_version = None
        self.show_device(None, transport_check(None, False), unsupported=isinstance(message, UnsupportedFirmware))
        self.usb.setText("Start USB DFU")
        self.ble.setText("Start BLE DFU")
        self.usb_info.clear()
        self.ble_info.clear()
        self.status.setText(str(message))

    def show_device(self, state, transport, *, unsupported=False):
        supported = self.valid()
        values = ("MiniMi++" if supported else "—", state.bootloader if state else "—",
                  self.version or "—", CHANNELS[state.typing] if state else "—",
                  CHANNELS[state.config] if state else "—")
        for field, value in zip(self.details, values):
            field.setText(value)

        available = state and (self.usb.isEnabled() or self.ble.isEnabled())
        testing = state is not None and state.state in (State.TESTING, State.TRIAL_NO_POWER)
        connection = "USB or Bluetooth"
        if state:
            connection = "Bluetooth" if state.layout == State.MCUBOOT and state.config else "USB"
        self.connection_hint.setText(
            f"Keep the {connection} connection to this computer active for the entire update.")
        if state and state.independent_unlock:
            hint = ("Use the original tab to finish the trial or follow the DFU unlock prompt."
                    if testing else "DFU authorization applies only to this update." if state.unlocked
                    else "Start DFU and follow the prompt. Your Vial lock setting stays unchanged.")
        elif testing and state.trial_controls:
            hint = ("Use the tab that started the trial. In another tab, choose Security → Unlock before continuing."
                    if WEB else "Choose Security → Unlock before continuing.")
        elif testing:
            hint = "Confirm on the keyboard to keep this version. Vial unlock is not required."
        elif state and state.state in (State.ARMED, State.RECEIVING, State.RECEIVED):
            hint = "Keep Vial unlocked. Locking it now cancels the update."
        elif state and state.unlocked:
            hint = "When finished, choose Security → Lock to lock the keyboard again."
        elif available:
            hint = "Start the update below and follow the unlock prompt."
        else:
            hint = "Unlock is available when an update method is ready."
        self.security_hint.setText(hint)
        power_ok = state and (state.config == 0 or state.ble_power_ready)
        power_tip = "BLE DFU requires at least 50% battery or external power."
        if state and state.layout == State.MCUBOOT and not state.usb_signed:
            power_tip = "This firmware requires external power for BLE DFU, regardless of battery level."
        checks = (
            ("Supported device", supported, ""),
            ("Supported firmware protocol", True if state else (False if unsupported else None), ""),
            ("Typing and Vial channels match", state and state.typing == state.config,
             "Connect Vial to the same USB or Bluetooth channel used for typing."),
            ("Enough battery level", power_ok, power_tip),
            ("Trial confirmation", None, hint) if testing and state.trial_controls else
            ("Vial unlock not required", None, hint) if testing else
            ("DFU authorized", state.unlocked, hint) if state and state.independent_unlock else
            ("Keyboard unlocked", state and state.unlocked, hint if state and state.unlocked else UNLOCK_TIP),
            ("DFU transport ready", *transport),
        )
        for field, icon, (label, passed, tip) in zip(self.checks, self.check_info, checks):
            field.set_result(label, passed)
            icon.setVisible(bool(tip))
            icon.setAccessibleName(f"About {label}")
            icon.setToolTip(tip)

    def query(self, action):
        device = self.device
        try:
            return self.request(action)
        except (OSError, RuntimeError):
            # One new sequence for a lost read. Never replay Prepare or a write.
            if action not in ("Firmware", "FirmwareVersion", "ReadCombos") or self.device is not device:
                raise
            return self.request(action)

    def read_state(self, action="Firmware", payload=b""):
        state = State(self.request(action, payload) if payload else self.query(action))
        self.check_upload_lock(state)
        if self.version is None:
            self.version = state.version_label(self.query("FirmwareVersion"))
        self.status.setText("Uploading firmware" if state.transferring else DFU_STAGES.get(state.state, ""))
        browser_supported = not WEB or self.device.desc.get("web_bluetooth", False)
        self.usb.setEnabled(state.usb and (state.layout == State.UF2 or WEB))
        final_step = state.trial_controls and state.state in (State.RECEIVED, State.TESTING)
        self.ble.setEnabled(state.ble and (final_step or (browser_supported and (WEB or state.state == State.READY))))
        label = {
            State.ARMED: "Waiting for key hold…",
            State.RECEIVING: "Upload signed image…" if WEB else "Waiting for SMP upload…",
            State.RECEIVED: "Waiting for trial boot request…",
            State.TESTING: "Confirm on the keyboard",
            State.TRIAL_NO_POWER: "Waiting for power…",
        }.get(state.state)
        if state.trial_controls and state.state in (State.RECEIVING, State.RECEIVED, State.TESTING):
            label = "Uploading…" if state.transferring else "Continue DFU…"
        transport = transport_check(state, browser_supported)
        guidance = signed_guidance(state, transport)
        self.ble.setText(label if state.config and label else "Start BLE DFU")
        if state.layout == State.MCUBOOT:
            self.usb.setText(label if not state.config and label else "Start USB DFU")
            usb = guidance if not state.config else "Switch both typing and Vial to USB to upload a signed image."
            if not state.config:
                guidance = "Switch both typing and Vial to the same paired Bluetooth channel."
        else:
            self.usb.setText("Start USB DFU")
            usb = ("Rebooting disconnects Vial. When the USB drive appears, copy the matching .uf2 file "
                   "to the drive and wait for the keyboard to restart." if state.usb
                   else "Switch both typing and Vial to USB, then click Refresh.")
        self.usb_info.setText(usb)
        self.ble_info.setText(guidance)
        if (self.prompt_stage == "confirm" and state.layout == State.MCUBOOT and
                state.state in (State.READY, State.NO_PEER, State.NO_POWER, State.SMALL_MTU)):
            self.confirmed_version = self.version
        if self.confirmed_version == self.version and state.state not in DFU_STAGES:
            self.status.setText(f"Firmware {self.version} confirmed. You can now restart the keyboard.")
        self.show_device(state, transport)
        self.update_prompt(state)
        self.displayed = state
        # Standby reads count as BLE activity. Poll only during a live update.
        # An idle keyboard may need one extra read after it schedules an ADC sample.
        retry = state.usb_signed and state.ble_power_ready is False and not self.power_retry
        self.power_retry = retry
        if retry or state.state in (State.ARMED, State.RECEIVING, State.RECEIVED, State.TESTING):
            if not self.timer.isActive():
                self.timer.start()
        else:
            self.timer.stop()
        return state

    def refresh_security(self, device):
        if device is self.device and self.panel.isVisible():
            self.refresh()

    def check_upload_lock(self, state):
        # The keyboard owns the selection deadline. Never infer expiry from a
        # dropped poll or the browser's countdown.
        if state.independent_unlock or self.temporary_upload is None:
            return
        channel, window = self.temporary_upload
        if (state.unlocked and state.config == channel and state.window == window
                and state.state in (State.RECEIVING, State.RECEIVED)):
            # Keep track of who unlocked the keyboard in case Replace is chosen.
            if state.transferring or state.state == State.RECEIVED:
                self.selecting = False
            return
        self.temporary_upload = None
        if self.selecting and self.can_relock(state, channel) and self.lock_device(self.device, refresh=False):
            state.unlocked = False

    @staticmethod
    def can_relock(state, channel):
        return (state and not state.independent_unlock and state.unlocked and state.trial_controls
                and state.config == channel
                and state.state not in DFU_STAGES)

    def lock_device(self, device, *, refresh=True):
        if device is not self.device or not self.valid():
            return False
        keyboard = device.keyboard
        try:
            verified = lock_and_verify(keyboard.dev, keyboard.usb_send)
        except (OSError, RuntimeError, ValueError):
            verified = False
        if verified:
            self.temporary_upload = None
        if refresh:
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
        if (event == "cancelled" and state and state.independent_unlock and state.state == State.RECEIVING
                and state.window.hex() == window and not state.transferring):
            try:
                self.discard_upload(state)
            except (OSError, RuntimeError, ValueError) as error:
                self.disable(error)
            self.paint_status()
            return
        if self.selecting and self.temporary_upload and self.temporary_upload[1].hex() == window:
            self.selecting = False
            if event == "cancelled":
                self.lock_device(self.device)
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
            if (state.trial_controls and (restart or state.state == State.TESTING)
                    and (self.ble if state.config else self.usb).isEnabled()
                    and self.last_prompt != (state.state, state.window)):
                self.ask(state, auto_restart=restart)
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)

    def start_usb(self):
        if self.busy or self.dialog or not self.valid():
            return
        if self.displayed and self.displayed.trial_controls:
            self.perform(True)
            return
        device = self.device
        try:
            state = self.read_state()
            if not self.usb.isEnabled():
                return
            if state.usb_signed:
                self.perform(True)
                return
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)
            return

        # Qt WebAssembly cannot run QMessageBox.question's nested event loop.
        dialog = QMessageBox(QMessageBox.Question, "USB DFU",
                             "Reboot into the USB bootloader? Vial will disconnect. Have the matching .uf2 file ready.",
                             QMessageBox.Yes | QMessageBox.Cancel, self.panel)
        dialog.setDefaultButton(QMessageBox.Cancel)
        dialog.setModal(True)

        def confirmed(result):
            self.busy = False
            # Unlocker pumps Qt events. Keep the emitting dialog alive until it returns.
            if result == QMessageBox.Yes and device is self.device:
                self.perform(True, reboot=True)
            dialog.deleteLater()

        self.busy = True
        dialog.finished.connect(confirmed)
        dialog.show()

    def start_ble(self):
        self.perform(False)

    @staticmethod
    def same_step(previous, current):
        return (previous and previous.independent_unlock == current.independent_unlock
                and previous.trial_controls == current.trial_controls
                and previous.trial_rollback == current.trial_rollback
                and previous.can_replace == current.can_replace
                and previous.layout == current.layout and previous.config == current.config
                and previous.state == current.state and previous.window == current.window)

    def finish_decision(self, token, result):
        # Ignore stale replies after disconnect, cancel or a new dialog.
        if isinstance(self.dialog, WebUpgradeDialog) and self.dialog.token == token:
            self.dialog.finished.emit(result)
            # Native browser dialogs finish outside Qt's input loop. Paint the
            # new status even if confirmation stopped the last polling timer.
            self.paint_status()

    def paint_status(self):
        # Resolve new label widths and wrapped text before painting the canvas.
        QCoreApplication.sendPostedEvents(None, QEvent.LayoutRequest)
        self.panel.window().repaint()
        QCoreApplication.processEvents(QEventLoop.ExcludeUserInputEvents)

    def cancel_auth(self, token):
        # A lost session invalidates its token. Never fall back to a global Lock.
        try:
            self.request("DfuAuth", DfuUnlock.CANCEL + token)
        except (OSError, RuntimeError, ValueError):
            pass

    def authorize_dfu(self, state, continuation):
        device = self.device
        dialog = self.dialog = DfuUnlock(self.panel, self.request)

        def finished(result):
            dialog.deleteLater()
            if self.dialog is not dialog:
                return
            self.dialog = None
            if device is not self.device or not self.valid():
                return
            if result != QDialog.Accepted:
                self.cancel_auth(dialog.token)
                if dialog.error:
                    self.disable(dialog.error)
                else:
                    self.refresh()
                return
            self.busy = True
            try:
                fresh = self.read_state()
                if (device is not self.device or not self.same_step(state, fresh) or not fresh.unlocked
                        or not (self.ble if fresh.config else self.usb).isEnabled()):
                    raise ValueError("Update conditions changed. Refresh and try again.")
                continuation(fresh, dialog.token)
            except (OSError, RuntimeError, ValueError) as error:
                if device is self.device:
                    self.cancel_auth(dialog.token)
                    self.disable(error)
            finally:
                self.busy = False

        dialog.finished.connect(finished)
        try:
            dialog.present()
        except (OSError, RuntimeError, ValueError):
            self.dialog = None
            dialog.deleteLater()
            raise

    def start_authorized(self, state, token):
        if state.layout == State.MCUBOOT:
            self.ask(state, grant=token)
            return
        keyboard = self.device.keyboard
        reply = keyboard.usb_send(keyboard.dev, b"\x0b" + token)
        if len(reply) != 32 or reply[0] != 0x0b or any(reply[1:]):
            raise ValueError("USB bootloader request refused. Check the keyboard and try again.")
        self.disable("Reboot requested. Copy the matching .uf2 file to the USB drive when it appears.")
        if WEB:
            self.device.dev.end_session_on_close = True
        self.device.dev.close()

    def change_upload(self, current, *, replace):
        # Schema 7 only supports replacement. Schema 8 closes the same window
        # for both actions and rotates its ID only when replacing.
        payload = current.window
        if current.independent_unlock:
            payload += b"\x01" if replace else b"\x02"
        if self.request("ChangeUpload", payload)[7]:
            raise ValueError("Update window changed. Refresh and check the upload status.")
        self.completed_window = None
        return self.read_state()

    def open_upload(self, current, temporary_unlock, grant=b""):
        replacing = current.state == State.RECEIVED
        if replacing:
            temporary_unlock = self.temporary_upload == (current.config, current.window)
            opened = self.change_upload(current, replace=True)
        else:
            opened = self.read_state("PrepareDFU", grant)
        if (opened.state != State.RECEIVING or opened.config != current.config or not opened.unlocked
                or opened.typing != opened.config or opened.transferring
                or (replacing and opened.window == current.window)):
            raise ValueError("Upload window did not open. Refresh and try again.")
        if temporary_unlock:
            self.temporary_upload = (opened.config, opened.window)
            self.selecting = True
        if WEB:
            vialglue.dfu_upload(opened.window.hex(), self.version, opened.config == 0)

    def discard_upload(self, current):
        if current.independent_unlock:
            closed = self.change_upload(current, replace=False)
        else:
            self.completed_window = None
            if not self.lock_device(self.device, refresh=False):
                raise ValueError("Could not verify that the upload was discarded. Refresh and check Vial security.")
            closed = self.read_state()
        if closed.unlocked or closed.state in DFU_STAGES or closed.state == State.BUSY:
            raise ValueError("Could not verify that the upload was discarded. Refresh and check the keyboard.")
        self.status.setText("Update discarded. The current firmware will keep running." if current.independent_unlock
                            else "Update discarded. Vial is locked. The current firmware will keep running.")

    def finish_trial(self, current, rollback, grant=b""):
        action = "RollbackTrial" if rollback else "ConfirmTrial"
        status = self.request(action, current.window + grant)[7]
        # Missing receipt is an explicit refusal. Do not repeat an ambiguous write.
        if current.independent_unlock and status == DFU_AUTH_REQUIRED and not grant:
            self.authorize_dfu(current, lambda state, token: self.finish_trial(state, rollback, token))
            return
        if status:
            hint = ("Check power and the active connection." if current.independent_unlock
                    else "Check power, choose Security → Unlock and retry.")
            raise ValueError(("Rollback refused. " if rollback else "Firmware not confirmed. ") + hint)
        if rollback:
            self.disable("Rollback requested. Reconnect after the keyboard restarts to verify the firmware.")
            return
        confirmed = self.read_state()
        if (not confirmed.trial_controls or confirmed.state not in
                (State.READY, State.NO_PEER, State.NO_POWER, State.SMALL_MTU, State.NO_SERVICE)):
            raise ValueError("Could not verify confirmation. Refresh before restarting.")
        self.confirmed_version = self.version
        self.status.setText(f"Firmware {self.version} confirmed. You can now restart the keyboard.")

    def ask(self, state, *, auto_restart=False, temporary_unlock=False, grant=b""):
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
            rollback = result == ROLLBACK and state.state == State.TESTING and state.trial_rollback
            replace = result == REPLACE and state.state == State.RECEIVED and state.can_replace
            discard = result == DISCARD and state.state == State.RECEIVED
            if result != QDialog.Accepted and not (rollback or replace or discard):
                if grant:
                    self.cancel_auth(grant)
                if temporary_unlock:
                    self.lock_device(device)
                else:
                    self.refresh()
                return
            self.busy = True
            try:
                current = self.read_state()
                if (device is not self.device or not self.same_step(state, current)
                        or not (self.ble if current.config else self.usb).isEnabled()
                        or (current.state != State.TESTING and not current.unlocked)):
                    raise ValueError("Update conditions changed. Refresh and try again.")
                if current.state == State.READY or replace:
                    self.open_upload(current, temporary_unlock, grant)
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
                if temporary_unlock and self.can_relock(self.displayed, state.config):
                    self.lock_device(device, refresh=False)
                self.disable(error)
            finally:
                self.busy = False

        dialog.finished.connect(finished)
        if WEB:
            # Paint the updated checklist after unlock before the browser covers Qt.
            self.paint_status()
            if self.dialog is not dialog:
                return
        dialog.present()

    def perform(self, usb, reboot=False):
        if self.busy or self.dialog or not self.valid():
            return
        self.busy = True
        device = self.device
        keyboard = device.keyboard
        temporary_unlock = False
        try:
            displayed = self.displayed
            before = self.read_state()
            if (before.layout == State.UF2) != reboot or not (self.usb if usb else self.ble).isEnabled():
                return
            if before.trial_controls:
                # A delayed click on Upload must never turn into a restart or confirmation.
                if not self.same_step(displayed, before) or device is not self.device:
                    return
                if before.state in (State.RECEIVED, State.TESTING):
                    self.ask(before)
                    return
            if before.independent_unlock:
                if before.state == State.READY:
                    self.authorize_dfu(before, self.start_authorized)
                elif WEB and before.state == State.RECEIVING and before.unlocked:
                    vialglue.dfu_upload(before.window.hex(), self.version, usb)
                return
            if device is not self.device or not Unlocker.unlock(keyboard):
                return
            temporary_unlock = before.trial_controls and before.state == State.READY and not before.unlocked
            # The modal unlock dialog processes device-change and routing events.
            if device is not self.device or keyboard.get_unlock_status() != 1:
                raise ValueError("Keyboard changed or locked. Refresh and try again.")
            state = self.read_state()
            temporary_unlock = temporary_unlock and self.can_relock(state, before.config)
            if state.ble_power_ready is False:
                # Keep the failed check and the one-shot ADC refresh visible.
                return
            if (not state.unlocked or not self.same_step(before, state)
                    or not (state.usb if usb else state.ble)):
                raise ValueError("Upgrade conditions changed. Refresh and try again.")
            if reboot:
                self.timer.stop()
                self.disable("Reboot requested. Copy the matching .uf2 file to the USB drive when it appears.")
                if WEB:
                    device.dev.end_session_on_close = True
                try:
                    keyboard.reset()
                except RuntimeError:
                    # USB can disappear before the bootloader command is acknowledged.
                    device.dev.close()
            elif state.state == State.READY:
                if state.trial_controls:
                    self.ask(state, temporary_unlock=temporary_unlock)
                    temporary_unlock = False  # The authorization dialog owns the unlock now.
                else:
                    self.read_state("PrepareDFU")
            elif WEB:
                vialglue.dfu_upload(state.window.hex(), self.version, usb)
        except (OSError, RuntimeError, ValueError) as error:
            self.disable(error)
        finally:
            self.busy = False
            if temporary_unlock:
                self.lock_device(device)
