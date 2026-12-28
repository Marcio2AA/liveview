"""Bloqueio de anúncios da Twitch por proxy HLS local (porte da lógica do TwitchAdSolutions/vaft,
usada também como referência no TeleSpec).

Como funciona:
  * o mpv toca  http://127.0.0.1:<porta>/live/<sessão>.m3u8  — só a playlist passa por aqui; os
    segmentos de vídeo vêm direto da CDN da Twitch;
  * a cada atualização baixamos a media playlist principal (playerType "popout", o mesmo que o
    vaft força);
  * se ela tiver o marcador de anúncio ("stitched"), usamos a playlist de uma sessão reserva
    (playerTypes de reserva, "aquecidas" em segundo plano) que esteja SEM anúncio; se não houver
    reserva limpa, o anúncio é cortado (segmentos que não são `,live` nunca entram);
  * montamos a NOSSA playlist, com numeração própria e PROGRAM-DATE-TIME, para não repetir nem
    pular trechos ao trocar de fonte — o mpv nunca precisa recarregar.

Só é usado na Twitch (lives). Se o proxy falhar, o chamador usa a URL direta como fallback.
"""

from __future__ import annotations

import collections
import random
import re
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import requests

AD_SIGNIFIER = "stitched"
PRIMARY_PLAYER_TYPE = "popout"
BACKUP_PLAYER_TYPES = ("autoplay", "embed", "popout")
BACKUP_TTL = 15.0 * 60.0
BACKUP_WARMUP = 40.0
FRESH_RETRY = 10.0
WINDOW = 12
FIRST_SEGMENT_WAIT = 45.0
PRIMARY_TIMEOUT = (4.0, 9.0)

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def _now() -> float:
    return time.time()


def parse_attributes(line: str) -> dict[str, str]:
    rest = line.split(":", 1)[1] if ":" in line else ""
    out: dict[str, str] = {}
    for m in _ATTR_RE.finditer(rest):
        val = m.group(2).strip()
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            val = val[1:-1]
        out[m.group(1)] = val
    return out


def parse_ts(text: str | None) -> float | None:
    if not text:
        return None
    try:
        s = text.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:  # noqa: BLE001
        return None


def parse_media(text: str, base_url: str = "") -> tuple[float, list[dict]]:
    """Retorna (target_duration, segmentos) de uma media playlist."""
    target = 6.0
    segs: list[dict] = []
    pdt: str | None = None
    map_uri: str | None = None
    extinf: tuple[float, str] | None = None
    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-TARGETDURATION:"):
            v = line.split(":", 1)[1].strip()
            try:
                target = float(v) if v else 6.0
            except ValueError:
                target = 6.0
        elif line.startswith("#EXT-X-PROGRAM-DATE-TIME:"):
            pdt = line.split(":", 1)[1].strip()
        elif line.startswith("#EXT-X-MAP:"):
            attrs = parse_attributes(line)
            uri = attrs.get("URI", "")
            map_uri = _resolve(uri, base_url) if uri else None
        elif line.startswith("#EXTINF:"):
            v = line[len("#EXTINF:"):]
            if "," in v:
                dur_s, title = v.split(",", 1)
            else:
                dur_s, title = v, ""
            try:
                dur = float(dur_s.strip())
            except ValueError:
                dur = 0.0
            extinf = (dur, title)
        elif not line.startswith("#") and extinf is not None:
            duration, title = extinf
            extinf = None
            segs.append({
                "duration": duration, "title": title, "url": _resolve(line, base_url),
                "pdt": pdt, "map": map_uri,
            })
            pdt = None
    return target, segs


def _resolve(url: str, base: str) -> str:
    if not url:
        return url
    if base and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        from urllib.parse import urljoin
        return urljoin(base, url)
    return url


def ad_end_time(text: str) -> float:
    end = 0.0
    for line in (text or "").splitlines():
        if line.startswith("#EXT-X-DATERANGE") and AD_SIGNIFIER in line:
            a = parse_attributes(line)
            start = parse_ts(a.get("START-DATE"))
            try:
                dur = float(a.get("DURATION") or 0.0)
            except ValueError:
                dur = 0.0
            if start:
                end = max(end, start + dur)
    return end


def is_live_segment(title: str) -> bool:
    # o vaft testa ",live" na linha #EXTINF; anúncios têm outro título (ex.: Amazon|...)
    return (title or "").startswith("live")


def _http_get(session: requests.Session, url: str, timeout=PRIMARY_TIMEOUT) -> str | None:
    try:
        r = session.get(url, timeout=timeout)
        if r.status_code == 200:
            return r.text
        return None
    except requests.RequestException:
        return None


def pixels(v: dict) -> int:
    return int(v.get("width") or 0) * int(v.get("height") or 0)


def match_variant(variants: list[dict], want: dict) -> dict | None:
    """Acha no outro master a variante equivalente (mesmo grupo, senão a resolução mais próxima)."""
    wg = str(want.get("group") or "")
    if wg:
        for v in variants:
            if str(v.get("group") or "") == wg:
                return v
    if not want.get("width") and not want.get("height"):
        for v in variants:
            if not v.get("width") and not v.get("height"):
                return v
        return None
    best: tuple[dict, int, float] | None = None
    wp = pixels(want)
    wfps = float(want.get("fps") or 0.0)
    for v in variants:
        if not v.get("width") and not v.get("height"):
            continue
        dp = abs(pixels(v) - wp)
        df = abs(float(v.get("fps") or 0.0) - wfps)
        if best is None or (dp, df) < (best[1], best[2]):
            best = (v, dp, df)
    return best[0] if best else None


class _Backup:
    __slots__ = ("ptype", "url", "created", "quality", "dead")

    def __init__(self, ptype: str, url: str, quality: str) -> None:
        self.ptype = ptype
        self.url = url
        self.created = _now()
        self.quality = quality
        self.dead = False


class _State:
    def __init__(self) -> None:
        self.segments: collections.deque = collections.deque()
        self.next_seq = 0
        self.disc_seq = 0
        self.target = 6.0
        self.last_pdt: float | None = None
        self.seen_urls: collections.deque = collections.deque(maxlen=64)
        self.last_source: str | None = None
        self.last_map: str | None = None
        self.showing_ad = False
        self.ad_mode = ""
        self.ad_ends = 0.0


class StreamSession:
    """Uma live tocando pelo proxy: playlist própria + sessões reserva aquecidas."""

    _ids = 0
    _ids_lock = threading.Lock()

    def __init__(self, proxy: "AdBlockProxy", login: str, variant: dict, fetch_master) -> None:
        with StreamSession._ids_lock:
            StreamSession._ids += 1
            self.id = f"{int(_now() * 1000):x}{StreamSession._ids:x}{random.randrange(16**6):06x}"
        self.proxy = proxy
        self.login = login
        self.variant = dict(variant)
        self.fetch_master = fetch_master
        self._lock = threading.RLock()
        self._closed = threading.Event()
        self._state = _State()
        self._backups: list[_Backup] = []
        self._last_fresh: dict[str, float] = {}
        self._requested_ads: set[str] = set()
        self._last_access = _now()
        self._session = requests.Session()
        self._session.headers.update({
            "User-Agent": UA, "Origin": "https://www.twitch.tv", "Referer": "https://www.twitch.tv/",
        })
        self._warm = threading.Thread(target=self._warm_loop, name=f"adblock-warm-{login}", daemon=True)
        self._warm.start()

    # -- utilidades ------------------------------------------------------------
    def is_closed(self) -> bool:
        return self._closed.is_set()

    def is_blocking_ad(self) -> bool:
        """True enquanto há anúncio sendo desviado/cortado (para o ícone de escudo na UI)."""
        # sem a trava: ela fica presa enquanto a playlist é baixada, e quem pergunta é a interface
        return bool(self._state.showing_ad)

    def _touch(self) -> None:
        self._last_access = _now()

    def _get(self, url: str, timeout=PRIMARY_TIMEOUT) -> str | None:
        return _http_get(self._session, url, timeout=timeout)

    def _spawn_get(self, url: str) -> None:
        def run() -> None:
            try:
                self._session.get(url, timeout=(4.0, 8.0))
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=run, daemon=True).start()

    def _consume_one_ad(self, text: str) -> None:
        """Igual ao vaft: baixa 1 segmento de anúncio por atualização em prerolls."""
        if '"MIDROLL"' in text or '"midroll"' in text:
            return
        _, segs = parse_media(text, self.variant.get("url") or "")
        for s in segs:
            if not is_live_segment(s["title"]):
                if s["url"] not in self._requested_ads:
                    self._requested_ads.add(s["url"])
                    self._spawn_get(s["url"])
                    break

    # -- sessões reserva -------------------------------------------------------
    def _new_backup(self, ptype: str) -> _Backup | None:
        try:
            variants = self.fetch_master(self.login, ptype)
        except Exception:  # noqa: BLE001
            return None
        if not variants:
            return None
        v = match_variant(variants, self.variant)
        if not v or not v.get("url"):
            return None
        label = str(v.get("label") or v.get("name") or ptype).replace(" (fonte)", "").replace(" (source)", "")
        return _Backup(ptype, str(v["url"]), label or ptype)

    def _warm_loop(self) -> None:
        while not self._closed.is_set():
            t = _now()
            for ptype in BACKUP_PLAYER_TYPES:
                if self._closed.is_set():
                    return
                with self._lock:
                    alive = [b for b in self._backups if b.ptype == ptype and not b.dead]
                    newest = max((b.created for b in alive), default=0.0)
                if not alive or t - newest > BACKUP_TTL:
                    nb = self._new_backup(ptype)
                    if nb is not None:
                        with self._lock:
                            self._backups.append(nb)
                # mantém só as reservas úteis (máx. 2 por tipo, descarta as velhas)
                with self._lock:
                    for pt in BACKUP_PLAYER_TYPES:
                        mine = sorted((b for b in self._backups if b.ptype == pt), key=lambda b: b.created, reverse=True)
                        keep = set(id(b) for b in mine[:2])
                        self._backups = [b for b in self._backups if b.ptype != pt or id(b) in keep]
                    snapshot = [b for b in self._backups if not b.dead]
                # mantém as reservas "assistindo" (prerolls avançam e consomem 1 segmento)
                for b in snapshot:
                    if self._closed.is_set():
                        return
                    text = self._get(b.url)
                    if text is None:
                        b.dead = True
                    elif AD_SIGNIFIER in text:
                        self._consume_one_ad(text)
            if self._closed.wait(8.0):
                return
            if _now() - self._last_access > 90.0:
                return  # o mpv parou de pedir: sessão abandonada

    def _backup_playlist(self) -> tuple[str, str, str] | None:
        t = _now()
        for ptype in BACKUP_PLAYER_TYPES:
            with self._lock:
                mine = sorted((b for b in self._backups if b.ptype == ptype and not b.dead), key=lambda b: b.created)
            for b in mine:
                text = self._get(b.url)
                if text is None:
                    b.dead = True
                elif AD_SIGNIFIER not in text:
                    return text, (b.quality or ptype), b.url
            with self._lock:
                last = self._last_fresh.get(ptype, 0.0)
                if t - last < FRESH_RETRY:
                    continue
                self._last_fresh[ptype] = t
            nb = self._new_backup(ptype)
            if nb is None:
                continue
            with self._lock:
                self._backups.append(nb)
            text = self._get(nb.url)
            if text is not None and AD_SIGNIFIER not in text:
                return text, (nb.quality or ptype), nb.url
        return None

    # -- nossa playlist --------------------------------------------------------
    @staticmethod
    def _ingest(st: _State, text: str, source: str, base_url: str) -> None:
        target, segs = parse_media(text, base_url)
        st.target = max(st.target, target)
        for s in segs:
            if not is_live_segment(s.get("title") or ""):
                continue  # segmento de anúncio
            pdt_ts = parse_ts(s.get("pdt"))
            if pdt_ts is not None and st.last_pdt is not None:
                if pdt_ts <= st.last_pdt + 0.25:
                    continue  # já temos esse trecho (de outra fonte)
            elif s["url"] in st.seen_urls:
                continue
            disc = bool(st.next_seq > 0 and (st.last_source != source or s.get("map") != st.last_map))
            st.segments.append({
                "seq": st.next_seq,
                "duration": float(s.get("duration") or 0.0),
                "title": s.get("title") or "",
                "url": s["url"],
                "pdt": s.get("pdt"),
                "map": s.get("map"),
                "discontinuity": disc,
            })
            st.next_seq += 1
            st.seen_urls.append(s["url"])
            if pdt_ts is not None:
                st.last_pdt = pdt_ts
            st.last_source = source
            st.last_map = s.get("map")
        while len(st.segments) > WINDOW:
            popped = st.segments.popleft()
            if popped.get("discontinuity"):
                st.disc_seq += 1

    @staticmethod
    def _render(st: _State) -> str:
        first_seq = st.segments[0]["seq"] if st.segments else st.next_seq
        out = [
            "#EXTM3U",
            "#EXT-X-VERSION:6",
            f"#EXT-X-TARGETDURATION:{int(st.target + 0.999)}",
            f"#EXT-X-MEDIA-SEQUENCE:{first_seq}",
            f"#EXT-X-DISCONTINUITY-SEQUENCE:{st.disc_seq}",
        ]
        cur_map = None
        for i, s in enumerate(st.segments):
            if s["discontinuity"] and i > 0:
                out.append("#EXT-X-DISCONTINUITY")
            m = s.get("map") or ""
            if m and cur_map != m:
                out.append(f'#EXT-X-MAP:URI="{m}"')
                cur_map = m
            p = s.get("pdt") or ""
            if p:
                out.append(f"#EXT-X-PROGRAM-DATE-TIME:{p}")
            out.append(f"#EXTINF:{float(s['duration']):.3f},{s['title']}")
            out.append(str(s["url"]))
        return "\n".join(out) + "\n"

    def _set_ad(self, st: _State, showing: bool, mode: str, ends: float) -> None:
        if showing != st.showing_ad or mode != st.ad_mode or abs(ends - st.ad_ends) > 1.0:
            st.showing_ad = showing
            st.ad_mode = mode
            st.ad_ends = ends

    def _refresh(self, st: _State) -> bool:
        primary_url = str(self.variant.get("url") or "")
        if not primary_url:
            return False
        text = self._get(primary_url)
        if text is None:
            return False
        if AD_SIGNIFIER in text:
            self._consume_one_ad(text)
            res = self._backup_playlist()
            if res is not None:
                backup, quality, backup_url = res
                self._set_ad(st, True, f"live em {quality} durante o anúncio", 0.0)
                self._ingest(st, backup, f"backup-{quality}", backup_url)
            else:
                # o DATERANGE some da playlist no meio do anúncio: guarda o maior fim visto
                ends = max(ad_end_time(text), st.ad_ends if st.showing_ad else 0.0)
                self._set_ad(st, True, "pulando o anúncio", ends)
                self._ingest(st, text, "primary", primary_url)
        else:
            if st.showing_ad:
                self._requested_ads.clear()
            self._set_ad(st, False, "", 0.0)
            self._ingest(st, text, "primary", primary_url)
        return True

    def wait_ready_for(self, timeout: float = FIRST_SEGMENT_WAIT) -> bool:
        """Atualiza até existir o 1º segmento da live (para o mpv não abrir playlist vazia)."""
        deadline = _now() + max(0.0, timeout)
        while not self._closed.is_set():
            with self._lock:
                self._touch()
                ok = self._refresh(self._state)
                if self._state.segments:
                    return True
                if not ok and self._state.next_seq == 0:
                    return False
            if _now() > deadline or self._closed.wait(1.5):
                return False
        return False

    def playlist(self) -> str | None:
        with self._lock:
            self._touch()
            ok = self._refresh(self._state)
            if not ok and not self._state.segments:
                return None
            return self._render(self._state)

    def close(self) -> None:
        self._closed.set()


class _Handler(BaseHTTPRequestHandler):
    proxy: "AdBlockProxy"

    def log_message(self, fmt, *args) -> None:  # noqa: A003
        pass

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        sid = ""
        if path.startswith("/live/"):
            last = path.rsplit("/", 1)[-1]
            sid = last[:-5] if last.endswith(".m3u8") else last
        sess = self.proxy.get(sid) if sid else None
        body = sess.playlist() if sess is not None else None
        if body is None:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/vnd.apple.mpegurl")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


class AdBlockProxy:
    """Servidor HTTP local (127.0.0.1, porta aleatória) que serve as playlists sem anúncio."""

    def __init__(self) -> None:
        self._sessions: dict[str, StreamSession] = {}
        self._lock = threading.Lock()
        handler = type("AdBlockHandler", (_Handler,), {"proxy": self})
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self._server.daemon_threads = True
        self.port = int(self._server.server_address[1])
        self._thread = threading.Thread(target=self._server.serve_forever, name="adblock-http", daemon=True)
        self._thread.start()

    def get(self, sid: str) -> StreamSession | None:
        with self._lock:
            return self._sessions.get(sid)

    def open(self, login: str, variant: dict, fetch_master) -> tuple[str, StreamSession]:
        """Nova sessão para a live `login` na qualidade `variant`; devolve (URL para o mpv, sessão)."""
        sess = StreamSession(self, login, variant, fetch_master)
        with self._lock:
            self._sessions[sess.id] = sess
        return f"http://127.0.0.1:{self.port}/live/{sess.id}.m3u8", sess

    def close(self, url_or_sid: str) -> None:
        sid = str(url_or_sid or "")
        if "/" in sid:
            last = sid.split("?", 1)[0].rsplit("/", 1)[-1]
            sid = last[:-5] if last.endswith(".m3u8") else last
        with self._lock:
            sess = self._sessions.pop(sid, None)
        if sess is not None:
            sess.close()

    def shutdown(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for s in sessions:
            s.close()
        try:
            self._server.shutdown()
            self._server.server_close()
        except Exception:  # noqa: BLE001
            pass


_instance: AdBlockProxy | None = None
_instance_lock = threading.Lock()


def get_proxy() -> AdBlockProxy:
    """Servidor proxy único do processo (iniciado sob demanda)."""
    global _instance
    with _instance_lock:
        if _instance is None:
            _instance = AdBlockProxy()
        return _instance


def shutdown_proxy() -> None:
    global _instance
    with _instance_lock:
        inst = _instance
        _instance = None
    if inst is not None:
        inst.shutdown()
