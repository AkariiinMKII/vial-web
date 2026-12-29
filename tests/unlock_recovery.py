"""WebHID reconnect must never resume an abandoned MiniMi++ unlock."""
from editor.minimi_protocol import cancel_interrupted_unlock
from protocol.constants import CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS, CMD_VIAL_LOCK


def status(unlocked, pending):
    return bytes((unlocked, pending, 0, 0, 0, 1)) + b"\xff" * 26


locked = status(0, 0)
pending = status(0, 1)
unlocked = status(1, 0)
read = bytes((CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_UNLOCK_STATUS))
lock = bytes((CMD_VIA_VIAL_PREFIX, CMD_VIAL_LOCK))


def check(first, expected, after=None):
    commands = [(read, first)]
    if after is not None:
        commands.extend([(lock, lock.ljust(32, b"\0")), (read, after)])

    def send(dev, request, retries=1):
        command, reply = commands.pop(0)
        assert request == command
        if request == lock:
            assert retries == 1
        return reply

    try:
        result = cancel_interrupted_unlock(None, send)
    except ValueError:
        result = "invalid"
    assert result == expected and not commands


check(locked, True)
check(unlocked, True)
check(pending, True, locked)
check(pending, False, pending)
check(pending, False, unlocked)
check(read.ljust(32, b"\0"), "invalid")
check(bytes((0, 1, 49)).ljust(32, b"\0"), "invalid")
check(pending, "invalid", b"")
print("Interrupted unlock, unchanged sessions, stale replies and Lock readback PASS")
