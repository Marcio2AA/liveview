"""Lives do YouTube acima de 1080p.

O HLS do YouTube para em 1080p; 1440p e 2160p só existem no DASH, em que cada pedido devolve um
segmento (`&sq=N`) com vídeo e áudio separados. O mpv não toca isso direto, então um servidor local
(127.0.0.1) emenda os segmentos em dois fluxos contínuos, vídeo e áudio, a partir do mesmo ponto.

Cada conexão do YouTube é limitada a mais ou menos a taxa do 4K: por isso baixamos alguns segmentos
em paralelo e entregamos em ordem.

Os segmentos trazem o tempo absoluto da live (milhões de segundos). O mpv zera o do vídeo, mas não o do
áudio, e ficaria esperando para sempre a hora de tocar o som; por isso os tempos das duas faixas são
reescritos aqui a partir da mesma origem.
"""

from __future__ import annotations

import collections
import math
import threading
import time
import uuid
from concurrent.futures import Future
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

PARALLEL = 3
BEHIND_S = 15.0           # distância da ponta da live ao abrir
GIVE_UP_S = 30.0          # sem segmento novo por este tempo: a live acabou ou o link venceu
RETRY_S = 1.0
TIMEOUT = (5.0, 25.0)
MAX_SESSIONS = 32


def _int(value) -> int:
    try:
        return int(value or 0)
    except ValueError:
        return 0


_MP4_PARENTS = (b"moov", b"trak", b"mdia", b"moof", b"traf")
_EBML_SEGMENT, _EBML_INFO, _EBML_CLUSTER = 0x18538067, 0x1549A966, 0x1F43B675
_EBML_TIMECODE, _EBML_SCALE = 0xE7, 0x2AD7B1


def _mp4_times(data: bytes):
    """(posição, tamanho, unidades por segundo) de cada campo de tempo absoluto de um segmento MP4."""
    scale, stack = 0, [(0, len(data))]
    while stack:
        pos, end = stack.pop()
        if pos + 8 > end:
            continue
        size, kind, head = int.from_bytes(data[pos:pos + 4], "big"), data[pos + 4:pos + 8], 8
        if size == 1:
            size, head = int.from_bytes(data[pos + 8:pos + 16], "big"), 16
        if size < head:                     # 0 = até o fim do arquivo; outros valores são inválidos
            continue
        stack.append((pos + size, end))
        body = pos + head
        if kind in _MP4_PARENTS:
            stack.append((body, min(pos + size, end)))
            continue
        wide = data[body:body + 1] == b"\x01"
        if kind == b"mdhd":
            at = body + (20 if wide else 12)
            scale = int.from_bytes(data[at:at + 4], "big")
        elif kind == b"tfdt" and scale:
            yield body + 4, 8 if wide else 4, scale
        elif kind == b"sidx":
            yield body + 12, 8 if wide else 4, int.from_bytes(data[body + 8:body + 12], "big")


def _webm_times(data: bytes):
    """O mesmo para WebM: o tempo de cada Cluster."""
    def number(at: int, keep_marker: bool) -> tuple[int, int]:
        length = 9 - data[at].bit_length()
        value = int.from_bytes(data[at:at + length], "big")
        return (value if keep_marker else value & ((1 << (7 * length)) - 1)), length

    pos, scale = 0, 1_000_000
    while pos + 12 <= len(data) and data[pos]:
        ident, id_len = number(pos, True)
        if not data[pos + id_len]:
            return
        size, size_len = number(pos + id_len, False)
        body = pos + id_len + size_len
        if ident in (_EBML_SEGMENT, _EBML_INFO, _EBML_CLUSTER):
            pos = body
            continue
        if ident == _EBML_SCALE:
            scale = int.from_bytes(data[body:body + size], "big") or scale
        elif ident == _EBML_TIMECODE:
            yield body, size, 1_000_000_000 / scale
        pos = body + size


def _times(data: bytes):
    fields = _webm_times(data) if data[:4] == b"\x1a\x45\xdf\xa3" else _mp4_times(data)
    return [f for f in fields if f[2] and f[0] + f[1] <= len(data)]


def first_time(data: bytes) -> float | None:
    """Tempo (s) em que o segmento começa; basta o começo dele."""
    fields = _times(data)
    if not fields:
        return None
    pos, size, scale = fields[0]
    return int.from_bytes(data[pos:pos + size], "big") / scale


def shift_times(data: bytes, origin: float) -> bytes:
    """O segmento com os tempos contados a partir de `origin` (s)."""
    out = bytearray(data)
    for pos, size, scale in _times(data):
        value = int.from_bytes(data[pos:pos + size], "big") - round(origin * scale)
        out[pos:pos + size] = max(0, value).to_bytes(size, "big")
    return bytes(out)


class LiveSession:
    """Uma live em uma qualidade: formatos de vídeo e áudio (do yt-dlp) e o segmento inicial comum."""

    def __init__(self, video: dict, audio: dict) -> None:
        self.tracks = {"v": video, "a": audio}
        self._lock = threading.Lock()
        self._start = -1
        self._start_at = 0.0
        self._origin = 0.0        # tempo da live em que o segmento inicial do vídeo começa

    @staticmethod
    def _get(fmt: dict, seq: int | None = None) -> requests.Response:
        url = str(fmt["url"]) + (f"&sq={seq}" if seq is not None else "")
        return requests.get(url, headers=fmt.get("http_headers") or {}, timeout=TIMEOUT)

    def start(self) -> int:
        """Segmento inicial. As duas faixas abrem quase juntas e precisam começar no mesmo ponto."""
        with self._lock:
            if self._start < 0 or time.monotonic() - self._start_at > 60.0:
                r = self._get(self.tracks["a"])
                r.raise_for_status()
                head = _int(r.headers.get("X-Head-Seqnum"))
                if head <= 0:
                    raise requests.RequestException("o YouTube não informou o ponto atual da live")
                seconds = _int(r.headers.get("X-Head-Time-Millis")) / 1000.0 / head or 5.0
                start = max(0, head - max(3, math.ceil(BEHIND_S / seconds)))
                self._origin = self._read_origin(start)
                self._start = start
                self._start_at = time.monotonic()
            return self._start

    def _read_origin(self, seq: int) -> float:
        fmt = self.tracks["v"]
        with requests.get(f"{fmt['url']}&sq={seq}", headers=fmt.get("http_headers") or {},
                          timeout=TIMEOUT, stream=True) as r:
            r.raise_for_status()
            data = b""
            for chunk in r.iter_content(4096):
                data += chunk
                origin = first_time(data)
                if origin is not None:
                    return origin
                if len(data) > 256 * 1024:
                    break
        raise requests.RequestException("segmento da live sem indicação de tempo")

    def _segment(self, fmt: dict, seq: int, stop: threading.Event) -> bytes | None:
        """Conteúdo do segmento; vazio se ele não existe mais; None se a live parou."""
        deadline = time.monotonic() + GIVE_UP_S
        while not stop.is_set():
            try:
                r = self._get(fmt, seq)
                if r.status_code == 200 and r.content:
                    return r.content
                if r.status_code == 404 and _int(r.headers.get("X-Head-Seqnum")) > seq + PARALLEL:
                    return b""
            except requests.RequestException:
                pass
            if time.monotonic() > deadline or stop.wait(RETRY_S):
                break
        return None

    def _fetch(self, fmt: dict, seq: int, stop: threading.Event) -> Future:
        """`_segment` em segundo plano. Thread "daemon": um download no meio não atrasa o fechamento do app."""
        result: Future = Future()

        def work() -> None:
            try:
                result.set_result(self._segment(fmt, seq, stop))
            except Exception as exc:  # noqa: BLE001
                result.set_exception(exc)

        threading.Thread(target=work, name="yt-live", daemon=True).start()
        return result

    def stream(self, track: str, write) -> None:
        """Entrega os segmentos em ordem a `write` até a live acabar ou o player fechar a conexão."""
        fmt, seq, stop = self.tracks[track], self.start(), threading.Event()
        origin = self._origin
        queue: collections.deque = collections.deque()
        try:
            while True:
                while len(queue) < PARALLEL:
                    queue.append(self._fetch(fmt, seq, stop))
                    seq += 1
                data = queue.popleft().result()
                if data is None:
                    return
                write(shift_times(data, origin))
        finally:
            stop.set()


class _Handler(BaseHTTPRequestHandler):
    proxy: "LiveProxy"

    def log_message(self, fmt, *args) -> None:  # noqa: A003
        pass

    def do_GET(self) -> None:  # noqa: N802
        _, _, rest = self.path.partition("/yt/")
        sid, _, track = rest.partition("/")
        session = self.proxy.get(sid)
        if session is None or track not in session.tracks:
            self.send_error(404)
            return
        try:
            session.start()
        except requests.RequestException:
            self.send_error(502)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            session.stream(track, self.wfile.write)
        except (OSError, requests.RequestException):
            pass                       # o player fechou a conexão


class LiveProxy:
    def __init__(self) -> None:
        self._sessions: collections.OrderedDict[str, LiveSession] = collections.OrderedDict()
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), type("YtLiveHandler", (_Handler,), {"proxy": self}))
        self._server.daemon_threads = True
        self.port = int(self._server.server_address[1])
        threading.Thread(target=self._server.serve_forever, name="yt-live-http", daemon=True).start()

    def get(self, sid: str) -> LiveSession | None:
        with self._lock:
            return self._sessions.get(sid)

    def open(self, video: dict, audio: dict) -> tuple[str, str]:
        """Endereços locais (vídeo, áudio) para o player."""
        sid = uuid.uuid4().hex
        with self._lock:
            self._sessions[sid] = LiveSession(video, audio)
            while len(self._sessions) > MAX_SESSIONS:
                self._sessions.popitem(last=False)
        base = f"http://127.0.0.1:{self.port}/yt/{sid}"
        return f"{base}/v", f"{base}/a"


_instance: LiveProxy | None = None
_instance_lock = threading.Lock()


def open_live(video: dict, audio: dict) -> tuple[str, str]:
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = LiveProxy()
    return _instance.open(video, audio)
