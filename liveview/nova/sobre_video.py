"""Escudo do anti-anúncio, Gostei e título sobre o vídeo: as mesmas janelas da interface atual.

A página não consegue desenhar por cima do vídeo nativo. No vídeo do canto (navegando) só o escudo aparece.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from ..overlays import AdBlockBadgeManager, MultiviewTitleOverlayManager, YouTubeLikeOverlayManager

MENOR = 400          # o vídeo do canto tem 336 px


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

    def _no_player(self) -> bool:
        return (self.controller.mv.width() >= MENOR
                and QGuiApplication.applicationState() == Qt.ApplicationActive)


class Escudo(_PorRelogio, AdBlockBadgeManager):
    def sync(self) -> None:
        if QApplication.activeModalWidget() is None:
            super().sync()
        else:                                    # senão ele fica por cima da janela de login
            for selo in self._badges.values():
                selo.hide()


class Gostei(_PorRelogio, YouTubeLikeOverlayManager):
    def _hovered_target(self):
        return super()._hovered_target() if self._no_player() else None

    def anota(self, vid: str, gostei: str, curtidas: str | None) -> None:
        """A aba Vídeo já sabe a avaliação: não precisa perguntar de novo ao YouTube."""
        antes = self._states.get(vid) or {}
        self._states[vid] = {"like_status": gostei, "like_count": antes.get("like_count", "") if curtidas is None else curtidas}


class Titulo(_PorRelogio, MultiviewTitleOverlayManager):
    def _hovered_tile(self):
        return super()._hovered_tile() if self._no_player() else None


class SobreVideo:
    def __init__(self, ponte) -> None:
        self.gostei, self.titulo, self.escudo = self.todos = (Gostei(ponte), Titulo(ponte), Escudo(ponte))

    def acompanha(self, sim: bool) -> None:
        for g in self.todos:
            g.acompanha(sim)

    def encerrar(self) -> None:
        for g in self.todos:
            g.shutdown()
