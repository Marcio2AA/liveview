"""Workspace do YouTube: Início, Inscrições, Assistir mais tarde, Buscar, Canal e Vídeo.

Inclui curtir/não curtir, adicionar/remover de “Assistir mais tarde”, entrar no canal,
página do vídeo com descrição e relacionados — tudo controlado pelos cookies do
navegador (conta Google escolhida pelo usuário no login).
"""

from __future__ import annotations

import re
import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .cards import CardGrid, ChannelRow, ShortsShelf, VideoRow, page_header
from .buttons import ActionButton, auto_fit, refresh_button
from .icons import icon
from .theme import ACCENT_TEXT
from .platforms.youtube import YouTubeAdapter
from .subscribe import SubscribeButton
from .util import ellipsis
from .widgets import AvatarWidget, ElidedLabel, HorizontalScroll, make_scroll
from .workers import run_async
from .workspace_base import PlatformWorkspace
from .workspace_kick import _cta_panel, _is_auth_error

VIDEO_TABS = (("videos", "Vídeos"), ("live", "Ao Vivo"), ("about", "Sobre"))


def _yt_item(yt: dict, *, kind: str | None = None) -> dict:
    """Converte um item do cliente YouTube no formato dos cartões/linhas."""
    is_live = bool(yt.get("live")) if kind is None else (kind == "live")
    vid = str(yt.get("video_id") or "")
    chan_ref = str(yt.get("channel_ref") or "")
    channel_id = str(yt.get("channel_id") or "")
    return {
        "kind": "live" if is_live else "video", "platform": "youtube", "id": vid,
        "title": str(yt.get("title") or ""), "channel": str(yt.get("channel") or ""),
        "channel_slug": chan_ref or channel_id, "channel_ref": chan_ref or channel_id,
        "channel_id": channel_id, "avatar": str(yt.get("avatar") or ""), "thumbnail": str(yt.get("thumbnail") or ""),
        "live": is_live, "viewers": None, "short": bool(yt.get("short")),
        "category": str(yt.get("views_text") or ""), "published": str(yt.get("published") or ""),
        "duration_text": ("Shorts" if yt.get("short") and not yt.get("duration_text")
                          else str(yt.get("duration_text") or "")),
        "later": bool(yt.get("later")), "verified": False,
    }


# A aba Inscrições é um retrato do feed FEsubscriptions: depois de alguns segundos ele já pode
# estar desatualizado (uma live terminou, o canal entrou ao vivo de novo, saiu vídeo novo…).
# Por isso a lista é recarregada em segundo plano quando fica "velha" e sempre que uma live
# do app começa ou termina (sem apagar o que já está na tela — stale-while-revalidate).
SUBS_TTL_S = 60.0
SUBS_AUTO_TICK_MS = 20_000


class YouTubeWorkspace(PlatformWorkspace):
    subscriptionChanged = Signal(str, bool)   # channel_id, inscrito

    def __init__(self, adapter: YouTubeAdapter, loader, parent: QWidget | None = None) -> None:
        self.yt = adapter
        self._home_gen = 0
        self._home_loaded = False
        self._home_loading = False
        self._home_chips: list[dict] = []
        self._home_chip_group: QButtonGroup | None = None
        self._home_chip_buttons: list[QPushButton] = []
        self._home_all_items: list[dict] = []
        self._home_chip_gen = 0
        self._home_current_chip = "Tudo"
        self._subs_gen = 0
        self._subs_loaded = False
        self._subs_loading = False
        self._subs_loaded_at = 0.0            # monotonic da última carga Bem-sucedida
        self._history_gen = 0
        self._history_loaded = False
        self._history_loading = False
        self._history_dirty = True
        self._later_gen = 0
        self._later_loaded = False
        self._later_loading = False
        self._later_dirty = True
        self._later_rows: list[VideoRow] = []
        self._search_gen = 0
        self._search_rows: list[QWidget] = []
        self._channel_gen = 0
        self._channel: dict | None = None
        self._channel_key = ""
        self._channel_tab_data: dict[str, list[dict]] = {}
        self._channel_rows: list[QWidget] = []
        self._video_gen = 0
        self._video_id = ""
        self._video_info: dict | None = None
        self._video_related_rows: list[VideoRow] = []
        self._rating_busy = False
        self._rating_seq = 0
        self._later_busy: set[str] = set()
        self._sub_busy: set[str] = set()
        self._channel_sub_loading = False
        # sessões de reprodução registradas no histórico (request.id -> contexto do beacon)
        self._history_sessions: dict[str, dict] = {}
        self._history_items: list[dict] = []   # último resultado normalizado do Histórico
        self._history_recent: list[dict] = []   # itens assistidos no app ainda não confirmados em FEhistory
        super().__init__(adapter, loader, parent)
        self._history_refresh_timer = QTimer(self)
        self._history_refresh_timer.setSingleShot(True)
        self._history_refresh_timer.timeout.connect(self._refresh_history_after_play)
        # recarga automática das Inscrições enquanto a aba está aberta
        self._subs_timer = QTimer(self)
        self._subs_timer.setInterval(SUBS_AUTO_TICK_MS)
        self._subs_timer.timeout.connect(self._subs_auto_tick)
        self.pageChanged.connect(self._on_page_changed_subs)

    # ======================================================================
    def nav_items(self) -> list[tuple[str, str, str]]:
        return [
            ("home", "Início", "home"),
            ("subscriptions", "Inscrições", "subscriptions"),
            ("history", "Histórico", "history"),
            ("later", "Assistir mais tarde", "watch_later"),
        ]

    def _build_pages(self) -> None:
        self.register_page("home", self._build_home_page())
        self.register_page("subscriptions", self._build_subs_page())
        self.register_page("history", self._build_history_page())
        self.register_page("later", self._build_later_page())
        self.register_page("search", self._build_search_page())
        self.register_page("channel", self._build_channel_page())
        self.register_page("video", self._build_video_page())
        self.show_page("home")

    # ---- helpers -----------------------------------------------------------
    def _logged(self) -> bool:
        return bool(self.account and self.yt.client.logged_in)

    def _grid_page(self, title: str, subtitle: str, cta_text: str, cta_button: str) -> tuple[QWidget, dict]:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 14, 24, 10)
        lay.setSpacing(10)
        refresh = refresh_button("Atualizar a página")
        head, _ = page_header(title, subtitle, right_widgets=[refresh])
        lay.addWidget(head)
        status = QLabel("")
        status.setObjectName("mutedSmall")
        status.setWordWrap(True)
        lay.addWidget(status)
        stack = QStackedWidget()
        grid = CardGrid(self.loader, show_channel_btn=True, show_later=True)
        stack.addWidget(grid)
        cta, cta_btn = _cta_panel(cta_text, cta_button)
        cta_btn.clicked.connect(lambda: self.loginRequested.emit("youtube"))
        stack.addWidget(make_scroll(cta))
        lay.addWidget(stack, 1)
        grid.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
        grid.multiRequested.connect(lambda item: self._play_yt_item(item, multiview=True))
        grid.channelRequested.connect(lambda item: self.open_channel(str(item.get("channel_ref") or item.get("channel_slug") or "")))
        grid.laterToggled.connect(self._toggle_later)
        return page, {"refresh": refresh, "status": status, "stack": stack, "grid": grid}

    # ---- Início -------------------------------------------------------------
    def _build_home_page(self) -> QWidget:
        page, refs = self._grid_page(
            "Início", "",
            "Entre na sua conta YouTube para ver o feed Início com recomendações personalizadas.",
            "Entrar no YouTube",
        )
        self.home_refresh, self.home_status, self.home_stack, self.home_grid = refs["refresh"], refs["status"], refs["stack"], refs["grid"]
        self.home_refresh.clicked.connect(lambda: self._load_home(force=True))

        # barra de assuntos (chips) do Início, como no YouTube: Tudo, Ao vivo, Música, Jogos…
        self.home_chips_bar = QWidget()
        self.home_chips_bar.setObjectName("homeChipsBar")
        hb = QHBoxLayout(self.home_chips_bar)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(4)
        self.home_chips_left = QPushButton()
        self.home_chips_left.setObjectName("iconBtn")
        self.home_chips_left.setFixedSize(26, 30)
        self.home_chips_left.setIconSize(QSize(18, 20))
        self.home_chips_left.setCursor(Qt.PointingHandCursor)
        self.home_chips_left.setToolTip("Rolar os assuntos para a esquerda")
        self.home_chips_left.clicked.connect(lambda: self._scroll_chips(-280))
        hb.addWidget(self.home_chips_left)
        self.home_chips_scroll = HorizontalScroll(spacing=8)
        self.home_chips_scroll.setFixedHeight(38)
        hb.addWidget(self.home_chips_scroll, 1)
        self.home_chips_right = QPushButton()
        self.home_chips_right.setObjectName("iconBtn")
        self.home_chips_right.setFixedSize(26, 30)
        self.home_chips_right.setIconSize(QSize(18, 20))
        self.home_chips_right.setCursor(Qt.PointingHandCursor)
        self.home_chips_right.setToolTip("Rolar os assuntos para a direita")
        self.home_chips_right.clicked.connect(lambda: self._scroll_chips(280))
        hb.addWidget(self.home_chips_right)
        self.home_chips_bar.setVisible(False)
        bar = self.home_chips_scroll.horizontalScrollBar()
        bar.valueChanged.connect(self._update_chip_arrows)
        bar.rangeChanged.connect(lambda _a, _b: self._update_chip_arrows())

        # prateleira de Shorts (cartões verticais 9:16)
        self.home_shorts = ShortsShelf(self.loader)
        self.home_shorts.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
        lay = page.layout()
        if lay is not None:
            lay.insertWidget(1, self.home_chips_bar)
            lay.insertWidget(3, self.home_shorts)
        return page

    def _scroll_chips(self, dx: int) -> None:
        self.home_chips_scroll.scroll_by(dx)
        QTimer.singleShot(0, self._update_chip_arrows)

    def _update_chip_arrows(self) -> None:
        bar = self.home_chips_scroll.horizontalScrollBar()
        overflow = bar.maximum() > bar.minimum()
        left, right = self.home_chips_scroll.can_scroll()
        self.home_chips_left.setVisible(overflow)
        self.home_chips_right.setVisible(overflow)
        self.home_chips_left.setEnabled(overflow and left)
        self.home_chips_right.setEnabled(overflow and right)
        self.home_chips_left.setIcon(icon("chevron_left", "#efeff1" if (overflow and left) else "#5a5a65", 20))
        self.home_chips_right.setIcon(icon("chevron_right", "#efeff1" if (overflow and right) else "#5a5a65", 20))

    def _render_home_chips(self, chips: list[dict]) -> None:
        """Desenha os chips de assuntos do Início (ex.: Tudo, Ao vivo, Música, Jogos…)."""
        lay = self.home_chips_scroll.lay
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._home_chips = [dict(c) for c in (chips or []) if isinstance(c, dict) and c.get("title")]
        self._home_chip_buttons = []
        self._home_chip_group = QButtonGroup(self)
        self._home_chip_group.setExclusive(True)
        if not self._home_chips:
            self.home_chips_bar.setVisible(False)
            return
        sel_idx = 0
        for i, c in enumerate(self._home_chips):
            if c.get("selected"):
                sel_idx = i
                break
        for i, c in enumerate(self._home_chips):
            btn = QPushButton(str(c.get("title") or ""))
            btn.setObjectName("topicChipBtn")
            btn.setFixedHeight(32)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setChecked(i == sel_idx)
            btn.clicked.connect(lambda _chk=False, idx=i: self._on_home_chip(idx))
            self._home_chip_group.addButton(btn, i)
            lay.addWidget(btn)
            self._home_chip_buttons.append(btn)
        lay.addStretch(1)
        self._home_current_chip = str(self._home_chips[sel_idx].get("title") or "Tudo")
        self.home_chips_bar.setVisible(True)
        self.home_chips_scroll.horizontalScrollBar().setValue(0)
        QTimer.singleShot(0, self._update_chip_arrows)

    def _home_empty_text(self, title: str = "") -> str:
        if title and title != "Tudo":
            return f"Nada em “{title}” agora."
        return ("O YouTube não retornou recomendações para esta conta agora "
                "(conta sem histórico de exibição). Troque de conta no botão de trocar conta "
                "ou veja a aba Inscrições.")

    def _apply_home_items(self, items: list[dict], *, status_prefix: str = "") -> None:
        norm = [_yt_item(it) for it in (items or []) if isinstance(it, dict) and it.get("video_id")]
        later_ids = self.yt._later_ids
        for it in norm:
            it["later"] = it["id"] in later_ids or self.yt.is_in_watch_later(it["id"])
        shorts = [it for it in norm if it.get("short")]
        videos = [it for it in norm if not it.get("short")]
        self.home_shorts.set_items(shorts, self.loader)
        empty_txt = self._home_empty_text(self._home_current_chip)
        if not videos and shorts:
            empty_txt = "Nenhum vídeo longo neste filtro — os Shorts estão logo acima."
        self.home_grid.set_items(videos, empty_text=empty_txt)
        title = self._home_current_chip or "Tudo"
        if norm:
            parts: list[str] = []
            if videos:
                parts.append(f"{len(videos)} vídeos e lives")
            if shorts:
                parts.append(f"{len(shorts)} Shorts")
            if title != "Tudo":
                self.home_status.setText(f"{title} · {' · '.join(parts)}")
            else:
                self.home_status.setText(" · ".join(parts) + " para você")
            self.home_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.home_status.setText(f"Sem itens em “{title}” agora · veja Inscrições ou troque de conta.")
            self.home_status.setStyleSheet("color: #ff9a1f; font-size: 12px;")

    def _on_home_chip(self, idx: int) -> None:
        if idx < 0 or idx >= len(self._home_chips):
            return
        chip = self._home_chips[idx]
        title = str(chip.get("title") or "")
        token = str(chip.get("token") or "")
        self._home_current_chip = title or "Tudo"
        if not token:
            # chip "Tudo" (página inicial): não precisa de rede, restaura o feed original
            self._home_chip_gen += 1
            self._apply_home_items(self._home_all_items)
            return
        if not self._logged():
            return
        self._home_chip_gen += 1
        gen = self._home_chip_gen
        self.home_status.setText(f"Carregando “{title}”…")
        self.home_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")

        def done(items, g=gen, t=title) -> None:
            if g != self._home_chip_gen:
                return
            self._home_current_chip = t
            self._apply_home_items(items or [], status_prefix=t)

        def fail(message: str, _tb: str, g=gen) -> None:
            if g != self._home_chip_gen:
                return
            self.home_status.setText(f"Não foi possível carregar “{self._home_current_chip}”: {message}")
            self.home_status.setStyleSheet("color: #ff8080; font-size: 12px;")
            if _is_auth_error(message):
                self.authInvalid.emit("youtube", message)

        run_async(lambda: self.yt.home_chip(token), on_done=done, on_error=fail)

    def _load_home(self, *, force: bool = False) -> None:
        if not self._logged():
            self.home_stack.setCurrentIndex(1)
            self.home_status.setText("")
            self.home_refresh.setEnabled(False)
            if hasattr(self, "home_chips_bar"):
                self.home_chips_bar.setVisible(False)
                self.home_shorts.setVisible(False)
            return
        self.home_refresh.setEnabled(True)
        self.home_stack.setCurrentIndex(0)
        if self._home_loading or (self._home_loaded and not force):
            return
        self._home_loading = True
        self._home_gen += 1
        gen = self._home_gen
        if not self.home_grid.items():
            self.home_status.setText("Carregando recomendações…")
            self.home_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.yt.home_bundle(),
                  on_done=lambda bundle, g=gen: self._on_home(bundle, g),
                  on_error=lambda msg, tb, g=gen: self._on_home_error(msg, g))

    def _on_home(self, bundle, gen: int) -> None:
        if gen != self._home_gen:
            return
        self._home_loading = False
        self._home_loaded = True
        if isinstance(bundle, dict):
            items = list(bundle.get("items") or [])
            chips = list(bundle.get("chips") or [])
        else:
            items = list(bundle or [])
            chips = []
        self._home_all_items = items
        self._home_chip_gen += 1
        self._home_current_chip = "Tudo"
        self._render_home_chips(chips)
        self._apply_home_items(items)

    def _on_home_error(self, message: str, gen: int) -> None:
        if gen != self._home_gen:
            return
        self._home_loading = False
        self.home_status.setText(f"Não foi possível carregar o Início: {message}")
        self.home_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        if _is_auth_error(message):
            self.authInvalid.emit("youtube", message)

    def _on_show_home(self) -> None:
        if not self._logged():
            self.home_stack.setCurrentIndex(1)
            self.home_refresh.setEnabled(False)
            return
        self._load_home(force=False)

    # ---- Inscrições -----------------------------------------------------------
    def _build_subs_page(self) -> QWidget:
        page, refs = self._grid_page(
            "Inscrições", "Novos vídeos e lives dos canais que você segue no YouTube",
            "Entre na sua conta YouTube para ver as novidades dos canais em que você se inscreveu.",
            "Entrar no YouTube",
        )
        self.subs_refresh, self.subs_status, self.subs_stack, self.subs_grid = refs["refresh"], refs["status"], refs["stack"], refs["grid"]
        self.subs_refresh.clicked.connect(lambda: self._load_subs(force=True))
        return page

    def _subs_is_stale(self) -> bool:
        """True se a lista de Inscrições precisa ser rebuscada (nunca carregou ou passou do TTL)."""
        if not self._subs_loaded:
            return True
        return (time.monotonic() - float(self._subs_loaded_at or 0.0)) >= SUBS_TTL_S

    def _invalidate_subs(self) -> None:
        """Marca as Inscrições como desatualizadas (ex.: uma live começou/terminou no app)."""
        self._subs_loaded_at = 0.0
        if self._current_page == "subscriptions" and self._logged() and not self._subs_loading:
            self._load_subs(force=True)

    def _on_page_changed_subs(self, key: str) -> None:
        if key == "subscriptions":
            if self._logged():
                self._subs_timer.start()
        else:
            self._subs_timer.stop()

    def _subs_auto_tick(self) -> None:
        """Enquanto a aba Inscrições está aberta, rebusca o feed quando ele fica velho."""
        if self._current_page != "subscriptions" or not self._logged():
            return
        if self._subs_loading or not self._subs_is_stale():
            return
        self._load_subs(force=True)

    def _load_subs(self, *, force: bool = False) -> None:
        if not self._logged():
            self.subs_stack.setCurrentIndex(1)
            self.subs_status.setText("")
            self.subs_refresh.setEnabled(False)
            return
        self.subs_refresh.setEnabled(True)
        self.subs_stack.setCurrentIndex(0)
        if self._subs_loading or (self._subs_loaded and not force):
            return
        self._subs_loading = True
        self._subs_gen += 1
        gen = self._subs_gen
        if not self.subs_grid.items():
            self.subs_status.setText("Carregando inscrições…")
            self.subs_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.yt.subscriptions_feed(),
                  on_done=lambda items, g=gen: self._on_subs(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_subs_error(msg, g))

    def _on_subs(self, items: list[dict], gen: int) -> None:
        if gen != self._subs_gen:
            return
        self._subs_loading = False
        self._subs_loaded = True
        self._subs_loaded_at = time.monotonic()
        norm = [_yt_item(it) for it in (items or []) if it.get("video_id")]
        for it in norm:
            it["later"] = self.yt.is_in_watch_later(it["id"])
        self.subs_grid.set_items(norm, empty_text="Nenhum vídeo recente dos seus canais inscritos.")
        self.subs_status.setText(
            f"{len(norm)} vídeos/lives dos canais inscritos" if norm else "Nenhum vídeo recente dos seus canais inscritos."
        )
        self.subs_status.setStyleSheet("color: #9a9aa5; font-size: 12px;" if norm else "color: #ff9a1f; font-size: 12px;")

    def _on_subs_error(self, message: str, gen: int) -> None:
        if gen != self._subs_gen:
            return
        self._subs_loading = False
        self.subs_status.setText(f"Não foi possível carregar as inscrições: {message}")
        self.subs_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        if _is_auth_error(message):
            self.authInvalid.emit("youtube", message)

    def _on_show_subscriptions(self) -> None:
        if not self._logged():
            self.subs_stack.setCurrentIndex(1)
            self.subs_refresh.setEnabled(False)
            self._subs_timer.stop()
            return
        # ao entrar na aba, rebusca se a lista já estiver velha (mantém a grade atual na tela
        # enquanto a nova chega, sem piscar "Carregando…")
        self._load_subs(force=self._subs_is_stale())
        self._subs_timer.start()

    # ---- Histórico ------------------------------------------------------------
    def _build_history_page(self) -> QWidget:
        page, refs = self._grid_page(
            "Histórico", "Vídeos e Shorts que você assistiu anteriormente",
            "Entre na sua conta YouTube para ver os vídeos e Shorts do seu histórico.",
            "Entrar no YouTube",
        )
        self.history_refresh, self.history_status = refs["refresh"], refs["status"]
        self.history_stack, self.history_grid = refs["stack"], refs["grid"]
        self.history_refresh.clicked.connect(lambda: self._load_history(force=True))
        self.history_shorts = ShortsShelf(self.loader)
        self.history_shorts.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
        lay = page.layout()
        if lay is not None:
            lay.insertWidget(2, self.history_shorts)
        return page

    def _load_history(self, *, force: bool = False) -> None:
        if not self._logged():
            self.history_stack.setCurrentIndex(1)
            self.history_status.setText("")
            self.history_refresh.setEnabled(False)
            self.history_shorts.setVisible(False)
            return
        self.history_refresh.setEnabled(True)
        self.history_stack.setCurrentIndex(0)
        if self._history_loading or (self._history_loaded and not force and not self._history_dirty):
            return
        self._history_loading = True
        self._history_gen += 1
        gen = self._history_gen
        if not self.history_grid.items():
            self.history_status.setText("Carregando histórico…")
            self.history_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.yt.history_feed(),
                  on_done=lambda items, g=gen: self._on_history(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_history_error(msg, g))

    def _on_history(self, items: list[dict], gen: int) -> None:
        if gen != self._history_gen:
            return
        self._history_loading = False
        self._history_loaded = True
        self._history_dirty = False
        norm = [_yt_item(it) for it in (items or []) if it.get("video_id")]
        later_ids = self.yt._later_ids
        for it in norm:
            it["later"] = it["id"] in later_ids or self.yt.is_in_watch_later(it["id"])
        # vídeos assistidos no LiveView há pouco podem ainda não ter aparecido no FEhistory
        # (o servidor leva alguns segundos): mantém no topo os que o servidor ainda não devolveu
        server_ids = {it.get("id") for it in norm}
        pending_local = [dict(it) for it in self._history_recent if it.get("id") not in server_ids]
        self._history_recent = [it for it in self._history_recent if it.get("id") in server_ids]
        if pending_local:
            norm = pending_local + norm
        self._history_items = norm
        shorts = [it for it in norm if it.get("short")]
        videos = [it for it in norm if not it.get("short")]
        self.history_shorts.set_items(shorts, self.loader)
        empty = ("Você ainda não assistiu a nenhum vídeo ou Short neste canal/conta. "
                 "Assista a algo e volte aqui para rever.")
        self.history_grid.set_items(videos, empty_text=empty)
        if norm:
            parts: list[str] = []
            if videos:
                parts.append(f"{len(videos)} vídeo(s)")
            if shorts:
                parts.append(f"{len(shorts)} Short(s)")
            self.history_status.setText(" · ".join(parts) + " no histórico")
            self.history_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.history_status.setText(empty)
            self.history_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")

    def _on_history_error(self, message: str, gen: int) -> None:
        if gen != self._history_gen:
            return
        self._history_loading = False
        self.history_status.setText(f"Não foi possível carregar o histórico: {message}")
        self.history_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        if _is_auth_error(message):
            self.authInvalid.emit("youtube", message)

    def _on_show_history(self) -> None:
        if not self._logged():
            self.history_stack.setCurrentIndex(1)
            self.history_refresh.setEnabled(False)
            self.history_shorts.setVisible(False)
            return
        # se houve reproduções no app desde a última carga, busca a versão do servidor
        # (forçado), mesclando com as entradas otimistas que o FEhistory ainda não devolveu
        force = bool(self._history_recent) or self._history_dirty
        self._load_history(force=force)

    # ---- Assistir mais tarde -----------------------------------------------------
    def _build_later_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        self.later_refresh = refresh_button("Atualizar a página")
        self.later_refresh.clicked.connect(lambda: self._load_later(force=True))
        head, _ = page_header("Assistir mais tarde", "Vídeos que você salvou para ver depois", right_widgets=[self.later_refresh])
        lay.addWidget(head)
        self.later_status = QLabel("")
        self.later_status.setObjectName("mutedSmall")
        self.later_status.setWordWrap(True)
        lay.addWidget(self.later_status)
        self.later_stack = QStackedWidget()
        self.later_list_host = QWidget()
        self.later_list_layout = QVBoxLayout(self.later_list_host)
        self.later_list_layout.setContentsMargins(0, 2, 4, 10)
        self.later_list_layout.setSpacing(6)
        self.later_list_layout.addStretch(1)
        self.later_stack.addWidget(make_scroll(self.later_list_host))
        cta, self.later_login_btn = _cta_panel(
            "Entre na sua conta YouTube para ver e gerenciar a sua lista “Assistir mais tarde”.", "Entrar no YouTube")
        self.later_login_btn.clicked.connect(lambda: self.loginRequested.emit("youtube"))
        self.later_stack.addWidget(make_scroll(cta))
        lay.addWidget(self.later_stack, 1)
        return page

    def _clear_later_rows(self) -> None:
        for w in self._later_rows:
            self.later_list_layout.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._later_rows = []

    def _load_later(self, *, force: bool = False) -> None:
        if not self._logged():
            self.later_stack.setCurrentIndex(1)
            self.later_status.setText("")
            self.later_refresh.setEnabled(False)
            return
        self.later_refresh.setEnabled(True)
        self.later_stack.setCurrentIndex(0)
        if self._later_loading or (self._later_loaded and not force and not self._later_dirty):
            return
        self._later_loading = True
        self._later_gen += 1
        gen = self._later_gen
        if not self._later_rows:
            self.later_status.setText("Carregando “Assistir mais tarde”…")
            self.later_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.yt.watch_later(),
                  on_done=lambda items, g=gen: self._on_later(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_later_error(msg, g))

    def _on_later(self, items: list[dict], gen: int) -> None:
        if gen != self._later_gen:
            return
        self._later_loading = False
        self._later_loaded = True
        self._later_dirty = False
        self._clear_later_rows()
        norm = [_yt_item(it, kind="video") for it in (items or []) if it.get("video_id")]
        for it in norm:
            it["later"] = True
        if not norm:
            self.later_status.setText("Sua lista “Assistir mais tarde” está vazia. Use o botão “Depois” nos vídeos para salvar aqui.")
            self.later_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.later_status.setText(f"{len(norm)} vídeo(s) salvos para ver depois")
            self.later_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        for it in norm:
            row = VideoRow(it, self.loader, show_channel_btn=True, show_remove=True)
            row.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
            row.multiRequested.connect(lambda item: self._play_yt_item(item, multiview=True))
            row.channelRequested.connect(lambda item: self.open_channel(str(item.get("channel_ref") or item.get("channel_slug") or "")))
            row.removeRequested.connect(self._toggle_later)
            self.later_list_layout.insertWidget(self.later_list_layout.count() - 1, row)
            self._later_rows.append(row)
        self._refresh_later_button_on_video_page()

    def _on_later_error(self, message: str, gen: int) -> None:
        if gen != self._later_gen:
            return
        self._later_loading = False
        self.later_status.setText(f"Não foi possível carregar “Assistir mais tarde”: {message}")
        self.later_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        if _is_auth_error(message):
            self.authInvalid.emit("youtube", message)

    def _on_show_later(self) -> None:
        if not self._logged():
            self.later_stack.setCurrentIndex(1)
            self.later_refresh.setEnabled(False)
            return
        self._load_later(force=False)

    # ---- alternar “Assistir mais tarde” -------------------------------------------
    def _ensure_later_known(self) -> None:
        """Carrega a lista em segundo plano para marcar corretamente os botões “Depois”."""
        if self._logged() and not self._later_loaded and not self._later_loading:
            self._load_later(force=False)

    def _toggle_later(self, item: dict) -> None:
        if not self._logged():
            self.loginRequested.emit("youtube")
            return
        vid = str(item.get("id") or item.get("video_id") or "")
        if not vid or vid in self._later_busy:
            return
        add = not self.yt.is_in_watch_later(vid)
        self._later_busy.add(vid)

        def work():
            return self.yt.set_watch_later(vid, add)

        def done(_res) -> None:
            self._later_busy.discard(vid)
            self._later_dirty = True
            self._apply_later_state(vid, add)
            self.toastRequested.emit(
                "Vídeo salvo em “Assistir mais tarde”." if add else "Vídeo removido de “Assistir mais tarde”."
            )

        def fail(message: str, _tb: str) -> None:
            self._later_busy.discard(vid)
            self._apply_later_state(vid, not add)
            self.toastRequested.emit(f"Não foi possível atualizar “Assistir mais tarde”: {message}")
            if _is_auth_error(message):
                self.authInvalid.emit("youtube", message)

        run_async(work, on_done=done, on_error=fail)

    def _apply_later_state(self, video_id: str, saved: bool) -> None:
        for grid in (getattr(self, "home_grid", None), getattr(self, "subs_grid", None),
                     getattr(self, "history_grid", None)):
            if grid is not None:
                grid.set_later_for(video_id, saved)
        for row in list(getattr(self, "_search_rows", [])) + list(getattr(self, "_channel_rows", [])):
            if isinstance(row, VideoRow) and str(row.item.get("id") or "") == video_id:
                row.item["later"] = saved
                row.set_later(saved)
        for row in self._video_related_rows:
            if str(row.item.get("id") or "") == video_id:
                row.item["later"] = saved
                row.set_later(saved)
        self._refresh_later_button_on_video_page()
        if self._current_page == "later" and not saved:
            # remove a linha da lista visível imediatamente
            for row in list(self._later_rows):
                if str(row.item.get("id") or "") == video_id:
                    self.later_list_layout.removeWidget(row)
                    self._later_rows.remove(row)
                    row.setParent(None)
                    row.deleteLater()
            if self._later_rows:
                self.later_status.setText(f"{len(self._later_rows)} vídeo(s) salvos para ver depois")
            else:
                self.later_status.setText("Sua lista “Assistir mais tarde” está vazia. Use o botão “Depois” nos vídeos para salvar aqui.")

    # ---- Buscar -------------------------------------------------------------------
    def _build_search_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        head, _ = page_header("Buscar no YouTube", "Encontre vídeos, lives e canais")
        lay.addWidget(head)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Nome do vídeo, canal ou assunto…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(38)
        self.search_edit.returnPressed.connect(self._run_search)
        row.addWidget(self.search_edit, 1)
        self.search_live_btn = QPushButton("Só ao vivo")
        self.search_live_btn.setObjectName("pillTabBtn")
        self.search_live_btn.setCheckable(True)
        self.search_live_btn.setCursor(Qt.PointingHandCursor)
        self.search_live_btn.setToolTip("Mostrar somente transmissões ao vivo")
        row.addWidget(self.search_live_btn)
        self.search_btn = QPushButton("Buscar")
        self.search_btn.setObjectName("accentBtn")
        self.search_btn.setIcon(icon("search", ACCENT_TEXT, 16))
        self.search_btn.setIconSize(QSize(16, 16))
        self.search_btn.setMinimumHeight(38)
        self.search_btn.setCursor(Qt.PointingHandCursor)
        self.search_btn.clicked.connect(self._run_search)
        row.addWidget(self.search_btn)
        lay.addLayout(row)
        self.search_status = QLabel("Digite algo e pressione Enter para buscar no YouTube.")
        self.search_status.setObjectName("muted")
        self.search_status.setWordWrap(True)
        lay.addWidget(self.search_status)
        self.search_host = QWidget()
        self.search_list_layout = QVBoxLayout(self.search_host)
        self.search_list_layout.setContentsMargins(0, 2, 4, 10)
        self.search_list_layout.setSpacing(6)
        self.search_list_layout.addStretch(1)
        lay.addWidget(make_scroll(self.search_host), 1)
        return page

    def _on_show_search(self) -> None:
        self.search_edit.setFocus()

    def _clear_search(self) -> None:
        for w in self._search_rows:
            self.search_list_layout.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._search_rows = []

    def _run_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            self.search_status.setText("Digite algo para buscar no YouTube.")
            return
        self._search_gen += 1
        gen = self._search_gen
        self._clear_search()
        self.search_btn.setEnabled(False)
        live_only = self.search_live_btn.isChecked()
        self.search_status.setText(f"Buscando por “{query}”…")
        self.search_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.yt.search_live(query) if live_only else self.yt.search(query),
                  on_done=lambda res, g=gen, q=query: self._on_search(res, g, q),
                  on_error=lambda msg, tb, g=gen, q=query: self._on_search_error(msg, g, q))

    def _on_search(self, res: dict, gen: int, query: str) -> None:
        if gen != self._search_gen:
            return
        self.search_btn.setEnabled(True)
        self._clear_search()
        channels = list((res or {}).get("channels") or [])
        videos = list((res or {}).get("videos") or [])
        if not channels and not videos:
            self.search_status.setText(f"Nada encontrado para “{query}”.")
            self.search_status.setStyleSheet("color: #ff9a1f; font-size: 12px;")
            return
        self.search_status.setText(f"{len(videos)} vídeo(s) e {len(channels)} canal(is) para “{query}”")
        self.search_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        self._ensure_later_known()
        for ch in channels[:6]:
            item = {
                "kind": "video", "platform": "youtube", "id": "", "title": "", "channel": str(ch.get("title") or ""),
                "channel_slug": str(ch.get("channel_id") or ""), "channel_ref": str(ch.get("channel_id") or ""),
                "channel_id": str(ch.get("channel_id") or ""), "avatar": str(ch.get("avatar") or ""),
                "thumbnail": "", "live": False, "viewers": None,
                "subtitle": " · ".join(x for x in (ch.get("subscriber_text") or "", ch.get("video_count_text") or "") if x),
            }
            row = ChannelRow(item, self.loader, show_play=False, show_multi=False)
            cid = str(ch.get("channel_id") or "")
            row.openRequested.connect(lambda _i, c=cid: self.open_channel(c))
            self.search_list_layout.insertWidget(self.search_list_layout.count() - 1, row)
            self._search_rows.append(row)
        for yt in videos[:40]:
            it = _yt_item(yt)
            it["later"] = self.yt.is_in_watch_later(it["id"])
            row = VideoRow(it, self.loader, show_channel_btn=True, show_later=True)
            row.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
            row.multiRequested.connect(lambda item: self._play_yt_item(item, multiview=True))
            row.channelRequested.connect(lambda item: self.open_channel(str(item.get("channel_ref") or item.get("channel_slug") or "")))
            row.laterToggled.connect(self._toggle_later)
            self.search_list_layout.insertWidget(self.search_list_layout.count() - 1, row)
            self._search_rows.append(row)

    def _on_search_error(self, message: str, gen: int, query: str) -> None:
        if gen != self._search_gen:
            return
        self.search_btn.setEnabled(True)
        self.search_status.setText(f"Falha na busca: {message}")
        self.search_status.setStyleSheet("color: #ff8080; font-size: 12px;")

    # ---- Canal ---------------------------------------------------------------------
    def _build_channel_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 10, 20, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        self.ch_back_btn = QPushButton()
        self.ch_back_btn.setObjectName("iconBtn")
        self.ch_back_btn.setIcon(icon("back", "#adadb8", 20))
        self.ch_back_btn.setIconSize(QSize(20, 20))
        self.ch_back_btn.setFixedSize(32, 32)
        self.ch_back_btn.setToolTip("Voltar")
        self.ch_back_btn.setCursor(Qt.PointingHandCursor)
        self.ch_back_btn.clicked.connect(lambda: self.show_page("home"))
        hdr.addWidget(self.ch_back_btn, 0, Qt.AlignVCenter)
        self.ch_avatar = AvatarWidget(48)
        hdr.addWidget(self.ch_avatar, 0, Qt.AlignVCenter)
        info = QVBoxLayout()
        info.setSpacing(1)
        self.ch_name = ElidedLabel("Carregando…")
        self.ch_name.setObjectName("channelName")
        info.addWidget(self.ch_name)
        self.ch_sub = ElidedLabel("")
        self.ch_sub.setObjectName("mutedSmall")
        info.addWidget(self.ch_sub)
        hdr.addLayout(info, 1)
        # mesma ordem da Twitch e da Kick: Assistir, Multiview, Inscrever-se, Atualizar
        self.ch_watch_btn = ActionButton("play", "Assistir", kind="primary")
        self.ch_watch_btn.clicked.connect(lambda: self._play_channel_main())
        self.ch_watch_btn.setVisible(False)
        hdr.addWidget(self.ch_watch_btn, 0, Qt.AlignVCenter)
        self.ch_multi_btn = ActionButton("multiview", "Multiview")
        self.ch_multi_btn.clicked.connect(lambda: self._play_channel_main(multiview=True))
        self.ch_multi_btn.setVisible(False)
        hdr.addWidget(self.ch_multi_btn, 0, Qt.AlignVCenter)
        self.ch_sub_btn = SubscribeButton()
        self.ch_sub_btn.clicked.connect(self._on_channel_subscribe_clicked)
        hdr.addWidget(self.ch_sub_btn, 0, Qt.AlignVCenter)
        self.ch_refresh_btn = refresh_button("Atualizar dados do canal")
        self.ch_refresh_btn.clicked.connect(lambda: self.open_channel(self._channel_key, reload=True))
        hdr.addWidget(self.ch_refresh_btn, 0, Qt.AlignVCenter)
        auto_fit(page, hdr, [self.ch_watch_btn, self.ch_multi_btn, self.ch_sub_btn, self.ch_refresh_btn])
        lay.addLayout(hdr)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(2)
        self.ch_tab_buttons: dict[str, QPushButton] = {}
        for key, label in VIDEO_TABS:
            btn = QPushButton(label)
            btn.setObjectName("tabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self._channel_set_tab(k))
            tabs_row.addWidget(btn)
            self.ch_tab_buttons[key] = btn
        tabs_row.addStretch(1)
        self.ch_tab_status = QLabel("")
        self.ch_tab_status.setObjectName("mutedSmall")
        tabs_row.addWidget(self.ch_tab_status)
        lay.addLayout(tabs_row)

        self.ch_tab_stack = QStackedWidget()
        self.ch_list_host = QWidget()
        self.ch_list_layout = QVBoxLayout(self.ch_list_host)
        self.ch_list_layout.setContentsMargins(0, 6, 4, 8)
        self.ch_list_layout.setSpacing(6)
        self.ch_list_layout.addStretch(1)
        self.ch_tab_stack.addWidget(make_scroll(self.ch_list_host))
        about = QWidget()
        al = QVBoxLayout(about)
        al.setContentsMargins(2, 8, 8, 8)
        al.setSpacing(6)
        self.ch_bio = QLabel("")
        self.ch_bio.setWordWrap(True)
        self.ch_bio.setTextFormat(Qt.PlainText)
        self.ch_bio.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.ch_bio.setStyleSheet("font-size: 13px; color: #dcdce0;")
        al.addWidget(self.ch_bio)
        self.ch_about_meta = QLabel("")
        self.ch_about_meta.setObjectName("muted")
        self.ch_about_meta.setWordWrap(True)
        self.ch_about_meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        al.addWidget(self.ch_about_meta)
        al.addStretch(1)
        self.ch_tab_stack.addWidget(make_scroll(about))
        self.ch_tab_stack.addWidget(QWidget())
        lay.addWidget(self.ch_tab_stack, 1)
        self._channel_set_tab("videos")
        return page

    def _channel_set_tab(self, key: str) -> None:
        if key not in self.ch_tab_buttons:
            return
        for k, btn in self.ch_tab_buttons.items():
            btn.setChecked(k == key)
        self.ch_tab_stack.setCurrentIndex(0 if key in ("videos", "live") else 1)
        if key in ("videos", "live") and self._channel is not None:
            self._render_channel_tab(key)

    def _render_channel_tab(self, key: str) -> None:
        self._clear_channel_rows()
        items = list(self._channel_tab_data.get(key) or [])
        self._ensure_later_known()
        if not items:
            self.ch_tab_status.setText("Nada aqui." if self._channel is not None else "")
            return
        self.ch_tab_status.setText(f"{len(items)} item(ns)")
        for yt in items:
            it = _yt_item(yt, kind=key if key == "live" else None)
            it["later"] = self.yt.is_in_watch_later(it["id"])
            row = VideoRow(it, self.loader, show_channel_btn=False, show_later=(key == "videos"))
            row.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
            row.multiRequested.connect(lambda item: self._play_yt_item(item, multiview=True))
            row.laterToggled.connect(self._toggle_later)
            self.ch_list_layout.insertWidget(self.ch_list_layout.count() - 1, row)
            self._channel_rows.append(row)

    def _clear_channel_rows(self) -> None:
        for w in self._channel_rows:
            self.ch_list_layout.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._channel_rows = []

    def open_channel(self, ref: str, *, reload: bool = False) -> None:
        ref = (ref or "").strip()
        if not ref:
            return
        key = ref
        # Ao entrar no canal (mesmo que já seja o aberto), todas as abas são recarregadas:
        # Vídeos, Ao Vivo e Sobre — sem esperar o botão Atualizar.
        self._channel_gen += 1
        gen = self._channel_gen
        self._channel_key = key
        self._channel = None
        self._channel_tab_data = {}
        self._clear_channel_rows()
        self.ch_name.setText("Carregando…")
        self.ch_sub.setText("")
        self.ch_avatar.set_avatar("", "?", self.loader)
        self.ch_bio.setText("")
        self.ch_about_meta.setText("")
        self.ch_tab_status.setText("Carregando canal…")
        self.ch_tab_buttons["videos"].setText("Vídeos")
        self.ch_tab_buttons["live"].setText("Ao Vivo")
        self.ch_tab_buttons["about"].setText("Sobre")
        self._channel_set_tab("videos")
        self._apply_channel_buttons()
        self.show_page("channel")

        def work():
            cid = self.yt.resolve_channel(ref)
            # busca as duas abas em paralelo (Vídeos e Ao Vivo); Sobre vem do cabeçalho do canal
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=2) as ex:
                fv = ex.submit(self.yt.get_channel, cid, "videos")
                fl = ex.submit(self.yt.get_channel, cid, "live")
                vids = fv.result()
                live = fl.result()
            return cid, vids, live

        run_async(work,
                  on_done=lambda res, g=gen: self._on_channel(res, g),
                  on_error=lambda msg, tb, g=gen: self._on_channel_error(msg, g))

    def _on_channel(self, res, gen: int) -> None:
        if gen != self._channel_gen:
            return
        cid, vids, live = res
        self._channel = vids
        self._channel_key = cid
        title = str(vids.get("title") or "")
        handle = str(vids.get("handle") or "")
        self.ch_name.setText(title or handle or cid)
        self.ch_sub.setText(" · ".join(x for x in (handle, str(vids.get("subscriber_text") or ""), f"youtube.com/{handle}" if handle else "") if x))
        self.ch_avatar.set_avatar(vids.get("avatar") or "", title or "?", self.loader)
        bio = str(vids.get("description") or "")
        self.ch_bio.setText(bio if bio else "Este canal não tem descrição.")
        self.ch_bio.setStyleSheet("font-size: 13px; color: #dcdce0;" if bio else "font-size: 13px; color: #7a7a85; font-style: italic;")
        meta = [f"Canal: {title}", f"ID: {cid}"]
        if handle:
            meta.append(f"Link: https://www.youtube.com/{handle}")
        if vids.get("subscriber_text"):
            meta.append(f"Inscritos: {vids.get('subscriber_text')}")
        self.ch_about_meta.setText("\n".join(meta))
        self._channel_tab_data = {"videos": list(vids.get("items") or [])[:40], "live": list(live.get("items") or [])[:30]}
        self.ch_tab_buttons["videos"].setText(f"Vídeos ({len(self._channel_tab_data['videos'])})")
        self.ch_tab_buttons["live"].setText(f"Ao Vivo ({len(self._channel_tab_data['live'])})")
        self.ch_tab_buttons["about"].setText("Sobre")
        self._channel_set_tab("videos")
        self._load_channel_subscription()

    def _channel_main_item(self) -> dict | None:
        """O que “Assistir” abre: a live no ar ou, sem live, o vídeo mais recente."""
        videos = self._channel_tab_data.get("videos") or []
        items = [*(self._channel_tab_data.get("live") or []), *videos]
        found = next((yt for yt in items if yt.get("live")), None) or next(iter(videos), None)
        return _yt_item(found) if found else None

    def _play_channel_main(self, *, multiview: bool = False) -> None:
        item = self._channel_main_item()
        if item is not None:
            self._play_yt_item(item, multiview=multiview)

    def _load_channel_subscription(self) -> None:
        """Descobre se a conta já é inscrita: a informação vem junto dos detalhes de um vídeo do canal."""
        self._channel_sub_loading = False
        item = self._channel_main_item()
        if self._channel is not None and item and self._logged() and self.yt.cached_subscribed(self._channel_key) is None:
            self._channel_sub_loading = True
            gen = self._channel_gen

            def finish(*_args) -> None:
                if gen == self._channel_gen:
                    self._channel_sub_loading = False
                    self._apply_channel_buttons()

            run_async(lambda: self.yt.video_details(item["id"]), on_done=finish, on_error=finish)
        self._apply_channel_buttons()

    def _apply_channel_buttons(self) -> None:
        item = self._channel_main_item()
        what = "a live" if item and item["live"] else "o vídeo mais recente"
        self.ch_watch_btn.setVisible(item is not None)
        self.ch_watch_btn.set_state(tip=f"Assistir {what} na tela selecionada do player")
        self.ch_multi_btn.setVisible(item is not None)
        self.ch_multi_btn.set_state(tip=f"Adicionar {what} em outra tela do multiview")
        ready = self._channel is not None
        self.ch_sub_btn.setVisible(ready)
        self.ch_sub_btn.set_subscription(
            bool(ready and self.yt.cached_subscribed(self._channel_key)),
            logged=self._logged(), busy=self._channel_key in self._sub_busy, loading=self._channel_sub_loading,
            enabled=ready, channel=str((self._channel or {}).get("title") or ""),
        )

    def _on_channel_subscribe_clicked(self) -> None:
        if self._channel is not None:
            self._toggle_subscription(self._channel_key, bool(self.yt.cached_subscribed(self._channel_key)),
                                      str(self._channel.get("title") or ""))

    def _on_channel_error(self, message: str, gen: int) -> None:
        if gen != self._channel_gen:
            return
        self.ch_name.setText("Canal indisponível")
        self.ch_sub.setText(message)
        self.ch_tab_status.setText("")
        for key, label in (("videos", "Vídeos"), ("live", "Ao Vivo"), ("about", "Sobre")):
            if key in self.ch_tab_buttons:
                self.ch_tab_buttons[key].setText(label)
        self.toastRequested.emit(f"Não foi possível abrir o canal: {message}")

    # ---- Vídeo (assistir) ------------------------------------------------------------
    def _build_video_page(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(20, 8, 20, 6)
        outer.setSpacing(6)
        self.vid_host = QWidget()
        self.vid_layout = QVBoxLayout(self.vid_host)
        self.vid_layout.setContentsMargins(0, 2, 6, 10)
        self.vid_layout.setSpacing(8)

        self.vid_title = QLabel("")
        self.vid_title.setWordWrap(True)
        self.vid_title.setTextFormat(Qt.PlainText)
        self.vid_title.setStyleSheet("font-size: 15px; font-weight: 800; color: #efeff1;")
        self.vid_title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.vid_layout.addWidget(self.vid_title)

        self.vid_meta = QLabel("")
        self.vid_meta.setObjectName("muted")
        self.vid_meta.setWordWrap(True)
        self.vid_layout.addWidget(self.vid_meta)

        chan_row = QHBoxLayout()
        chan_row.setSpacing(9)
        self.vid_avatar = AvatarWidget(38)
        chan_row.addWidget(self.vid_avatar)
        ccol = QVBoxLayout()
        ccol.setSpacing(0)
        self.vid_channel = ElidedLabel("")
        self.vid_channel.setStyleSheet("font-size: 13px; font-weight: 700; color: #efeff1;")
        ccol.addWidget(self.vid_channel)
        self.vid_subs = QLabel("")
        self.vid_subs.setObjectName("mutedSmall")
        ccol.addWidget(self.vid_subs)
        chan_row.addLayout(ccol, 1)
        self.vid_sub_btn = SubscribeButton()
        self.vid_sub_btn.clicked.connect(self._on_subscribe_clicked)
        chan_row.addWidget(self.vid_sub_btn)
        self.vid_channel_btn = ActionButton("person", "Canal", "Abrir a página deste canal")
        self.vid_channel_btn.clicked.connect(self._open_video_channel)
        chan_row.addWidget(self.vid_channel_btn)
        self.vid_multi_btn = ActionButton("multiview", "Multiview", "Adicionar este vídeo em outra tela do multiview")
        self.vid_multi_btn.clicked.connect(self._multi_current_video)
        chan_row.addWidget(self.vid_multi_btn)
        self.vid_layout.addLayout(chan_row)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.like_btn = ActionButton("thumb_up", "Gostei")
        self.like_btn.clicked.connect(self._on_like_clicked)
        actions.addWidget(self.like_btn)
        self.dislike_btn = ActionButton("thumb_down", "Não gostei")
        self.dislike_btn.clicked.connect(self._on_dislike_clicked)
        actions.addWidget(self.dislike_btn)
        self.later_btn = ActionButton("watch_later", "Mais tarde", labels=("Salvo",))
        self.later_btn.setCheckable(True)
        self.later_btn.clicked.connect(self._on_later_btn_clicked)
        actions.addWidget(self.later_btn)
        actions.addStretch(1)
        self.vid_layout.addLayout(actions)

        self.vid_desc = QLabel("")
        self.vid_desc.setWordWrap(True)
        self.vid_desc.setTextFormat(Qt.PlainText)
        self.vid_desc.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.vid_desc.setStyleSheet(
            "font-size: 12px; color: #adadb8; background: #18181b; border-radius: 8px; padding: 10px;"
        )
        self.vid_desc.setVisible(False)
        self.vid_layout.addWidget(self.vid_desc)

        rel_title = QLabel("Próximos vídeos")
        rel_title.setObjectName("sectionHeader")
        self.vid_rel_title = rel_title
        self.vid_layout.addWidget(rel_title)
        self.vid_rel_host = QWidget()
        self.vid_rel_layout = QVBoxLayout(self.vid_rel_host)
        self.vid_rel_layout.setContentsMargins(0, 0, 0, 0)
        self.vid_rel_layout.setSpacing(6)
        self.vid_layout.addWidget(self.vid_rel_host)
        self.vid_layout.addStretch(1)
        outer.addWidget(make_scroll(self.vid_host), 1)
        self._video_related_rows = []
        return page

    def _clear_related(self) -> None:
        for w in self._video_related_rows:
            self.vid_rel_layout.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._video_related_rows = []

    def _play_yt_item(self, item: dict, *, multiview: bool = False, open_page: bool = True) -> None:
        try:
            request = self.yt.request_from_item(item)
        except Exception as exc:  # noqa: BLE001
            self.toastRequested.emit(f"Não foi possível abrir este vídeo: {exc}")
            return
        if open_page and not multiview:
            # a página do vídeo (abaixo do player) já fica carregada ao voltar para a navegação
            self.show_page("video")
            self._load_video(request.id, force=True)
        self.play_request(request, multiview=multiview)

    def _load_video(self, video_id: str, *, force: bool = False) -> None:
        if not video_id:
            return
        if not force and video_id == self._video_id and self._video_info is not None:
            return
        self._video_gen += 1
        gen = self._video_gen
        self._video_id = video_id
        self._video_info = None
        self.vid_title.setText("Carregando informações do vídeo…")
        self.vid_meta.setText("")
        self.vid_channel.setText("")
        self.vid_subs.setText("")
        self.vid_avatar.set_avatar("", "?", self.loader)
        self.vid_desc.setVisible(False)
        self._clear_related()
        self._apply_video_buttons()
        run_async(lambda: self.yt.video_details(video_id),
                  on_done=lambda info, g=gen, v=video_id: self._on_video_info(v, info, g),
                  on_error=lambda msg, tb, g=gen, v=video_id: self._on_video_error(msg, g))

    def _on_video_error(self, message: str, gen: int) -> None:
        if gen != self._video_gen:
            return
        self.vid_title.setText("Não foi possível carregar as informações deste vídeo")
        self.vid_meta.setText(message)

    def _on_video_info(self, video_id: str, info: dict, gen: int) -> None:
        if gen != self._video_gen or not isinstance(info, dict):
            return
        self._video_info = info
        self.vid_title.setText(str(info.get("title") or "Sem título"))
        bits = [str(info.get("views_text") or ""), str(info.get("published") or "")]
        if info.get("is_live"):
            bits.insert(0, "● AO VIVO")
        self.vid_meta.setText(" · ".join(b for b in bits if b))
        self.vid_channel.setText(str(info.get("channel") or ""))
        self.vid_subs.setText(str(info.get("subscriber_text") or ""))
        self.vid_avatar.set_avatar(info.get("avatar") or "", info.get("channel") or "?", self.loader)
        desc = str(info.get("description") or "").strip()
        self.vid_desc.setText(desc)
        self.vid_desc.setVisible(bool(desc))
        self._clear_related()
        self._ensure_later_known()
        for yt in (info.get("related") or [])[:25]:
            it = _yt_item(yt)
            it["later"] = self.yt.is_in_watch_later(it["id"])
            row = VideoRow(it, self.loader, show_channel_btn=False, show_later=True)
            row.playRequested.connect(lambda item: self._play_yt_item(item, open_page=True))
            row.multiRequested.connect(lambda item: self._play_yt_item(item, multiview=True))
            row.laterToggled.connect(self._toggle_later)
            self.vid_rel_layout.addWidget(row)
            self._video_related_rows.append(row)
        self.vid_rel_title.setVisible(bool(self._video_related_rows))
        self._apply_video_buttons()

    def _apply_video_buttons(self) -> None:
        info = self._video_info or {}
        status = str(info.get("like_status") or "INDIFFERENT")
        count = str(info.get("like_count") or "").strip()
        # nunca desabilita durante o envio: a avaliação é otimista e aparece na hora
        liked, disliked = status == "LIKE", status == "DISLIKE"
        self.like_btn.set_state(
            label=count or "Gostei", active=liked,
            tip=("Remover gostei" if liked else "Gostar deste vídeo") + (f" · {count} curtidas" if count else ""),
        )
        self.like_btn.setAccessibleName(f"Gostei, {count} curtidas" if count else "Gostei")
        self.dislike_btn.set_state(
            active=disliked,
            tip="Remover não gostei" if disliked else "Não gostei deste vídeo",
        )
        self.like_btn.setEnabled(bool(info))
        self.dislike_btn.setEnabled(bool(info))
        self.vid_channel_btn.setEnabled(bool(info.get("channel_id") or info.get("channel_ref")))
        self.later_btn.setEnabled(bool(self._video_id))
        self._refresh_later_button_on_video_page()
        self._apply_video_subscribe_button()

    def _apply_video_subscribe_button(self) -> None:
        if not hasattr(self, "vid_sub_btn"):
            return
        info = self._video_info or {}
        cid = str(info.get("channel_id") or "")
        subscribed = bool(info.get("subscribed"))
        cached = self.yt.cached_subscribed(cid) if cid else None
        if cached is not None:
            subscribed = cached
            info["subscribed"] = subscribed
        self.vid_sub_btn.set_subscription(
            subscribed,
            logged=self._logged(),
            busy=cid in self._sub_busy,
            loading=not info,
            enabled=bool(info) and bool(cid),
            channel=str(info.get("channel") or ""),
        )

    def _on_subscribe_clicked(self) -> None:
        info = self._video_info or {}
        cid = str(info.get("channel_id") or "")
        if not info or not cid:
            self._apply_video_subscribe_button()
            return
        self._toggle_subscription(cid, bool(info.get("subscribed")), str(info.get("channel") or ""))

    def _refresh_subscribe_buttons(self) -> None:
        self._apply_video_subscribe_button()
        self._apply_channel_buttons()

    def _toggle_subscription(self, cid: str, subscribed: bool, channel: str) -> None:
        """Inscreve ou cancela; os botões do vídeo e do canal leem o estado do cache do adaptador."""
        if not self._logged():
            self._refresh_subscribe_buttons()
            self.loginRequested.emit("youtube")
            return
        if cid in self._sub_busy:
            return
        target = not subscribed
        self._sub_busy.add(cid)
        # feedback imediato (otimista)
        self.yt._subscribed_cache[cid] = target
        self._refresh_subscribe_buttons()
        self.toastRequested.emit(
            f"Inscrito em {channel or 'canal'}." if target
            else f"Inscrição cancelada em {channel or 'canal'}."
        )

        def done(res) -> None:
            self._sub_busy.discard(cid)
            actual = bool(res) if isinstance(res, bool) else target
            self.yt._subscribed_cache[cid] = actual
            self._refresh_subscribe_buttons()
            self.subscriptionChanged.emit(cid, actual)
            self.followedChanged.emit()
            if self._current_page == "subscriptions":
                self._subs_loaded = False
            if self._current_page == "history":
                self._history_dirty = True

        def fail(message: str, _tb: str) -> None:
            self._sub_busy.discard(cid)
            self.yt._subscribed_cache[cid] = not target
            self._refresh_subscribe_buttons()
            self.toastRequested.emit(f"Não foi possível atualizar a inscrição: {message}")
            if _is_auth_error(message):
                self.authInvalid.emit("youtube", message)

        run_async(lambda: self.yt.set_subscription(cid, target), on_done=done, on_error=fail)

    def _on_external_subscription(self, channel_id: str, subscribed: bool) -> None:
        """Sincroniza o botão da página do vídeo quando a inscrição muda no player."""
        cid = str(channel_id or "")
        if not cid:
            return
        self.yt._subscribed_cache[cid] = bool(subscribed)
        info = self._video_info or {}
        if str(info.get("channel_id") or "") == cid:
            info["subscribed"] = bool(subscribed)
            self._apply_video_subscribe_button()
        self._apply_channel_buttons()
        if self._current_page in ("subscriptions", "history"):
            self._subs_loaded = False
            self._history_dirty = True

    def video_id_is_loaded(self) -> bool:
        return bool(self._video_info and self._video_id)

    def _refresh_later_button_on_video_page(self) -> None:
        if not hasattr(self, "later_btn"):
            return
        saved = bool(self._video_id and self.yt.is_in_watch_later(self._video_id))
        self.later_btn.blockSignals(True)
        self.later_btn.setChecked(saved)
        self.later_btn.blockSignals(False)
        self.later_btn.set_state(
            icon_name="check" if saved else "watch_later", label="Salvo" if saved else "Mais tarde", active=saved,
            tip="Remover de Assistir mais tarde" if saved else "Salvar em Assistir mais tarde",
        )

    def _on_later_btn_clicked(self) -> None:
        if not self._logged():
            self._apply_video_buttons()
            self.loginRequested.emit("youtube")
            return
        if not self._video_id:
            return
        info = self._video_info or {}
        self._toggle_later({
            "id": self._video_id, "video_id": self._video_id, "kind": "live" if info.get("is_live") else "video",
            "title": info.get("title") or "", "channel": info.get("channel") or "",
            "channel_ref": info.get("channel_ref") or "", "channel_id": info.get("channel_id") or "",
            "thumbnail": "", "published": info.get("published") or "", "views_text": info.get("views_text") or "",
            "duration_text": "", "live": bool(info.get("is_live")),
        })

    def _on_like_clicked(self) -> None:
        info = self._video_info or {}
        if not info:
            return
        if not self._logged():
            self._apply_video_buttons()
            self.loginRequested.emit("youtube")
            return
        if self._rating_busy:
            return
        new_action = "none" if info.get("like_status") == "LIKE" else "like"
        self._send_rating(new_action)

    def _on_dislike_clicked(self) -> None:
        info = self._video_info or {}
        if not info:
            return
        if not self._logged():
            self._apply_video_buttons()
            self.loginRequested.emit("youtube")
            return
        if self._rating_busy:
            return
        new_action = "none" if info.get("like_status") == "DISLIKE" else "dislike"
        self._send_rating(new_action)

    def _send_rating(self, action: str) -> None:
        vid = self._video_id
        if not vid:
            return
        info = self._video_info or {}
        prev_status = str(info.get("like_status") or "INDIFFERENT")
        self._rating_busy = True
        self._rating_seq += 1
        seq = self._rating_seq
        gen = self._video_gen

        expected = {"like": "LIKE", "dislike": "DISLIKE", "none": "INDIFFERENT"}[action]
        # atualização otimista: o botão e o aviso confirmam a ação na hora
        info["like_status"] = expected
        self._apply_video_buttons()
        if action == "like":
            msg = "Você marcou “Gostei” neste vídeo."
        elif action == "dislike":
            msg = "Você marcou “Não gostei” neste vídeo."
        else:
            msg = "Curtida removida." if prev_status == "LIKE" else "Avaliação removida."
        self.toastRequested.emit(msg)

        def work():
            self.yt.set_rating(vid, action)
            # o estado de curtida pode levar alguns instantes para refletir no `next`
            import time as _time
            last = None
            for attempt in range(4):
                if attempt:
                    _time.sleep(0.6)
                try:
                    last = self.yt.video_details(vid)
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(last, dict) and str(last.get("like_status") or "") == expected:
                    return last
            if isinstance(last, dict):
                last = dict(last)
                last["like_status"] = expected
                return last
            raise RuntimeError("Não foi possível confirmar a avaliação.")

        def done(result) -> None:
            self._rating_busy = False
            if gen != self._video_gen or vid != self._video_id or seq != self._rating_seq:
                self._apply_video_buttons()
                return
            if isinstance(result, dict):
                # mantém os dados já exibidos e atualiza só a avaliação/contagem
                self._video_info.update({k: result.get(k) for k in ("like_status", "like_count")})
            self._apply_video_buttons()

        def fail(message: str, _tb: str) -> None:
            self._rating_busy = False
            if seq == self._rating_seq and vid == self._video_id and self._video_info is not None:
                self._video_info["like_status"] = prev_status
            self._apply_video_buttons()
            self.toastRequested.emit(f"Não foi possível avaliar o vídeo: {message}")
            if _is_auth_error(message):
                self.authInvalid.emit("youtube", message)

        run_async(work, on_done=done, on_error=fail)

    def _open_video_channel(self) -> None:
        info = self._video_info or {}
        ref = str(info.get("channel_id") or info.get("channel_ref") or "")
        if ref:
            self.open_channel(ref)

    def _multi_current_video(self) -> None:
        if not self._video_id:
            return
        info = self._video_info or {}
        self._play_yt_item({
            "kind": "live" if info.get("is_live") else "video", "id": self._video_id,
            "title": info.get("title") or "", "channel": info.get("channel") or "",
            "channel_ref": info.get("channel_ref") or "", "channel_slug": info.get("channel_ref") or "",
            "channel_id": info.get("channel_id") or "", "live": bool(info.get("is_live")),
            "thumbnail": "", "duration_text": "",
        }, multiview=True)

    # ======================================================================
    # Conta / eventos do player
    # ======================================================================
    def _on_account_changed(self) -> None:
        self._home_loaded = False
        self._home_loading = False
        self._subs_loaded = False
        self._subs_loading = False
        self._subs_loaded_at = 0.0
        self._history_loaded = False
        self._history_loading = False
        self._history_dirty = True
        self._later_loaded = False
        self._later_loading = False
        self._later_dirty = True
        self._clear_later_rows()
        self._clear_search()
        for grid in (self.home_grid, self.subs_grid, self.history_grid):
            grid.set_items([])
        self.history_shorts.set_items([], self.loader)
        self._history_items = []
        self._history_recent = []
        self._history_sessions = {}
        self._home_loaded = False
        self._subs_loaded = False
        self._history_loaded = False
        if self._logged():
            self._ensure_later_known()
        if self._current_page == "home":
            self._on_show_home()
        elif self._current_page == "subscriptions":
            self._on_show_subscriptions()
        elif self._current_page == "history":
            self._on_show_history()
        elif self._current_page == "later":
            self._on_show_later()
        self._refresh_later_button_on_video_page()
        self._apply_video_buttons()
        self._load_channel_subscription()

    def on_player_selection(self, request) -> None:
        if (request is not None and request.platform == "youtube" and request.id
                and self._current_page == "video" and request.id != self._video_id):
            self._load_video(request.id, force=True)

    def on_player_stream(self, request, plan) -> None:
        if request.platform != "youtube" or not request.id:
            return
        try:
            if not request.title:
                request.title = str(plan.title or "")
            if plan.extra.get("channel") and not request.channel:
                request.channel = str(plan.extra.get("channel") or request.channel)
            if plan.extra.get("channel_id") and not request.channel_id:
                request.channel_id = str(plan.extra.get("channel_id"))
        except Exception:  # noqa: BLE001
            pass
        if self._current_page == "video" and request.id != self._video_id:
            self._load_video(request.id, force=True)
        self._history_dirty = True
        self._history_record_start(request)
        try:
            if getattr(request, "kind", "") == "live" or getattr(plan, "is_live", False) or getattr(request, "live", False):
                # uma live começou/continou no app: o feed de Inscrições pode ter mudado
                self._invalidate_subs()
        except Exception:  # noqa: BLE001
            pass

    # ---- histórico: registrar o que foi assistido no app --------------------------------
    def _history_record_start(self, request) -> None:
        """Avisa o YouTube (beacon videostats) que o vídeo começou a ser assistido no LiveView."""
        if request is None or getattr(request, "platform", "") != "youtube":
            return
        if getattr(request, "kind", "") != "video" or getattr(request, "live", False):
            return
        vid = str(getattr(request, "id", "") or "")
        if not vid or not self._logged():
            return
        # entrada imediata no Histórico do app (otimista): o FEhistory só reflete depois do beacon
        self._note_history_item(request)
        def work():
            session = self.yt.client.record_playback_start(vid)
            return session

        def done(session) -> None:
            if isinstance(session, dict) and session:
                self._history_sessions[vid] = session
            self._history_dirty = True
            # a conta pode demorar alguns segundos para listar o vídeo em FEhistory: tenta de novo
            # (sem forçar se o usuário não estiver na aba) quando a gravação estiver mais velha
            self._history_refresh_timer.start(8000)

        def fail(_m: str, _tb: str) -> None:
            return

        run_async(work, on_done=done, on_error=fail)

    def _note_history_item(self, request) -> None:
        """Coloca o vídeo no topo da aba Histórico assim que ele começa (feedback imediato)."""
        vid = str(getattr(request, "id", "") or "")
        if not vid:
            return
        try:
            item = {
                "id": vid, "video_id": vid, "kind": "video", "title": str(getattr(request, "title", "") or ""),
                "channel": str(getattr(request, "channel", "") or ""),
                "channel_id": str(getattr(request, "channel_id", "") or ""),
                "channel_ref": str(getattr(request, "channel_slug", "") or ""),
                "thumbnail": str(getattr(request, "thumbnail", "") or ""),
                "avatar": str(getattr(request, "avatar", "") or ""),
                "duration_text": str((getattr(request, "extra", None) or {}).get("duration_text") or ""),
                "viewers": None, "category": "", "published": "", "later": False, "verified": False,
                "live": False, "short": False, "history_optimistic": True,
            }
            if not item["title"]:
                info = self._video_info or {}
                if str(info.get("video_id") or "") == vid:
                    item["title"] = str(info.get("title") or "")
                    item["channel"] = item["channel"] or str(info.get("channel") or "")
            self._history_recent = [it for it in self._history_recent if it.get("id") != vid]
            self._history_recent.insert(0, item)
            del self._history_recent[60:]
            if self._current_page == "history" and self._history_loaded:
                # já está na aba: atualiza a lista na hora, sem esperar o servidor
                self._prepend_history_rows(self._history_recent[0])
        except Exception:  # noqa: BLE001
            pass

    def on_playback_progress(self, request, watched: float) -> None:
        """Progresso periódico (a cada ~15 s): envia ``watchtime`` para o histórico da conta."""
        if request is None or getattr(request, "platform", "") != "youtube":
            return
        vid = str(getattr(request, "id", "") or "")
        session = self._history_sessions.get(vid)
        if not session or not self._logged():
            return
        try:
            self.yt.client.record_playback_watchtime(session, seconds=float(watched or 0.0))
        except Exception:  # noqa: BLE001
            pass

    def on_playback_closed(self, request, watched: float) -> None:
        """A tela do vídeo foi fechada: encerra a sessão no histórico (watchtime final)."""
        if request is None or getattr(request, "platform", "") != "youtube":
            return
        if getattr(request, "kind", "") == "live" or getattr(request, "live", False):
            # a live saiu do player (encerrou ou o usuário fechou): a lista de Inscrições pode
            # estar mostrando essa live antiga — atualiza se a aba estiver aberta
            self._invalidate_subs()
            return
        vid = str(getattr(request, "id", "") or "")
        session = self._history_sessions.pop(vid, None)
        if not session:
            return
        try:
            self.yt.client.record_playback_end(session, seconds=float(watched or 0.0))
        except Exception:  # noqa: BLE001
            pass
        self._history_dirty = True
        self._history_refresh_timer.start(4000)

    def on_playback_ended(self, request, watched: float) -> None:
        """A reprodução terminou (EOF): encerra o beacon; o vídeo fica no topo do Histórico."""
        self.on_playback_closed(request, watched)

    def _refresh_history_after_play(self) -> None:
        """Recarrega a aba Histórico (se estiver aberta) depois do beacon ser processado."""
        if self._current_page != "history" or not self._logged():
            return
        self._load_history(force=True)

    def _prepend_history_rows(self, item: dict) -> None:
        """Atualiza a grade do Histórico com o item recém-assistido (topo), sem recarregar tudo."""
        try:
            norm = [_yt_item(item)]
            later_ids = self.yt._later_ids
            for it in norm:
                it["later"] = it["id"] in later_ids or self.yt.is_in_watch_later(it["id"])
            cur = list(getattr(self, "_history_items", []) or [])
            cur = [c for c in cur if c.get("id") != norm[0]["id"]]
            merged = norm + cur
            self._history_items = merged
            videos = [it for it in merged if not it.get("short")]
            self.history_grid.set_items(videos, empty_text="Você ainda não assistiu a nenhum vídeo ou Short neste canal/conta. Assista a algo e volte aqui para rever.")
        except Exception:  # noqa: BLE001
            pass

    # ---- deep link ------------------------------------------------------------------
    def open_deep_link(self, value: str) -> None:
        value = (value or "").strip()
        if not value:
            return
        m = re.search(r"(?:watch\?v=|youtu\.be/|shorts/|live/)([A-Za-z0-9_-]{11})", value)
        if not m and re.match(r"^[A-Za-z0-9_-]{11}$", value):
            m = re.match(r"^([A-Za-z0-9_-]{11})$", value)
        if m:
            vid = m.group(1)
            self._play_yt_item({"kind": "video", "id": vid, "title": ""}, open_page=True)
            return
        if "@" in value or "/channel/" in value or re.match(r"^UC[0-9A-Za-z_-]{22}$", value):
            self.open_channel(value)
            return
        self.show_page("search")
        self.search_edit.setText(value)
        self._run_search()
