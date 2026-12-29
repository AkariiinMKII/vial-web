# vial-web

## MiniMi++

This fork integrates the MiniMi++ Mod Combos, Custom and Firmware Upgrade tabs and lighting controls into Vial Web.
The editors require matching USB or Bluetooth VID, PID and Vial UID. Use a WebHID browser
and [firmware with MP v7](https://github.com/AkariiinMKII/zmk-minimi_pp).
Custom contains Lock indicators, Layer indicators, Connectivity, Power and Experimental.
Each Reset restores only its section in the form. Preview or save to apply.
Power controls idle mode and deep sleep independently.
By default, Vial follows the typing output. Enable Independent Vial connection
under Experimental to keep configuring over the current link while typing elsewhere.

The desktop launcher and WebAssembly build share the editor and pinned Vial GUI
revision in [tools/vial](tools/vial/README.md). The web build patches its staged
Python files only. The desktop launcher uses a separate local checkout.

## Firmware Upgrade (experimental)

The paired firmware must report its layout and current routes. Both USB DFU and
BLE DFU require matching typing and configuration channels and standard Vial
unlock. USB restarts an ordinary board into its UF2 bootloader. BLE requires a
verified MCUboot bench build, USB power and physical confirmation. Never copy
an ordinary UF2 onto a board using the dual-slot layout.

The web client uses WebHID for Vial and a separate Web Bluetooth permission to
upload a local signed image. The desktop editor supports preparation for an
external SMP client. The browser checks the window ID, image format and digest.
MCUboot verifies the signature during the user-requested trial boot.

Run `node tests/ble-dfu.cjs [signed-image.bin]` with Node 22 or later to simulate
a transfer. With the patched desktop Python tree on `PYTHONPATH`, run
`QT_QPA_PLATFORM=offscreen python tests/firmware_upgrade.py` to test the editor.

## Docker development environment

Run the commands from the Vial Web root, either in a standalone checkout or
inside a Git submodule. The Docker helper passes the checked-out Vial Web commit
to the container so the asset version does not depend on the parent repository.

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
