# SPDX-License-Identifier: GPL-2.0-or-later
"""A single File → Load dialog for verified AKT keyboards."""
from itertools import count
import json
import os
import sys
from textwrap import fill

from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)
from editor.akt_unlock import challenge_reference
from editor.minimi_backup import (
    APPLIED, DESELECTED, ERRORS, INCOMPLETE, MISSING_USER_KEY, PARTIAL, PENDING, SKIPPED,
    UNSUPPORTED, BackupError, LightingError, communication_problem, prepare_layout,
)
from editor.minimi_firmware import ChecklistLabel, ChecklistTip, UpgradeSteps
from editor.minimi_panel import note
from editor.minimi_protocol import (
    UNLOCK_BLOCKED, UNLOCK_HOLDING, lock_and_verify, unlock_flags, valid_unlock_poll,
)


def display_result(plan, name, finished):
    """Return the checklist state, short label and the reason shared with the report."""
    result = plan.results[name]
    if result == PENDING:
        if finished:
            return None, "Skipped", "Restore stopped before this item was processed."
        return None, "Pending", ""
    if result == APPLIED:
        return True, "Applied", ""
    if result == INCOMPLETE:
        return False, "Failed", plan.explanation(name, result)
    if result[0] is False:
        return False, "Failed", result[1]
    return None, "Skipped", plan.explanation(name, result)


LOCK_FAILURE = "Vial could not verify that the keyboard was locked."
LOCK_ADVICE = "Check Security → Lock before leaving Vial."
REFRESH_FAILURE = "Vial could not refresh the keyboard settings."
REFRESH_ADVICE = "Reconnect to check the keyboard."
SAVE_NOTICE = "Keep the keyboard powered on for a few seconds to finish saving."
CANCEL_NOTICE = "Completed changes remain on the keyboard. Remaining items were not restored."


def file_problem(error):
    """Only show known causes during the read-only file check."""
    if isinstance(error, BackupError):
        return str(error)
    return failure_details(error, checking_file=True)[0]


def failure_details(error, *, checking_file=False):
    """Return a short cause and separate guidance. Never export raw driver errors."""
    if isinstance(error, LightingError):
        return str(error), "Read the lighting settings again before retrying."
    message = str(error).lower()
    verify = "Read the keyboard settings again before retrying."
    cause = communication_problem(error)
    if cause:
        return cause, verify
    if checking_file:
        if "changed elsewhere" in message:
            return "The keyboard settings changed during the check.", ""
        if "flash write" in message:
            return "The keyboard could not return its saved settings.", ""
    if "locked during restore" in message or "locked again" in message:
        return "The keyboard was locked during restore.", "Reopen the backup to unlock the keyboard."
    for phrase, cause, advice in (
        ("flash write", "The keyboard could not save this item to flash.", verify),
        ("changed elsewhere", "The keyboard settings changed during restore.", verify),
        ("keyboard changed", "The selected keyboard changed.", "Reconnect to the original keyboard."),
        ("keyboard rejected", "The keyboard rejected the request.", verify),
        ("did not confirm", "The keyboard did not confirm the new settings.", verify),
        ("another unlock", "Another unlock is in progress.", "Finish or cancel that unlock first."),
        ("read the unlock keys", "Vial could not read the unlock keys.", verify),
        ("unexpected unlock status", "The keyboard returned an invalid unlock status.", verify),
        ("unlock", "Vial could not complete the unlock.", "Release the keys before retrying."),
    ):
        if phrase in message:
            return cause, advice
    if checking_file:
        return "Vial could not finish checking this backup.", ""
    return "The restore failed for an unknown reason.", "Check the active connection and read the keyboard again."


def format_restore_report(plan, rows, title, *, failure, started, cancelled, reconnect):
    """Format the final checklist without inspecting the device or the original file."""
    checks = [name for name in rows if name in ("Vial lock", "Refresh")]
    items = [name for name in rows if name not in checks]
    statuses = [rows[name][1] for name in items]
    counts = ", ".join(f"{statuses.count(label)} {label.lower()}" for label in ("Applied", "Skipped", "Failed"))
    lines = ["Vial restore report", "===================", f"Outcome             {title}",
             f"Restore items       {counts}"]
    if checks:
        # Only failed post-restore or lock checks get their own checklist rows.
        lines.append(f"Additional checks   {len(checks)} failed")

    reasons = {}

    def reference(reason):
        if not reason:
            return "-"
        number = reasons.setdefault(reason, len(reasons) + 1)
        return f"[{number}]"

    # A lock problem needs attention even when another action failed first.
    actions = [LOCK_ADVICE] if "Vial lock" in checks else []
    if failure:
        stage, cause, advice = failure
        # Unlock and other preflight errors have no corresponding item.
        suffix = "" if stage in rows else "  " + reference(cause)
        if not started and stage == "Restore":
            stage = "Before the first write"
        lines.append(f"Stopped at          {stage}{suffix}")
        if not started:
            lines.append("No changes were sent.")
        actions.append(advice)
    elif cancelled:
        lines.append(CANCEL_NOTICE)
    else:
        if reconnect:
            actions.append(f"Reconnect Vial on {reconnect}.")
        actions.append(SAVE_NOTICE)

    for heading, names in (("Item", items), ("Additional check", checks)):
        if names:
            lines.extend(("", f"{heading:<20}Status      Reason", "------------------  ----------  ------"))
            for name in names:
                _, status, reason = rows[name]
                lines.append(f"{name:<20}{status:<12}{reference(reason)}")

    if reasons:
        lines.extend(("", "Reasons"))
        for reason, number in reasons.items():
            prefix = f"[{number}] "
            lines.append(fill(reason, width=80, break_on_hyphens=False,
                              initial_indent=prefix, subsequent_indent=" " * len(prefix)))
    if plan.results["Custom"] in (INCOMPLETE, UNSUPPORTED) and len(plan.unsupported_options) > 2:
        lines.extend(("", "Unsupported Custom settings"))
        for label in plan.unsupported_options:
            label = label.removeprefix("the ")
            lines.append(f"- {label[0].upper()}{label[1:]}")

    results = plan.results.values()
    if MISSING_USER_KEY in results:
        actions.append("Check the User keys before retrying. Vial left each affected group unchanged.")
    if INCOMPLETE in results:
        actions.append("Check which settings were applied before retrying.")
    if SKIPPED in results:
        actions.append("Unlock the keyboard to include protected items.")
    if actions:
        lines.extend(("", "Next steps"))
        for advice in dict.fromkeys(actions):
            lines.append(fill(advice, width=80, break_on_hyphens=False, initial_indent="- ", subsequent_indent="  "))
    return "\n".join(lines) + "\n"


def action(text, callback):
    button = QPushButton(text)
    button.setAutoDefault(False)
    button.clicked.connect(callback)
    button.setMinimumHeight(30)
    return button


class BackupDrop(QWidget):
    def __init__(self, dialog):
        super().__init__(dialog)
        self.dialog = dialog
        self.setAcceptDrops(True)
        self.setObjectName("backupDrop")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet("#backupDrop {border:2px solid #8a9099; border-radius:6px;}")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 16, 14, 16)
        self.choose = action("Choose File", self.browse)
        layout.addWidget(self.choose)
        self.filename = note("or drag & drop here")
        self.filename.setTextFormat(Qt.PlainText)
        layout.addWidget(self.filename, 1)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a backup", "", "Vial layout (*.vil)")
        if path:
            self.load(path)

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()
            self.load(urls[0].toLocalFile())

    def load(self, path):
        self.filename.setText(self.fontMetrics().elidedText(os.path.basename(path), Qt.ElideMiddle, 265))
        if not path.lower().endswith(".vil"):
            self.dialog.file_error("Vial backups must be .vil files.")
            return
        try:
            with open(path, "rb") as stream:
                raw = stream.read(MAX_BACKUP + 1)
        except ERRORS:
            self.dialog.file_error("Vial could not open this backup file.")
        else:
            self.dialog.validate_file(raw)


# One monotonically increasing session id distinguishes late browser replies
# from a new File → Load on the same device.
sessions = count(1)
MAX_BACKUP = 1024 * 1024


def file_event(window, token, sequence, action, encoded=""):
    dialog = getattr(window, "akt_restore", None)
    if not dialog or dialog.phase not in ("file", "unavailable") or dialog.token != token:
        return
    if action == "cancel":
        dialog.reject()
    elif dialog.phase != "file":
        return
    elif action == "check" and sequence > dialog.sequence:
        dialog.sequence = sequence
        dialog.validate_file(bytes.fromhex(encoded))
    elif action == "next" and sequence == dialog.sequence and dialog.plan:
        dialog.advance()


class RestoreDialog(QDialog):
    """One restore owns the UI and only the Vial unlock it initiated."""

    steps_by_phase = {"file": 1, "review": 2, "unlock": 2, "select": 3, "running": 3, "report": 4}
    titles = ("File", "Unlock", "Restore", "Results")

    def __init__(self, window, plan):
        super().__init__(window)
        self.main = window
        self.plan = plan
        self.kb = plan.kb if plan else window.keymap_editor.keyboard
        self.token = None
        self.stop_requested = False
        self.device = window.autorefresh.current_device
        self.owns_unlock = False
        self.unlock_completed = False
        self.denied = set()
        self.previous_selection = None
        self.phase = None
        self.info_tip = ChecklistTip(self)
        self.busy = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.advance)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setModal(True)
        self.setWindowTitle("Restore configuration")
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(20, 20, 20, 20)
        header = QHBoxLayout()
        header.setSpacing(12)
        self.steps = UpgradeSteps(1, self)
        header.addWidget(self.steps)
        self.heading = note("")
        font = self.heading.font()
        font.setBold(True)
        font.setPointSize(max(11, font.pointSize() + 1))
        self.heading.setFont(font)
        header.addWidget(self.heading, 1)
        layout.addLayout(header)
        self.hint = note("")
        self.hint.setTextFormat(Qt.PlainText)
        instructions = QHBoxLayout()
        instructions.addWidget(self.hint, 1)
        self.unlock_items = action("Unlock", lambda: self.advance(unlock=True))
        instructions.addWidget(self.unlock_items)
        layout.addLayout(instructions)
        self.body = QVBoxLayout()
        self.body.setSpacing(7)
        layout.addLayout(self.body)
        layout.addStretch()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(8)
        self.progress.setStyleSheet("QProgressBar {background:#222529; border:0; border-radius:4px;}"
                                    "QProgressBar::chunk {background:#70c7ff; border-radius:4px;}")
        self.progress.hide()
        layout.addWidget(self.progress)
        footer = QHBoxLayout()
        self.select_all = action("Select all", lambda: self.select(True))
        self.select_none = action("Select none", lambda: self.select(False))
        self.skip = action("Skip", self.skip_protected)
        self.download = action("Download report", self.download_report)
        self.status = QLabel()
        self.status.hide()
        footer.addWidget(self.select_all)
        footer.addWidget(self.select_none)
        footer.addWidget(self.download)
        footer.addWidget(self.status)
        footer.addStretch()
        self.primary = action("", self.advance)
        self.primary.setStyleSheet(
            "QPushButton:enabled {color:white; background:#246895; border-radius:4px; padding:0 14px;}"
            "QPushButton:hover:enabled {background:#2878aa;}"
            "QPushButton:pressed:enabled {background:#184f75;}")
        self.cancel = action("Cancel", self.reject)
        footer.addWidget(self.primary)
        footer.addWidget(self.skip)
        footer.addWidget(self.cancel)
        layout.addLayout(footer)
        self.finished.connect(self.cleanup)
        window.combobox_devices.currentIndexChanged.connect(self.device_changed)

    def present(self):
        self.check_device()
        self.main.akt_restore = self
        self.main.lock_ui()
        self.resize(480, 408)
        if self.plan:
            self.review()
            return
        self.page("file", "Choose a .vil backup for this keyboard.")
        self.primary.setText("Next")
        self.primary.setEnabled(False)
        if sys.platform == "emscripten":
            self.token = next(sessions)
            self.sequence = 0
            self.browser("open")
        else:
            self.drop = BackupDrop(self)
            self.body.addWidget(self.drop)
            self.feedback = note("")
            self.feedback.setTextFormat(Qt.PlainText)
            self.body.addWidget(self.feedback)
            self.show()

    def browser(self, mode, **message):
        import vialglue
        vialglue.load_layout(json.dumps(dict(mode=mode, token=self.token, sequence=self.sequence, **message)))

    def file_feedback(self, state, message):
        if self.phase != "file":
            return
        if not self.current():
            self.end_selection()
            return
        self.primary.setEnabled(bool(self.plan))
        self.primary.setText("Use standard layout only" if self.plan and self.plan.standard_only else "Next")
        if self.token:
            self.browser("result", state=state, message=message, button=self.primary.text())
        else:
            colors = {"ready": ("#74df9f", "#176833"), "error": ("#ff9090", "#ae1826"),
                      "partial": ("#ffcd73", "#865000")}
            color = colors[state][self.palette().window().color().lightness() >= 128]
            self.feedback.setStyleSheet("color:" + color)
            self.feedback.setText(message)

    def end_selection(self):
        # A new file cannot restore the original device session.
        self.phase = "unavailable"
        self.plan = None
        self.primary.setEnabled(False)
        self.primary.hide()
        self.cancel.setText("Close")
        message = ("The keyboard disconnected." if self.main.autorefresh.current_device is None
                   else "The selected keyboard changed.")
        if self.token:
            self.browser("unavailable", message=message)
        else:
            self.drop.hide()
            self.hint.setText(message)
            self.feedback.hide()

    def file_error(self, message):
        self.plan = None
        self.file_feedback("error", message)

    def validate_file(self, raw):
        if self.phase != "file":
            return
        self.plan = None
        self.primary.setEnabled(False)
        try:
            self.check_device()
            if len(raw) > MAX_BACKUP:
                raise BackupError("The backup exceeds the 1 MB limit.")
            plan = prepare_layout(self.kb, raw)
            self.check_device()
        except ERRORS as error:
            self.file_error(file_problem(error))
            return
        if self.phase != "file":
            return
        self.plan = plan
        warnings = []
        if plan.standard_only:
            warnings.append(plan.standard_only)
            if plan.akt_excluded:
                warnings.append("AKT settings will be skipped.")
        # Use checklist labels and order. Several limits can affect one row,
        # and a partially restorable row may still be selectable.
        limited = [name for name, result in plan.results.items()
                   if result == UNSUPPORTED or result[0] == PARTIAL or name in plan.partial]
        if limited:
            warnings.append("Some settings cannot be restored (" + ", ".join(limited) + ").")
        if warnings:
            self.file_feedback("partial", " ".join(warnings))
        else:
            message = "Ready to restore."
            if "akatech" not in plan.data:
                message += " No AKT settings included."
            self.file_feedback("ready", message)

    def close_picker(self):
        if self.token:
            self.browser("close")
            self.token = None

    def review(self):
        review = self.plan.protected and not self.unlocked()
        self.check_device()
        if self.phase == "unavailable":
            return
        self.close_picker()
        self.primary.setEnabled(True)
        if review:
            self.page("review", "These items need Vial unlock. Choose Skip to restore only unprotected items.")
            for name, reason in self.plan.protected.items():
                self.add_row(QLabel(name), reason)
            self.primary.setText("Unlock")
        else:
            self.selection()
        self.show()

    def page(self, phase, description):
        self.phase = phase
        step = self.steps_by_phase[phase]
        self.steps.step = step
        self.steps.skipped_step = 2 if step > 2 and not self.unlock_completed else None
        self.steps.setAccessibleName(f"Step {step} of 4")
        description_text = ""
        if self.steps.skipped_step:
            description_text = ("Unlock not required" if not self.plan.protected else
                                "Unlock skipped" if self.denied else "Unlock not completed")
        self.steps.setAccessibleDescription(description_text)
        self.steps.update()
        self.heading.setText(self.titles[step - 1])
        self.hint.setText(description)
        self.info_tip.hide()
        self.info_icons = {}
        while self.body.count():
            widget = self.body.takeAt(0).widget()
            widget.hide()
            widget.deleteLater()
        self.select_all.setVisible(phase == "select")
        self.select_none.setVisible(phase == "select")
        self.skip.setVisible(phase == "review")
        self.download.setVisible(phase == "report")
        self.unlock_items.setVisible(phase == "select" and bool(self.denied))
        self.primary.setVisible(phase in ("file", "review"))
        self.progress.setVisible(phase in ("unlock", "running"))
        self.status.setVisible(phase == "running")
        self.cancel.setText("Close" if phase == "report" else "Cancel")
        self.cancel.setEnabled(True)
        self.details = {}

    def add_row(self, label, text, explanation=""):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(label)
        detail = note(text)
        detail.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        detail.setTextFormat(Qt.PlainText)
        layout.addWidget(detail, 1)
        if explanation or self.phase in ("running", "report"):
            icon = self.info_tip.icon()
            icon.setAccessibleName("About " + label.text())
            # Keep the right-aligned status column stationary as sections finish.
            policy = icon.sizePolicy()
            policy.setRetainSizeWhenHidden(True)
            icon.setSizePolicy(policy)
            self.info_icons[label.text()] = icon
            layout.addWidget(icon)
            self.set_info(label.text(), explanation)
        self.details[label.text()] = detail
        self.body.addWidget(row)

    def set_info(self, name, explanation):
        icon = self.info_icons[name]
        icon.setAccessibleDescription(explanation)
        icon.setToolTip(explanation)
        icon.setVisible(bool(explanation))

    def checked(self):
        return {name for name, box in self.choices.items() if box.isChecked()}

    def update_options(self):
        has_options = any(box.isEnabled() for box in self.choices.values())
        self.select_all.setEnabled(has_options)
        self.select_none.setEnabled(has_options)
        self.primary.setVisible(has_options)
        self.primary.setEnabled(bool(self.checked()))
        self.cancel.setText("Cancel" if has_options else "Close")

    def select(self, checked):
        for box in self.choices.values():
            if box.isEnabled():
                box.setChecked(checked)

    def skip_protected(self):
        if self.phase == "review" and not self.busy:
            self.denied = set(self.plan.protected)
            self.selection()

    def current(self):
        return (self.device is not None and self.device is self.main.autorefresh.current_device and
                self.device is self.main.keymap_editor.device and self.device.keyboard is self.kb)

    def check_device(self):
        if not self.current():
            raise ValueError("Keyboard changed. Reconnect and try again.")

    def unlocked(self):
        unlocked, pending = unlock_flags(self.kb.dev, self.kb.usb_send)
        if pending:
            raise ValueError("Another unlock is in progress. Close it and try again.")
        return bool(unlocked)

    def authorize(self):
        if self.unlocked():
            self.selection()
            return
        positions = self.kb.get_unlock_keys()
        if len(positions) != 2 or len(set(positions)) != 2:
            raise ValueError("Could not read the unlock keys.")
        reference = challenge_reference(self.kb, positions)
        self.page("unlock", "Press and hold both blue keys beside the space bar." if reference is None else
                  "Press and hold both highlighted keys.")
        if reference is None:
            reference = QWidget()
            chord = QHBoxLayout(reference)
            chord.setSpacing(6)
            for width, color in ((52, "#246895"), (156, "#666e78"), (52, "#246895")):
                cap = QLabel()
                cap.setFixedSize(width, 48)
                cap.setStyleSheet(f"background:{color}; border-radius:6px; border-bottom:4px solid #24282d;")
                chord.addWidget(cap)
        self.body.addWidget(reference, alignment=Qt.AlignHCenter)
        self.cue = QLabel("Press")
        self.cue.setAlignment(Qt.AlignCenter)
        self.cue.setStyleSheet("font-size:26px; font-weight:bold; color:" +
                               ("#80cbff" if self.palette().window().color().lightness() < 128 else "#165c95"))
        self.body.addWidget(self.cue)
        self.progress.setRange(0, 50)
        self.progress.setValue(0)
        self.owns_unlock = True
        self.kb.unlock_start()
        self.timer.start(150)

    def poll(self):
        data = self.kb.unlock_poll()
        if not valid_unlock_poll(data) or not any(data[:2]):
            raise ValueError("Unlock interrupted. Release the keys and try again.")
        unlocked, _, remaining, phase = data[:4]
        self.progress.setValue(50 - remaining)
        self.cue.setText({UNLOCK_BLOCKED: "Release", UNLOCK_HOLDING: "Keep holding"}.get(phase, "Press"))
        if unlocked:
            self.selection()
        else:
            self.timer.start(150)

    def selection(self):
        # Protected items reach selection only after a verified unlock or an explicit Skip.
        self.unlock_completed = bool(self.plan.protected) and not self.denied
        hint = "Select the items to restore."
        if self.denied:
            hint += " Unlock to include protected items."
        elif self.owns_unlock:
            hint += " Vial will lock again when you finish or cancel."
        self.page("select", hint)
        self.choices = {}
        for name, result in self.plan.results.items():
            enabled = result == PENDING and name not in self.denied
            if name in self.denied:
                result = SKIPPED
            elif enabled and name in self.plan.partial:
                result = INCOMPLETE
            box = QCheckBox(name)
            box.setEnabled(enabled)
            box.setChecked(enabled and (self.previous_selection is None or name in self.previous_selection))
            box.toggled.connect(self.update_options)
            self.add_row(box, "" if enabled else "Skipped", self.plan.explanation(name, result))
            self.details[name].setEnabled(enabled)
            self.choices[name] = box
        self.primary.setText("Start")
        self.update_options()

    def start(self):
        selected = self.checked()
        if not selected:
            return
        if self.plan.protected.keys() & selected and not self.unlocked():
            raise ValueError("The keyboard has locked again. Reopen the file to authorize the restore.")
        self.check_device()
        self.plan.select(selected, self.denied)
        self.page("running", "Do not close Vial or disconnect the keyboard.")
        self.labels = {}
        for name in self.plan.results:
            self.add_result(name)
        self.progress.setRange(0, len(selected))
        self.progress.setValue(0)
        self.kb.restoring_akt_layout = True
        self.work = self.plan.restore_steps(self.relock)
        self.advance_section()

    def add_result(self, name):
        label = ChecklistLabel()
        self.labels[name] = label
        label.setText(name)
        self.add_row(label, "")

    def result(self, name, state, text, reason, running=False):
        label = self.labels[name]
        if running:
            label.set_running(name)
        else:
            label.set_result(name, state, pending=self.phase == "running" and self.plan.results[name] == PENDING)
        detail = self.details[name]
        detail.setText(text)
        detail.setPalette(label.palette())
        label.setAccessibleName(f"{name}, {text}")
        label.setAccessibleDescription(reason)
        self.set_info(name, reason)

    def advance_section(self):
        if self.stop_requested:
            self.work.close()
            self.finish_restore(cancelled=True)
            return
        try:
            active = next(self.work)
        except StopIteration as finished:
            self.finish_restore(finished.value)
            return
        remaining = list(self.plan.results.values()).count(PENDING)
        done = self.progress.maximum() - remaining
        self.status.setText(f"{done + 1} of {self.progress.maximum()}")
        self.progress.setValue(done)
        for name in self.plan.results:
            if name == active:
                self.result(name, None, "Restoring", "", running=True)
            else:
                self.result(name, *display_result(self.plan, name, finished=False))
        self.timer.start(16)  # Let Qt paint the status and accept Cancel between sections.

    def advance(self, *, unlock=False):
        # Single-shot timers never fire inside the preceding HID transaction.
        if self.phase in ("report", "closed", "unavailable") or self.busy:
            return
        self.busy = True
        try:
            self.check_device()
            if self.phase == "file" and self.plan:
                self.review()
            elif self.phase == "review":
                self.authorize()
            elif self.phase == "unlock":
                self.poll()
            elif self.phase == "select" and unlock and self.denied:
                # Preserve edits to unprotected items when returning from step 2.
                self.previous_selection = self.checked() | self.denied
                self.denied.clear()
                self.authorize()
            elif self.phase == "select":
                self.start()
            elif self.phase == "running":
                self.advance_section()
        except ERRORS as error:
            if self.phase == "file":
                self.file_error(file_problem(error))
            elif self.phase != "unavailable":
                self.finish_restore(error=error)
        finally:
            self.busy = False

    def relock(self):
        if not self.owns_unlock:
            return
        self.check_device()
        self.owns_unlock = False
        if not lock_and_verify(self.kb.dev, self.kb.usb_send):
            raise ValueError("Check Security → Lock before leaving Vial.")

    def finish_restore(self, reconnect=None, error=None, cancelled=False):
        self.timer.stop()
        started = self.phase == "running"
        stage = self.plan.active or self.titles[self.steps_by_phase[self.phase] - 1]
        self.kb.restoring_akt_layout = False
        results = self.plan.results
        try:
            self.relock()
        except ERRORS as failure:
            results["Vial lock"] = (False, LOCK_FAILURE)
            if not error:
                stage = "Vial lock"
            error = error or failure
        self.release_ui()
        if not error:
            try:
                if reconnect:
                    self.main.minimi.end_connection("Layout restored.")
                else:
                    self.main.rebuild()
            except ERRORS as failure:
                stage = "Refresh"
                error = failure
        interruption = None
        if error:
            title = "Restore interrupted" if started else "Could not start restore"
            if stage == "Vial lock":
                cause, advice = LOCK_FAILURE, LOCK_ADVICE
            elif stage == "Refresh":
                cause, advice = REFRESH_FAILURE, REFRESH_ADVICE
            else:
                cause, advice = failure_details(error)
            interruption = stage, cause, advice
            if self.plan.active or stage in ("Vial lock", "Refresh"):
                results[stage] = (False, cause)
            detail = f"{cause} {advice}"
            if not started:
                detail += " No changes were sent."
            if "Vial lock" in results and stage != "Vial lock":
                detail += " " + LOCK_ADVICE
        elif cancelled:
            title = "Restore cancelled"
            detail = CANCEL_NOTICE
        else:
            skipped = any(value[0] == PARTIAL or value in (UNSUPPORTED, DESELECTED) for value in results.values())
            title = ("Some items could not be fully restored" if INCOMPLETE in results.values() else
                     "Some settings were skipped" if skipped else "Layout restored" if APPLIED in results.values()
                     else "All settings are up to date")
            detail = (f"Reconnect Vial on {reconnect}. " if reconnect else "") + SAVE_NOTICE
        self.setObjectName("aktRestoreReport")
        self.page("report", f"{title}. {detail}")
        self.labels = {}
        rows = {name: display_result(self.plan, name, finished=True) for name in results}
        for name, row in rows.items():
            self.add_result(name)
            self.result(name, *row)
        self.report_text = format_restore_report(self.plan, rows, title, failure=interruption, started=started,
                                                 cancelled=cancelled, reconnect=reconnect)
        self.hide()
        self.setModal(False)
        self.show()

    def download_report(self):
        if self.phase != "report":
            return
        if sys.platform == "emscripten":
            import vialglue
            vialglue.save_restore_report(self.report_text)
            return

        from PyQt5.QtCore import QIODevice, QSaveFile
        from PyQt5.QtWidgets import QMessageBox

        path, _ = QFileDialog.getSaveFileName(self, "Save restore report", "vial-restore-report.txt",
                                              "Text files (*.txt)")
        if not path:
            return
        if not path.lower().endswith(".txt"):
            QMessageBox.warning(self, "Restore report", "Choose a .txt file for the report.")
            return
        output = QSaveFile(path)
        data = self.report_text.encode("utf-8")
        if not output.open(QIODevice.WriteOnly) or output.write(data) != len(data) or not output.commit():
            QMessageBox.warning(self, "Could not save report", output.errorString())

    def release_ui(self):
        if getattr(self.main, "akt_restore", None) is self:
            self.main.akt_restore = None
            self.main.unlock_ui()

    def device_changed(self):
        if self.phase == "file":
            if not self.current():
                self.end_selection()
        elif self.phase not in ("running", "unavailable"):
            self.reject()

    def reject(self):
        if self.phase == "running":
            # Never abort a HID command or split a multi-packet section.
            self.stop_requested = True
            self.cancel.setEnabled(False)
            return
        if not self.busy:
            super().reject()

    def cleanup(self):
        self.timer.stop()
        self.close_picker()
        self.phase = "closed"
        if self.owns_unlock:
            try:
                self.relock()
            except ERRORS:
                self.main.statusBar().showMessage("Check Security → Lock before leaving Vial.")
        self.release_ui()
