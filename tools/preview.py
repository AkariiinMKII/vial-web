"""Archive verified local builds and serve the current one on loopback."""
import argparse
from functools import partial
import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from web_build import ROOT, assets, verify


def checksums(bundle, names):
    return "".join(f"{hashlib.sha256((bundle / name).read_bytes()).hexdigest()}  {name}\n"
                   for name in sorted(names))


def unchanged(target, names, expected):
    if target.is_symlink() or (target / "static").is_symlink():
        return False
    # Opening an archive in Finder can add local metadata.
    paths = [target / name for name in [*names, "SHA256SUMS"]]
    if any(p.is_symlink() or not p.is_file() for p in paths):
        return False
    allowed = {*paths, target / "static"}
    for path in target.rglob("*"):
        if path not in allowed and (path.name != ".DS_Store" or path.is_symlink() or not path.is_file()):
            return False
    return ((target / "SHA256SUMS").read_bytes() == expected.encode()
            and checksums(target, names) == expected)


def publish(staged, store, revision):
    version = verify(staged / "static")
    target = store / f"{revision[:12]}-{version[:12]}"
    names = ["config.json", *(f"static/{name}" for name in assets(version))]
    expected = checksums(staged, names)
    if target.exists() or target.is_symlink():
        if not unchanged(target, names, expected):
            raise SystemExit(f"Test package has changed: {target}")
    else:
        (staged / "SHA256SUMS").write_text(expected)
        staged.rename(target)
    return target


def archive(source, store):
    revision = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip()
    store.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=store) as tmp:
        staged = Path(tmp) / "site"
        subprocess.run([sys.executable, ROOT / "tools/package.py", source, staged], check=True)
        return publish(staged, store, revision)


class Preview(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-only", action="store_true", help="verify and archive without starting a server")
    args = parser.parse_args()
    package = archive(ROOT / "src/build", ROOT / "build-test/web")
    print(f"Local test package: {package}", flush=True)
    if args.archive_only:
        return
    handler = partial(Preview, directory=str(package / "static"))
    with ThreadingHTTPServer(("127.0.0.1", 8000), handler) as server:
        print("Verified Vial preview at http://127.0.0.1:8000/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
