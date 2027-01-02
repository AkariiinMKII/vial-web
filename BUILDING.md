# Build and package Vial Web

Run commands from the repository root. Local builds and GitHub Actions use the same Vial GUI and VIA database revisions. Prepare the two source checkouts once.

```sh
git clone https://github.com/vial-kb/vial-gui.git
git -C vial-gui checkout --detach "$(cat tools/vial/revision.txt)"
git clone https://github.com/vial-kb/via-keymap-precompiled.git
git -C via-keymap-precompiled checkout --detach "$(cat tools/vial/via-revision.txt)"
```

Run `python3 tools/web_build.py --check-upstreams` to verify both checkouts and the VIA database file. To update the database, change `tools/vial/via-revision.txt` to the full commit ID and repeat the database checkout command.

## Docker

Use Linux containers with AMD64 emulation on ARM hosts. The helper selects `linux/amd64` for Emscripten 3.1.10. The target is WebAssembly.

```sh
./docker-local.sh image
mkdir -p sources
docker run --rm --platform linux/amd64 -v "$PWD:/work:ro" -v "$PWD/sources:/work/sources" vial-web-local:3.1.10 bash fetch-deps.sh
./docker-local.sh check
./docker-local.sh deps
./docker-local.sh build
```

`check` verifies both upstream revisions, the database file and six dependency archives. `deps` rebuilds CPython, Qt and PyQt in the Docker volume. Run `./docker-local.sh build` again after editing the application.

## Native Linux

After preparing the same two checkouts, run the native scripts.

```sh
./fetch-emsdk.sh
./fetch-deps.sh
./build-deps.sh
(cd src && ./build.sh)
```

## Verify the build

Use a fresh output directory to package the compiled files and check that they match the current sources.

```sh
python3 tools/package.py src/build release
```

Serve `release/static` with the isolation headers from `release/config.json`. The [development guide](#local-development-and-tests) covers local previews and automated tests.

## Desktop checkout

To prepare a desktop development copy, run these commands from the repository root. The installer edits only the new checkout.

```sh
git clone https://github.com/vial-kb/vial-gui.git ../vial-gui-desktop
git -C ../vial-gui-desktop checkout --detach "$(cat tools/vial/revision.txt)"
python3 tools/vial/install.py ../vial-gui-desktop
```

## Local development and tests

On `dev`, `./docker-local.sh check` also tests the compiler and editor installation. A local Docker build automatically archives the verified site. After either build method, start the preview from the repository root.

```sh
python3 tools/preview.py
```

The preview verifies `src/build` and serves the site at [localhost](http://127.0.0.1:8000/) without caching. Restart the preview after rebuilding. To archive without starting a server, use `python3 tools/preview.py --archive-only`. Run `shasum -a 256 -c SHA256SUMS` in `build-test/web/<commit>-<content>/` to verify an archive.

For an isolated desktop test, use this checkout in place of the separate desktop copy above.

```sh
git clone https://github.com/vial-kb/vial-gui.git build-test/desktop
git -C build-test/desktop checkout --detach "$(cat tools/vial/revision.txt)"
python3 tools/vial/install.py build-test/desktop
```

Run the following checks with Qt installed in the desktop Python environment and Node.js 22 or later.

```sh
PYTHONPATH="$PWD/build-test/desktop/src/main/python" QT_QPA_PLATFORM=offscreen python3 tests/firmware_upgrade.py
PYTHONPATH="$PWD/build-test/desktop/src/main/python" QT_QPA_PLATFORM=offscreen python3 tests/layout_backup.py
node tests/ble-dfu.cjs
node tests/web-locks.cjs
```

## Lightweight regression CI

[Regression checks](.github/workflows/vial-regression.yml) run on pushes and pull requests targeting `dev` when the application, editor, build helpers, regression tests, test dependencies or workflow change. Documentation-only changes are skipped. The job uses Node.js 22 and Python 3.12 on Ubuntu 24.04 x64. It installs [prebuilt wheels](tests/requirements-linux.txt) with hash verification and runs Qt offscreen. The pinned `vial-gui` checkout stays clean while the desktop and Web tests patch separate copies. The build checks use a temporary VIA database.

Each `tests/*.cjs` and `tests/*.py` script runs in its own process, except the shared `akt_fixture.py` helper. All suites run even if one fails. The job reports failures by filename. Keep `tests/check-toolchain.sh` with the Docker checks. The regression job skips the WebAssembly build, packaging and deployment.

## Deployment

The [workflow](.github/workflows/vial-web.yml) builds on changes to build inputs on `main` or by manual dispatch. It packages `src/build` into `release/` and uploads the verified `vial-web` artifact. Preserve the isolation headers in `config.json` when serving the static files.

To deploy from the same run, configure `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` and `VERCEL_TOKEN` as repository secrets and set `VERCEL_DEPLOY_ENABLED` to `true`. Main deploys to Production. A manual run on `dev` can deploy to Preview. Other branches only build. Disable duplicate Git-triggered builds in Vercel.
