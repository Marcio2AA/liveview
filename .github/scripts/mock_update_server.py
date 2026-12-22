#!/usr/bin/env python3
"""Servidor HTTP local que simula a API de releases do GitHub.

Usado pelo workflow "Teste de live update (Windows)" para apontar o LiveView
(LIVEVIEW_GITHUB_API) a uma release sintética e validar o fluxo completo de
atualização com o pacote compilado de verdade.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True, help="pasta com os assets da release simulada")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--version", default="99.0.0")
    args = parser.parse_args()
    root = Path(args.dir).resolve()
    host = "127.0.0.1"
    base = f"http://{host}:{args.port}"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *fmt_args):
            print("MOCK " + (fmt % fmt_args), flush=True)

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 (API do BaseHTTPRequestHandler)
            path = urlparse(self.path).path
            if path == "/releases/latest":
                assets = []
                for item in sorted(root.iterdir()):
                    if item.is_file():
                        assets.append({
                            "name": item.name,
                            "browser_download_url": f"{base}/download/{item.name}",
                        })
                payload = {
                    "tag_name": f"v{args.version}",
                    "name": f"LiveView {args.version}",
                    "body": "release simulada para teste de live update",
                    "html_url": f"{base}/releases/v{args.version}",
                    "published_at": "2026-12-21T00:00:00Z",
                    "assets": assets,
                }
                self._send(200, json.dumps(payload).encode("utf-8"), "application/json")
                return
            if path.startswith("/download/"):
                name = unquote(path[len("/download/"):])
                target = (root / name).resolve()
                if target.parent != root or not target.is_file():
                    self._send(404, b"not found", "text/plain")
                    return
                data = target.read_bytes()
                self._send(200, data, mimetypes.guess_type(target.name)[0] or "application/octet-stream")
                return
            self._send(404, b"not found", "text/plain")

    server = ThreadingHTTPServer((host, args.port), Handler)
    print(f"MOCK listening on {base} serving {root}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
