"""Carregamento assíncrono de imagens (avatares, capas, emotes, badges) com cache em memória."""

from __future__ import annotations

import threading
from collections import OrderedDict

import requests
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .workers import run_async

_IMAGE_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Accept": "image/avif,image/webp,image/apng,image/png,image/*,*/*;q=0.8",
}


class ImageLoader(QObject):
    loaded = Signal(str, QImage)  # url, imagem

    def __init__(self, parent: QObject | None = None, max_cache: int = 800) -> None:
        super().__init__(parent)
        self._cache: "OrderedDict[str, QImage]" = OrderedDict()
        self._pending: set[str] = set()
        self._failed: set[str] = set()
        self._lock = threading.Lock()
        self._max_cache = max_cache

    def get(self, url: str) -> QImage | None:
        """Retorna a imagem do cache ou agenda o download (retorna None enquanto carrega)."""
        if not url or not isinstance(url, str):
            return None
        with self._lock:
            img = self._cache.get(url)
            if img is not None:
                self._cache.move_to_end(url)
                return img
            if url in self._pending or url in self._failed:
                return None
            self._pending.add(url)
        run_async(lambda: self._fetch(url), on_done=lambda img, u=url: self._on_done(u, img),
                  on_error=lambda msg, tb, u=url: self._on_error(u))
        return None

    @staticmethod
    def _fetch(url: str) -> QImage:
        resp = requests.get(url, headers=_IMAGE_HEADERS, timeout=15)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        img = QImage()
        if not img.loadFromData(resp.content):
            raise RuntimeError("imagem inválida")
        return img

    def _on_done(self, url: str, img: QImage) -> None:
        with self._lock:
            self._pending.discard(url)
            self._cache[url] = img
            while len(self._cache) > self._max_cache:
                self._cache.popitem(last=False)
        self.loaded.emit(url, img)

    def _on_error(self, url: str) -> None:
        with self._lock:
            self._pending.discard(url)
            self._failed.add(url)
