# Build and preview Vial Web

Run commands from the repository root. Both build paths use the same pinned Vial GUI revision. Prepare the two source checkouts once.

```sh
git clone https://github.com/vial-kb/vial-gui.git
git -C vial-gui checkout --detach "$(cat tools/vial/revision.txt)"
git clone https://github.com/vial-kb/via-keymap-precompiled.git
```

## Docker

Use Linux containers with AMD64 emulation on ARM hosts. The helper selects `linux/amd64` for Emscripten 3.1.10. The target is WebAssembly.

```sh
./docker-local.sh image
mkdir -p sources
docker run --rm --platform linux/amd64 -v "$PWD:/work:ro" -v "$PWD/sources:/work/sources" vial-web-local:3.1.10 bash fetch-deps.sh
./docker-local.sh check
./docker-local.sh deps
./docker-local.sh build
python3 tools/preview.py
```

`check` verifies the GUI revision and six dependency archives. `deps` rebuilds CPython, Qt and PyQt in the Docker volume. For editor changes, stop the server, repeat `build` and restart the preview at [localhost](http://127.0.0.1:8000/).

## Native Linux

After preparing the same two checkouts, run the native scripts.

```sh
./fetch-emsdk.sh
./fetch-deps.sh
./build-deps.sh
(cd src && ./build.sh)
python3 tools/preview.py
```

## Verification

The preview checks `src/build` against the source tree and serves without caching. Use `python3 tools/preview.py --archive-only` to keep a verified local build without starting a server. Local archives live in `build-test/web/<commit>-<content>/`. Run `shasum -a 256 -c SHA256SUMS` inside an archive.

To prepare a desktop development copy, run these commands from the repository root. The installer edits only the new checkout.

```sh
git clone https://github.com/vial-kb/vial-gui.git build-test/desktop
git -C build-test/desktop checkout --detach "$(cat tools/vial/revision.txt)"
python3 tools/vial/install.py build-test/desktop
```

On `dev`, use the desktop Python environment with Qt installed and Node.js 22 or later.

```sh
PYTHONPATH="$PWD/build-test/desktop/src/main/python" QT_QPA_PLATFORM=offscreen python3 tests/firmware_upgrade.py
node tests/ble-dfu.cjs
node tests/web-locks.cjs
```

## Deployment

The [workflow](.github/workflows/vial-web.yml) builds on changes to build inputs on `main` or by manual dispatch. It packages `src/build` into `release/` and uploads the verified `vial-web` artifact. Preserve the isolation headers in `config.json` when serving the static files.

To deploy from the same run, configure `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` and `VERCEL_TOKEN` as repository secrets and set `VERCEL_DEPLOY_ENABLED` to `true`. Main deploys to Production. A manual run on `dev` can deploy to Preview. Other branches only build. Disable duplicate Git-triggered builds in Vercel.
