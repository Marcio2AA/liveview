"""Base dos "browse controllers" de plataforma (Kick, Twitch, YouTube).

Cada plataforma é só um conjunto de páginas de navegação (Em alta/Início, Seguindo/Inscrições,
Assistir mais tarde, Buscar, Canal, Vídeo…). O player (multiview) e o chat são ÚNICOS e
compartilhados entre as três plataformas — ficam em `playerpage.PlayerController`, e as
plataformas se misturam nas telas.

As páginas chamam `self.play_item(...)` / `self.play_request(...)` (que delegam ao player
compartilhado) e continuam enxergando `self.mv` e `self.chat_hub` através do player.
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from .platforms.base import PlatformAdapter, PlaybackPlan, StreamRequest
from .workers import run_async

FOLLOW_POLL_MS = 5000   # intervalo entre conferências depois de abrir o navegador
FOLLOW_WAIT_S = 300.0   # desiste de esperar o clique no navegador depois disso


class PlatformWorkspace(QWidget):
    loginRequested = Signal(str)
    authInvalid = Signal(str, str)
    toastRequested = Signal(str)
    accountChanged = Signal(str)
    pageChanged = Signal(str)
    followedChanged = Signal()

    def __init__(self, adapter: PlatformAdapter, loader, player, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.adapter = adapter
        self.loader = loader
        self.player = player
        self.account: dict | None = adapter.account
        self._pages: dict[str, QWidget] = {}
        self._current_page = ""
        self._pending_follow: tuple[str, bool, float] | None = None  # (canal, seguir?, prazo)
        self._follow_checking = False
        self._follow_timer = QTimer(self)
        self._follow_timer.setInterval(FOLLOW_POLL_MS)
        self._follow_timer.timeout.connect(self._check_pending_follow)
        QGuiApplication.instance().applicationStateChanged.connect(self._on_app_state)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.pages_stack = QStackedWidget()
        self.pages_stack.setStyleSheet("QStackedWidget { background: transparent; }")
        root.addWidget(self.pages_stack)

        self._build_pages()

    # -- compatibilidade: o player/chat agora são globais -------------------------
    @property
    def mv(self):
        return self.player.mv

    @property
    def chat_hub(self):
        return self.player.chat_hub

    # -- páginas (implementado pelas subclasses) --------------------------------
    def _build_pages(self) -> None:  # pragma: no cover
        raise NotImplementedError

    def nav_items(self) -> list[tuple[str, str, str]]:  # pragma: no cover
        """[(chave, rótulo, ícone)] para a barra lateral."""
        raise NotImplementedError

    def default_page(self) -> str:
        items = self.nav_items()
        return items[0][0] if items else ""

    def register_page(self, key: str, widget: QWidget) -> None:
        self._pages[key] = widget
        self.pages_stack.addWidget(widget)

    def has_page(self, key: str) -> bool:
        return key in self._pages

    def show_page(self, key: str) -> None:
        widget = self._pages.get(key)
        if widget is None:
            return
        self.pages_stack.setCurrentWidget(widget)
        self._current_page = key
        self.pageChanged.emit(key)
        hook = getattr(self, f"_on_show_{key}", None)
        if callable(hook):
            hook()

    def current_page(self) -> str:
        return self._current_page

    def search(self, query: str) -> None:
        """Busca a partir do campo da barra lateral (abre a página de resultados)."""
        query = (query or "").strip()
        edit = getattr(self, "search_edit", None)
        if edit is not None:
            edit.setText(query)
        if not query:
            return
        self.show_page("search")
        run = getattr(self, "_run_search", None)
        if callable(run):
            run()

    # -- reprodução (delega ao player compartilhado) --------------------------------
    def play_item(self, item: dict, *, multiview: bool = False) -> None:
        try:
            request = self.adapter.request_from_item(item)
        except Exception as exc:  # noqa: BLE001
            self.toastRequested.emit(f"Não foi possível abrir este item: {exc}")
            return
        self.play_request(request, multiview=multiview)

    def play_request(self, request: StreamRequest, *, multiview: bool = False, slot: int | None = None) -> None:
        self.player.play(request, multiview=multiview, slot=slot)

    # -- seguir pelo navegador (quando a plataforma barra a ação pelo app) ---------------
    def follow_in_browser(self, url: str, channel: str, do_follow: bool) -> None:
        """Abre o canal no navegador para a pessoa seguir por lá; o app confere até aparecer."""
        action = "Seguir" if do_follow else "deixar de seguir"
        if not QDesktopServices.openUrl(QUrl(url)):
            self.toastRequested.emit(f"Abra {url} no navegador e clique em {action}.")
        else:
            self.toastRequested.emit(
                f"{self.adapter.name} só aceita isso pelo navegador. Abri o canal: clique em {action} por lá.")
        self._pending_follow = (channel, do_follow, time.monotonic() + FOLLOW_WAIT_S)
        self._follow_timer.start()

    def _on_app_state(self, state) -> None:
        if state == Qt.ApplicationActive and self._pending_follow is not None:
            self._check_pending_follow()

    def _check_pending_follow(self) -> None:
        """Pergunta à plataforma até o clique dado no navegador aparecer (ou o prazo acabar)."""
        if self._pending_follow is None or time.monotonic() > self._pending_follow[2]:
            self._pending_follow = None
            self._follow_timer.stop()
            return
        if self._follow_checking:
            return
        self._follow_checking = True
        channel = self._pending_follow[0]

        def done(following) -> None:
            self._follow_checking = False
            if following is None:
                self._load_following(force=True)  # sem resposta direta: confere pela lista
            else:
                self._resolve_pending_follow(channel, following)

        def fail(_message: str, _tb: str) -> None:
            self._follow_checking = False
            self._load_following(force=True)

        run_async(lambda: self.adapter.is_following(channel), on_done=done, on_error=fail)

    def _resolve_pending_follow(self, channel: str, following: bool) -> None:
        if self._pending_follow is None or self._pending_follow[:2] != (channel, following):
            return
        self._pending_follow = None
        self._follow_timer.stop()
        self._set_following(channel, following)
        self._load_following(force=True)
        self.followedChanged.emit()
        # a lista da plataforma pode demorar alguns segundos a mais que a consulta do canal
        QTimer.singleShot(8000, self.followedChanged.emit)
        self.toastRequested.emit(f"Agora você segue {channel}." if following else f"Você deixou de seguir {channel}.")

    def _sync_followed_channel(self, followed: set[str]) -> None:
        """Lista de seguidos recarregada: confirma a ação que ficou pendente no navegador."""
        if self._pending_follow is not None:
            channel = self._pending_follow[0]
            self._resolve_pending_follow(channel, channel in followed)

    def _check_open_channel(self) -> None:
        """Acerta o botão Seguir do canal aberto mesmo que ele não esteja na lista carregada."""
        channel = self._open_channel_key()
        if not self.account or not channel:
            return

        def done(following) -> None:
            if following is not None and not self._follow_busy:
                self._set_following(channel, following)

        run_async(lambda: self.adapter.is_following(channel), on_done=done)

    def _set_following(self, channel: str, following: bool) -> None:
        """Registra se o canal é seguido e atualiza o botão (implementado por Kick e Twitch)."""

    def _open_channel_key(self) -> str:
        """Identificador do canal aberto na página Canal."""
        return ""

    # -- hooks do player (chamados pelo MainWindow) -----------------------------------
    def on_player_stream(self, request: StreamRequest, plan: PlaybackPlan) -> None:
        """Uma transmissão desta plataforma começou (ou foi recarregada)."""

    def on_player_selection(self, request: StreamRequest | None) -> None:
        """A tela selecionada do player mudou."""

    # -- conta ------------------------------------------------------------------------
    def set_account_ui(self, account: dict | None) -> None:
        self.account = account if isinstance(account, dict) and account else None
        self._on_account_changed()

    def _on_account_changed(self) -> None:
        """Atualizar páginas que dependem da conta (seguindo, inscrições, etc.)."""

    # -- encerramento ------------------------------------------------------------------
    def shutdown(self) -> None:
        pass
