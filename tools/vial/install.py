"""Install into a desktop checkout or the Python tree staged for WebAssembly."""
import argparse
from pathlib import Path
import shutil
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("directory", type=Path)
parser.add_argument("--web", action="store_true", help="Patch a staged Python tree for WebHID")
args = parser.parse_args()
root = args.directory if args.web else args.directory / "src/main/python"
window = root / "main_window.py"
text = window.read_text()
if "from editor.minimi import MiniMi" not in text:
    for before, after in [
        ("from editor.qmk_settings import QmkSettings", "from editor.qmk_settings import QmkSettings\nfrom editor.minimi import MiniMi"),
        ("self.qmk_settings = QmkSettings()", "self.qmk_settings = QmkSettings()\n        self.minimi = MiniMi()"),
        ('(self.qmk_settings, "QMK Settings"),', '(self.minimi, "Custom"), (self.qmk_settings, "QMK Settings"),'),
        ("self.qmk_settings, self.matrix_tester", "self.minimi, self.qmk_settings, self.matrix_tester"),
    ]:
        if text.count(before) != 1:
            raise SystemExit("Unsupported Vial GUI revision: " + before)
        text = text.replace(before, after)
# Update checkouts that already have the editor installed.
text = text.replace('(self.minimi, "MiniMi++")', '(self.minimi, "Custom")')
# A paired but inactive profile can remain visible to HIDAPI after a channel switch.
if not args.web and "MiniMi++ Bluetooth unavailable" not in text:
    anchor = "        except ProtocolError:"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial device selection revision")
    text = text.replace(anchor, """        except (RuntimeError, OSError):
            device = self.autorefresh.current_device
            if not device or device.desc.get("product_string") != "MiniMi++ [BLE]":
                raise
            self.autorefresh.select_device(-1)
            self.rebuild()
            self.refresh_tabs()
            QMessageBox.warning(self, "MiniMi++ Bluetooth unavailable",
                                "Select this computer's Bluetooth channel on the keyboard, "
                                "then click Refresh. You can also connect over USB.")
            return
""" + anchor)
if "from editor.minimi import MiniMiLighting as RGBConfigurator" not in text:
    anchor = "from editor.rgb_configurator import RGBConfigurator"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial lighting editor revision")
    text = text.replace(anchor, "from editor.minimi import MiniMiLighting as RGBConfigurator")
compile(text, str(window), "exec")
shutil.copyfile(Path(__file__).with_name("minimi.py"), root / "editor/minimi.py")
window.write_text(text)
if args.web:
    # WebHID uses vial-gui's UID probe, not the desktop HIDAPI transport list.
    sys.exit(0)

# Some Bluetooth HID stacks expose an address instead of the DIS serial marker.
# Restrict fallback discovery to the MiniMi++ vendor collection.
util = root / "util.py"
source = util.read_text()
if "def minimi_transport(" not in source:
    marker = "def find_vial_devices("
    loop = "    for dev in hid.enumerate():"
    if source.count(marker) != 1 or source.count(loop) != 1:
        raise SystemExit("Unsupported Vial device discovery revision")
    helper = '''def minimi_transport(dev):
    if (dev.get("vendor_id"), dev.get("product_id"), dev.get("usage_page"), dev.get("usage")) != (
            0xA1CA, 0x323E, 0xFF60, 0x61):
        return None
    return {1: "USB", 2: "BLE"}.get(dev.get("bus_type"))


'''
    source = source.replace(marker, helper + marker)
    source = source.replace(loop, loop + '''
        transport = minimi_transport(dev)
        if transport:
            dev = dict(dev, product_string="MiniMi++ [{}]".format(transport))
            if transport == "BLE" and is_rawhid(dev, quiet):
                filtered.append(VialKeyboard(dev))
                continue''')
    compile(source, str(util), "exec")
    util.write_text(source)
