"""Lives do YouTube acima de 1080p.

O HLS do YouTube para em 1080p; 1440p e 2160p só existem no DASH, em que cada pedido devolve um
segmento (`&sq=N`) com vídeo e áudio separados. O mpv não toca isso direto, então um servidor local
(127.0.0.1) emenda os segmentos em dois fluxos contínuos, vídeo e áudio, a partir do mesmo ponto.

Cada conexão do YouTube é limitada a mais ou menos a taxa do 4K: por isso baixamos alguns segmentos
em paralelo e entregamos em ordem.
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


class LiveSession:
    """Uma live em uma qualidade: formatos de vídeo e áudio (do yt-dlp) e o segmento inicial comum."""

    def __init__(self, video: dict, audio: dict) -> None:
        self.tracks = {"v": video, "a": audio}
        self._lock = threading.Lock()
        self._start = -1
        self._start_at = 0.0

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
                self._start = max(0, head - max(3, math.ceil(BEHIND_S / seconds)))
                self._start_at = time.monotonic()
            return self._start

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
        queue: collections.deque = collections.deque()
        try:
            while True:
                while len(queue) < PARALLEL:
                    queue.append(self._fetch(fmt, seq, stop))
                    seq += 1
                data = queue.popleft().result()
                if data is None:
                    return
                write(data)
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
