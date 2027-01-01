"""Install into a desktop checkout or the Python tree staged for WebAssembly."""
import argparse
from pathlib import Path
import shutil
import sys


def prepare_web_proxy(path):
    """Validate the whole WebHID patch before modifying any staged files."""
    source = path.read_text()
    original = """            data = hid_send(dev, struct.pack("BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID), retries=20)
            uid = data[4:12]"""
    probe = """            from editor.minimi_protocol import akt_capabilities, cancel_interrupted_unlock, route_error
            try:
                data = hid_send(dev, struct.pack("BB", CMD_VIA_VIAL_PREFIX, CMD_VIAL_GET_KEYBOARD_ID), retries=20)
            except RuntimeError:
                vialglue.fatal_error("Keyboard did not respond. Reload Vial and choose the active connection.")
                return []
            error = route_error(data)
            if error:
                vialglue.fatal_error(error)
                return []
            uid = data[4:12]
            if akt_capabilities(data):
                try:
                    ready = cancel_interrupted_unlock(dev, hid_send)
                except (RuntimeError, OSError, ValueError):
                    vialglue.fatal_error("Could not verify the keyboard lock. Check the connection and retry.")
                    return []
                if not ready:
                    vialglue.fatal_error("The keyboard is still waiting for unlock. Disconnect and reconnect the active USB or Bluetooth link, then retry.")
                    return []
            else:
                vialglue.standard_device()"""
    write = "        def write(self, data):"
    close = """        # Probes share the browser's connection. Only an explicit reboot ends it.
        end_session_on_close = False

        def close(self):
            if self.end_session_on_close:
                self.end_session_on_close = False
                vialglue.close_device()

""" + write
    if source.count(probe) != 1 or source.count(close) != 1:
        if (source.count(original) != 1 or source.count(write) != 1
                or "vialglue.standard_device()" in source or "def close(self):" in source):
            raise SystemExit("Unexpected or outdated WebHID patch in hidproxy.py. "
                             "Recreate the web staging directory from the pinned Vial GUI.")
        source = source.replace(original, probe).replace(write, close)
    compile(source, str(path), "exec")
    return source


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("directory", type=Path)
parser.add_argument("--web", action="store_true", help="Patch a staged Python tree for WebHID")
args = parser.parse_args()
root = args.directory if args.web else args.directory / "src/main/python"
if args.web:
    proxy = root / "hidproxy.py"
    web_proxy = prepare_web_proxy(proxy)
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
# HIDAPI can still list the inactive USB interface and paired Bluetooth profiles.
if not args.web and "Keyboard connection unavailable" not in text:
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
            QMessageBox.warning(self, "Keyboard connection unavailable",
                                "Check the USB or Bluetooth connection used for Vial, "
                                "then click Refresh and choose the matching device.")
            return
""" + anchor)
if "from editor.minimi import MiniMiLighting as RGBConfigurator" not in text:
    anchor = "from editor.rgb_configurator import RGBConfigurator"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial lighting editor revision")
    text = text.replace(anchor, "from editor.minimi import MiniMiLighting as RGBConfigurator")
if "def update_bootloader_action(" not in text:
    action = "        self.security_menu.addAction(keyboard_reset_act)"
    reboot = "    def reboot_to_bootloader(self):"
    if text.count(action) != 1 or text.count(reboot) != 1:
        raise SystemExit("Unsupported Vial bootloader action")
    text = text.replace(action, action + """
        self.keyboard_reset_act = keyboard_reset_act
        self.minimi.transport_changed.connect(self.update_bootloader_action)""")
    text = text.replace(reboot, """    def update_bootloader_action(self, transport):
        device = self.minimi.device
        recovery = supports_akt(device, USB_UF2)
        visible = recovery or not supports_akt(device)
        self.keyboard_reset_act.setVisible(visible)
        usb_required = recovery and transport != "USB"
        label = "Enter UF2 bootloader…" if recovery else tr("MenuSecurity", "Reboot to bootloader")
        self.keyboard_reset_act.setText(label + " (USB required)" if usb_required else label)
        self.keyboard_reset_act.setEnabled(visible and not usb_required)

""" + reboot)
if "from editor.minimi_firmware import FirmwareUpgrade" not in text:
    for anchor, replacement in [
        ("from editor.minimi import MiniMi, ModCombos", "from editor.minimi import MiniMi, ModCombos\n"
         "from editor.minimi_firmware import FirmwareUpgrade\nfrom editor.minimi_protocol import DFU, USB_UF2, supports_akt"),
        ("self.minimi = MiniMi(self.combobox_devices)", "self.minimi = MiniMi(self.combobox_devices)\n"
         "        self.minimi_upgrade = FirmwareUpgrade()"),
        ('(self.minimi, "Custom"),', '(self.minimi, "Custom"), (self.minimi_upgrade, "Firmware Upgrade"),'),
        ("self.minimi, self.qmk_settings,", "self.minimi, self.minimi_upgrade, self.qmk_settings,"),
        ("    def reboot_to_bootloader(self):", """    def reboot_to_bootloader(self):
        device = self.autorefresh.current_device
        if supports_akt(device):
            if supports_akt(device, USB_UF2) and device is self.minimi_upgrade.device:
                self.minimi_upgrade.start_uf2()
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
            if supports_akt(device, DFU) and device.desc.get("resume_trial"):
                for i in range(self.tabs.count()):
                    if self.tabs.widget(i).editor is self.minimi_upgrade:
                        self.tabs.setCurrentIndex(i)
                        break""")
# Keep upstream Lock for other keyboards. Use verified lock status on AKT keyboards.
if "self.minimi_upgrade.lock_device(" not in text:
    handler = """    def lock_keyboard(self):
        if isinstance(self.autorefresh.current_device, VialKeyboard):
            self.autorefresh.current_device.keyboard.lock()"""
    refresh = """
            if supports_akt(self.autorefresh.current_device, DFU):
                self.minimi_upgrade.refresh_security(self.autorefresh.current_device)"""
    unlock = """    def unlock_keyboard(self):
        if isinstance(self.autorefresh.current_device, VialKeyboard):
            Unlocker.unlock(self.autorefresh.current_device.keyboard)"""
    if text.count(handler) != 1 or text.count(unlock) != 1:
        raise SystemExit("Unsupported Vial security handlers")
    text = text.replace(handler, """    def lock_keyboard(self):
        device = self.autorefresh.current_device
        if isinstance(device, VialKeyboard):
            if supports_akt(device, DFU):
                self.minimi_upgrade.lock_device(device)
            else:
                device.keyboard.lock()""")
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

# Only the explicit File actions use extended backups. The native flasher
# keeps its private layout snapshot and restore flow.
if "from editor.minimi_backup import load_layout, show_backup" not in text:
    for anchor, replacement in [
        ("from editor.minimi import MiniMi, ModCombos",
         "from editor.minimi import MiniMi, ModCombos\nfrom editor.minimi_backup import load_layout, show_backup"),
        ("        self.keymap_editor.restore_layout(layout)\n        self.rebuild()",
         "        load_layout(self, layout)"),
        ("    def on_layout_load(self):",
         """    def on_layout_load(self):
        if supports_akt(self.keymap_editor.device):
            load_layout(self)
            return"""),
        ("                self.keymap_editor.restore_layout(data)\n                self.rebuild()",
         "                self.on_layout_loaded(data)"),
        ("    def on_layout_save(self):",
         """    def on_layout_save(self):
        if supports_akt(self.keymap_editor.device):
            show_backup(self)
            return"""),
        ("""                with open(dialog.selectedFiles()[0], "wb") as outf:
                    outf.write(self.keymap_editor.save_layout())""",
         """                layout = self.keymap_editor.save_layout()
                if layout is None:
                    return
                with open(dialog.selectedFiles()[0], "wb") as outf:
                    outf.write(layout)"""),
    ]:
        if text.count(anchor) != 1:
            raise SystemExit("Unsupported Vial layout action: " + anchor)
        text = text.replace(anchor, replacement)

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
for name in ("akt_unlock", "minimi", "minimi_protocol", "minimi_panel", "minimi_custom", "minimi_combos", "minimi_firmware",
             "minimi_keymap", "minimi_legend", "minimi_backup", "minimi_restore"):
    module = Path(__file__).with_name(name + ".py")
    compile(module.read_text(), str(module), "exec")
    shutil.copyfile(module, root / "editor" / module.name)
if not args.web and "self.minimi.release_on_close()" not in text:
    anchor = "    def closeEvent(self, e):"
    if text.count(anchor) != 1:
        raise SystemExit("Unsupported Vial close handler")
    text = text.replace(anchor, anchor + """
        if self.minimi.device is self.autorefresh.current_device:
            self.minimi.release_on_close()""")
window.write_text(text)
# Both clients must reject a cancelled or expired unlock and abort the pending edit.
from web_unlock import install_unlock_cancellation
install_unlock_cancellation(root)

# Parse the optional AKT extension only from the HID response for this layout.
# A file override or stale metadata from an earlier reload cannot grant access.
from web_unlock import replace
comm = root / "protocol" / "keyboard_comm.py"
# Native callers run the same codec synchronously. The restore dialog yields
# to Qt between sections so a repaint never has to run a nested event loop.
replace(comm, "    def restore_layout(self, data):",
        """    def restore_layout(self, data):
        for _ in self.restore_layout_steps(data):
            pass

    def restore_layout_steps(self, data):""")
for marker, section in (
        ("# restore keymap", "Keymap"),
        ('self.restore_macros(data.get("macro"))', "Macros"),
        ('self.restore_tap_dance(data.get("tap_dance", []))', "Tap Dance"),
        ('self.restore_combo(data.get("combo", []))', "Combos"),
        ('self.restore_key_override(data.get("key_override", []))', None)):
    line = "        " + marker
    replace(comm, line, f"        yield {section!r}\n" + line)

# AKT checks the full encoding before unlock. Keep Vial's original clipping
# for native restores only, before comparing the bytes with the keyboard.
macro = root / "protocol" / "macro.py"
replace(macro, "        full_macro = []", """        data = self.layout_macro_bytes(macros)
        if not getattr(self, "restoring_akt_layout", False):
            data = data[:self.macro_memory]
        if data != self.macro:
            if not Unlocker.unlock(self):
                return
            self.set_macro(data)

    def layout_macro_bytes(self, macros):
        full_macro = []""")
replace(macro, """        # TODO: log a warning if macro is cutoff
        data = self.macros_serialize(full_macro)[0:self.macro_memory]
        if data != self.macro:
            if not Unlocker.unlock(self):
                return
            self.set_macro(data)""", """        return self.macros_serialize(full_macro)""")

# JSON arrays and entries read from the device are lists and tuples respectively.
# Do not re-send identical protected entries when restoring an AKT layout.
for table in ("tap_dance", "combo"):
    condition = f"        if self.{table}_entries[idx] == entry:"
    replace(root / "protocol" / (table + ".py"), condition,
            f"""        if getattr(self, "restoring_akt_layout", False) and tuple(self.{table}_entries[idx]) == tuple(entry):
            return
{condition}""")

# Let the AKT Lighting tab specialize only the QMK underglow picker.
rgb = root / "editor" / "rgb_configurator.py"
replace(rgb, "class RGBConfigurator(BasicEditor):",
        "class RGBConfigurator(BasicEditor):\n    rgblight_handler = QmkRgblightHandler")
replace(rgb, "        self.handler_rgblight = QmkRgblightHandler(self.container)",
        "        self.handler_rgblight = self.rgblight_handler(self.container)")
replace(comm, "        self.sideload = False\n        if sideload_json is not None:", """        self.sideload = False
        self.akt_profile = None
        if sideload_json is not None:""")
replace(comm, "            # get the size", """            identity = bytes(data)
            # get the size""")
replace(comm, "            payload = json.loads(lzma.decompress(payload))", """            payload = json.loads(lzma.decompress(payload))
            from editor.minimi_protocol import parse_profile
            self.akt_profile = parse_profile(identity, payload)""")
device = root / "vial_device.py"
anchor = "        self.keyboard = Keyboard(self.dev)\n        self.keyboard.reload(override_json)"
replace(device, anchor, anchor + """
        if self.keyboard.akt_profile:
            profile = self.keyboard.akt_profile
            self.desc["product_string"] = profile.model
            if profile.manufacturer:
                self.desc["manufacturer_string"] = profile.manufacturer""")

if args.web:
    proxy.write_text(web_proxy)
    sys.exit(0)

# Some Bluetooth HID stacks expose an address instead of the DIS serial marker.
# Only include the vendor Raw HID collection. Keep VIA stacks and sideloads first.
util = root / "util.py"
source = util.read_text()
if "minimi_transport=transport" not in source:
    loop = "    for dev in hid.enumerate():"
    tail = "                filtered.append(VialKeyboard(dev, via_stack=True))"
    if source.count(loop) != 1 or source.count(tail) != 1:
        raise SystemExit("Unsupported Vial device discovery revision")
    source = source.replace(loop, loop + """
        transport = {1: "USB", 2: "BLE"}.get(dev.get("bus_type"))
        if transport and (dev.get("usage_page"), dev.get("usage")) == (0xFF60, 0x61):
            dev = dict(dev, minimi_transport=transport)""")
    source = source.replace(tail, tail + """
        elif dev.get("minimi_transport") == "BLE" and is_rawhid(dev, quiet):
            filtered.append(VialKeyboard(dev))""")
    compile(source, str(util), "exec")
    util.write_text(source)
