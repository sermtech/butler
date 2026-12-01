"""Static HTTPS server for `spike_translator_bergamot.html` (docs/live-translator.md 9.3).

Not a test -- nothing asserts, and `manual/` is excluded by `pytest.ini`.

    python -X utf8 test\\manual\\spike_translator_bergamot_serve.py
        --host 100.64.0.1 --port 8790 --cert-dir E:/Butler-Data/.butler/ssl
        --data E:/Butler-Spike/translator

Serves: `/` (the page beside this file), `/engine/*` and `/models/<dir>/<file>`
from `<data>/models/bergamot/`, `GET /api/clips` (audio.json `clips` and
`short`), and `POST /api/result?name=bergamot-<tag>` which writes the body to
`<data>/bake/<name>.json`. The cert dir is only read. Standalone, stdlib only.
The engine is single threaded, so no COOP/COEP headers are sent.
"""
from __future__ import annotations

import argparse
import json
import re
import ssl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".wasm": "application/wasm", ".json": "application/json"}
NAME = re.compile(r"^bergamot-[A-Za-z0-9._-]{1,40}$")
MAX_POST = 64 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    data: Path
    models: Path

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path: Path) -> None:
        if not path.is_file():
            self._send(404, b"not found", "text/plain")
            return
        self._send(200, path.read_bytes(), TYPES.get(path.suffix, "application/octet-stream"))

    def do_GET(self) -> None:
        url = urlparse(self.path).path
        if url in ("/", "/index.html"):
            self._file(HERE / "spike_translator_bergamot.html")
        elif url == "/api/clips":
            audio = json.loads((self.data / "audio.json").read_text(encoding="utf-8"))
            self._send(200, json.dumps({"clips": audio["clips"], "short": audio["short"]}).encode(), TYPES[".json"])
        elif url.startswith(("/engine/", "/models/")):
            rel = url.removeprefix("/models/").lstrip("/")
            target = (self.models / rel).resolve()
            if self.models.resolve() not in target.parents:
                self._send(403, b"forbidden", "text/plain")
                return
            self._file(target)
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:
        q = urlparse(self.path)
        name = parse_qs(q.query).get("name", [""])[0]
        if q.path != "/api/result" or not NAME.match(name):
            self._send(400, b"bad request", "text/plain")
            return
        n = int(self.headers.get("Content-Length", "0"))
        if not 0 < n <= MAX_POST:
            self._send(400, b"bad length", "text/plain")
            return
        body = self.rfile.read(n)
        json.loads(body)  # fail fast on a malformed body
        out = self.data / "bake" / f"{name}.json"
        out.write_bytes(body)
        print(f"wrote {out} ({n} bytes)", flush=True)
        self._send(200, b'{"ok": true}', TYPES[".json"])


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--cert-dir", default="E:/Butler-Data/.butler/ssl")
    ap.add_argument("--data", default="E:/Butler-Spike/translator")
    a = ap.parse_args()
    Handler.data = Path(a.data)
    Handler.models = Path(a.data) / "models" / "bergamot"
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(Path(a.cert_dir) / "cert.pem", Path(a.cert_dir) / "key.pem")
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    print(f"serving https://{a.host}:{a.port}/", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
