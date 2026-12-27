"""Ponte local das lives do YouTube acima de 1080p: emenda os segmentos em ordem e a partir do mesmo ponto."""

import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests

from liveview import yt_live

HEAD, LAST = 100, 104      # ponta ao abrir e último segmento da live
MISSING = 99               # segmento que se perdeu


class _YouTube(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        seq = int(parse_qs(url.query).get("sq", [HEAD])[0])
        ok = seq <= LAST and seq != MISSING
        body = f"{url.path[1]}{seq};".encode() if ok else b""
        self.send_response(200 if ok else 404)
        self.send_header("X-Head-Seqnum", str(HEAD if "sq" not in url.query else LAST))
        self.send_header("X-Head-Time-Millis", str(HEAD * 5000))
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class LiveProxyTests(unittest.TestCase):
    def setUp(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _YouTube)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        for name, value in (("GIVE_UP_S", 0.3), ("RETRY_S", 0.05)):
            patcher = mock.patch.object(yt_live, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _open(self, base: str) -> tuple[str, str]:
        return yt_live.open_live({"url": f"{base}/v?x=1"}, {"url": f"{base}/a?x=1"})

    def test_faixas_em_ordem_desde_o_mesmo_segmento(self) -> None:
        video, audio = self._open(self.base)
        for url, track in ((video, "v"), (audio, "a")):
            expected = "".join(f"{track}{n};" for n in range(97, LAST + 1) if n != MISSING)
            self.assertEqual(requests.get(url, timeout=10).text, expected)

    def test_enderecos_invalidos(self) -> None:
        video, _audio = self._open("http://127.0.0.1:9")      # YouTube fora do ar
        self.assertEqual(requests.get(video, timeout=10).status_code, 502)
        self.assertEqual(requests.get(video + "x", timeout=10).status_code, 404)


if __name__ == "__main__":
    unittest.main()
