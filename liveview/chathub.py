"""ChatHub: vários chats ao mesmo tempo (um por tela do multiview), com abas selecionáveis.

- Cada tela ocupada por uma live com chat ganha uma aba (ex.: “KICK · gabepeixe”).
- Clicar na aba (ou selecionar a tela no multiview) mostra o chat correspondente.
- Quando a live termina, a aba/chat é removida (`close_chat`).
"""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .chat import ChatPanel
from .icons import icon

PLATFORM_COLORS = {"kick": "#53fc18", "twitch": "#9146ff", "youtube": "#ff0033"}
PLATFORM_NAMES = {"kick": "KICK", "twitch": "TWITCH", "youtube": "YOUTUBE"}


class _ChatTab(QFrame):
    clicked = Signal(int)
    closeClicked = Signal(int)

    def __init__(self, slot: int, platform: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slot = slot
        self._full_text = str(text or "")
        self._display_text = self._full_text
        parts = self._full_text.split(" · ", 1)
        if len(parts) == 2 and parts[0] in ("KICK", "TWITCH", "YOUTUBE"):
            self._display_text = parts[1]
        self.setObjectName("chatTab")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumWidth(0)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setToolTip(self._full_text)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 3, 2, 3)
        lay.setSpacing(3)
        color = PLATFORM_COLORS.get(platform, "#9aa4b2")
        dot = QLabel("●")
        dot.setFixedWidth(9)
        dot.setStyleSheet(f"color: {color}; font-size: 8px;")
        lay.addWidget(dot)
        self.label_btn = QPushButton(self._display_text)
        self.label_btn.setFlat(True)
        self.label_btn.setCursor(Qt.PointingHandCursor)
        self.label_btn.setMinimumWidth(0)
        self.label_btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.label_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; margin: 0px;"
            " font-size: 11px; font-weight: 700; color: #adadb8; text-align: left; }"
        )
        self.label_btn.clicked.connect(lambda: self.clicked.emit(self.slot))
        lay.addWidget(self.label_btn, 1)
        self.close_btn = QPushButton()
        self.close_btn.setObjectName("iconBtn")
        self.close_btn.setIcon(icon("close", "#9a9aa5", 11))
        self.close_btn.setIconSize(QSize(11, 11))
        self.close_btn.setFixedSize(18, 18)
        self.close_btn.setToolTip("Fechar este chat (a tela continua tocando)")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(lambda: self.closeClicked.emit(self.slot))
        lay.addWidget(self.close_btn)

    def _update_label(self) -> None:
        avail = max(16, self.label_btn.width() - 2)
        elided = self.label_btn.fontMetrics().elidedText(self._display_text, Qt.ElideRight, avail)
        if self.label_btn.text() != elided:
            self.label_btn.setText(elided)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_label()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._update_label()

    def set_active(self, active: bool) -> None:
        self.setObjectName("chatTabActive" if active else "chatTab")
        self.label_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; margin: 0px;"
            " font-size: 11px; font-weight: 700; color: " + ("#ffffff" if active else "#adadb8") + "; text-align: left; }"
        )
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()
        self._update_label()


class ChatHub(QFrame):
    """Abas de chat + pilha de `ChatPanel` (um por tela do multiview)."""

    loginRequested = Signal(str)          # plataforma
    authInvalid = Signal(str, str)        # plataforma, mensagem
    chatEnded = Signal(int, str)          # slot, motivo (live encerrou)
    chatClosedByUser = Signal(int)        # slot, usuário fechou a aba
    streamEvent = Signal(str, object)     # repassa eventos de stream do painel atual

    def __init__(self, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatHub")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.loader = loader
        self.panels: dict[int, ChatPanel] = {}
        self.tabs: dict[int, _ChatTab] = {}
        self._current: int | None = None
        self._titles: dict[int, str] = {}
        self._platforms: dict[int, str] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # barra de abas
        self.tabs_bar = QFrame()
        self.tabs_bar.setObjectName("chatTabsBar")
        self.tabs_bar.setAttribute(Qt.WA_StyledBackground, True)
        tb = QHBoxLayout(self.tabs_bar)
        tb.setContentsMargins(6, 5, 6, 5)
        tb.setSpacing(4)
        self.tabs_layout = tb
        self.tabs_hint = QLabel("")
        self.tabs_hint.setObjectName("mutedSmall")
        self.tabs_hint.setVisible(False)
        root.addWidget(self.tabs_bar)

        # páginas
        self.stack = QStackedWidget()
        self.stack.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        root.addWidget(self.stack, 1)

        self.empty_page = QWidget()
        ep = QVBoxLayout(self.empty_page)
        ep.setContentsMargins(18, 18, 18, 18)
        ep.addStretch(1)
        t = QLabel("Nenhum chat aberto")
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size: 14px; font-weight: 700; color: #adadb8;")
        ep.addWidget(t)
        s = QLabel("Abra uma live (Kick, Twitch ou YouTube) para acompanhar o chat ou um vídeo do YouTube para ver e postar comentários.")
        s.setAlignment(Qt.AlignCenter)
        s.setWordWrap(True)
        s.setObjectName("muted")
        ep.addWidget(s)
        ep.addStretch(1)
        self.stack.addWidget(self.empty_page)
        self.setVisible(False)

    # -- consultas -----------------------------------------------------------
    def has_chats(self) -> bool:
        return bool(self.panels)

    def current_panel(self) -> ChatPanel | None:
        if self._current is None:
            return None
        return self.panels.get(self._current)

    def panel_for(self, slot: int) -> ChatPanel | None:
        return self.panels.get(slot)

    # -- abrir / fechar ------------------------------------------------------
    def open_chat(self, slot: int, adapter, channel: dict, account: dict | None, *, label: str, platform: str,
                  select: bool = True) -> ChatPanel:
        """Cria (ou substitui) o chat da tela `slot`. Seleciona-o se `select` ou se não houver chat ativo."""
        if slot in self.panels:
            self.close_chat(slot, emit=False)
        panel = ChatPanel(self.loader, self)
        panel.loginRequested.connect(lambda p=platform: self.loginRequested.emit(p))
        panel.authInvalid.connect(lambda msg, p=platform: self.authInvalid.emit(p, msg))
        panel.chatEnded.connect(lambda reason, s=slot: self._on_panel_chat_ended(s, reason))
        panel.streamEvent.connect(self._on_panel_stream_event)
        self.panels[slot] = panel
        self._platforms[slot] = platform
        self._titles[slot] = label
        self.stack.addWidget(panel)

        tab = _ChatTab(slot, platform, label, self.tabs_bar)
        tab.clicked.connect(self.select_slot)
        tab.closeClicked.connect(self._on_tab_close)
        self.tabs[slot] = tab
        # abas dividem a largura disponível igualmente (o rótulo é elidido se faltar espaço)
        self.tabs_layout.addWidget(tab, 1)
        QTimer.singleShot(0, tab._update_label)

        try:
            panel.open(adapter, channel, account)
        except Exception:  # noqa: BLE001
            pass
        self.setVisible(True)
        if select or self._current is None or self._current not in self.panels:
            self.select_slot(slot)
        self._update_tabs_bar()
        return panel

    def close_chat(self, slot: int, *, emit: bool = False) -> None:
        panel = self.panels.pop(slot, None)
        tab = self.tabs.pop(slot, None)
        self._titles.pop(slot, None)
        self._platforms.pop(slot, None)
        if tab is not None:
            self.tabs_layout.removeWidget(tab)
            tab.setParent(None)
            tab.deleteLater()
        if panel is not None:
            try:
                panel.loginRequested.disconnect()
                panel.authInvalid.disconnect()
                panel.chatEnded.disconnect()
                panel.streamEvent.disconnect()
            except Exception:  # noqa: BLE001
                pass
            try:
                panel.shutdown()
            except Exception:  # noqa: BLE001
                pass
            self.stack.removeWidget(panel)
            panel.setParent(None)
            panel.deleteLater()
        if self._current == slot:
            self._current = None
            remaining = sorted(self.panels.keys())
            if remaining:
                self.select_slot(remaining[0])
            else:
                self.stack.setCurrentWidget(self.empty_page)
                self.setVisible(False)
        self._update_tabs_bar()
        if emit:
            self.chatClosedByUser.emit(slot)

    def close_all(self) -> None:
        for slot in list(self.panels.keys()):
            self.close_chat(slot)
        self._current = None
        self.setVisible(False)

    def _on_tab_close(self, slot: int) -> None:
        self.close_chat(slot, emit=True)

    def _on_panel_chat_ended(self, slot: int, reason: str) -> None:
        self.chatEnded.emit(slot, reason)

    def _on_panel_stream_event(self, kind: str, payload) -> None:
        # identifica o slot do painel que emitiu
        panel = self.sender()
        slot = None
        for s, p in self.panels.items():
            if p is panel:
                slot = s
                break
        if kind == "offline" and slot is not None:
            self.chatEnded.emit(slot, "A live terminou.")
            return
        self.streamEvent.emit(kind, payload)

    # -- seleção -------------------------------------------------------------
    def select_slot(self, slot: int) -> None:
        panel = self.panels.get(slot)
        if panel is None:
            return
        self._current = slot
        self.stack.setCurrentWidget(panel)
        for s, tab in self.tabs.items():
            tab.set_active(s == slot)
        self._update_tabs_bar()

    # redesenha as abas conforme o painel ativo e a contagem (sem mostrar o painel: ele pode ter
    # sido ocultado pelo usuário, e quem controla isso é o PlayerController)
    def _update_tabs_bar(self) -> None:
        if self._current is not None and self._current in self.tabs:
            tab = self.tabs[self._current]
            color = PLATFORM_COLORS.get(self._platforms.get(self._current, ""), "#adadb8")
            tab.setStyleSheet(
                f"#chatTabActive {{ border-bottom: 2px solid {color}; background: #26262c;"
                " border-top-left-radius: 6px; border-top-right-radius: 6px; }"
            )
        for s, tab in self.tabs.items():
            if s != self._current:
                tab.setStyleSheet(
                    "#chatTab { background: transparent; border-bottom: 2px solid transparent; }"
                )
        self.tabs_hint.setText("")
        for tab in self.tabs.values():
            tab._update_label()

    # -- conta ---------------------------------------------------------------
    def set_account(self, account: dict | None, *, platform: str | None = None) -> None:
        for slot, panel in self.panels.items():
            if platform is not None and self._platforms.get(slot) != platform:
                continue
            try:
                panel.set_account(account)
            except Exception:  # noqa: BLE001
                pass
