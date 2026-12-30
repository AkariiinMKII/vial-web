"""Serve one verified build on loopback without touching existing release trees."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


class Preview(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()


with TemporaryDirectory() as temp:
    subprocess.run([sys.executable, ROOT / "tools/package.py", ROOT / "src/build", temp], check=True)
    handler = partial(Preview, directory=str(Path(temp) / "static"))
    with ThreadingHTTPServer(("127.0.0.1", 8000), handler) as server:
        print("Verified Vial preview at http://127.0.0.1:8000/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
