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
        ("from editor.qmk_settings import QmkSettings", "from editor.qmk_settings import QmkSettings\nfrom editor.minimi import MiniMi, ModCombos"),
        ("self.combobox_devices.addItem(dev.title())",
         "self.combobox_devices.addItem(MiniMi.dropdown_title(dev))"),
        ("self.qmk_settings = QmkSettings()", "self.qmk_settings = QmkSettings()\n        self.mod_combos = ModCombos()\n        self.minimi = MiniMi(self.combobox_devices)"),
        ('(self.qmk_settings, "QMK Settings"),', '(self.mod_combos, "Mod Combos"), (self.minimi, "Custom"), (self.qmk_settings, "QMK Settings"),'),
        ("self.qmk_settings, self.matrix_tester", "self.mod_combos, self.minimi, self.qmk_settings, self.matrix_tester"),
    ]:
        if text.count(before) != 1:
            raise SystemExit("Unsupported Vial GUI revision: " + before)
        text = text.replace(before, after)
# The desktop launcher reuses its patched checkout on every start.
text = text.replace('(self.minimi, "Custom"), (self.mod_combos, "Mod Combos"),',
                    '(self.mod_combos, "Mod Combos"), (self.minimi, "Custom"),')
# HIDAPI can still list the inactive USB interface and paired Bluetooth profiles.
if not args.web and "MiniMi++ connection unavailable" not in text:
    anchor = "        except ProtocolError:"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial device selection revision")
    text = text.replace(anchor, """        except (RuntimeError, OSError):
            device = self.autorefresh.current_device
            if not device or not device.desc.get("minimi_transport"):
                raise
            self.autorefresh.select_device(-1)
            self.rebuild()
            self.refresh_tabs()
            QMessageBox.warning(self, "MiniMi++ connection unavailable",
                                "Select the active USB or Bluetooth output on the keyboard, "
                                "then click Refresh and choose the matching device.")
            return
""" + anchor)
if "from editor.minimi import MiniMiLighting as RGBConfigurator" not in text:
    anchor = "from editor.rgb_configurator import RGBConfigurator"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial lighting editor revision")
    text = text.replace(anchor, "from editor.minimi import MiniMiLighting as RGBConfigurator")
compile(text, str(window), "exec")
for name in ("minimi", "minimi_protocol", "minimi_panel", "minimi_custom", "minimi_combos"):
    module = Path(__file__).with_name(name + ".py")
    compile(module.read_text(), str(module), "exec")
    shutil.copyfile(module, root / "editor" / module.name)
window.write_text(text)
if args.web:
    # Keep channel-specific GAP names out of the Vial device title.
    proxy = root / "hidproxy.py"
    source = proxy.read_text()
    if 'desc.update(manufacturer_string="AkaTech", product_string="MiniMi++")' not in source:
        anchor = """            data = hid_send(dev, struct.pack("BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID), retries=20)
            uid = data[4:12]"""
        if source.count(anchor) != 1:
            raise SystemExit("Unsupported Vial Web UID probe")
        source = source.replace(anchor, """            from editor.minimi import UID
            mini = (desc.get("vendor_id"), desc.get("product_id")) == (0xA1CA, 0x323E)
            try:
                data = hid_send(dev, struct.pack("BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID),
                                retries=3 if mini else 20)
            except RuntimeError:
                if not mini:
                    raise
                vialglue.fatal_error("MiniMi++ did not respond. Reload Vial and choose the keyboard's active USB or Bluetooth output.")
                return []
            uid = data[4:12]
            if mini and int.from_bytes(uid, "little") == UID:
                desc.update(manufacturer_string="AkaTech", product_string="MiniMi++")""")
        compile(source, str(proxy), "exec")
        proxy.write_text(source)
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
            dev = dict(dev, product_string="MiniMi++", minimi_transport=transport)
            if transport == "BLE" and is_rawhid(dev, quiet):
                filtered.append(VialKeyboard(dev))
                continue''')
    compile(source, str(util), "exec")
    util.write_text(source)
