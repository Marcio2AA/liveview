"""Seguir pelo navegador: quando a Kick ou a Twitch só aceita o clique no site, abre o canal lá
e pergunta à plataforma até o clique aparecer (mesma regra da interface atual)."""

from __future__ import annotations

import time

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication

from ..workers import run_async
from ..workspace_base import FOLLOW_POLL_MS, FOLLOW_WAIT_S


def segue(ad, ref: str) -> bool | None:
    """True/False se a pessoa segue o canal; sem resposta direta, confere pela lista."""
    resposta = ad.is_following(ref)
    if resposta is None and ad.id != "youtube":
        alvo = ref.lower()
        return any(alvo in (str(c.get("slug") or "").lower(), str(c.get("login") or "").lower()) for c in ad.get_followed())
    return resposta


class SeguirNoNavegador(QObject):
    confirmado = Signal(str, str, bool)      # plataforma, canal, seguindo

    def __init__(self, pai) -> None:
        super().__init__(pai)
        self._espera: tuple | None = None    # (adaptador, canal, seguir, prazo)
        self._conferindo = False
        self._relogio = QTimer(self)
        self._relogio.setInterval(FOLLOW_POLL_MS)
        self._relogio.timeout.connect(self._confere)
        QGuiApplication.instance().applicationStateChanged.connect(self._voltou)

    def abre(self, ad, ref: str, seguir: bool) -> str:
        """Abre o canal no navegador e devolve o aviso para a pessoa."""
        url = f"https://kick.com/{ref}" if ad.id == "kick" else f"https://www.twitch.tv/{ref}"
        acao = "Seguir" if seguir else "deixar de seguir"
        self._espera = (ad, ref, seguir, time.monotonic() + FOLLOW_WAIT_S)
        self._relogio.start()
        if QDesktopServices.openUrl(QUrl(url)):
            return f"{ad.name} só aceita isso pelo navegador. Abri o canal: clique em {acao} por lá."
        return f"Abra {url} no navegador e clique em {acao}."

    def para(self) -> None:
        self._espera = None
        self._relogio.stop()

    def _voltou(self, estado) -> None:
        if estado == Qt.ApplicationActive and self._espera is not None:
            self._confere()

    def _confere(self) -> None:
        espera = self._espera
        if espera is None or time.monotonic() > espera[3] or not espera[0].account:
            self.para()
            return
        if self._conferindo:
            return
        self._conferindo = True
        ad, ref, seguir, _prazo = espera

        def feito(seguindo) -> None:
            self._conferindo = False
            if self._espera is espera and seguindo == seguir:
                self.para()
                self.confirmado.emit(ad.id, ref, seguir)

        run_async(lambda: segue(ad, ref), on_done=feito, on_error=lambda *_a: setattr(self, "_conferindo", False))
