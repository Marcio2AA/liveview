"""Carregamento assíncrono de imagens (avatares, capas, emotes, badges) com cache em memória.

Suporta emotes animados (GIF, WebP animado, APNG): além do primeiro quadro usado em
avatares/capas/seletor, ``get_animation(url)`` decodifica todos os quadros e emite
``animationLoaded`` para o chat animar os emotes com ``QImageReader``.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass

import requests
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, Qt, Signal
from PySide6.QtGui import QImage, QImageReader

from .workers import run_async

_IMAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "image/avif,image/webp,image/apng,image/png,image/gif,image/*,*/*;q=0.8",
}

MAX_ANIM_FRAMES = 300       # quadros mantidos por emote animado (subamostra se exceder)
MAX_READ_FRAMES = 2000      # limite absoluto ao ler o arquivo
MAX_ANIM_DIM = 56           # maior dimensão dos quadros em cache (px) para poupar memória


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


def _reader_for(data: bytes) -> tuple[QBuffer, QImageReader]:
    buf = QBuffer()
    buf.setData(QByteArray(data))  # copia os bytes para o buffer interno (sem ponteiro solto)
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf)
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    return buf, reader


def decode_first_frame(data: bytes) -> tuple[QImage, int, bool]:
    """Decodifica só o primeiro quadro e informa (imagem, nº de quadros, animada?)."""
    buf, reader = _reader_for(data)
    try:
        count = reader.imageCount()
        animated = bool(reader.supportsAnimation()) and count > 1
        img = reader.read()
        if img.isNull():
            raise RuntimeError("imagem inválida")
        return img, int(count or 1), animated
    finally:
        buf.close()


def decode_animation_bytes(data: bytes, *, max_frames: int = MAX_ANIM_FRAMES,
                           max_dim: int = MAX_ANIM_DIM) -> Animation | None:
    """Decodifica todos os quadros de um GIF/WebP/APNG (retorna None se for estático)."""
    buf, reader = _reader_for(data)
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
        buf.close()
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
                 max_anim_cache: int = 48, max_raw_bytes: int = 64 * 1024 * 1024) -> None:
        super().__init__(parent)
        self._cache: "OrderedDict[str, object]" = OrderedDict()  # QImage | Animation
        self._raw: "OrderedDict[str, bytes]" = OrderedDict()
        self._raw_bytes = 0
        self._pending: set[str] = set()
        self._pending_anim: set[str] = set()
        self._anim_decoding: set[str] = set()
        self._animated: set[str] = set()
        self._no_anim: set[str] = set()
        self._failed: set[str] = set()
        self._lock = threading.Lock()
        self._max_cache = max_cache
        self._max_anim_cache = max_anim_cache
        self._max_raw_bytes = max_raw_bytes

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
            if url in self._failed:
                return None
            if url not in self._pending:
                self._pending.add(url)
                schedule = True
        if schedule:
            run_async(lambda: self._fetch_first(url), on_done=lambda res, u=url: self._on_first(u, res),
                      on_error=lambda msg, tb, u=url: self._on_error(u))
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
            if url in self._failed or url in self._no_anim:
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
            run_async(lambda: self._fetch_first(url), on_done=lambda res, u=url: self._on_first(u, res),
                      on_error=lambda msg, tb, u=url: self._on_error(u))
        if start_decode:
            self._start_anim_decode(url)
        return None

    # -- download / decodificação (threads) -----------------------------------
    @staticmethod
    def _fetch_first(url: str) -> tuple[QImage, bytes, int, bool]:
        resp = requests.get(url, headers=_IMAGE_HEADERS, timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.content
        img, count, animated = decode_first_frame(data)
        return img, data, count, animated

    def _remember_raw_locked(self, url: str, data: bytes) -> None:
        if url in self._raw:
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

    def _trim_cache_locked(self) -> None:
        while len(self._cache) > self._max_cache:
            self._cache.popitem(last=False)
        anim_keys = [k for k, v in self._cache.items() if isinstance(v, Animation)]
        while len(anim_keys) > self._max_anim_cache:
            old = anim_keys.pop(0)
            self._cache.pop(old, None)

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
                self._cache[url] = img
                self._cache.move_to_end(url)
                self._trim_cache_locked()
            self._remember_raw_locked(url, data)
            if url in self._pending_anim and animated and url not in self._anim_decoding:
                self._anim_decoding.add(url)
                start_decode = True
        self.loaded.emit(url, img)
        if start_decode:
            self._start_anim_decode(url)

    def _start_anim_decode(self, url: str) -> None:
        data = self._get_raw(url)
        if data is None:
            # bytes já foram descartados do cache: baixa de novo em segundo plano
            def fetch():
                resp = requests.get(url, headers=_IMAGE_HEADERS, timeout=15)
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                return resp.content
            run_async(lambda: decode_animation_bytes(fetch()),
                      on_done=lambda anim, u=url: self._on_anim(u, anim),
                      on_error=lambda msg, tb, u=url: self._on_anim_error(u))
            return
        run_async(lambda: decode_animation_bytes(data),
                  on_done=lambda anim, u=url: self._on_anim(u, anim),
                  on_error=lambda msg, tb, u=url: self._on_anim_error(u))

    def _on_anim(self, url: str, anim: Animation | None) -> None:
        with self._lock:
            self._anim_decoding.discard(url)
            self._pending_anim.discard(url)
            if anim is None or len(anim.frames) <= 1:
                self._no_anim.add(url)
                anim = None
            else:
                self._cache[url] = anim
                self._cache.move_to_end(url)
                self._trim_cache_locked()
        if anim is not None:
            self.animationLoaded.emit(url)

    def _on_anim_error(self, url: str) -> None:
        with self._lock:
            self._anim_decoding.discard(url)
            self._pending_anim.discard(url)
            self._no_anim.add(url)

    def _on_error(self, url: str) -> None:
        with self._lock:
            self._pending.discard(url)
            self._pending_anim.discard(url)
            self._anim_decoding.discard(url)
            self._failed.add(url)
