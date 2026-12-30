# vial-web

## AkaTech Suit

A keyboard can enable the AKT v1 editors without registering a VID, PID or Vial UID.
Its live Vial identity and embedded layout must agree on the available features.
A sideloaded definition cannot grant access. Devices without this extension use standard Vial.
Firmware Upgrade additionally checks the target loader and active route. MCUboot verifies
the signature on the device. Use separate signing keys for different hardware profiles.

AKT stays at v1 throughout prerelease development. Update the client,
firmware and test fixtures together using a single report format.

Each AKT v1 device reports a little-endian 32-bit capability mask in GetKeyboardId bytes 20–23.
Vial hides unsupported tabs, sections and actions. Experimental appears for OS detection,
independent Vial connections or both. The status preview and manual Swap button require
OS detection. Keymap swap indicators use the separate Swap capability.
Each Reset restores only its section in the form. Preview or save to apply.
Power controls idle mode and deep sleep independently.
By default, Vial follows the typing output. Enable Independent Vial connection
under Experimental to keep configuring over the current link while typing elsewhere.

The desktop launcher and WebAssembly build share the editor and pinned Vial GUI
revision in [tools/vial](tools/vial/README.md). The web build patches its staged
Python files only. The desktop launcher uses a separate local checkout.

## Security → Unlock

Vial Web shows the two keys beside Space on MiniMi++ and S46R with the default
unlock chord. For other AKT layouts and custom chords, it highlights the actual
unlock keys on Vial’s keyboard diagram. Both views support the AKT hold progress,
release cue and cancellation. Desktop Vial uses the keyboard diagram throughout.
Keyboards without verified AKT capabilities use Vial’s native unlock dialog and protocol.

## Firmware Upgrade (experimental)

Use the same channel for typing and Vial. Start DFU and follow the unlock
prompt. Release all keys first, then hold the physical
MO1 and MO2 keys on either side of Space for 5 seconds. Security → Unlock
uses the same 5-second hold in its own prompt. Release all keys when prompted.
A full bar means success. An empty bar with **Release** means you need to try again. After
3 seconds without a valid unlock poll, start a new unlock request.
Each prompt authorizes only its own operation. DFU preserves the current Vial lock state.
Use AKT v1 with the matching dual-slot MCUboot loader. Never copy a standard UF2
onto a dual-slot board. The file picker checks the application against the
keyboard's loader fingerprint. MCUboot verifies the signature before trial boot.

On dual-slot keyboards, Vial Web accepts a newer signed `.bin` over USB HID or
Bluetooth. BLE requires at least 50% battery or external power. Choose the same
keyboard in the Web Bluetooth picker. Keep the tab open during the update.

1. **Authorize** — Enter the warning exactly as shown and open the upload window
   within 120 seconds of authorization. If it expires, start DFU again.
2. **Upload** — Choose or drop the signed file and start the upload within
   180 seconds. The connection has 60 seconds to start and the transfer
   expires after 45 seconds without progress.
3. **Restart** — Once the keyboard confirms receipt, **Restart** replaces
   **Upload** in the same dialog. The progress bar fills over 10 seconds.
   Click **Restart** to proceed immediately or **Cancel** to stop the countdown.
   **Discard** ends the update without restarting. Vial security stays
   unchanged. **Replace** opens a new 180-second file selection window and
   invalidates the previous upload. Both actions remain available through
   **Continue DFU** after you cancel the countdown, until the upload expires.
   MCUboot verifies the signature before the trial. Vial tries to reconnect.
4. **Confirm** — Test the keyboard and click **Keep firmware** to keep the update.
   After 10 seconds the prompt closes and the trial continues. Use **Continue DFU**
   to reopen it. A restart before confirmation restores the previous version.
   This includes waking from deep sleep on battery power.

Run `node tests/ble-dfu.cjs [signed-image.bin]` with Node 22 or later to simulate
a transfer. With the patched desktop Python tree on `PYTHONPATH`, run
`QT_QPA_PLATFORM=offscreen python tests/firmware_upgrade.py` to test the editor.

## Docker development environment

Run the commands from the Vial Web root. Local Docker builds save verified
test packages in `build-test/web/<commit>-<content>/`. The two identifiers
are the first 12 characters of the Git revision and the compiled asset digest.
Different builds of the same commit can coexist. An identical build reuses
its package after verification. Git ignores these archives.

After building, run `python3 tools/preview.py` to serve the current package
at http://127.0.0.1:8000/ with caching disabled. Stop the previous server
first. Rebuild and restart after changing the sources. The preview checks
`src/build` against the current sources and refuses modified packages.
Use `python3 tools/preview.py --archive-only` to archive a native build
without serving it. Run `shasum -a 256 -c SHA256SUMS` inside a package to
verify its files. GitHub Actions packages `src/build` directly into `release/`.

Use Docker Desktop with Linux containers. The pinned Emscripten 3.1.10 image
is AMD64 only. The helper explicitly uses `linux/amd64` even on Apple Silicon.
The target is still WebAssembly. Keep AMD64 emulation enabled on ARM hosts.

From this checkout, clone and pin the two upstream repositories as shown below.
Skip the clone commands for existing checkouts. To prepare the local toolchain:

```sh
./docker-local.sh image
mkdir -p sources
docker run --rm --platform linux/amd64 -v "$PWD:/work:ro" -v "$PWD/sources:/work/sources" vial-web-local:3.1.10 bash fetch-deps.sh
./docker-local.sh check
```

The check verifies all six archives and the GUI revision and prepares the
Emscripten ports. The build installs the embedded editors, and the release
packaging step verifies their presence in the compiled application.

On `dev`, `./docker-local.sh check` also runs `tests/check-toolchain.sh`
inside the container. It compiles a pthread WebAssembly probe and checks
the Mod Combos, Custom and Firmware Upgrade tabs in a temporary copy of the GUI.

For a full build, run `./docker-local.sh deps` once to compile the pinned
CPython, Qt and PyQt dependencies, then `./docker-local.sh build` to package
Vial Web. The dependency step replaces the dependency tree in the Docker
volume. The build step replaces `src/build`. Both use the same embedded
Custom editor as the desktop client.

## Linux build without Docker

```
git clone https://github.com/AkariiinMKII/vial-web.git
cd vial-web
git clone https://github.com/vial-kb/vial-gui.git
git -C vial-gui checkout --detach "$(cat tools/vial/revision.txt)"
git clone https://github.com/vial-kb/via-keymap-precompiled.git
./fetch-emsdk.sh
./fetch-deps.sh
./build-deps.sh
cd src
./build.sh
```

## GitHub Actions deployment

Only pushes to main start automatic builds. Pull requests and pushes to other
branches do not start a build. You can run the workflow manually on a selected
branch. Each build uploads the verified Vercel Build Output v3 bundle as the
vial-web artifact. Serve its static directory with the isolation headers from
config.json so the Qt worker can use shared memory.

For deployment, configure VERCEL_ORG_ID, VERCEL_PROJECT_ID and VERCEL_TOKEN as
GitHub Actions secrets, then set the repository variable VERCEL_DEPLOY_ENABLED
to true. The deploy job only uses the artifact from the same run. Main deploys
to Production. A manual run on dev can deploy to Preview. Other branches only
build the artifact. Configure approval rules on the production environment if
needed. Disable duplicate Git-triggered builds on the Vercel project when
using this workflow.
