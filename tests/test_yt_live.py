"""Ponte local das lives do YouTube acima de 1080p: emenda os segmentos em ordem e a partir do mesmo ponto."""

import struct
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import requests

from liveview import yt_live

HEAD, LAST = 100, 104      # ponta ao abrir e último segmento da live
MISSING = 99               # segmento que se perdeu


def _box(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(body), kind) + body


def _mp4(seconds: float, tag: bytes, scale: int = 44100) -> bytes:
    mdhd = _box(b"mdhd", bytes(12) + struct.pack(">I", scale) + bytes(8))
    tfdt = _box(b"tfdt", b"\x01\0\0\0" + struct.pack(">Q", round(seconds * scale)))
    return (_box(b"ftyp", b"dash") + _box(b"moov", _box(b"trak", _box(b"mdia", mdhd)))
            + _box(b"moof", _box(b"traf", tfdt)) + _box(b"mdat", tag))


def _webm(seconds: float, tag: bytes) -> bytes:
    unknown = b"\x01" + b"\xff" * 7
    info = b"\x15\x49\xa9\x66\x87" + b"\x2a\xd7\xb1\x83" + (1_000_000).to_bytes(3, "big")
    cluster = b"\xe7\x88" + struct.pack(">Q", round(seconds * 1000)) + b"\xa3" + bytes([0x80 | len(tag)]) + tag
    return b"\x1a\x45\xdf\xa3\x80\x18\x53\x80\x67" + unknown + info + b"\x1f\x43\xb6\x75" + unknown + cluster


# como no YouTube: tempo absoluto da live nas duas faixas, com 5 s por segmento
SEGMENT = {"v": _webm, "a": _mp4}
OFFSET = {"v": 0.0, "a": 0.02}


class _YouTube(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        seq = int(parse_qs(url.query).get("sq", [HEAD])[0])
        ok = seq <= LAST and seq != MISSING
        track = url.path[1]
        body = SEGMENT[track](21_618_000 + seq * 5 + OFFSET[track], f"{track}{seq};".encode()) if ok else b""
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
            # os tempos saem contados do início do vídeo, nas duas faixas (senão o som nunca toca)
            expected = b"".join(SEGMENT[track]((n - 97) * 5 + OFFSET[track], f"{track}{n};".encode())
                                for n in range(97, LAST + 1) if n != MISSING)
            self.assertEqual(requests.get(url, timeout=10).content, expected)

    def test_tempo_de_segmento_cortado_no_meio(self) -> None:
        for data in (_webm(7, b"x"), _mp4(7, b"x")):
            seen = {yt_live.first_time(data[:n]) for n in range(len(data) + 1)}
            self.assertEqual(seen, {None, 7.0})

    def test_enderecos_invalidos(self) -> None:
        video, _audio = self._open("http://127.0.0.1:9")      # YouTube fora do ar
        self.assertEqual(requests.get(video, timeout=10).status_code, 502)
        self.assertEqual(requests.get(video + "x", timeout=10).status_code, 404)


if __name__ == "__main__":
    unittest.main()
