# Vial Web

This build of [Vial](https://github.com/vial-kb/vial-gui) adds Mod Combos, Custom settings and firmware updates for keyboards that report matching AKT v1 capabilities. Other keyboards use the standard Vial interface.

Choose **Start Vial** in a WebHID browser and select your keyboard. Use one client at a time.

Use **File → Save current layout** and **Load saved layout** for `.vil` backups. AKT backups include saved Custom settings, Mod Combos, available RGB lighting and User key names. Save any Custom preview first. AKT settings require the same model, Vial ID and a compatible AKT interface.

Choose a backup, unlock or skip protected items if prompted, then select the sections to restore and click **Start**. Hover over an info icon for details. **Skipped** includes matching settings. **Failed** can mean some changes were applied or could not be confirmed. Check the keyboard before retrying. **Download report** saves item totals, numbered reasons and next steps as text. Lock and refresh failures are listed separately.

Cancelling stops before the next section and keeps completed changes. Keep the keyboard powered on for a few seconds. Pairings and authorization stay on the device.

For signed updates use **Firmware Upgrade**. On supported USB keyboards, **Security → Enter UF2 bootloader** requires a separate physical hold and restart confirmation.

[AkaTech Suit documentation](https://github.com/AkariiinMKII/zmk-features-akatech-suit) · [Build and preview](BUILDING.md) · [Desktop client](tools/vial/README.md)
