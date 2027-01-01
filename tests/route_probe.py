"""Run discovery through the installed web proxy without a physical keyboard."""
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
with TemporaryDirectory() as tmp:
    stage = Path(tmp) / "web"
    shutil.copytree(root / "vial-gui/src/main/python", stage)
    install = [sys.executable, root / "tools/vial/install.py", "--web", stage]
    subprocess.run(install, check=True)
    proxy = stage / "hidproxy.py"
    current = proxy.read_text()
    subprocess.run(install, check=True)
    assert proxy.read_text() == current
    # The standard-device hook predates route checks. Neither that marker
    # nor a partial patch should let stale code through a repeated install.
    editor = stage / "editor/minimi_protocol.py"
    original = editor.read_bytes()
    editor.write_text("# staged file must be untouched on failure")
    for broken in (current.replace("error = route_error(data)", "error = None"),
                   current.replace("vialglue.close_device()", "pass")):
        assert broken != current
        proxy.write_text(broken)
        result = subprocess.run(install, capture_output=True, text=True)
        assert result.returncode and "Recreate the web staging directory" in result.stderr
        assert proxy.read_text() == broken and editor.read_bytes().startswith(b"# staged file")
    editor.write_bytes(original)
    proxy.write_text(current)

    sys.path.insert(0, str(stage))
    from editor.minimi_protocol import route_error, akt_capabilities
    from protocol.constants import CMD_VIAL_GET_UNLOCK_STATUS

    glue = Mock()
    glue.get_device_desc.return_value = '{"path":"selected"}'
    send = Mock()
    with patch.dict(sys.modules, vialglue=glue, util=Mock(hid_send=send)), patch.object(sys, "platform", "emscripten"):
        import hidproxy

        def discover(*replies):
            glue.reset_mock()
            send.reset_mock()
            send.side_effect = replies
            devices = hidproxy.hid.enumerate()
            assert send.call_args_list[0].args[1] == b"\xfe\x00"
            return devices

        marker = bytes(16) + b"AKT\x01" + bytes(4) + b"ROUTE" + bytes(2)
        for reason, hint in ((1, "Switch typing"), (2, "Release in Custom")):
            reply = marker + bytes([reason])
            assert not discover(reply)
            assert send.call_count == 1 and not akt_capabilities(reply)
            glue.fatal_error.assert_called_once()
            assert hint in glue.fatal_error.call_args.args[0]
            glue.standard_device.assert_not_called()
            for i in range(31):
                malformed = bytearray(reply)
                malformed[i] ^= 1
                assert route_error(malformed) is None
        for reply in (marker, marker + b"\x03", marker + bytes(2), bytes(32), b"\xfe" + bytes(31)):
            assert discover(reply) == [{"path": "selected"}]
            glue.standard_device.assert_called_once()
            glue.fatal_error.assert_not_called()
        uid = bytes(4) + b"keyboard" + bytes(4)
        assert discover(uid + bytes(16))[0]["serial_number"].startswith("vial:")
        glue.standard_device.assert_called_once()
        assert not discover(RuntimeError())
        assert "did not respond" in glue.fatal_error.call_args.args[0]
        identity = uid + b"AKT\x01\x01" + bytes(11)
        assert discover(identity, bytes(6) + bytes([255]) * 26)[0]["serial_number"].startswith("vial:")
        assert send.call_args.args[1] == bytes([0xfe, CMD_VIAL_GET_UNLOCK_STATUS])
        glue.standard_device.assert_not_called()
        glue.fatal_error.assert_not_called()
print("WebHID inactive and pinned routes, strict ID matching, timeout and normal discovery PASS")
