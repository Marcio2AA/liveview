"""Painel de chat ao vivo genérico (Kick, Twitch, YouTube): histórico, tempo real,
renderização completa, emotes e envio sem limite.

O `ChatPanel` não conhece nenhuma plataforma: ele conversa com um `ChatAdapter`
(veja `platforms/base.py`), que traduz mensagens/eventos e implementa o envio.
- Mensagens são renderizadas em widgets QTextBrowser próprios (uma por mensagem), com
  quebra automática de linha, emotes como imagem, badges, cores de usuário, links e respostas.
- Texto nunca é truncado na exibição.
- O compositor aceita texto ilimitado; ao enviar, mensagens maiores que o limite da
  plataforma são divididas automaticamente em partes e enviadas em sequência.
"""

from __future__ import annotations

import html
import math
import re
import time
import uuid
from collections import OrderedDict, deque
from datetime import datetime, timezone

from PySide6.QtCore import QEvent, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPalette, QTextDocument
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .chat_utils import (
    body_from_parts,
    message_ref_of,
    parse_resource_url,
    plan_chunks,
    render_content_html,
    render_message_html,
    render_notice_html,
    split_message,
)
from .emote_providers import ExternalEmote, ExternalEmoteSet
from .emotes import EmotesPanel
from .icons import icon
from .theme import ACCENT_TEXT
from .poll_widget import PollCard
from .polls import poll_key
from .util import ellipsis

MAX_MESSAGES = 400
HIDDEN_MAX_MESSAGES = 80   # chat em segundo plano: guarda só o suficiente para retomar
SEND_GAP_MS = 650      # intervalo entre partes de uma mensagem longa
SEND_TIMEOUT_MS = 60000
SLOW_SEND_MS = 3000    # após isso, mostra "enviando…" (o envio segue; o eco confirma)

_SRC_RE = re.compile(r'src="((?:emote|badge)://[^"]+)"')

_STATUS_COLORS = {
    "connected": ("#00c48c", "#8fce74"),
    "connecting": ("#ff9a1f", "#cfa14c"),
    "reconnecting": ("#ff9a1f", "#cfa14c"),
    "offline": ("#9a9aa5", "#9a9aa5"),
}


# ---------------------------------------------------------------------------
# Widget de mensagem
# ---------------------------------------------------------------------------

class _ViewAnimation:
    """Estado de animação de um recurso de imagem dentro de uma mensagem."""

    __slots__ = ("real_url", "animation", "res_urls", "start_ms", "frame_idx")

    def __init__(self, real_url: str, animation, res_urls: list[str], start_ms: float) -> None:
        self.real_url = real_url
        self.animation = animation
        self.res_urls = res_urls
        self.start_ms = start_ms
        self.frame_idx = -1


class MessageView(QTextBrowser):
    """Uma mensagem (ou aviso) com altura ajustada ao conteúdo e imagens assíncronas."""

    def __init__(self, loader, parent: QWidget | None = None, *, selectable: bool = True) -> None:
        super().__init__(parent)
        self.loader = loader
        self._html = ""
        self._urls: set[str] = set()
        self._res_by_real: dict[str, set[str]] = {}
        self._anims: dict[str, _ViewAnimation] = {}
        self._last_width = -1
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setOpenExternalLinks(False)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._on_anchor)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(1)
        self.setObjectName("messageView")
        try:
            pal = self.palette()
            pal.setColor(QPalette.Base, Qt.transparent)
            pal.setColor(QPalette.Window, Qt.transparent)
            self.setPalette(pal)
        except Exception:  # noqa: BLE001
            pass
        self.setAutoFillBackground(False)
        self.viewport().setAutoFillBackground(False)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        try:
            self.document().setDocumentMargin(0)
        except Exception:  # noqa: BLE001
            pass
        if selectable:
            self.setTextInteractionFlags(Qt.TextBrowserInteraction | Qt.TextSelectableByMouse)

    def _on_anchor(self, url: QUrl) -> None:
        s = url.toString()
        if s.startswith("http://") or s.startswith("https://"):
            QDesktopServices.openUrl(url)

    # -- carga de imagens (emotes/badges) ---------------------------------
    def loadResource(self, rtype: int, url: QUrl):  # noqa: N802
        try:
            if rtype != QTextDocument.ImageResource:
                return None
            parsed = parse_resource_url(url.toString())
            if parsed is None:
                return None
            _, real_url = parsed
            anim = self._anims.get(real_url)
            if anim is not None:
                frames = anim.animation.frames
                idx = anim.frame_idx if 0 <= anim.frame_idx < len(frames) else 0
                return frames[idx]
            if self.loader is None:
                return None
            img = self.loader.get(real_url)
            if img is not None and not img.isNull():
                return img
        except Exception:  # noqa: BLE001
            return None
        return None

    @property
    def resource_urls(self) -> set[str]:
        return self._urls

    @property
    def real_urls(self) -> set[str]:
        return set(self._res_by_real)

    @property
    def has_animations(self) -> bool:
        return bool(self._anims)

    def attach_animation(self, real_url: str, animation) -> bool:
        """Registra a animação de um recurso (mantém o início se já existia)."""
        res_urls = sorted(self._res_by_real.get(real_url) or ())
        if not res_urls or animation is None or len(animation.frames) <= 1:
            return False
        now = time.monotonic() * 1000.0
        existing = self._anims.get(real_url)
        start = existing.start_ms if existing is not None else now
        self._anims[real_url] = _ViewAnimation(real_url, animation, res_urls, start)
        return True

    def tick_animations(self, now_ms: float) -> bool:
        """Avança os quadros; atualiza o documento só quando algum quadro mudou."""
        if not self._anims:
            return False
        changed = False
        for anim in self._anims.values():
            idx = anim.animation.frame_index(now_ms - anim.start_ms)
            if idx == anim.frame_idx:
                continue
            anim.frame_idx = idx
            frame = anim.animation.frames[idx]
            for res_url in anim.res_urls:
                self.document().addResource(QTextDocument.ImageResource, QUrl(res_url), frame)
            changed = True
        if changed:
            doc = self.document()
            doc.markContentsDirty(0, doc.characterCount())
            self.viewport().update()
        return changed

    def _wrapper(self) -> str:
        return (
            '<div style="font-size: 13px; color: #efeff1; margin: 0px;">'
            f"{self._html}</div>"
        )

    def set_html(self, html_text: str) -> None:
        self._html = html_text or ""
        self._last_width = -1
        self._collect_urls()
        self.setHtml(self._wrapper())
        self._relayout()

    def update_image_resource(self, real_url: str, image: QImage) -> bool:
        """Atualiza no documento só os recursos da imagem que chegou (sem reparsear o HTML)."""
        res_urls = self._res_by_real.get(real_url)
        if not res_urls or image is None or image.isNull():
            return False
        doc = self.document()
        for res_url in res_urls:
            doc.addResource(QTextDocument.ImageResource, QUrl(res_url), image)
        self._last_width = -1
        doc.markContentsDirty(0, doc.characterCount())
        self._relayout()
        self.viewport().update()
        return True

    def refresh_html(self) -> None:
        """Re-renderiza o mesmo HTML para carregar imagens que chegaram do cache/rede."""
        if not self._html:
            return
        cursor_pos = self.textCursor().position()
        self.blockSignals(True)
        self.setHtml(self._wrapper())
        self.blockSignals(False)
        cursor = self.textCursor()
        cursor.setPosition(min(cursor_pos, max(0, self.document().characterCount() - 1)))
        self._relayout()

    def _collect_urls(self) -> None:
        urls = set(_SRC_RE.findall(self._html))
        self._urls = urls
        self._res_by_real = {}
        for u in urls:
            parsed = parse_resource_url(u)
            if parsed is None:
                continue
            real_url = parsed[1]
            self._res_by_real.setdefault(real_url, set()).add(u)
            if self.loader is None:
                continue
            self.loader.get(real_url)
            get_anim = getattr(self.loader, "get_animation", None)
            if callable(get_anim):
                anim = get_anim(real_url)
                if anim is not None:
                    self.attach_animation(real_url, anim)
        # remove animações de recursos que não estão mais no HTML
        for real_url in list(self._anims):
            if real_url not in self._res_by_real:
                self._anims.pop(real_url, None)

    def _relayout(self) -> None:
        w = max(20, self.viewport().width() or self.width() - 2)
        if w == self._last_width:
            return
        self._last_width = w
        doc = self.document()
        doc.setTextWidth(w)
        h = doc.size().height()
        if not math.isfinite(h) or h <= 0:
            h = 18
        new_h = int(math.ceil(h)) + 3
        if self.minimumHeight() != new_h or self.maximumHeight() != new_h:
            self.setFixedHeight(new_h)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()


# ---------------------------------------------------------------------------
# Compositor
# ---------------------------------------------------------------------------

class ComposerEdit(QPlainTextEdit):
    submitRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText("Escreva no chat… (Enter envia · Shift+Enter quebra linha)")
        self.setFixedHeight(64)
        self.setTabChangesFocus(True)
        self.setStyleSheet("QPlainTextEdit { background: #1f1f23; border: 1px solid #2f2f35; border-radius: 8px; padding: 6px 8px; font-size: 13px; }")

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
            event.accept()
            self.submitRequested.emit()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# Painel de chat
# ---------------------------------------------------------------------------

class ChatPanel(QFrame):
    loginRequested = Signal()
    authInvalid = Signal(str)
    streamEvent = Signal(str, object)  # "live" | "offline", payload
    chatEnded = Signal(str)            # motivo (a live terminou / chat encerrou)

    def __init__(self, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("chatPanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMinimumWidth(300)
        self.loader = loader
        self.adapter = None
        self.account: dict | None = None
        self.channel: dict | None = None
        self.platform = ""
        self.platform_name = ""
        self._limits = (500, 2048)
        self._ended = False

        self._msg_views: "OrderedDict[str, MessageView]" = OrderedDict()
        self._msg_ids: set[str] = set()
        self._msg_data: dict[str, dict] = {}
        self._external_map = None
        self._pending: dict[str, dict] = {}          # message_ref -> {view, content, server_id, msg}
        self._pending_by_id: dict[str, str] = {}     # server id -> message_ref
        self._url_views: dict[str, set[MessageView]] = {}
        self._notice_views: deque[MessageView] = deque()
        self._stick_bottom = True
        self._unread = 0
        self._has_history = False
        self._load_seq = 0
        self._send_queue: list[str] = []
        self._send_index = 0
        self._send_total = 0
        self._sending = False
        self._inflight_ref = ""
        self._gen = 0
        self._ever_shown = False
        self._in_batch = False
        self._pending_scroll = False
        self._incoming_queue: deque[dict] = deque()
        self._watched_win = None

        self._send_timer = QTimer(self)
        self._send_timer.setSingleShot(True)
        self._send_timer.timeout.connect(self._on_send_timeout)

        # enquetes: estado por live (quando ocultas) e voto em andamento
        self._poll: dict | None = None
        self._poll_hidden: set[str] = set()      # ids ocultados pelo usuário nesta live
        self._polls_seen: set[str] = set()        # ids já anunciados (aviso único)
        self._vote_pending: str = ""              # poll_id aguardando confirmação do voto
        self._poll_closed_ids: set[str] = set()
        self._stuck = False                       # envio que não respondeu: segue confirmando pelo eco

        # atualiza o "enviando" só se o envio continuar sem resposta por um tempo
        self._slow_timer = QTimer(self)
        self._slow_timer.setSingleShot(True)
        self._slow_timer.timeout.connect(self._on_slow_send)

        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(50)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(16)
        self._flush_timer.timeout.connect(self._flush_incoming)

        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(0)
        self._scroll_timer.timeout.connect(self._on_coalesced_scroll)

        self._build_ui()
        if self.loader is not None:
            self.loader.loaded.connect(self._on_image_loaded)
            try:
                self.loader.animationLoaded.connect(self._on_animation_loaded)
            except Exception:  # noqa: BLE001
                pass
        app = QApplication.instance()
        if app is not None:
            try:
                app.applicationStateChanged.connect(self._on_app_state_changed)
            except Exception:  # noqa: BLE001
                pass

    # -- construção da interface ------------------------------------------
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # cabeçalho
        header = QWidget()
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 9, 10, 8)
        hl.setSpacing(7)
        self.title_label = QLabel("Chat ao vivo")
        self.title_label.setObjectName("h3")
        hl.addWidget(self.title_label, 1)
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet("color: #9a9aa5; font-size: 10px;")
        hl.addWidget(self.status_dot)
        self.status_label = QLabel("conectando…")
        self.status_label.setObjectName("mutedSmall")
        hl.addWidget(self.status_label)
        self.mode_label = QLabel("")
        self.mode_label.setObjectName("mutedSmall")
        hl.addWidget(self.mode_label)
        root.addWidget(header)

        # barra de mensagem fixada
        self.pinned_bar = QFrame()
        self.pinned_bar.setObjectName("pinnedBar")
        self.pinned_bar.setAttribute(Qt.WA_StyledBackground, True)
        pb = QHBoxLayout(self.pinned_bar)
        pb.setContentsMargins(10, 6, 10, 6)
        pb.setSpacing(7)
        pin_icon = QLabel()
        pin_icon.setPixmap(icon("pin", "#9bdc6a", 16).pixmap(16, 16))
        pin_icon.setAlignment(Qt.AlignTop)
        pb.addWidget(pin_icon)
        self.pinned_label = QLabel("")
        self.pinned_label.setWordWrap(True)
        self.pinned_label.setTextFormat(Qt.RichText)
        self.pinned_label.setStyleSheet("color: #d6e6cc; font-size: 12px;")
        self.pinned_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        pb.addWidget(self.pinned_label, 1)
        self.pinned_bar.setVisible(False)
        root.addWidget(self.pinned_bar)

        # área de mensagens
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.messages_host = QWidget()
        self.messages_layout = QVBoxLayout(self.messages_host)
        self.messages_layout.setContentsMargins(9, 8, 7, 8)
        self.messages_layout.setSpacing(3)
        self.messages_layout.addStretch(1)
        self.scroll.setWidget(self.messages_host)
        root.addWidget(self.scroll, 1)

        sb = self.scroll.verticalScrollBar()
        sb.valueChanged.connect(self._on_scroll_value)
        sb.rangeChanged.connect(self._on_scroll_range)

        # botão "novas mensagens"
        self.unread_wrap = QWidget()
        uw = QHBoxLayout(self.unread_wrap)
        uw.setContentsMargins(0, 2, 0, 4)
        uw.addStretch(1)
        self.unread_btn = QPushButton("↓ 0 novas mensagens")
        self.unread_btn.setObjectName("unreadBtn")
        self.unread_btn.setCursor(Qt.PointingHandCursor)
        self.unread_btn.clicked.connect(self.scroll_to_bottom)
        uw.addWidget(self.unread_btn)
        uw.addStretch(1)
        self.unread_wrap.setVisible(False)
        root.addWidget(self.unread_wrap)

        # cartão de enquete (acima do compositor; oculto quando não há enquete)
        self.poll_card = PollCard(self)
        self.poll_card.voteRequested.connect(self._on_vote_requested)
        self.poll_card.dismissed.connect(self._on_poll_dismissed)
        self.poll_card.set_login_callback(self.loginRequested.emit)
        root.addWidget(self.poll_card)

        # seletor de emotes (oculto até clicar no botão)
        self.emote_panel = EmotesPanel(self.loader)
        self.emote_panel.setVisible(False)
        self.emote_panel.emotePicked.connect(self._insert_emote)
        self.emote_panel.closeRequested.connect(self._hide_emotes)
        root.addWidget(self.emote_panel)

        # compositor
        composer = QFrame()
        composer.setObjectName("composer")
        composer.setAttribute(Qt.WA_StyledBackground, True)
        cl = QVBoxLayout(composer)
        cl.setContentsMargins(9, 8, 9, 8)
        cl.setSpacing(6)

        self.edit = ComposerEdit()
        self.edit.submitRequested.connect(self._on_submit)
        self.edit.textChanged.connect(self._update_counter)
        cl.addWidget(self.edit)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.emote_btn = QPushButton()
        self.emote_btn.setObjectName("iconBtn")
        self.emote_btn.setCheckable(True)
        self.emote_btn.setIcon(icon("smile", "#adadb8", 20))
        self.emote_btn.setIconSize(QSize(20, 20))
        self.emote_btn.setFixedSize(34, 34)
        self.emote_btn.setToolTip("Emotes e emojis")
        self.emote_btn.setCursor(Qt.PointingHandCursor)
        self.emote_btn.toggled.connect(self._toggle_emotes)
        controls.addWidget(self.emote_btn)

        self.counter = QLabel("")
        self.counter.setObjectName("mutedSmall")
        self.counter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.counter.setMinimumWidth(10)
        controls.addWidget(self.counter, 1)

        self.login_btn = QPushButton("Entrar para conversar")
        self.login_btn.setObjectName("accentBtn")
        self.login_btn.setCursor(Qt.PointingHandCursor)
        self.login_btn.clicked.connect(self.loginRequested.emit)
        self.login_btn.setVisible(False)
        controls.addWidget(self.login_btn)

        self.send_btn = QPushButton("Enviar")
        self.send_btn.setObjectName("accentBtn")
        self.send_btn.setIcon(icon("send", ACCENT_TEXT, 16))
        self.send_btn.setIconSize(QSize(16, 16))
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.clicked.connect(self._on_submit)
        controls.addWidget(self.send_btn)
        cl.addLayout(controls)

        root.addWidget(composer)
        self._apply_account_state()

    # -- conta -------------------------------------------------------------
    def set_account(self, account: dict | None) -> None:
        self.account = account if isinstance(account, dict) and account.get("username") else None
        self._apply_account_state()
        if self.adapter is not None:
            try:
                self.adapter.set_account(self.account)
            except Exception:  # noqa: BLE001
                pass

    def _apply_account_state(self) -> None:
        logged = self.account is not None and self.adapter is not None
        enabled = bool(logged and not self._ended)
        self.edit.setEnabled(enabled)
        self.emote_btn.setEnabled(self.adapter is not None)
        self.login_btn.setVisible(bool(self.account is None and self.adapter is not None and not self._ended))
        if self._ended:
            self.edit.setPlaceholderText("O chat desta live foi encerrado.")
        elif self.account is None:
            hint = "Entre na sua conta para participar do chat."
            if self.adapter is not None and getattr(self.adapter, "logged_out_hint", ""):
                hint = self.adapter.logged_out_hint
            elif self.platform_name:
                hint = f"Entre na sua conta {self.platform_name} para participar do chat."
            self.edit.setPlaceholderText(hint)
        else:
            placeholder = "Escreva no chat… (Enter envia · Shift+Enter quebra linha)"
            if self.adapter is not None:
                placeholder = getattr(self.adapter, "composer_placeholder", placeholder) or placeholder
            self.edit.setPlaceholderText(placeholder)
        self._update_counter()
        try:
            self.poll_card.set_logged_in(bool(self.account))

            if self._poll is not None:
                self._poll = dict(self._poll, logged_in=bool(self.account))
                self.poll_card.set_poll({**self._poll, "vote_pending": self._vote_pending == self._poll.get("id")})
        except Exception:  # noqa: BLE001
            pass

    # -- abrir / fechar canal ----------------------------------------------
    def open(self, adapter, channel: dict, account: dict | None) -> None:
        """Abre o chat usando um `ChatAdapter` (já pertencente a este painel)."""
        self.close()
        self.adapter = adapter
        self.platform = getattr(adapter, "platform", "") or ""
        self.platform_name = getattr(adapter, "platform_name", "") or self.platform.title()
        self.channel = channel
        self.account = account if isinstance(account, dict) and account.get("username") else None
        self._ended = False
        self._gen += 1
        limits = getattr(adapter, "message_limits", (500, 2048)) or (500, 2048)
        try:
            self._limits = (int(limits[0]), int(limits[1]))
        except Exception:  # noqa: BLE001
            self._limits = (500, 2048)

        # sinais do adaptador
        adapter.historyReady.connect(self._on_history)
        adapter.messageReceived.connect(self._on_adapter_message)
        adapter.messageDeleted.connect(self._on_adapter_deleted)
        adapter.chatCleared.connect(self._on_adapter_cleared)
        adapter.pinnedChanged.connect(self._on_adapter_pinned)
        adapter.noticeReceived.connect(self._on_notice)
        adapter.statusChanged.connect(self._on_status)
        adapter.streamEvent.connect(self.streamEvent.emit)
        adapter.emotesReady.connect(self._on_emotes_ready)
        adapter.sendSucceeded.connect(self._on_sent)
        adapter.sendFailed.connect(self._on_send_error)
        adapter.chatEnded.connect(self._on_adapter_chat_ended)
        adapter.authInvalid.connect(self.authInvalid.emit)
        adapter.pollUpdated.connect(self._on_poll_updated)
        adapter.voteFinished.connect(self._on_vote_finished)

        label = channel.get("username") or channel.get("title") or channel.get("slug") or "Chat"
        prefix = getattr(adapter, "panel_title_prefix", "Chat") or "Chat"
        self.title_label.setText(f"{prefix} · {label}" if label else prefix)
        self._show_modes(channel.get("chat_modes"))
        adapter.streamEvent.connect(lambda kind, data: self._show_modes(data) if kind == "modes" else None)

        self._stick_bottom = True
        self._has_history = False
        self._hide_unread()
        self._poll = None
        self._poll_hidden = set()
        self._polls_seen = set()
        self._vote_pending = ""
        self._poll_closed_ids = set()
        try:
            self.poll_card.clear()
        except Exception:  # noqa: BLE001
            pass
        self._set_status("connecting")
        self._apply_account_state()
        if getattr(adapter, "supports_emotes", False):
            self.emote_panel.set_loading(label)
        try:
            adapter.start(channel, self.account)
        except Exception as exc:  # noqa: BLE001
            self._add_notice(f"Não foi possível abrir o chat: {exc}", tone="error")
            self._set_status("offline")

    def close(self) -> None:
        self._gen += 1
        self._send_timer.stop()
        self._flush_timer.stop()
        self._scroll_timer.stop()
        self._incoming_queue.clear()
        adapter = self.adapter
        self.adapter = None
        if adapter is not None:
            for sig in (
                adapter.historyReady, adapter.messageReceived, adapter.messageDeleted, adapter.chatCleared,
                adapter.pinnedChanged, adapter.noticeReceived, adapter.statusChanged, adapter.streamEvent,
                adapter.emotesReady, adapter.sendSucceeded, adapter.sendFailed, adapter.chatEnded,
                adapter.authInvalid, adapter.pollUpdated, adapter.voteFinished,
            ):
                try:
                    sig.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            try:
                adapter.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                adapter.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self._pending.clear()
        self._pending_by_id.clear()
        self._send_queue = []
        self._send_index = 0
        self._send_total = 0
        self._sending = False
        self._stuck = False
        self._slow_timer.stop()
        self._inflight_ref = ""
        self._poll = None
        self._poll_hidden = set()
        self._polls_seen = set()
        self._vote_pending = ""
        self._poll_closed_ids = set()
        self.poll_card.clear()
        self._clear_messages()
        self._hide_pinned()
        self._hide_unread()
        self._has_history = False
        self._load_seq = 0
        self._hide_emotes()
        self.emote_panel.set_sections([])
        self._external_map = None
        self.mode_label.setText("")
        self.title_label.setText("Chat ao vivo")
        self._ended = False
        self._set_status("offline")
        self.channel = None
        self.platform = ""
        self.platform_name = ""
        self._update_counter()
        self._apply_account_state()

    def shutdown(self) -> None:
        self.close()

    # -- status da conexão -------------------------------------------------
    def _show_modes(self, modes) -> None:
        modes = [modes] if isinstance(modes, str) and modes else list(modes or [])
        self.mode_label.setText(" · ".join(str(m) for m in modes))
        self.mode_label.setToolTip("Regras do chat deste canal" if modes else "")

    def _set_status(self, key: str, text: str = "") -> None:
        dot, col = _STATUS_COLORS.get(key, _STATUS_COLORS["offline"])
        self.status_dot.setStyleSheet(f"color: {dot}; font-size: 10px;")
        self.status_label.setStyleSheet(f"color: {col}; font-size: 11px;")
        if key == "connected":
            label = "conectado"
            if self.adapter is not None:
                label = getattr(self.adapter, "connected_status_text", "conectado") or "conectado"
            self.status_label.setText(label)
        elif key == "connecting":
            self.status_label.setText(text or "conectando…")
        elif key == "reconnecting":
            self.status_label.setText(text or "reconectando…")
        else:
            self.status_label.setText(text or "desconectado")

    def _on_status(self, key: str, detail: str = "") -> None:
        self._set_status(key, detail or "")

    # -- eventos do adaptador ----------------------------------------------
    def _on_history(self, messages) -> None:
        if self.adapter is None or not self.channel:
            return
        if not isinstance(messages, list):
            return
        was_stick = self._stick_bottom
        initial = not self._has_history
        history = messages[-MAX_MESSAGES:]
        prev_batch = self._in_batch
        self._in_batch = True
        self._pending_scroll = False
        try:
            for raw in history:
                if isinstance(raw, dict):
                    self._add_message(raw, force_stick=False)
            if initial:
                self._has_history = True
                if not history:
                    empty_txt = "Nenhuma mensagem recente neste chat."
                    if self.adapter is not None:
                        empty_txt = getattr(self.adapter, "empty_history_text", empty_txt) or empty_txt
                    self._add_notice(empty_txt, tone="muted")
        finally:
            self._in_batch = prev_batch
        self._enforce_cap()
        if initial or was_stick:
            self._stick_bottom = True
            self.scroll_to_bottom(force=True)

    def _on_adapter_message(self, msg: dict) -> None:
        if self.adapter is None or not isinstance(msg, dict):
            return
        # Em chat visível, junta rajadas de mensagens num único lote de UI.
        if self._ever_shown and self.isVisible() and not self._in_batch:
            self._incoming_queue.append(msg)
            if not self._flush_timer.isActive():
                self._flush_timer.start()
            return
        self._process_adapter_message(msg)

    def _flush_incoming(self) -> None:
        if self._in_batch or not self._incoming_queue:
            return
        batch = list(self._incoming_queue)
        self._incoming_queue.clear()
        if self.adapter is None:
            return
        self._in_batch = True
        self._pending_scroll = False
        try:
            for msg in batch:
                if isinstance(msg, dict):
                    self._process_adapter_message(msg)
        finally:
            self._in_batch = False
        self._enforce_cap()
        if self._pending_scroll:
            self._pending_scroll = False
            if not self._scroll_timer.isActive():
                self._scroll_timer.start()

    def _process_adapter_message(self, msg: dict) -> None:
        if self.adapter is None or not isinstance(msg, dict):
            return
        if msg.get("type") in ("notice", "system"):
            self._add_notice(str(msg.get("content") or msg.get("text") or ""), tone=str(msg.get("tone") or "muted"))
            return
        msg_id = msg.get("id")
        key = str(msg_id) if msg_id is not None else ""
        ref = str(msg.get("ref") or message_ref_of(msg) or msg.get("echo_ref") or "")
        pending_ref = ""
        if ref and ref in self._pending:
            pending_ref = ref
        elif key and key in self._pending_by_id:
            pending_ref = self._pending_by_id[key]
        # a mensagem (que cansa de ser o eco da nossa) já chegou: o placeholder "enviando…"
        # deve dar lugar a ela, logo antes de inseri-la no fim do chat
        if pending_ref:
            self._remove_pending_view(pending_ref)
        if key and key in self._msg_ids:
            if pending_ref:
                self._resolve_pending(pending_ref)
            return
        self._add_message(msg, force_stick=False)
        if pending_ref:
            # a mensagem já está na tela: o placeholder cumpriu o papel (mesmo que o id do eco e
            # o id da resposta do envio sejam diferentes, não sobra "pendente")
            self._resolve_pending(pending_ref)

    def _on_adapter_deleted(self, mid) -> None:
        if mid is None:
            return
        key = str(mid)
        view = self._msg_views.pop(key, None)
        self._msg_data.pop(key, None)
        if view is not None:
            self._msg_ids.discard(key)
            self._remove_view(view)

    def _on_adapter_cleared(self) -> None:
        for view in list(self._msg_views.values()):
            self._remove_view(view)
        self._msg_views.clear()
        self._msg_ids.clear()
        self._hide_pinned()
        self._add_notice("O chat foi limpo pelo moderador.", tone="muted")

    def _on_adapter_pinned(self, msg) -> None:
        if not msg:
            self._hide_pinned()
            return
        if isinstance(msg, dict):
            self._set_pinned(msg)

    def _on_notice(self, text: str, tone: str = "muted") -> None:
        if self.adapter is None:
            return
        self._add_notice(str(text), tone=tone or "muted")

    def _on_emotes_ready(self, sections) -> None:
        if self.adapter is None:
            return
        sections = list(sections or [])
        try:
            self.emote_panel.set_sections(sections)
        except Exception:  # noqa: BLE001
            self.emote_panel.set_sections([])
        try:
            from .emotes import external_map_from_sections

            ext_map = external_map_from_sections(sections)
            self._external_map = ext_map or None
        except Exception:  # noqa: BLE001
            self._external_map = None
        self._apply_external_to_messages()

    def _apply_external_to_messages(self) -> None:
        """Re-renderiza as mensagens visíveis com os emotes externos recém-carregados."""
        if self._external_map is None:
            return
        for key, view in list(self._msg_views.items()):
            msg = self._msg_data.get(key)
            if not isinstance(msg, dict):
                continue
            try:
                self._unregister_view(view)
                view.set_html(render_message_html(
                    msg, pending=False, emote_height=28, external_emotes=self._external_map,
                ))
                self._register_view(view)
            except RuntimeError:
                continue
        for entry in list(self._pending.values()):
            view = entry.get("view")
            msg = entry.get("msg")
            if view is None or not isinstance(msg, dict) or entry.get("failed"):
                continue
            try:
                self._unregister_view(view)
                view.set_html(render_message_html(
                    msg, pending=not entry.get("sent", False), emote_height=28,
                    external_emotes=self._external_map,
                ))
                self._register_view(view)
            except RuntimeError:
                continue

    def _on_adapter_chat_ended(self, reason: str) -> None:
        if self.adapter is None:
            return
        self._ended = True
        reason = reason or "A live terminou."
        self._add_notice(f"{reason} O chat foi encerrado.", tone="warn")
        self._set_status("offline", "encerrado")
        self._sending = False
        self._send_timer.stop()
        self._send_queue = []
        self._apply_account_state()
        self.chatEnded.emit(reason)

    # -- enquetes ------------------------------------------------------------
    def _on_poll_updated(self, poll: dict) -> None:
        if self.adapter is None or not isinstance(poll, dict):
            return
        pid = poll_key(poll)
        if not pid:
            return
        event = str(poll.get("event") or "update")
        closed = bool(poll.get("closed")) or event == "close"
        if closed:
            self._poll_closed_ids.add(pid)
        poll = dict(poll, closed=closed)
        # guarda sempre o estado mais recente (mesmo oculto), para reabrir ao trocar/voltar
        choices = []
        for ch in poll.get("choices") or []:
            c = dict(ch)
            if not closed:
                c["server_selected"] = bool(c.get("selected"))
            choices.append(c)
        poll = dict(poll, choices=choices)
        pending = (self._vote_pending == pid)
        self._poll = poll
        if pid in self._poll_hidden:
            return
        if closed and not (choices and any(c.get("has_vote_data") or c.get("selected") for c in choices)) and not poll.get("meta_text"):
            # encerrada sem dados de resultado: apenas some
            self.poll_card.clear()
            return
        if event == "open" and pid not in self._polls_seen:
            self._polls_seen.add(pid)
            # aviso discreto e único (não rouba o foco de quem digita)
            self._add_notice(f"Nova enquete no chat: {ellipsis(str(poll.get('question') or ''), 90)}", tone="accent")
        self.poll_card.set_logged_in(bool(self.account))
        self.poll_card.set_poll(dict(poll, logged_in=bool(self.account), vote_pending=pending))

    def _on_poll_dismissed(self, poll_id: str) -> None:
        if poll_id:
            self._poll_hidden.add(poll_id)

    def _on_vote_requested(self, poll_id: str, index: int) -> None:
        adapter = self.adapter
        if adapter is None or not poll_id:
            return
        if self.account is None:
            self.loginRequested.emit()
            return
        if self._vote_pending:
            return  # um voto por vez
        poll = self._poll or {}
        if poll_key(poll) != poll_id:
            return
        if poll.get("closed"):
            self.poll_card.set_error("Esta enquete já foi encerrada.")
            return
        self._vote_pending = poll_id
        # otimista: marca a escolha e mostra "registrando…" antes de a rede confirmar
        choices = []
        for ch in poll.get("choices") or []:
            c = dict(ch)
            c["selected"] = int(c.get("index") or 0) == int(index)
            choices.append(c)
        optimistic = dict(poll, choices=choices, vote_pending=True, logged_in=bool(self.account))
        self._poll = optimistic
        self.poll_card.set_poll(optimistic, clear_error=True)
        try:
            adapter.vote(poll_id, int(index))
        except Exception as exc:  # noqa: BLE001
            self._on_vote_finished(poll_id, int(index), False, str(exc))

    def _on_vote_finished(self, poll_id: str, index: int, ok: bool, error: str) -> None:
        if self.adapter is None:
            return
        if self._vote_pending != poll_id:
            return
        self._vote_pending = ""
        poll = self._poll or {}
        if ok:
            if poll_key(poll) == poll_id:
                self._poll = dict(poll, vote_pending=False)
                self.poll_card.set_poll(self._poll, clear_error=True)
                self._add_notice(f"Voto registrado na enquete: {ellipsis(str(poll.get('question') or ''), 70)}", tone="accent")
            return
        message = error or "Não foi possível registrar o voto."
        if poll_key(poll) == poll_id:
            # reverte TODAS as escolhas otimistas voltando ao que o servidor tinha marcado
            choices = []
            for ch in poll.get("choices") or []:
                c = dict(ch)
                c["selected"] = bool(ch.get("server_selected"))
                choices.append(c)
            self._poll = dict(poll, choices=choices, vote_pending=False)
            self.poll_card.set_poll(self._poll, error=message)
        low = message.lower()
        if "sessão" in low or "entre na sua conta" in low or "login" in low or "autenticad" in low or "unauth" in low:
            self.authInvalid.emit(message)

    # -- fixadas -------------------------------------------------------------
    def _set_pinned(self, msg: dict) -> None:
        if not isinstance(msg, dict):
            return
        sender = msg.get("sender") if isinstance(msg.get("sender"), dict) else {}
        username = str(msg.get("display_name") or sender.get("display_name") or sender.get("username") or "")
        if msg.get("body_html") is not None:
            body = str(msg.get("body_html") or "")
        elif str(msg.get("platform") or "") == "kick":
            body = html.escape(ellipsis(str(msg.get("content") or "").replace("\n", " "), 400))
        else:
            body = html.escape(ellipsis(str(msg.get("content") or "").replace("\n", " "), 400))
        if not body.strip():
            return
        prefix = f"<b>@{html.escape(username)}</b>: " if username else ""
        self.pinned_label.setText(
            f'<span style="color:#9bdc6a; font-weight:700;">Mensagem fixada</span> — {prefix}{body}'
        )
        self.pinned_bar.setVisible(True)

    def _hide_pinned(self) -> None:
        self.pinned_bar.setVisible(False)
        self.pinned_label.setText("")

    # -- imagens assíncronas ----------------------------------------------
    def _on_image_loaded(self, url: str, image: QImage) -> None:
        views = self._url_views.get(url)
        if not views:
            return
        live_views = set(self._msg_views.values()) | set(self._notice_views)
        live_views.update(e.get("view") for e in self._pending.values() if e.get("view") is not None)
        for view in list(views):
            try:
                if view not in live_views:
                    views.discard(view)
                    continue
                if not view.update_image_resource(url, image):
                    view.refresh_html()
            except RuntimeError:
                views.discard(view)
        if not views:
            self._url_views.pop(url, None)

    @staticmethod
    def _resource_keys(view: MessageView) -> list[str]:
        keys: list[str] = []
        for raw in view.resource_urls:
            parsed = parse_resource_url(raw)
            keys.append(parsed[1] if parsed is not None else raw)
        return keys

    def _register_view(self, view: MessageView) -> None:
        for key in self._resource_keys(view):
            self._url_views.setdefault(key, set()).add(view)
        self._update_anim_timer()

    def _unregister_view(self, view: MessageView) -> None:
        for key in self._resource_keys(view):
            s = self._url_views.get(key)
            if s is not None:
                s.discard(view)
                if not s:
                    self._url_views.pop(key, None)
        self._update_anim_timer()

    def _active_views(self) -> list[MessageView]:
        views: list[MessageView] = []
        seen: set[int] = set()
        for view in list(self._msg_views.values()) + list(self._notice_views):
            if id(view) not in seen:
                seen.add(id(view))
                views.append(view)
        for entry in list(self._pending.values()):
            view = entry.get("view")
            if view is not None and id(view) not in seen:
                seen.add(id(view))
                views.append(view)
        return views

    def _on_animation_loaded(self, url: str) -> None:
        if self.loader is None or not url:
            return
        anim = None
        for view in self._active_views():
            try:
                if url not in view.real_urls:
                    continue
                if anim is None:
                    anim = self.loader.get_animation(url)
                    if anim is None:
                        return
                view.attach_animation(url, anim)
            except RuntimeError:
                continue
        self._update_anim_timer()

    def _animations_allowed(self) -> bool:
        if not self._ever_shown:
            return True  # instância ainda não exibida (testes/construção)
        try:
            if not self.isVisible():
                return False
            win = self.window()
            if win is not None and (not win.isVisible() or win.isMinimized()):
                return False
        except RuntimeError:
            return False
        app = QApplication.instance()
        if app is not None:
            try:
                if app.applicationState() == Qt.ApplicationState.ApplicationInactive:
                    return False
            except Exception:  # noqa: BLE001
                pass
        return True

    def _animated_views(self) -> list[MessageView]:
        views = self._active_views()
        if not self._ever_shown:
            return views
        out: list[MessageView] = []
        for view in views:
            try:
                if view.isVisible():
                    out.append(view)
            except RuntimeError:
                continue
        return out

    def _update_anim_timer(self) -> None:
        has_anim = False
        if self._animations_allowed():
            for view in self._animated_views():
                try:
                    if view.has_animations:
                        has_anim = True
                        break
                except RuntimeError:
                    continue
        if has_anim:
            if not self._anim_timer.isActive():
                self._anim_timer.start()
        elif self._anim_timer.isActive():
            self._anim_timer.stop()

    def _on_app_state_changed(self, *_args) -> None:
        self._update_anim_timer()

    def _on_anim_tick(self) -> None:
        if not self._animations_allowed():
            self._anim_timer.stop()
            return
        now_ms = time.monotonic() * 1000.0
        any_anim = False
        for view in self._animated_views():
            try:
                if not view.has_animations:
                    continue
                any_anim = True
                view.tick_animations(now_ms)
            except RuntimeError:
                continue
        if not any_anim:
            self._anim_timer.stop()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._ever_shown = True
        win = self.window()
        if win is not None and win is not self._watched_win:
            if self._watched_win is not None:
                try:
                    self._watched_win.removeEventFilter(self)
                except RuntimeError:
                    pass
            self._watched_win = win
            win.installEventFilter(self)
        self._update_anim_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._update_anim_timer()
        if self._ever_shown:
            self._enforce_cap()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._watched_win and event.type() in (
            QEvent.WindowStateChange, QEvent.ActivationChange, QEvent.Hide, QEvent.Show,
            QEvent.ApplicationDeactivate, QEvent.ApplicationActivate,
        ):
            self._update_anim_timer()
        return super().eventFilter(obj, event)

    # -- mensagens ---------------------------------------------------------
    def _add_message(self, msg: dict, *, force_stick: bool) -> MessageView | None:
        msg_id = msg.get("id")
        key = str(msg_id) if msg_id is not None else f"tmp-{uuid.uuid4()}"
        if key in self._msg_views:
            return None
        near = force_stick or self._is_near_bottom()
        view = MessageView(self.loader, self.messages_host)
        view.set_html(render_message_html(
            msg, pending=False, emote_height=28, external_emotes=self._external_map,
        ))
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, view)
        self._msg_views[key] = view
        self._msg_ids.add(key)
        self._msg_data[key] = msg
        self._register_view(view)
        if not self._in_batch:
            self._enforce_cap()
        self._after_append(view, near=near, force=force_stick)
        return view

    def _add_notice(self, text: str, *, tone: str = "muted") -> MessageView:
        colors = {"muted": "#9a9aa5", "warn": "#ff9a1f", "accent": "#86d86a", "error": "#ff8080"}
        color = colors.get(tone, colors["muted"])
        near = self._is_near_bottom()
        view = MessageView(self.loader, self.messages_host, selectable=True)
        view.set_html(render_notice_html(text, color=color))
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, view)
        self._notice_views.append(view)
        if not self._in_batch:
            self._enforce_cap()
        self._after_append(view, near=near, force=False)
        return view

    def _message_limit(self) -> int:
        if self._ever_shown and not self.isVisible():
            return HIDDEN_MAX_MESSAGES
        return MAX_MESSAGES

    def _schedule_bottom_scroll(self) -> None:
        if self._in_batch:
            self._pending_scroll = True
            return
        if not self._scroll_timer.isActive():
            self._scroll_timer.start()

    def _on_coalesced_scroll(self) -> None:
        self._pending_scroll = False
        if self._stick_bottom:
            self.scroll_to_bottom(force=True)

    def _after_append(self, view: MessageView, *, near: bool, force: bool) -> None:
        if force:
            self._stick_bottom = True
        if self._stick_bottom or near:
            self._stick_bottom = True
            self._schedule_bottom_scroll()
        else:
            self._unread += 1
            self.unread_btn.setText(
                f"↓ {self._unread} nova{'s' if self._unread > 1 else ''} mensagem{'s' if self._unread > 1 else ''}"
            )
            self.unread_wrap.setVisible(True)

    def _enforce_cap(self) -> None:
        limit = self._message_limit()
        while len(self._msg_views) + len(self._notice_views) > limit:
            if self._msg_views:
                key, view = self._msg_views.popitem(last=False)
                self._msg_ids.discard(key)
                self._msg_data.pop(key, None)
                self._remove_view(view)
            elif self._notice_views:
                view = self._notice_views.popleft()
                self._remove_view(view)
            else:
                break

    def _remove_view(self, view: MessageView) -> None:
        self._unregister_view(view)
        try:
            if view in self._notice_views:
                self._notice_views.remove(view)
        except ValueError:
            pass
        self.messages_layout.removeWidget(view)
        view.setParent(None)
        view.deleteLater()

    def _clear_messages(self) -> None:
        for view in list(self._msg_views.values()):
            self._remove_view(view)
        for view in list(self._notice_views):
            self._remove_view(view)
        self._msg_views.clear()
        self._msg_ids.clear()
        self._msg_data.clear()
        self._notice_views.clear()
        self._url_views.clear()
        self._anim_timer.stop()
        self._scroll_timer.stop()
        self._flush_timer.stop()
        self._incoming_queue.clear()
        self._pending_scroll = False
        self._unread = 0
        self._stick_bottom = True

    # -- rolagem -----------------------------------------------------------
    def _is_near_bottom(self) -> bool:
        sb = self.scroll.verticalScrollBar()
        return (sb.maximum() - sb.value()) <= 70

    def _on_scroll_value(self, _value: int) -> None:
        if self._is_near_bottom():
            self._stick_bottom = True
            self._hide_unread()
        else:
            self._stick_bottom = False

    def _on_scroll_range(self, _min: int, maximum: int) -> None:
        if self._stick_bottom:
            self.scroll.verticalScrollBar().setValue(maximum)

    def scroll_to_bottom(self, force: bool = False) -> None:
        self._stick_bottom = True
        self._hide_unread()
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())
        QTimer.singleShot(0, lambda: self._delayed_scroll(0))
        QTimer.singleShot(50, lambda: self._delayed_scroll(50))

    def _delayed_scroll(self, delay: int) -> None:
        try:
            if delay and not self._stick_bottom:
                return
            sb = self.scroll.verticalScrollBar()
            sb.setValue(sb.maximum())
        except RuntimeError:
            pass

    def _hide_unread(self) -> None:
        self._unread = 0
        self.unread_wrap.setVisible(False)

    # -- emotes ------------------------------------------------------------
    def _toggle_emotes(self, checked: bool) -> None:
        self.emote_panel.setVisible(bool(checked))
        if checked:
            self.emote_panel.search_edit.setFocus()
        else:
            self.edit.setFocus()

    def _hide_emotes(self) -> None:
        self.emote_btn.setChecked(False)

    def _insert_emote(self, emote) -> None:
        if not self.edit.isEnabled():
            return
        if getattr(emote, "section", "") == "unicode":
            text = emote.name
        else:
            text = emote.token + " "
        cursor = self.edit.textCursor()
        cursor.insertText(text)
        self.edit.setTextCursor(cursor)
        self.edit.ensureCursorVisible()
        self.edit.setFocus()

    # -- envio -------------------------------------------------------------
    def _platform_label(self) -> str:
        return self.platform_name or "plataforma"

    def _update_counter(self) -> None:
        text = self.edit.toPlainText()
        mg, mb = self._limits
        plan = plan_chunks(text, mg, mb)
        n = plan["chunks"]
        logged = self.account is not None
        if n > 1:
            self.counter.setText(f"Texto longo: será enviado em {n} partes")
            self.counter.setToolTip(
                f"O {self._platform_label()} aceita cerca de {mg} caracteres (e {mb} bytes) por mensagem. "
                "Seu texto não é cortado: ele é dividido automaticamente em partes e enviado em sequência."
            )
            self.counter.setStyleSheet("color: #ff9a1f; font-size: 11px;")
        elif n == 1:
            self.counter.setText(f"{plan['chars']} caractere{'s' if plan['chars'] != 1 else ''} · 1 mensagem")
            self.counter.setToolTip("")
            self.counter.setStyleSheet("color: #9a9aa5; font-size: 11px;")
        else:
            self.counter.setText("")
            self.counter.setToolTip("")
            self.counter.setStyleSheet("color: #9a9aa5; font-size: 11px;")
        busy = self._sending
        can_send = logged and n > 0 and not busy and self.channel is not None and self.adapter is not None and not self._ended
        self.send_btn.setEnabled(can_send)
        if busy and self._send_total:
            self.send_btn.setText(f"Enviando {min(self._send_index + 1, self._send_total)}/{self._send_total}…")
        else:
            self.send_btn.setText("Enviar")
        self.send_btn.setToolTip(
            "Entre na sua conta para enviar mensagens." if not logged
            else ("Aguarde o envio atual terminar." if busy else "Enviar mensagem (Enter)")
        )

    def _on_submit(self) -> None:
        if self._sending or not self.channel or self.adapter is None or self._ended:
            return
        if self.account is None:
            self.loginRequested.emit()
            return
        raw = self.edit.toPlainText()
        mg, mb = self._limits
        chunks = split_message(raw, mg, mb)
        if not chunks:
            return
        self.edit.clear()
        self._send_queue = list(chunks)
        self._send_total = len(chunks)
        self._send_index = 0
        self._sending = True
        self._update_counter()
        self._send_next()

    def _send_next(self) -> None:
        if not self._sending or not self.channel or self.adapter is None:
            return
        if self._send_index >= len(self._send_queue):
            self._finish_sending()
            return
        chunk = self._send_queue[self._send_index]
        ref = str(uuid.uuid4())
        self._add_pending(ref, chunk)
        self._update_counter()
        self._inflight_ref = ref
        self._send_timer.start(SEND_TIMEOUT_MS)
        self._slow_timer.start(SLOW_SEND_MS)
        try:
            self.adapter.send(chunk, ref)
        except Exception as exc:  # noqa: BLE001
            self._send_timer.stop()
            self._slow_timer.stop()
            self._on_send_error(ref, str(exc))

    def _on_slow_send(self) -> None:
        """O servidor ainda não respondeu ao envio: avisa sem cancelar (o eco confirma depois)."""
        entry = self._pending.get(self._inflight_ref)
        view = entry.get("view") if entry else None
        if view is None or entry.get("failed") or entry.get("sent"):
            return
        try:
            self._unregister_view(view)
            view.set_html(self._sending_html(entry.get("content", ""), entry.get("msg")))
            self._register_view(view)
        except RuntimeError:
            pass

    def _on_send_timeout(self) -> None:
        ref = self._inflight_ref
        if not ref or not self._sending:
            return
        entry = self._pending.get(ref)
        if entry is not None and entry.get("failed"):
            return
        if entry is None:
            self._on_send_error(ref, "O envio demorou demais e foi cancelado (sem resposta do servidor).")
            return
        if entry.get("sent"):
            # a confirmação (eco) já chegou, mas o fluxo travou: destrava
            self._on_sent(ref, entry.get("server_id", ""))
            return
        # O servidor ainda não confirmou. Em vez de cancelar (e mostrar um erro que depois se
        # revela falso quando o eco chega), a mensagem fica "aguardando confirmação" e a fila
        # segue: a resposta do envio ou o eco completo confirmam este pendente quando chegarem.
        view = entry.get("view")
        if view is not None:
            try:
                self._unregister_view(view)
                view.set_html(self._sending_html(entry.get("content", ""), entry.get("msg")))
                self._register_view(view)
            except RuntimeError:
                pass
        entry["stuck"] = True
        self._send_timer.stop()
        self._slow_timer.stop()
        self._inflight_ref = ""
        self._send_index = min(self._send_index + 1, len(self._send_queue))
        self._update_counter()
        if self._send_index < len(self._send_queue):
            QTimer.singleShot(SEND_GAP_MS, lambda: self._send_next() if self._sending and self.adapter is not None else None)
        else:
            self._finish_sending()

    def _on_sent(self, ref: str, server_id: str = "") -> None:
        if self.adapter is None:
            return
        entry = self._pending.get(ref) if ref else None
        if not self._sending and entry is None:
            return
        # o envio em andamento ("inflight") é quem avança a fila; numa parte que já estourou o
        # tempo (`_stuck`), a confirmação reconcilia o pendente e destrava o envio da próxima
        pending_inflight = self._sending and not self._stuck and ref == self._inflight_ref
        if entry is not None:
            if server_id:
                entry["server_id"] = str(server_id)
                self._pending_by_id[str(server_id)] = ref
            if not entry.get("sent"):
                self._mark_pending_sent(ref)
            # a confirmação (eco ou resposta do envio) pode chegar antes de a mensagem ser
            # inserida: nesse caso o pendente continua esperando o eco; `_on_adapter_message`
            # troca o placeholder pela mensagem quando ela chegar. Só removemos aqui se a
            # mensagem já estiver no chat.
            if (server_id and str(server_id) in self._msg_ids) or entry.get("echo_done"):
                self._resolve_pending(ref)
        if entry is not None:
            entry.pop("stuck", None)
        if not pending_inflight:
            return
        self._send_timer.stop()
        self._slow_timer.stop()
        self._inflight_ref = ""
        self._send_index += 1
        self._update_counter()
        if self._send_index < len(self._send_queue):
            QTimer.singleShot(SEND_GAP_MS, lambda: self._send_next() if self._sending and self.adapter is not None else None)
        else:
            self._finish_sending()

    def _on_send_error(self, ref: str, message: str = "") -> None:
        """Slot de ``ChatAdapter.sendFailed(message_ref, mensagem)``.

        Atenção à ordem: o sinal emite (ref, mensagem). Antes o slot recebia (message, ref) e
        trocava os dois — o "Não foi possível enviar: <código>" mostrava o UUID do envio em vez
        do motivo, e o pendente nunca era marcado.
        """
        if self.adapter is None:
            return
        if not isinstance(ref, str):
            ref, message = str(message or ""), str(ref or "")
        ref = str(ref or "")
        message = str(message or "") or "falha desconhecida"
        self._send_timer.stop()
        self._slow_timer.stop()
        entry = self._pending.get(ref) if ref else None
        # já confirmada pelo eco (ex.: recusa atrasada do send_message depois do eco): ignora
        if entry is not None and entry.get("sent"):
            return
        if not self._sending and entry is None:
            return
        view = entry.get("view") if entry else None
        if entry is not None:
            entry["failed"] = message
            entry.pop("stuck", None)
            try:
                if view is not None:
                    self._unregister_view(view)
                    view.set_html(self._failed_html(entry.get("content", ""), message))
                    self._register_view(view)
            except RuntimeError:
                pass
        # o estado da própria mensagem já diz o motivo (sem repetir o aviso no chat)
        if entry is None:
            self._add_notice(f"Não foi possível enviar: {ellipsis(message, 140)}", tone="error")
        remaining = self._send_queue[self._send_index:]
        if remaining:
            restore = " ".join(remaining)
            current = self.edit.toPlainText()
            if not current.strip():
                self.edit.setPlainText(restore)
            elif restore not in current:
                self.edit.setPlainText(current.rstrip() + " " + restore)
            self.edit.moveCursor(self.edit.textCursor().MoveOperation.End)
        self._stuck = False
        self._sending = False
        self._inflight_ref = ""
        self._send_queue = []
        self._send_index = 0
        self._send_total = 0
        self._update_counter()
        low = (message or "").lower()
        if "sessão expirou" in low or "autenticad" in low or "entre na sua conta" in low or "unauth" in low:
            self.authInvalid.emit(message)

    def _finish_sending(self) -> None:
        self._send_timer.stop()
        self._slow_timer.stop()
        self._sending = False
        self._stuck = False
        self._inflight_ref = ""
        self._send_queue = []
        self._send_index = 0
        self._send_total = 0
        self._update_counter()

    def _sending_html(self, content: str, msg: dict | None) -> str:
        """HTML de "enviando…" para uma mensagem ainda sem confirmação do servidor."""
        if self.platform == "kick":
            body = render_content_html(content, emote_height=28, external=self._external_map)
        else:
            from .chat_utils import plain_content
            body = html.escape(plain_content(content) if self.platform == "kick" else content)
        return body + ' <span style="color:#9a9aa5; font-size: 11px;">(enviando…)</span>'

    def _failed_html(self, content: str, message: str) -> str:
        if self.platform == "kick":
            body = render_content_html(content, emote_height=28, external=self._external_map)
        else:
            body = html.escape(content)
        return (
            body
            + ' <span style="color:#ff8080; font-size: 11px;">(não enviada: '
            + html.escape(ellipsis(message, 120)) + ")</span>"
        )

    def _pending_message(self, ref: str, content: str) -> dict:
        if self.adapter is not None:
            try:
                msg = self.adapter.pending_message(content, self.account)
                if isinstance(msg, dict):
                    msg = dict(msg)
                    msg.setdefault("id", f"pending-{ref}")
                    msg.setdefault("type", "message")
                    msg.setdefault("platform", self.platform)
                    msg.setdefault("created_at", datetime.now(timezone.utc).isoformat())
                    msg["metadata"] = {"message_ref": ref}
                    return msg
            except Exception:  # noqa: BLE001
                pass
        account = self.account or {}
        return {
            "id": f"pending-{ref}",
            "content": content,
            "type": "message",
            "platform": self.platform or "generic",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "metadata": {"message_ref": ref},
            "sender": {
                "id": account.get("id") or 0,
                "username": account.get("username") or "você",
                "color": "#ff9a3c",
            },
        }

    def _add_pending(self, ref: str, content: str) -> MessageView:
        msg = self._pending_message(ref, content)
        near = self._is_near_bottom()
        view = MessageView(self.loader, self.messages_host)
        view.set_html(render_message_html(
            msg, pending=True, emote_height=28, external_emotes=self._external_map,
        ))
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, view)
        self._pending[ref] = {"view": view, "content": content, "msg": msg}
        self._register_view(view)
        self._after_append(view, near=near, force=True)
        return view

    def _mark_pending_sent(self, ref: str) -> None:
        entry = self._pending.get(ref)
        if not entry:
            return
        entry["sent"] = True
        view = entry.get("view")
        msg = dict(entry.get("msg") or {})
        if view is not None:
            try:
                self._unregister_view(view)
                view.set_html(render_message_html(
                    msg, pending=False, emote_height=28, external_emotes=self._external_map,
                ))
                self._register_view(view)
            except RuntimeError:
                pass

    def _remove_pending_view(self, ref: str) -> None:
        """Tira o placeholder da mensagem pendente da tela (mantendo o registro até o fim)."""
        entry = self._pending.get(ref)
        if not entry:
            return
        view = entry.pop("view", None)
        if view is not None:
            self._remove_view(view)

    def _resolve_pending(self, ref: str) -> None:
        entry = self._pending.pop(ref, None)
        if not entry:
            return
        sid = entry.get("server_id")
        if sid:
            self._pending_by_id.pop(str(sid), None)
        view = entry.get("view")
        if view is not None:
            self._remove_view(view)
