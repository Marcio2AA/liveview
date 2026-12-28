"""Carregamento assíncrono de imagens (avatares, capas, emotes, badges) com cache em memória e em disco.

Suporta emotes animados (GIF, WebP animado, APNG): além do primeiro quadro usado em
avatares/capas/seletor, ``get_animation(url)`` decodifica todos os quadros e emite
``animationLoaded`` para o chat animar os emotes com ``QImageReader``.

O download/decodificação roda num pool dedicado e limitado (para não disputar as
threads das chamadas de API nem saturar a rede na abertura), com deduplicação por URL,
cache em disco com limite de tamanho e miniaturas reduzidas para o tamanho de exibição.
"""

from __future__ import annotations

import hashlib
import math
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import requests
from PySide6.QtCore import QByteArray, QDataStream, QObject, QThreadPool, Qt, Signal
from PySide6.QtGui import QImage, QImageReader
from requests.adapters import HTTPAdapter

from .workers import run_async

_IMAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "image/avif,image/webp,image/apng,image/png,image/gif,image/*,*/*;q=0.8",
}

FALHA_ESPERA_S = 60.0       # imagem que falhou volta a ser pedida depois disto
MAX_ANIM_FRAMES = 300       # quadros mantidos por emote animado (subamostra se exceder)
MAX_READ_FRAMES = 2000      # limite absoluto ao ler o arquivo
MAX_ANIM_DIM = 56           # maior dimensão dos quadros em cache (px) para poupar memória
MAX_IMAGE_DIM = 720         # maior lado da imagem estática guardada (miniaturas de exibição)
MAX_IMAGE_BYTES = 64 * 1024 * 1024      # imagens decodificadas (~90 capas); as que saem voltam do disco
MAX_RAW_BYTES = 16 * 1024 * 1024        # arquivos originais dos emotes animados
MAX_DISK_CACHE_BYTES = 160 * 1024 * 1024
MAX_DISK_ENTRY_BYTES = 20 * 1024 * 1024
DISK_PRUNE_INTERVAL = 10.0


@dataclass
class Animation:
    """Sequência de quadros de um emote animado."""

    frames: list[QImage]
    delays: list[int]  # milissegundos por quadro

    @property
    def total_duration(self) -> int:
        total = sum(self.delays)
        return total if total > 0 else max(1, len(self.frames)) * 100

    def frame_index(self, elapsed_ms: float) -> int:
        if len(self.frames) <= 1:
            return 0
        total = self.total_duration
        t = elapsed_ms % total
        acc = 0
        for idx, delay in enumerate(self.delays):
            acc += delay
            if t < acc:
                return idx
        return len(self.frames) - 1


def _reader_for(data: bytes) -> tuple[QDataStream, QImageReader]:
    """Cria o leitor sobre um buffer interno do Qt; o QDataStream é o dono e deve viver mais que ele.

    Não use um QBuffer criado em Python aqui: seus métodos virtuais pedem o GIL, e o Qt os chama
    segurando o mutex global dos formatos de imagem. Se a interface estiver com o GIL esperando
    esse mesmo mutex (ex.: layout do chat), o aplicativo congela para sempre. O buffer que o
    QDataStream cria é C++ puro e nunca toca no GIL.
    """
    # Só o construtor de um argumento guarda os bytes; com o modo de abertura o Qt guardaria um
    # ponteiro para o QByteArray temporário.
    stream = QDataStream(QByteArray(data))
    reader = QImageReader(stream.device())
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    return stream, reader


def _downscale_first(image: QImage, max_dim: int = MAX_IMAGE_DIM) -> QImage:
    if max_dim > 0 and max(image.width(), image.height()) > max_dim:
        image = image.scaled(max_dim, max_dim, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return image


def decode_first_frame(data: bytes) -> tuple[QImage, int, bool]:
    """Decodifica só o primeiro quadro e informa (imagem, nº de quadros, animada?)."""
    stream, reader = _reader_for(data)
    try:
        count = reader.imageCount()
        animated = bool(reader.supportsAnimation()) and count > 1
        img = reader.read()
        if img.isNull():
            raise RuntimeError("imagem inválida")
        return img, int(count or 1), animated
    finally:
        del reader  # antes do stream, que é o dono do buffer
        del stream


def decode_animation_bytes(data: bytes, *, max_frames: int = MAX_ANIM_FRAMES,
                           max_dim: int = MAX_ANIM_DIM) -> Animation | None:
    """Decodifica todos os quadros de um GIF/WebP/APNG (retorna None se for estático)."""
    stream, reader = _reader_for(data)
    try:
        frames: list[QImage] = []
        delays: list[int] = []
        while len(frames) < MAX_READ_FRAMES:
            img = reader.read()
            if img.isNull():
                break
            if max_dim and max(img.width(), img.height()) > max_dim:
                img = img.scaled(max_dim, max_dim, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            delay = reader.nextImageDelay()
            if delay <= 0:
                delay = 100
            frames.append(img)
            delays.append(max(10, min(int(delay), 1000)))
    finally:
        del reader  # antes do stream, que é o dono do buffer
        del stream
    if len(frames) <= 1:
        return None
    if len(frames) > max_frames:
        step = int(math.ceil(len(frames) / max_frames))
        merged_delays = [sum(delays[i:i + step]) for i in range(0, len(frames), step)]
        frames = frames[::step]
        delays = merged_delays[:len(frames)]
    return Animation(frames=frames, delays=delays)


class ImageLoader(QObject):
    loaded = Signal(str, QImage)       # url, primeiro quadro
    animationLoaded = Signal(str)      # url (animation pronta em get_animation)

    def __init__(self, parent: QObject | None = None, max_cache: int = 800,
                 max_anim_cache: int = 48, max_raw_bytes: int = MAX_RAW_BYTES, *,
                 max_image_bytes: int = MAX_IMAGE_BYTES, disk_cache: bool = True,
                 pool_size: int = 6, disk_dir: str | os.PathLike | None = None) -> None:
        super().__init__(parent)
        self._cache: "OrderedDict[str, object]" = OrderedDict()  # QImage | Animation
        self._sizes: dict[str, int] = {}
        self._cache_bytes = 0
        self._raw: "OrderedDict[str, bytes]" = OrderedDict()
        self._raw_bytes = 0
        self._pending: set[str] = set()
        self._pending_anim: set[str] = set()
        self._anim_decoding: set[str] = set()
        self._animated: set[str] = set()
        self._no_anim: set[str] = set()
        self._failed: dict[str, float] = {}         # url -> quando falhou
        self._lock = threading.Lock()
        self._disk_lock = threading.Lock()
        self._max_cache = max(1, int(max_cache))
        self._max_anim_cache = max(1, int(max_anim_cache))
        self._max_raw_bytes = max(0, int(max_raw_bytes))
        self._max_image_bytes = max(1, int(max_image_bytes))
        self._disk_cache = bool(disk_cache)
        self._disk_dir_override = os.fspath(disk_dir) if disk_dir is not None else None
        self._disk_dir_cache: str | None = None
        self._last_prune = 0.0
        self._closed = False

        # Sessão HTTP própria com pool de conexões (menos TLS handshakes e sem cookie jar).
        self._session = requests.Session()
        self._session.headers.update(_IMAGE_HEADERS)
        pool = HTTPAdapter(pool_connections=8, pool_maxsize=max(8, int(pool_size) * 2))
        self._session.mount("https://", pool)
        self._session.mount("http://", pool)

        # Pool dedicado: avatares/capas não competem com chamadas de API nem abrem threads demais.
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(1, int(pool_size)))
        self._pool.setExpiryTimeout(15000)

    # -- API -----------------------------------------------------------------
    def get(self, url: str) -> QImage | None:
        """Retorna a imagem do cache ou agenda o download (retorna None enquanto carrega)."""
        if not url or not isinstance(url, str):
            return None
        schedule = False
        with self._lock:
            item = self._cache.get(url)
            if item is not None:
                self._cache.move_to_end(url)
                if isinstance(item, Animation):
                    return item.frames[0] if item.frames else None
                return item
            if self._falhou_ha_pouco(url):
                return None
            if url not in self._pending:
                self._pending.add(url)
                schedule = True
        if schedule:
            self._submit(lambda: self._fetch_first(url),
                         on_done=lambda res, u=url: self._on_first(u, res),
                         on_error=lambda msg, tb, u=url: self._on_error(u), priority=2)
        return None

    def get_animation(self, url: str) -> Animation | None:
        """Retorna a animação pronta ou agenda a decodificação (None enquanto carrega)."""
        if not url or not isinstance(url, str):
            return None
        start_decode = False
        schedule_load = False
        with self._lock:
            item = self._cache.get(url)
            if isinstance(item, Animation):
                self._cache.move_to_end(url)
                return item
            if self._falhou_ha_pouco(url) or url in self._no_anim:
                self._pending_anim.discard(url)
                return None
            self._pending_anim.add(url)
            if item is not None:  # primeiro quadro já em cache
                if url in self._animated and url not in self._anim_decoding:
                    self._anim_decoding.add(url)
                    start_decode = True
                elif url not in self._animated and url not in self._pending:
                    self._no_anim.add(url)
                    self._pending_anim.discard(url)
            elif url not in self._pending:
                self._pending.add(url)
                schedule_load = True
        if schedule_load:
            self._submit(lambda: self._fetch_first(url),
                         on_done=lambda res, u=url: self._on_first(u, res),
                         on_error=lambda msg, tb, u=url: self._on_error(u), priority=1)
        if start_decode:
            self._start_anim_decode(url)
        return None

    def close(self) -> None:
        """Encerra a sessão HTTP e o pool dedicado (chamado ao fechar a janela)."""
        if self._closed:
            return
        self._closed = True
        try:
            self._pool.clear()
            self._pool.waitForDone(600)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._session.close()
        except Exception:  # noqa: BLE001
            pass

    shutdown = close

    # -- cache em disco -------------------------------------------------------
    def _disk_dir(self) -> str | None:
        if not self._disk_cache or self._closed:
            return None
        if self._disk_dir_override is not None:
            path = self._disk_dir_override
        else:
            if self._disk_dir_cache is None:
                try:
                    from .config import cache_dir

                    self._disk_dir_cache = str(cache_dir() / "images")
                except Exception:  # noqa: BLE001
                    self._disk_dir_cache = ""
            path = self._disk_dir_cache
        if not path:
            return None
        return path

    def _disk_path(self, url: str) -> str | None:
        base = self._disk_dir()
        if not base:
            return None
        digest = hashlib.sha256(url.encode("utf-8", "surrogatepass")).hexdigest()
        return os.path.join(base, digest + ".img")

    def _disk_read(self, url: str) -> bytes | None:
        path = self._disk_path(url)
        if not path:
            return None
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            if not data:
                return None
            now = time.time()
            try:
                os.utime(path, (now, now))
            except OSError:
                pass
            return data
        except OSError:
            return None

    def _disk_delete(self, url: str) -> None:
        path = self._disk_path(url)
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass

    def _disk_write(self, url: str, data: bytes) -> None:
        if not data or len(data) > MAX_DISK_ENTRY_BYTES:
            return
        path = self._disk_path(url)
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, path)
        except OSError:
            try:
                os.unlink(tmp)
            except Exception:  # noqa: BLE001
                pass
            return
        now = time.time()
        if now - self._last_prune < DISK_PRUNE_INTERVAL:
            return
        with self._disk_lock:
            if now - self._last_prune < DISK_PRUNE_INTERVAL:
                return
            self._last_prune = now
            self._prune_disk(now)

    def _prune_disk(self, now: float | None = None) -> None:
        base = self._disk_dir()
        if not base:
            return
        try:
            entries = []
            total = 0
            with os.scandir(base) as it:
                for entry in it:
                    if not entry.name.endswith(".img") or not entry.is_file(follow_symlinks=False):
                        continue
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    entries.append((st.st_mtime, st.st_size, entry.path))
                    total += st.st_size
            if total <= MAX_DISK_CACHE_BYTES:
                return
            entries.sort(key=lambda e: e[0])
            for mtime, size, path in entries:
                if total <= MAX_DISK_CACHE_BYTES:
                    break
                # não apaga o que acabou de ser gravado
                if now is not None and now - mtime < 2.0:
                    continue
                try:
                    os.unlink(path)
                    total -= size
                except OSError:
                    pass
        except OSError:
            pass

    # -- download / decodificação (threads) -----------------------------------
    def _submit(self, fn, *, on_done=None, on_error=None, priority: int = 0) -> None:
        if self._closed:
            return
        run_async(fn, on_done=on_done, on_error=on_error, pool=self._pool, priority=priority)

    def _download_bytes(self, url: str) -> bytes:
        data = self._disk_read(url)
        if data is not None:
            return data
        resp = self._session.get(url, timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.content
        if not data:
            raise RuntimeError("imagem vazia")
        return data

    def _fetch_first(self, url: str) -> tuple[QImage, bytes, int, bool]:
        # 1) tenta o cache em disco; se estiver corrompido, descarta e baixa de novo
        data = self._disk_read(url)
        if data is not None:
            try:
                img, count, animated = decode_first_frame(data)
                img = _downscale_first(img)
                return img, data, count, animated
            except Exception:  # noqa: BLE001
                self._disk_delete(url)
        resp = self._session.get(url, timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.content
        if not data:
            raise RuntimeError("imagem vazia")
        img, count, animated = decode_first_frame(data)
        img = _downscale_first(img)
        self._disk_write(url, data)
        return img, data, count, animated

    def _remember_raw_locked(self, url: str, data: bytes) -> None:
        if self._max_raw_bytes <= 0 or len(data) > self._max_raw_bytes:
            return
        if url in self._raw:
            self._raw.move_to_end(url)
            return
        self._raw[url] = data
        self._raw_bytes += len(data)
        while self._raw_bytes > self._max_raw_bytes and len(self._raw) > 1:
            old_url, old_data = next(iter(self._raw.items()))
            if old_url in self._pending_anim or old_url in self._anim_decoding:
                # não descarta um arquivo que ainda vai virar animação
                moved = self._raw.pop(old_url)
                self._raw[old_url] = moved
                if all(k in self._pending_anim or k in self._anim_decoding for k in self._raw):
                    break
                continue
            self._raw.pop(old_url, None)
            self._raw_bytes -= len(old_data)

    def _get_raw(self, url: str) -> bytes | None:
        with self._lock:
            data = self._raw.get(url)
            if data is not None:
                self._raw.move_to_end(url)
            return data

    @staticmethod
    def _entry_bytes(item) -> int:
        try:
            if isinstance(item, Animation):
                return sum(f.sizeInBytes() for f in item.frames)
            return int(item.sizeInBytes())
        except Exception:  # noqa: BLE001
            try:
                if isinstance(item, Animation):
                    return sum(f.width() * f.height() * 4 for f in item.frames)
                return item.width() * item.height() * 4
            except Exception:  # noqa: BLE001
                return 0

    def _put_cache_locked(self, url: str, item) -> None:
        old = self._cache.pop(url, None)
        if old is not None:
            self._cache_bytes -= self._sizes.pop(url, 0)
        self._cache[url] = item
        size = self._entry_bytes(item)
        self._sizes[url] = size
        self._cache_bytes += size
        self._trim_cache_locked()

    def _trim_cache_locked(self) -> None:
        while len(self._cache) > self._max_cache:
            self._pop_oldest_locked()
        anim_keys = [k for k, v in self._cache.items() if isinstance(v, Animation)]
        while len(anim_keys) > self._max_anim_cache:
            old = anim_keys.pop(0)
            self._drop_key_locked(old)
        while self._cache_bytes > self._max_image_bytes and len(self._cache) > 1:
            self._pop_oldest_locked()

    def _pop_oldest_locked(self) -> None:
        old_url, _ = self._cache.popitem(last=False)
        self._cache_bytes -= self._sizes.pop(old_url, 0)

    def _drop_key_locked(self, url: str) -> None:
        if url in self._cache:
            self._cache.pop(url, None)
            self._cache_bytes -= self._sizes.pop(url, 0)

    def _on_first(self, url: str, result) -> None:
        img, data, count, animated = result
        start_decode = False
        with self._lock:
            self._pending.discard(url)
            if animated:
                self._animated.add(url)
            else:
                self._no_anim.add(url)
                self._pending_anim.discard(url)
            if not isinstance(self._cache.get(url), Animation):
                self._put_cache_locked(url, img)
            if animated:
                # só arquivos animados precisam dos bytes originais para decodificar quadros
                self._remember_raw_locked(url, data)
            if url in self._pending_anim and animated and url not in self._anim_decoding:
                self._anim_decoding.add(url)
                start_decode = True
            elif not animated:
                self._pending_anim.discard(url)
        if not self._closed:
            self.loaded.emit(url, img)
        if start_decode:
            self._start_anim_decode(url)

    def _start_anim_decode(self, url: str) -> None:
        data = self._get_raw(url)
        if data is None:
            # bytes já foram descartados do cache: relê do disco ou baixa em segundo plano
            self._submit(lambda: decode_animation_bytes(self._download_bytes(url)),
                         on_done=lambda anim, u=url: self._on_anim(u, anim),
                         on_error=lambda msg, tb, u=url: self._on_anim_error(u), priority=-1)
            return
        self._submit(lambda: decode_animation_bytes(data),
                     on_done=lambda anim, u=url: self._on_anim(u, anim),
                     on_error=lambda msg, tb, u=url: self._on_anim_error(u), priority=-1)

    def _on_anim(self, url: str, anim: Animation | None) -> None:
        with self._lock:
            self._anim_decoding.discard(url)
            self._pending_anim.discard(url)
            if anim is None or len(anim.frames) <= 1:
                self._no_anim.add(url)
                anim = None
            else:
                self._put_cache_locked(url, anim)
        if anim is not None and not self._closed:
            self.animationLoaded.emit(url)

    def _on_anim_error(self, url: str) -> None:
        with self._lock:
            self._anim_decoding.discard(url)
            self._pending_anim.discard(url)
            self._no_anim.add(url)

    def _falhou_ha_pouco(self, url: str) -> bool:
        quando = self._failed.get(url)
        return quando is not None and time.monotonic() - quando < FALHA_ESPERA_S

    def _on_error(self, url: str) -> None:
        with self._lock:
            self._pending.discard(url)
            self._pending_anim.discard(url)
            self._anim_decoding.discard(url)
            self._failed[url] = time.monotonic()
