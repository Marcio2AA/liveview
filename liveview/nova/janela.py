"""Janela da interface nova: a página HTML ocupa tudo e o vídeo fica por cima dela, no retângulo
que a própria página pede. No Linux o vídeo é uma janela nativa do mpv; no Windows e no macOS o
libmpv pinta no próprio widget (`video.py`). Nos dois casos nada da página pode ser desenhado
sobre o vídeo.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QCursor, QGuiApplication
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QWidget

from .. import __version__, config, relatorio
from ..images import ImageLoader
from ..theme import build_qss
from .ponte import Ponte

PAGINA = Path(__file__).resolve().parent / "pagina" / "index.html"
FUNDO = "#0d0b0b"
SOME_BARRA_MS = 2600
TECLAS = {Qt.Key_Space: "espaco", Qt.Key_M: "m", Qt.Key_F: "f", Qt.Key_C: "c", Qt.Key_R: "r", Qt.Key_P: "p", Qt.Key_N: "n", Qt.Key_S: "s", Qt.Key_Escape: "esc",
          Qt.Key_Left: "esquerda", Qt.Key_Right: "direita", Qt.Key_Up: "cima", Qt.Key_Down: "baixo",
          Qt.Key_MediaPlay: "mTocar", Qt.Key_MediaTogglePlayPause: "mTocar", Qt.Key_MediaPause: "mTocar", Qt.Key_MediaNext: "mProxima", Qt.Key_MediaPrevious: "mAnterior",
          Qt.Key_1: "1", Qt.Key_2: "2", Qt.Key_3: "3", Qt.Key_4: "4"}


class Pagina(QWebEnginePage):
    def acceptNavigationRequest(self, url, _tipo, _principal) -> bool:  # noqa: N802
        return url.isLocalFile()   # a ponte dá acesso às contas: só a nossa página entra

    def javaScriptConsoleMessage(self, nivel, msg, linha, _origem) -> None:  # noqa: N802
        if nivel == QWebEnginePage.ErrorMessageLevel and "Error" in msg and "Refused to" not in msg:
            relatorio.registra("Página da interface nova", f"linha {linha}: {msg[:300]}")
        print(f"[LiveView] página, linha {linha}: {msg[:300]}", file=sys.stderr)


class Janela(QWidget):
    def __init__(self, *, startup_channel: str = "") -> None:
        super().__init__()
        self.titulo("")
        self._avisou_problema = False
        cores = self.palette()
        cores.setColor(cores.ColorRole.Window, QColor(FUNDO))
        self.setPalette(cores)
        self.cheia = False
        self.barra_visivel = True
        self.some = bool(config.load_settings().get("controls_autohide"))   # a barra some também em janela
        self._no_player = False
        self._max = False
        self._parado = 0
        self._cursor = QPoint()
        self._quedas = 0
        self._encerrada = False
        self.loader = ImageLoader(self)      # usado pela janela de login
        self.ponte = Ponte(self, startup_channel)
        self._cria_pagina()
        self.ponte.mv.setStyleSheet(build_qss())
        self.ponte.mv.raise_()
        self._barra_ate = 0.0
        self._vigia = QTimer(self)
        self._vigia.setInterval(200)
        self._vigia.timeout.connect(self._mouse)
        self._restaura_geometria()

    def titulo(self, canal: str) -> None:
        self.setWindowTitle(f"{canal} – LiveView {__version__}" if canal else f"LiveView {__version__}")

    def avisa_problema(self) -> None:
        """Chamado quando o app anota uma falha própria (uma vez por uso, para não incomodar)."""
        if not self._avisou_problema:
            self._avisou_problema = True
            self.ponte.aviso("O LiveView encontrou um problema. Clique aqui para relatar.", "bug")

    # ---- página ------------------------------------------------------------------
    def _cria_pagina(self) -> None:
        self._perfil = QWebEngineProfile()             # sem nome = nada gravado em disco
        self._perfil.setHttpCacheMaximumSize(48 * 1024 * 1024)
        self.ui = QWebEngineView(self)
        self._pagina = Pagina(self._perfil, self.ui)
        self._pagina.setBackgroundColor(QColor(FUNDO))
        self._pagina.renderProcessTerminated.connect(self._pagina_caiu)
        self.ui.setPage(self._pagina)
        self.ui.setContextMenuPolicy(Qt.NoContextMenu)
        ajustes = self._pagina.settings()
        ajustes.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)   # miniaturas e emotes
        ajustes.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)     # estilo.css e app.js
        QGuiApplication.instance().applicationStateChanged.connect(self._anima)
        canal = QWebChannel(self._pagina)
        canal.registerObject("ponte", self.ponte.canal)
        self._pagina.setWebChannel(canal)
        self.ui.load(QUrl.fromLocalFile(str(PAGINA)))

    def _anima(self, estado) -> None:
        """Emotes animados param quando o app perde o foco (o Qt 6.7 ainda não oferece isso)."""
        ajustes = self._pagina.settings()
        if hasattr(ajustes, "setImageAnimationPolicy"):
            politica = QWebEngineSettings.ImageAnimationPolicy
            ajustes.setImageAnimationPolicy(politica.Disallow if estado == Qt.ApplicationInactive else politica.Allow)

    def _pagina_caiu(self, situacao, codigo: int) -> None:
        if self._encerrada or situacao == QWebEnginePage.NormalTerminationStatus:
            return
        self._quedas += 1
        relatorio.registra("A página da interface nova caiu", f"código {codigo}")
        print(f"[LiveView] a página caiu (código {codigo}), tentativa {self._quedas}", file=sys.stderr)
        if self._quedas <= 3:
            QTimer.singleShot(500, self.ui.reload)     # o vídeo e o chat continuam no Python

    # ---- geometria ----------------------------------------------------------------
    def _restaura_geometria(self) -> None:
        salvo = config.load_settings()
        g = salvo.get("geometry")
        g = g if isinstance(g, list) and len(g) == 4 and all(isinstance(v, int) for v in g) else None
        tela = (QGuiApplication.screenAt(QPoint(g[0] + g[2] // 2, g[1] + g[3] // 2)) if g else None) or QGuiApplication.primaryScreen()
        area = tela.availableGeometry()
        # em telas com escala alta a área útil pode ser menor que o mínimo: a janela nunca passa dela
        larg, alt = max(480, area.width() - 16), max(360, area.height() - 56)
        self.setMinimumSize(min(900, larg), min(560, alt))
        w, h = (g[2], g[3]) if g else (1480, 900)
        w, h = max(self.minimumWidth(), min(w, larg)), max(self.minimumHeight(), min(h, alt))
        self.resize(w, h)
        if g:
            self.move(max(area.x(), min(g[0], area.right() - w)), max(area.y(), min(g[1], area.bottom() - h)))
        if salvo.get("maximized"):
            self.setWindowState(Qt.WindowMaximized)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        self.ui.setGeometry(self.rect())
        super().resizeEvent(ev)

    # ---- vídeo --------------------------------------------------------------------
    def posiciona_video(self, x, y, w, h, visivel) -> None:
        mv = self.ponte.mv
        if visivel and w > 8 and h > 8:
            mv.setGeometry(round(x), round(y), round(w), round(h))
            if not mv.isVisible():
                mv.show()
                mv.raise_()
            mv.sync_native_video()
        elif mv.isVisible():
            mv.hide()

    def traz_para_frente(self) -> None:
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.raise_()
        self.activateWindow()

    # ---- tela cheia ---------------------------------------------------------------
    def alterna_cheia(self) -> None:
        if self.cheia:
            self.sai_da_cheia()
        elif not self.ponte.mv.is_empty():
            self.cheia, self.barra_visivel, self._parado = True, True, 0
            self._max = self.isMaximized()
            self.showFullScreen()
            self.vigia_barra()
            self.ponte.agenda_estado()

    def sai_da_cheia(self) -> None:
        if not self.cheia:
            return
        self._fim_da_cheia()
        self.showMaximized() if self._max else self.showNormal()

    def _fim_da_cheia(self) -> None:
        self.cheia, self.barra_visivel = False, True
        self.vigia_barra()
        self.ponte.agenda_estado()

    def vigia_barra(self, no_player: bool | None = None) -> None:
        """Acompanha o ponteiro só quando a barra pode sumir: tela cheia, ou a opção ligada com o player aberto."""
        if no_player is not None:
            self._no_player = no_player
        if self.cheia or (self.some and self._no_player):
            if not self._vigia.isActive():
                self._parado = 0
                self._vigia.start()
        else:
            self._vigia.stop()
            if not self.barra_visivel:
                self.barra_visivel = True
                self.ponte.agenda_estado()

    def segura_barra(self, ms: int) -> None:
        """O vídeo cobre a página: um aviso só é visto com a barra aberta."""
        self._barra_ate = max(self._barra_ate, time.monotonic() + max(0, min(20000, ms)) / 1000)
        if not self.barra_visivel:
            self.barra_visivel = True
            self.ponte.agenda_estado()

    def _mouse(self) -> None:
        p = QCursor.pos()
        mexeu = (p - self._cursor).manhattanLength() > 3
        self._cursor = p
        if not self.cheia:           # em janela, mexer no chat ou no topo não traz a barra de volta
            local, mv = self.mapFromGlobal(p), self.ponte.mv
            mexeu = mexeu and mv.x() <= local.x() <= mv.x() + mv.width() and mv.y() <= local.y() <= self.height()
        self._parado = 0 if mexeu else self._parado + self._vigia.interval()
        # com o ponteiro sobre a barra ela não some
        q = self.mapFromGlobal(p)
        na_barra = self.barra_visivel and self.height() - 100 < q.y() <= self.height() and (self.cheia or 0 <= q.x() <= self.ponte.mv.x() + self.ponte.mv.width())
        visivel = na_barra or self._parado < SOME_BARRA_MS or time.monotonic() < self._barra_ate
        if visivel != self.barra_visivel:
            self.barra_visivel = visivel
            self.ponte.agenda_estado()

    def changeEvent(self, ev) -> None:  # noqa: N802
        if ev.type() == QEvent.WindowStateChange and self.cheia and not self.isFullScreen() and not self.isMinimized():
            self._fim_da_cheia()   # o gerenciador de janelas tirou da tela cheia
        super().changeEvent(ev)

    def keyPressEvent(self, ev) -> None:  # noqa: N802
        # o foco está no vídeo: a página decide o que a tecla faz
        nome = TECLAS.get(ev.key())
        if nome and not ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            self.ponte.emite("tecla", nome)
        elif ev.key() == Qt.Key_B and ev.modifiers() & Qt.ControlModifier:
            self.ponte.emite("tecla", "topo")
        else:
            super().keyPressEvent(ev)

    # ---- fim ------------------------------------------------------------------------
    def closeEvent(self, ev) -> None:  # noqa: N802
        g = self.normalGeometry() if self.isMaximized() or self.isFullScreen() else self.geometry()
        config.save_settings({**config.load_settings(), "geometry": [g.x(), g.y(), g.width(), g.height()],
                              "maximized": self._max if self.cheia else self.isMaximized()})
        self.shutdown()
        super().closeEvent(ev)

    def shutdown(self) -> None:
        if self._encerrada:
            return
        self._encerrada = True
        self._vigia.stop()
        self.ponte.encerrar()
        self.loader.close()

    def libera_pagina(self) -> None:
        """Depois do laço de eventos: a página precisa morrer antes do perfil, e os dois antes do app."""
        import shiboken6

        for obj in (self._pagina, self._perfil):
            if shiboken6.isValid(obj):
                shiboken6.delete(obj)
