"""Escudo do anti-anúncio sobre o vídeo, com as peças da interface atual.

A página não consegue desenhar por cima do vídeo nativo.
"""

from __future__ import annotations

from PySide6.QtCore import QTimer

from ..overlays import AdBlockBadgeManager


class _PorRelogio:
    """A interface atual filtra os eventos do app inteiro; com o QtWebEngine isso derruba o processo."""

    def _init_watch(self, interval_ms: int = 250, *, active_only: bool = True) -> None:
        self._watch_app = None
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.sync)

    def acompanha(self, sim: bool) -> None:
        if sim != self._timer.isActive():
            self._timer.start() if sim else self._timer.stop()
            self.sync()


class Escudo(_PorRelogio, AdBlockBadgeManager):
    pass


class SobreVideo:
    def __init__(self, ponte) -> None:
        self.escudo = Escudo(ponte)

    def acompanha(self, sim: bool) -> None:
        self.escudo.acompanha(sim)

    def encerrar(self) -> None:
        self.escudo.shutdown()
