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
if "add_akatech_about(self)" not in text:
    anchor = "        self.about_menu.addAction(about_vial_act)"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial About menu")
    text = text.replace(anchor, anchor + """
        from editor.minimi import add_akatech_about
        add_akatech_about(self)""")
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
                                "Check the USB or Bluetooth connection used for Vial, "
                                "then click Refresh and choose the matching device.")
            return
""" + anchor)
if "from editor.minimi import MiniMiLighting as RGBConfigurator" not in text:
    anchor = "from editor.rgb_configurator import RGBConfigurator"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial lighting editor revision")
    text = text.replace(anchor, "from editor.minimi import MiniMiLighting as RGBConfigurator")
if args.web and "def update_bootloader_action(" not in text:
    action = "        self.security_menu.addAction(keyboard_reset_act)"
    reboot = "    def reboot_to_bootloader(self):"
    if text.count(action) != 1 or text.count(reboot) != 1:
        raise SystemExit("Unsupported Vial bootloader action")
    text = text.replace(action, action + """
        self.keyboard_reset_act = keyboard_reset_act
        self.minimi.transport_changed.connect(self.update_bootloader_action)""")
    text = text.replace(reboot, """    def update_bootloader_action(self, transport):
        device = self.minimi.device
        usb_required = is_minimi(device) and transport != "USB"
        label = tr("MenuSecurity", "Reboot to bootloader")
        self.keyboard_reset_act.setText(label + " (USB required)" if usb_required else label)
        self.keyboard_reset_act.setEnabled(not usb_required)

""" + reboot)
if "from editor.minimi_firmware import FirmwareUpgrade" not in text:
    for anchor, replacement in [
        ("from editor.minimi import MiniMi, ModCombos", "from editor.minimi import MiniMi, ModCombos\n"
         "from editor.minimi_firmware import FirmwareUpgrade\nfrom editor.minimi_protocol import is_minimi"),
        ("self.minimi = MiniMi(self.combobox_devices)", "self.minimi = MiniMi(self.combobox_devices)\n"
         "        self.minimi_upgrade = FirmwareUpgrade()"),
        ('(self.minimi, "Custom"),', '(self.minimi, "Custom"), (self.minimi_upgrade, "Firmware Upgrade"),'),
        ("self.minimi, self.qmk_settings,", "self.minimi, self.minimi_upgrade, self.qmk_settings,"),
        ("    def reboot_to_bootloader(self):", """    def reboot_to_bootloader(self):
        device = self.autorefresh.current_device
        if is_minimi(device):
            if device is self.minimi_upgrade.device:
                self.minimi_upgrade.start_usb()
            return"""),
    ]:
        if text.count(anchor) != 1:
            raise SystemExit("Unsupported Vial firmware editor revision: " + anchor)
        text = text.replace(anchor, replacement)
if args.web and 'desc.get("resume_trial")' not in text:
    ready = "            QTimer.singleShot(100, vialglue.notify_ready)"
    if text.count(ready) != 1:
        raise SystemExit("Unsupported Vial Web startup sequence")
    text = text.replace(ready, ready + """
            device = self.autorefresh.current_device
            if is_minimi(device) and device.desc.get("resume_trial"):
                for i in range(self.tabs.count()):
                    if self.tabs.widget(i).editor is self.minimi_upgrade:
                        self.tabs.setCurrentIndex(i)
                        break""")
# Keep upstream Lock for other keyboards. Only MiniMi++ uses verified lock status.
if "self.minimi_upgrade.lock_device(" not in text:
    handler = """    def lock_keyboard(self):
        if isinstance(self.autorefresh.current_device, VialKeyboard):
            self.autorefresh.current_device.keyboard.lock()"""
    refresh = "\n            self.minimi_upgrade.refresh_security(self.autorefresh.current_device)"
    unlock = """    def unlock_keyboard(self):
        if isinstance(self.autorefresh.current_device, VialKeyboard):
            Unlocker.unlock(self.autorefresh.current_device.keyboard)"""
    if text.count(handler) != 1 or text.count(unlock) != 1:
        raise SystemExit("Unsupported Vial security handlers")
    text = text.replace(handler + refresh, handler)
    text = text.replace(handler, """    def lock_keyboard(self):
        device = self.autorefresh.current_device
        if isinstance(device, VialKeyboard):
            if is_minimi(device):
                self.minimi_upgrade.lock_device(device)
            else:
                device.keyboard.lock()""")
    if unlock + refresh not in text:
        text = text.replace(unlock, unlock + refresh)
if "from editor.minimi_keymap import MiniMiKeymap" not in text:
    for before, after in [
        ("from editor.keymap_editor import KeymapEditor", "from editor.minimi_keymap import MiniMiKeymap as KeymapEditor"),
        ("self.minimi = MiniMi(self.combobox_devices)", "self.minimi = MiniMi(self.combobox_devices)\n"
         "        self.keymap_editor.bind_status(self.minimi)"),
    ]:
        if text.count(before) != 1:
            raise SystemExit("Unsupported Vial keymap editor: " + before)
        text = text.replace(before, after)

widget = root / "widgets/keyboard_widget.py"
source = widget.read_text()
if "from editor.minimi_legend import draw_legend" not in source:
    for field in ("mask", "text"):
        label = "mask_text" if field == "mask" else "text"
        anchor = f"qp.drawText(key.{field}_rect, Qt.AlignCenter, key.{label})"
        if source.count(anchor) != 1:
            raise SystemExit("Unsupported Vial key legend: " + anchor)
        source = source.replace(anchor, f"draw_legend(qp, key, key.{field}_rect, key.{label})")
    source = "from editor.minimi_legend import draw_legend\n" + source
    compile(source, str(widget), "exec")
    widget.write_text(source)
compile(text, str(window), "exec")
for name in ("minimi", "minimi_protocol", "minimi_panel", "minimi_custom", "minimi_combos", "minimi_firmware",
             "minimi_keymap", "minimi_legend"):
    module = Path(__file__).with_name(name + ".py")
    compile(module.read_text(), str(module), "exec")
    shutil.copyfile(module, root / "editor" / module.name)
window.write_text(text)
# Both clients must reject a cancelled or expired unlock and abort the pending edit.
from web_unlock import install_unlock_cancellation
install_unlock_cancellation(root)

if args.web:
    # Keep channel-specific GAP names out of the Vial device title.
    proxy = root / "hidproxy.py"
    source = proxy.read_text()
    if "vialglue.standard_device()" not in source:
        anchor = """            data = hid_send(dev, struct.pack("BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID), retries=20)
            uid = data[4:12]"""
        if source.count(anchor) != 1:
            raise SystemExit("Unsupported Vial Web UID probe")
        source = source.replace(anchor, """            from editor.minimi_protocol import is_minimi_candidate, matches_minimi
            candidate = is_minimi_candidate(desc)
            try:
                data = hid_send(dev, struct.pack("BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID),
                                retries=3 if candidate else 20)
            except RuntimeError:
                if not candidate:
                    raise
                vialglue.fatal_error("MiniMi++ did not respond. Reload Vial and choose the keyboard's active USB or Bluetooth output.")
                return []
            uid = data[4:12]
            if matches_minimi(desc, int.from_bytes(uid, "little")):
                from editor.minimi_protocol import cancel_interrupted_unlock
                try:
                    ready = cancel_interrupted_unlock(dev, hid_send)
                except (RuntimeError, OSError, ValueError):
                    vialglue.fatal_error("Could not verify MiniMi++ lock status. Check the connection and retry.")
                    return []
                if not ready:
                    vialglue.fatal_error("MiniMi++ is still waiting for unlock. Disconnect and reconnect the active USB or Bluetooth link, then retry.")
                    return []
                desc.update(manufacturer_string="AkaTech", product_string="MiniMi++")
            elif candidate:
                vialglue.standard_device()""")
    if "def close(self):" not in source:
        anchor = "        def write(self, data):"
        if source.count(anchor) != 1:
            raise SystemExit("Unsupported WebHID proxy")
        source = source.replace(anchor, """        # Probes share the browser's connection. Only an explicit reboot ends it.
        end_session_on_close = False

        def close(self):
            if self.end_session_on_close:
                self.end_session_on_close = False
                vialglue.close_device()

""" + anchor)
    compile(source, str(proxy), "exec")
    proxy.write_text(source)
    sys.exit(0)

# Some Bluetooth HID stacks expose an address instead of the DIS serial marker.
# Restrict fallback discovery to the MiniMi++ vendor collection.
util = root / "util.py"
source = util.read_text()
# Refresh the generated discovery hook on repeated desktop installs.
marker = "def find_vial_devices("
loop = "    for dev in hid.enumerate():"
if source.count(marker) != 1 or source.count(loop) != 1:
    raise SystemExit("Unsupported Vial device discovery revision")
if "def minimi_transport(" in source:
    source = source[:source.index("def minimi_transport(")] + source[source.index(marker):]
    start = source.index(loop) + len(loop)
    end = source.index('        if dev["vendor_id"] == sideload_vid', start)
    source = source[:start] + "\n" + source[end:]
helper = """def minimi_transport(dev):
    from editor.minimi_protocol import is_minimi_candidate
    if not is_minimi_candidate(dev) or (dev.get("usage_page"), dev.get("usage")) != (0xFF60, 0x61):
        return None
    return {1: "USB", 2: "BLE"}.get(dev.get("bus_type"))


"""
source = source.replace(marker, helper + marker)
source = source.replace(loop, loop + """
        transport = minimi_transport(dev)
        if transport:
            dev = dict(dev, minimi_transport=transport)
            if transport == "BLE" and is_rawhid(dev, quiet):
                filtered.append(VialKeyboard(dev))
                continue""")
compile(source, str(util), "exec")
util.write_text(source)

device = root / "vial_device.py"
source = device.read_text()
if "if is_minimi(self):" not in source:
    anchor = "        self.keyboard = Keyboard(self.dev)\n        self.keyboard.reload(override_json)"
    if source.count(anchor) != 1:
        raise SystemExit("Unsupported Vial keyboard initialization")
    source = source.replace(anchor, anchor + """
        from editor.minimi_protocol import is_minimi
        if is_minimi(self):
            self.desc.update(manufacturer_string="AkaTech", product_string="MiniMi++")""")
    compile(source, str(device), "exec")
    device.write_text(source)
