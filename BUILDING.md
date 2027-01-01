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

Serve `release/static` with the isolation headers from `release/config.json`. The [development guide](https://github.com/AkariiinMKII/vial-web/blob/dev/BUILDING.md) covers local previews and automated tests.

## Desktop checkout

To prepare a desktop development copy, run these commands from the repository root. The installer edits only the new checkout.

```sh
git clone https://github.com/vial-kb/vial-gui.git ../vial-gui-desktop
git -C ../vial-gui-desktop checkout --detach "$(cat tools/vial/revision.txt)"
python3 tools/vial/install.py ../vial-gui-desktop
```

## Deployment

The [workflow](.github/workflows/vial-web.yml) builds on changes to build inputs on `main` or by manual dispatch. It packages `src/build` into `release/` and uploads the verified `vial-web` artifact. Preserve the isolation headers in `config.json` when serving the static files.

To deploy from the same run, configure `VERCEL_ORG_ID`, `VERCEL_PROJECT_ID` and `VERCEL_TOKEN` as repository secrets and set `VERCEL_DEPLOY_ENABLED` to `true`. Main deploys to Production. A manual run on `dev` can deploy to Preview. Other branches only build. Disable duplicate Git-triggered builds in Vercel.
