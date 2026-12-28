"""Página do player central — um único player/multiview compartilhado por Kick, Twitch e YouTube,
com o chat à direita. As plataformas se misturam nas telas; o chat mostrado é o da tela selecionada.
"""

from __future__ import annotations

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from .chathub import ChatHub
from .icons import icon
from .multiview import MultiViewWidget
from .platforms.base import PlatformAdapter, PlaybackPlan, StreamRequest
from .subscribe import SubscribeButton
from .util import format_count
from .widgets import AvatarWidget, ElidedLabel
from .workers import run_async

LIVE_CHECK_INTERVAL_MS = 45000


class GlobalAdapter(PlatformAdapter):
    """Adaptador "roteador": o MultiView pede para resolver e ele chama o adaptador da plataforma."""

    id = "player"
    name = "Player"

    def __init__(self, adapters: dict) -> None:
        super().__init__()
        self.adapters = adapters

    def resolve(self, request: StreamRequest, *, variant_id: str | None = None,
                audio_id: str | None = None) -> PlaybackPlan:
        adapter = self.adapters.get(request.platform)
        if adapter is None:
            raise RuntimeError(f"Plataforma indisponível: {request.platform}")
        return adapter.resolve(request, variant_id=variant_id, audio_id=audio_id)


class PlayerController(QObject):
    """Dono do MultiView + ChatHub: toca streams de qualquer plataforma, abre/fecha chats,
    verifica lives que saíram do ar e avisa a janela principal sobre mudanças."""

    playbackLoading = Signal(object)           # request (começou a carregar)
    playbackStarted = Signal(object, object)   # request, plan
    playbackEnded = Signal(int)                # slot fechado
    playbackProgress = Signal(int, object, float)  # idx, request, segundos assistidos (periódico)
    playbackClosed = Signal(int, object, float)    # idx, request, segundos assistidos (tela fechada)
    playbackFinished = Signal(int, object, float)  # idx, request, segundos assistidos (VOD terminou)
    selectionChanged = Signal(object)          # request selecionado (ou None)
    emptyChanged = Signal(bool)
    openChannelRequested = Signal(object)      # request
    browseBackRequested = Signal()
    loginRequested = Signal(str)
    authInvalid = Signal(str, str)
    toastRequested = Signal(str)
    fullscreenRequested = Signal(bool)
    sidebarToggleRequested = Signal()
    statsRequested = Signal()
    pipReturned = Signal()

    def __init__(self, adapters: dict, loader, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.adapters = adapters
        self.loader = loader
        self.mv = MultiViewWidget(GlobalAdapter(adapters))
        self.chat_hub = ChatHub(loader)
        self._chat_user_visible = True
        self._live_busy: set[int] = set()
        self._fullscreen = False

        self.page = PlayerPage(self)

        self.mv.selectionChanged.connect(self._on_mv_selection)
        self.mv.loadStarted.connect(self._on_load_started)
        self.mv.streamStarted.connect(self._on_stream_started)
        self.mv.streamReloaded.connect(self._on_stream_reloaded)
        self.mv.slotClosed.connect(self._on_slot_closed)
        self.mv.streamEnded.connect(self._on_stream_ended)
        self.mv.playbackProgress.connect(self.playbackProgress.emit)
        self.mv.slotClosedByUser.connect(self._on_slot_closed_by_user)
        self.mv.slotVideoFinished.connect(self.playbackFinished.emit)
        self.mv.streamError.connect(self._on_stream_error)
        self.mv.emptyChanged.connect(self._on_empty_changed)
        self.mv.toastRequested.connect(self.toastRequested.emit)
        self.mv.fullscreenRequested.connect(self._toggle_fullscreen)
        self.mv.pipChanged.connect(self._on_pip_changed)
        self.mv.pipReturned.connect(self.pipReturned.emit)
        self.mv.chatToggleRequested.connect(self._toggle_chat)
        self.mv.sidebarToggleRequested.connect(self.sidebarToggleRequested.emit)
        self.mv.statsRequested.connect(self.statsRequested.emit)
        self.chat_hub.loginRequested.connect(self.loginRequested.emit)
        self.chat_hub.authInvalid.connect(self.authInvalid.emit)
        self.chat_hub.chatEnded.connect(self._on_chat_ended)

        self._live_timer = QTimer(self)
        self._live_timer.setInterval(LIVE_CHECK_INTERVAL_MS)
        self._live_timer.timeout.connect(self._check_lives)
        self._live_timer.start()

        from .overlays import (
            AdBlockBadgeManager,
            MultiviewTitleOverlayManager,
            YouTubeLikeOverlayManager,
        )
        self.adblock_badges = AdBlockBadgeManager(self)
        self.youtube_like_overlay = YouTubeLikeOverlayManager(self)
        self.multiview_titles = MultiviewTitleOverlayManager(self)

    # -- operações ------------------------------------------------------------
    def play(self, request: StreamRequest, *, multiview: bool = False, slot: int | None = None) -> int | None:
        if multiview:
            return self.mv.add_to_multiview(request)
        return self.mv.load_stream(request, slot=slot)

    def selected_request(self) -> StreamRequest | None:
        return self.mv.selected_request()

    def stream_count(self) -> int:
        return self.mv.stream_count()

    def is_empty(self) -> bool:
        return self.mv.is_empty()

    def close_current(self) -> None:
        self.mv.close_slot(self.mv.selected)

    def close_all(self) -> None:
        self.mv.close_all()
        try:
            self.chat_hub.close_all()
        except Exception:  # noqa: BLE001
            pass
        self._sync_chat_visibility()

    def open_selected_channel(self) -> None:
        req = self.selected_request()
        if req is not None and (req.channel_slug or req.channel_id or req.channel):
            self.openChannelRequested.emit(req)

    def handle_key(self, event) -> bool:
        return self.mv.handle_key(event.key(), event.modifiers())

    def _toggle_fullscreen(self) -> None:
        target = not self._fullscreen
        if self.mv.is_empty():
            target = False
        if target and self.mv.pip_active():
            self.mv.close_pip()  # em tela cheia só sobraria o aviso no lugar do vídeo
        self._fullscreen = target
        self.mv.set_fullscreen_state(target)
        self.page.set_fullscreen(target)
        self.fullscreenRequested.emit(target)

    def _on_pip_changed(self, active: bool) -> None:
        if active and self._fullscreen:
            self._toggle_fullscreen()

    def set_fullscreen(self, on: bool) -> None:
        self._fullscreen = bool(on)
        self.mv.set_fullscreen_state(self._fullscreen)
        self.page.set_fullscreen(self._fullscreen)

    def toggle_chat(self) -> None:
        self._toggle_chat()

    def set_sidebar_visible(self, visible: bool) -> None:
        self.mv.set_sidebar_visible(visible)

    def on_account_changed(self, platform: str) -> None:
        """Login/logout: atualiza a conta dos chats abertos e reabre os chats das lives da plataforma."""
        adapter = self.adapters.get(platform)
        if adapter is None:
            return
        self.chat_hub.set_account(adapter.account, platform=platform)
        for idx, slot in enumerate(self.mv.slots):
            if not slot.occupied or slot.request is None:
                continue
            req = slot.request
            if req.platform != platform:
                continue
            is_live_chat = req.kind == "live" and req.live
            is_yt_comments = platform == "youtube" and req.kind == "video"
            if not (is_live_chat or is_yt_comments):
                continue
            self.chat_hub.close_chat(idx)
            self._open_chat(idx, req)
        self._sync_chat_visibility()
        try:
            self.youtube_like_overlay.invalidate()
        except Exception:  # noqa: BLE001
            pass
        self.page.refresh_top()

    # -- callbacks do multiview ---------------------------------------------------
    def _on_load_started(self, idx: int, request: StreamRequest) -> None:
        # a tela está sendo substituída (ex.: live → vídeo): fecha o chat/comentários antigos
        self.chat_hub.close_chat(idx)
        self.chat_hub.select_slot(idx)
        self.page.refresh_top()
        self._sync_chat_visibility()
        self.playbackLoading.emit(request)

    def _on_mv_selection(self, idx: int) -> None:
        self.chat_hub.select_slot(idx)
        self.page.refresh_top()
        self.selectionChanged.emit(self.selected_request())

    def _on_stream_started(self, idx: int, request: StreamRequest, plan: PlaybackPlan) -> None:
        # abre o chat da live ou os comentários do vídeo (quando a plataforma oferecer)
        self._open_chat(idx, request)
        self._sync_chat_visibility()
        self.page.refresh_top()
        self.playbackStarted.emit(request, plan)

    def _on_stream_reloaded(self, idx: int, plan: PlaybackPlan) -> None:
        self.page.refresh_top()

    def _on_slot_closed(self, idx: int) -> None:
        self.chat_hub.close_chat(idx)
        self._sync_chat_visibility()
        self.page.refresh_top()
        self.playbackEnded.emit(idx)

    def _on_slot_closed_by_user(self, idx: int, request, watched: float) -> None:
        self.playbackClosed.emit(idx, request, watched)

    def _on_stream_ended(self, idx: int, reason: str) -> None:
        self.chat_hub.close_chat(idx)
        self._sync_chat_visibility()
        self.toastRequested.emit(reason or "A live terminou.")

    def _on_stream_error(self, idx: int, message: str) -> None:
        if self.mv.slots[idx].occupied:
            self.toastRequested.emit(message)

    def _on_chat_ended(self, idx: int, reason: str) -> None:
        slot = self.mv.slots[idx] if 0 <= idx < len(self.mv.slots) else None
        # Só uma live de verdade pode ser encerrada pelo fim do chat. Se o chat de uma
        # transmissão encerrada (replay) ou de um vídeo terminar, o player continua.
        if (slot is not None and slot.occupied and slot.plan is not None and slot.plan.is_live
                and slot.request is not None and slot.request.kind == "live"):
            self.mv.end_live_slot(idx, reason or "A live terminou.")
            return
        self.chat_hub.close_chat(idx)
        self._sync_chat_visibility()

    def _on_empty_changed(self, empty: bool) -> None:
        self.page.refresh_top()
        self._sync_chat_visibility()
        self.emptyChanged.emit(empty)

    def _toggle_chat(self) -> None:
        self._chat_user_visible = not self._chat_user_visible
        self._sync_chat_visibility()

    def _sync_chat_visibility(self) -> None:
        show = bool(self._chat_user_visible and self.chat_hub.has_chats() and not self.mv.is_empty())
        was = self.chat_hub.isVisible()
        self.chat_hub.setVisible(show)
        if show and not was:
            QTimer.singleShot(0, self.page.sync_chat_size)
        elif show:
            QTimer.singleShot(0, self.page.sync_chat_size)
        self.mv.set_chat_visible(self._chat_user_visible)

    def _open_chat(self, idx: int, request: StreamRequest) -> None:
        adapter = self.adapters.get(request.platform)
        if adapter is None:
            return
        try:
            chat_adapter = adapter.create_chat(request)
        except Exception:  # noqa: BLE001
            chat_adapter = None
        if chat_adapter is None:
            return
        channel = request.chat.get("channel") if isinstance(request.chat, dict) else None
        if not isinstance(channel, dict):
            channel = dict(request.chat) if isinstance(request.chat, dict) else {}
            channel.update({
                "slug": request.channel_slug, "username": request.channel or request.channel_slug,
                "title": request.title, "id": request.channel_id,
            })
        if request.platform == "youtube":
            if request.id and not channel.get("video_id"):
                channel["video_id"] = request.id
            if request.kind == "live" and request.channel_id and not channel.get("channel_id"):
                channel["channel_id"] = request.channel_id
            if not channel.get("username"):
                channel["username"] = request.channel or request.title or request.channel_slug
        label = adapter.chat_label(request)
        self.chat_hub.open_chat(
            idx, chat_adapter, channel, adapter.account, label=label, platform=adapter.id,
            select=(idx == self.mv.selected),
        )
        # um chat novo sempre aparece (mesmo que o usuário tenha ocultado antes)
        self._chat_user_visible = True
        self._sync_chat_visibility()

    # -- verificação periódica de lives ----------------------------------------------
    def _check_lives(self) -> None:
        for idx, slot in enumerate(self.mv.slots):
            if not slot.occupied or slot.request is None or idx in self._live_busy:
                continue
            req = slot.request
            if req.kind != "live" or slot.status == "waiting":     # agendada: ainda não está no ar
                continue
            adapter = self.adapters.get(req.platform)
            if adapter is None:
                continue
            self._live_busy.add(idx)
            gen = slot.generation

            def done(alive, i=idx, r=req, g=gen) -> None:
                self._live_busy.discard(i)
                if alive is False and self.mv.slots[i].occupied and self.mv.slots[i].generation == g:
                    if self.mv.slots[i].request is r:
                        self.mv.end_live_slot(i, "A live terminou.")

            def fail(_m, _tb, i=idx) -> None:
                self._live_busy.discard(i)

            run_async(lambda a=adapter, r=req: a.is_live(r), on_done=done, on_error=fail)

    def shutdown(self) -> None:
        self._live_timer.stop()
        try:
            self.adblock_badges.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.youtube_like_overlay.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.multiview_titles.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.chat_hub.close_all()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.mv.shutdown()
        except Exception:  # noqa: BLE001
            pass


class PlayerPage(QWidget):
    """Centro da janela quando está no player: barra de informações (1 tela) + multiview + chat."""

    subscriptionChanged = Signal(str, bool)

    def __init__(self, controller: PlayerController) -> None:
        super().__init__(controller.parent() if isinstance(controller.parent(), QWidget) else None)
        self.controller = controller
        self.setObjectName("playerPage")
        self._fullscreen = False
        self._sub_channel = ""
        self._sub_key = ""
        self._sub_state = False
        self._sub_busy = False
        self._sub_loading = False
        self._sub_seq = 0

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.splitter = QSplitter(Qt.Horizontal)
        self.splitter.setObjectName("playerSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(5)
        root.addWidget(self.splitter)

        left = QWidget()
        left.setObjectName("playerLeft")
        left.setMinimumWidth(400)
        self.left_panel = left
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.setSpacing(0)

        # ---- barra superior (só com uma tela aberta, como no TeleSpec) ------------
        self.top_bar = QFrame()
        self.top_bar.setObjectName("playerTopBar")
        self.top_bar.setAttribute(Qt.WA_StyledBackground, True)
        self.top_bar.setStyleSheet("QFrame#playerTopBar { background: #18181b; border-bottom: 1px solid #2f2f35; }")
        self.top_bar.setFixedHeight(56)
        tb = QHBoxLayout(self.top_bar)
        tb.setContentsMargins(10, 6, 14, 6)
        tb.setSpacing(9)

        self.back_btn = QPushButton()
        self.back_btn.setObjectName("iconBtn")
        self.back_btn.setIcon(icon("back", "#efeff1", 20))
        self.back_btn.setIconSize(QSize(20, 20))
        self.back_btn.setFixedSize(34, 34)
        self.back_btn.setToolTip("Voltar à navegação (o vídeo continua)")
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(controller.browseBackRequested.emit)
        tb.addWidget(self.back_btn)

        self.avatar = AvatarWidget(36)
        tb.addWidget(self.avatar)

        col = QVBoxLayout()
        col.setSpacing(0)
        name_row = QHBoxLayout()
        name_row.setSpacing(8)
        self.name_btn = QPushButton("")
        self.name_btn.setCursor(Qt.PointingHandCursor)
        self.name_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; padding: 0px; margin: 0px;"
            " color: #efeff1; font-size: 15px; font-weight: 700; text-align: left; }"
            " QPushButton:hover { color: #ff963f; }"
        )
        self.name_btn.setToolTip("Abrir a página do canal")
        self.name_btn.clicked.connect(controller.open_selected_channel)
        name_row.addWidget(self.name_btn)
        self.live_pill = QLabel("AO VIVO")
        self.live_pill.setObjectName("livePill")
        self.live_pill.setVisible(False)
        name_row.addWidget(self.live_pill)
        self.viewers_label = QLabel("")
        self.viewers_label.setStyleSheet("color: #adadb8; font-size: 12px;")
        name_row.addWidget(self.viewers_label)
        name_row.addStretch(1)
        col.addLayout(name_row)
        self.title_label = ElidedLabel("")
        self.title_label.setStyleSheet("color: #adadb8; font-size: 12px;")
        col.addWidget(self.title_label)
        tb.addLayout(col, 1)
        self.copy_btn = QPushButton()
        self.copy_btn.setObjectName("iconBtn")
        self.copy_btn.setIcon(icon("link", "#efeff1", 20))
        self.copy_btn.setIconSize(QSize(20, 20))
        self.copy_btn.setFixedSize(34, 34)
        self.copy_btn.setToolTip("Copiar o link para compartilhar")
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.clicked.connect(self._on_copy_link)
        tb.addWidget(self.copy_btn)
        self.sub_btn = SubscribeButton()
        self.sub_btn.setVisible(False)
        self.sub_btn.clicked.connect(self._on_sub_clicked)
        tb.addWidget(self.sub_btn)

        lv.addWidget(self.top_bar)
        lv.addWidget(controller.mv, 1)
        self.splitter.addWidget(left)

        # ---- chat à direita (painel delimitado e redimensionável) -------------------
        self.chat_hub = controller.chat_hub
        self.chat_hub.setMinimumWidth(300)
        self.chat_hub.setMaximumWidth(480)
        self.chat_hub.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        self.splitter.addWidget(self.chat_hub)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setSizes([1000, 348])

        self.refresh_top()

    def sync_chat_size(self) -> None:
        """Garante o painel de chat dentro dos limites, sem nunca sobrepor o vídeo."""
        total = self.splitter.width()
        if total <= 0 or not self.chat_hub.isVisible():
            return
        handle = self.splitter.handleWidth()
        sizes = self.splitter.sizes()
        right = sizes[1] if len(sizes) > 1 and sizes[1] >= 300 else 348
        right = max(300, min(460, int(right)))
        left = total - right - handle
        if left < 400:
            left = 400
            right = max(260, total - left - handle)
        self.splitter.setSizes([max(100, left), right])

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self.sync_chat_size)

    def set_fullscreen(self, on: bool) -> None:
        self._fullscreen = bool(on)
        self.refresh_top()

    def refresh_top(self) -> None:
        req = self.controller.selected_request()
        n = self.controller.stream_count()
        show = bool(req is not None and n == 1 and not self._fullscreen)
        self.top_bar.setVisible(show)
        if req is None:
            return
        slot = self.controller.mv.selected_slot()
        plan = slot.plan
        name = req.channel or req.channel_slug or req.title or "Canal"
        self.name_btn.setText(name)
        self.avatar.set_avatar(req.avatar or "", name, self.controller.loader)
        title = (plan.title if plan and plan.title else "") or req.title or ""
        if req.kind == "live" and not req.live:
            title = title or "Transmissão encerrada"
        self.title_label.setText(title)
        is_live = bool(req.kind == "live" and req.live)
        self.live_pill.setVisible(is_live)
        bits = []
        viewers = req.extra.get("viewers") if isinstance(req.extra, dict) else None
        if is_live and viewers:
            bits.append(f"{format_count(viewers)} assistindo")
        category = req.extra.get("category") if isinstance(req.extra, dict) else None
        if category:
            bits.append(str(category))
        self.viewers_label.setText(" · ".join(bits))
        self._refresh_subscribe_button(req)

    # ---- inscrever-se / cancelar inscrição (YouTube) ---------------------------
    def _fy(self):
        return self.controller.adapters.get("youtube")

    def _apply_sub_btn(self, *, loading: bool = False) -> None:
        yt = self._fy()
        req = self.controller.selected_request()
        channel = ""
        if req is not None:
            channel = req.channel or req.channel_slug or req.title or ""
        self.sub_btn.set_subscription(
            bool(self._sub_state),
            logged=bool(yt is not None and yt.account),
            busy=self._sub_busy,
            loading=loading,
            channel=channel,
        )

    def _refresh_subscribe_button(self, req) -> None:
        yt = self._fy()
        cid = ""
        if req is not None:
            chat = req.chat if isinstance(req.chat, dict) else {}
            extra = req.extra if isinstance(req.extra, dict) else {}
            cid = str(req.channel_id or chat.get("channel_id") or extra.get("channel_id") or "")
        show = bool(req is not None and req.platform == "youtube" and yt is not None and cid)
        if not show:
            self.sub_btn.setVisible(False)
            self._sub_key = ""
            self._sub_channel = ""
            return
        self.sub_btn.setVisible(True)
        cached = yt.cached_subscribed(cid)
        key = f"{cid}:{getattr(req, 'id', '')}"
        if cached is not None:
            self._sub_state = bool(cached)
            self._sub_channel = cid
            self._sub_key = key
            self._sub_loading = False
            self._apply_sub_btn()
            return
        if key == self._sub_key:
            self._apply_sub_btn(loading=self._sub_loading)
            return
        self._sub_key = key
        self._sub_channel = cid
        self._sub_state = False
        self._sub_loading = bool(getattr(req, "id", ""))
        self._apply_sub_btn(loading=self._sub_loading)
        vid = str(getattr(req, "id", "") or "")
        if not vid:
            self._apply_sub_btn()
            return
        seq = self._sub_seq + 1
        self._sub_seq = seq

        def work():
            return yt.video_details(vid)

        def done(info) -> None:
            if seq != self._sub_seq:
                return
            self._sub_loading = False
            if isinstance(info, dict):
                cid2 = str(info.get("channel_id") or cid)
                st = bool(info.get("subscribed"))
                yt._subscribed_cache[cid2] = st
                if cid2 == self._sub_channel or cid == self._sub_channel:
                    self._sub_state = st
            self._apply_sub_btn()

        def fail(_message: str, _tb: str) -> None:
            if seq != self._sub_seq:
                return
            self._sub_loading = False
            self._apply_sub_btn()

        run_async(work, on_done=done, on_error=fail)

    def _on_copy_link(self) -> None:
        req = self.controller.selected_request()
        if req is None:
            return
        url = req.share_url()
        if not url:
            self.controller.toastRequested.emit("Este conteúdo não tem um link para compartilhar.")
            return
        clip = QGuiApplication.clipboard()
        if clip is None:
            self.controller.toastRequested.emit("Não foi possível acessar a área de transferência.")
            return
        clip.setText(url)
        what = "Link da live copiado" if (req.kind == "live" and req.live) else "Link do vídeo copiado"
        self.controller.toastRequested.emit(f"{what}: {url}")

    def _on_sub_clicked(self) -> None:
        req = self.controller.selected_request()
        yt = self._fy()
        if req is None or yt is None or req.platform != "youtube":
            return
        cid = str(req.channel_id or self._sub_channel or "")
        if not cid or self._sub_busy or self._sub_loading:
            self._apply_sub_btn(loading=self._sub_loading)
            return
        if not yt.account:
            self._apply_sub_btn()
            self.controller.toastRequested.emit("Entre na sua conta YouTube para se inscrever nos canais.")
            self.controller.loginRequested.emit("youtube")
            return
        target = not bool(self._sub_state)
        prev = bool(self._sub_state)
        self._sub_busy = True
        self._sub_state = target
        self._apply_sub_btn()
        self.controller.toastRequested.emit(
            f"Inscrito em {req.channel or 'canal'}." if target
            else f"Inscrição cancelada em {req.channel or 'canal'}."
        )
        seq = self._sub_seq + 1
        self._sub_seq = seq
        channel_id = cid

        def work():
            return yt.set_subscription(channel_id, target)

        def done(res) -> None:
            self._sub_busy = False
            actual = bool(res) if isinstance(res, bool) else target
            yt._subscribed_cache[channel_id] = actual
            if seq == self._sub_seq:
                self._sub_state = actual
                self._apply_sub_btn()
            self.subscriptionChanged.emit(channel_id, actual)

        def fail(message: str, _tb: str) -> None:
            self._sub_busy = False
            if seq == self._sub_seq:
                self._sub_state = prev
                self._apply_sub_btn()
            self.controller.toastRequested.emit(f"Não foi possível atualizar a inscrição: {message}")
            low = (message or "").lower()
            if "conta" in low or "login" in low or "401" in low:
                self.controller.loginRequested.emit("youtube")

        run_async(work, on_done=done, on_error=fail)

    def on_external_subscription(self, channel_id: str, subscribed: bool) -> None:
        cid = str(channel_id or "")
        if not cid:
            return
        yt = self._fy()
        if yt is not None:
            yt._subscribed_cache[cid] = bool(subscribed)
        if cid == self._sub_channel:
            self._sub_state = bool(subscribed)
            self._apply_sub_btn()
