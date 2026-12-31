"""Exercise the installed Vial dialog with real Qt widgets and a mock Web bridge."""
from base64 import b64decode
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtGui import QImage
from PyQt5.QtWidgets import QApplication, QDialog

from akt_fixture import PROFILE, UID
from editor.akt_unlock import AktUnlocker, challenge_reference, reference_png
from editor.minimi_protocol import POWER
from kle_serial import Key
from unlocker import Unlocker

app = QApplication([])
chord = ((3, 3), (3, 6))
other = ((0, 0), (0, 1))
keys = []
for index, (row, col) in enumerate((*other, *chord)):
    key = Key()
    key.layout_index = -1
    key.x, key.row, key.col = index, row, col
    keys.append(key)


def challenge(profile, expected, positions=chord, *, uid=UID, sideload=False, web=True, cancel=False):
    native = expected == "native"
    bridge = Mock()
    bridge.unlock_cancelled.return_value = cancel
    keyboard = SimpleNamespace(keyboard_id=uid, akt_profile=profile, sideload=sideload,
                               keys=keys, encoders=[], get_unlock_status=lambda: 0,
                               get_unlock_keys=Mock(return_value=positions), unlock_start=Mock(),
                               unlock_poll=Mock(return_value=b"\x01\x00\x00" if native else bytes([1]) + bytes(31)))
    device = SimpleNamespace(keyboard=keyboard)
    window = Mock()
    window.autorefresh.current_device = device
    Unlocker.global_main_window = window
    Unlocker.global_layout_editor = None
    dialogs = []

    def show(dialog):
        dialogs.append(dialog)
        dialog.unlock_poller()

    with patch.dict(sys.modules, vialglue=bridge), patch.object(sys, "platform", "emscripten" if web else "linux"), \
            patch.object(Unlocker, "show", show):
        result = Unlocker.unlock(keyboard)
    assert result == (QDialog.Rejected if cancel else QDialog.Accepted)
    dialog, = dialogs
    dialog.timer.stop()
    assert type(dialog) is (Unlocker if native else AktUnlocker)
    keyboard.get_unlock_keys.assert_called_once()
    keyboard.unlock_start.assert_called_once()
    assert {(w.desc.row, w.desc.col) for w in dialog.keyboard_reference.widgets if w.on} == set(positions)
    if not web:
        assert not bridge.mock_calls
        return
    bridge.unlock_done.assert_called_once()
    if native:
        bridge.dfu_prompt.assert_not_called()
        bridge.unlock_cancelled.assert_not_called()
        bridge.unlock_status.assert_called_once_with(0)
        return bridge.unlock_start.call_args.args[0]
    bridge.unlock_start.assert_not_called()
    if cancel:
        window.minimi_upgrade.lock_device.assert_called_once_with(device)
        keyboard.unlock_poll.assert_not_called()
    else:
        bridge.unlock_status.assert_called_once_with(0, 0)
    if expected == "compact":
        bridge.dfu_prompt.assert_called_once_with("unlock", 0, None)
    else:
        stage, seconds, png = bridge.dfu_prompt.call_args.args
        assert stage == "unlock" and seconds == 0
        return b64decode(png, validate=True)


# Even a matching model/UID with a sideload or no valid capabilities is native.
reference = challenge(None, "native")
assert reference.startswith(b"\x89PNG")
challenge(PROFILE, "native", uid=UID+1)
challenge(PROFILE, "native", sideload=True)
challenge(PROFILE._replace(flags=0), "native")
challenge(PROFILE, "compact")
challenge(PROFILE._replace(model="S46r"), "compact")
challenge(PROFILE._replace(model="S46R"), "compact", positions=chord[::-1])
generic = PROFILE._replace(model="Another keyboard", flags=POWER)
assert challenge(generic, "layout") == reference
custom = challenge(None, "native", other)
assert custom != reference
assert challenge(PROFILE._replace(unlock=other), "layout", other) == custom
assert challenge(PROFILE, "layout", other) == custom
for profile, expected in ((PROFILE, None), (generic, reference), (PROFILE._replace(unlock=other), custom)):
    widget = challenge_reference(SimpleNamespace(akt_profile=profile, keys=keys, encoders=[]))
    if expected is None:
        assert widget is None
    else:
        actual = QImage.fromData(b64decode(reference_png(widget)))
        assert actual.convertToFormat(QImage.Format_ARGB32) == QImage.fromData(expected).convertToFormat(QImage.Format_ARGB32)
challenge(generic, "layout", cancel=True)
challenge(PROFILE, "compact", cancel=True)
challenge(generic, "layout", web=False)
challenge(None, "native", web=False)
print("Native Vial, AKT full layout, MiniMi++/S46R compact, custom chords and cancellation PASS")
