#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

# Emscripten 3.1.10 ships a single-architecture Docker image.
platform=linux/amd64
image=vial-web-local:3.1.10
case "${1:-check}" in
  image) exec docker build --platform "$platform" -t "$image" - < Dockerfile ;;
  check|deps|build) ;;
  *) echo "Usage: $0 [image|check|deps|build]" >&2; exit 2 ;;
esac
mounts=()
if [[ ${1:-check} == build ]]; then
    mkdir -p src/build
    mounts+=(-v "$PWD/src/build:/output")
fi
docker run -i --rm --platform "$platform" \
    -v "$PWD:/project:ro" \
    -v vial-web-amd64-3110:/work \
    -v vial-web-emsdk-3110:/emsdk/upstream/emscripten/cache \
    "${mounts[@]}" "$image" bash -e -s -- "${1:-check}" <<'LINUX'
test "$(dpkg --print-architecture)" = amd64
for name in .git tools patches vial-gui via-keymap-precompiled version.sh sources; do
    ln -sfn "/project/$name" "/work/$name"
done
ln -sfn /emsdk /work/emsdk
git config --global --add safe.directory /work
git config --global --add safe.directory /project/vial-gui
git config --global --add safe.directory /project/via-keymap-precompiled
test "$(git -C vial-gui rev-parse HEAD)" = "$(cat tools/vial/revision.txt)"
test -f via-keymap-precompiled/via_keyboard_stack.json
source ./version.sh
(
    cd sources
    echo "$XZ_HASH  xz-$XZ_VER.tar.gz
$CPYTHON_HASH  cpython-$CPYTHON_VER.tar.gz
$QT_HASH  qt-everywhere-src-$QT_VER.tar.xz
$SIP_HASH  sip-$SIP_VER.tar.gz
$PYQT5SIP_HASH  PyQt5_sip-$PYQT5SIP_VER.tar.gz
$PYQT5_HASH  PyQt5-$PYQT5_VER.tar.gz" | sha256sum -c -
)
case "$1" in
    check)
        source ./emsdk/emsdk_env.sh
        git rev-parse HEAD
        git -C via-keymap-precompiled rev-parse HEAD
        emcc --version | head -1
        embuilder build zlib bzip2 freetype libpng
        echo 'int main(void) {return 0;}' > /tmp/check.c
        emcc -pthread /tmp/check.c -o /tmp/check.js
        test -s /tmp/check.wasm
        cp -R vial-gui/src/main/python /tmp/gui
        python3 tools/vial/install.py --web /tmp/gui
        grep -F '(self.minimi, "Custom")' /tmp/gui/main_window.py
        echo 'Vial Web toolchain OK'
        ;;
    deps)
        bash /project/build-deps.sh
        ;;
    build)
        test -f deps/cpython/builddir/emscripten-browser/libpython3.11.a || { echo 'Run deps first'; exit 1; }
        mkdir -p src
        cp /project/src/*.* src/
        cd src
        bash build.sh
        cp -R build/. /output/
        ;;
esac
LINUX
