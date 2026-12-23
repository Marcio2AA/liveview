"""Workspace da Twitch: Explorar (lives em destaque), Seguindo, Buscar e Canal (ao vivo, VODs, Sobre)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .cards import CardGrid, CategoryGrid, ChannelRow, VideoRow, chip_button, page_header
from .icons import icon
from .platforms.twitch import TwitchAdapter
from .util import format_count, format_datetime_pt
from .widgets import AvatarWidget, make_scroll
from .workers import run_async
from .workspace_base import PlatformWorkspace
from .workspace_kick import _cta_panel, _is_auth_error


def live_item_from_stream(s: dict) -> dict:
    login_name = str(s.get("login") or s.get("channel_slug") or "")
    return {
        "kind": "live", "platform": "twitch", "id": "", "title": str(s.get("title") or ""),
        "channel": str(s.get("display_name") or s.get("channel") or login_name), "channel_slug": login_name,
        "channel_id": str(s.get("channel_id") or s.get("id") or ""), "avatar": str(s.get("avatar") or ""),
        "thumbnail": str(s.get("thumbnail") or ""), "live": True, "viewers": s.get("viewers") or 0,
        "category": str(s.get("category") or ""), "verified": False,
    }


def live_item_from_followed(c: dict) -> dict:
    login_name = str(c.get("login") or "")
    return {
        "kind": "live", "platform": "twitch", "id": "", "title": str(c.get("title") or ""),
        "channel": str(c.get("display_name") or login_name), "channel_slug": login_name,
        "channel_id": str(c.get("id") or ""), "avatar": str(c.get("avatar") or ""), "thumbnail": "",
        "live": bool(c.get("is_live")), "viewers": c.get("viewers"), "category": str(c.get("category") or ""),
        "verified": False,
    }


def live_item_from_channel(ch: dict) -> dict:
    live = ch.get("live") or {}
    login_name = str(ch.get("login") or "")
    return {
        "kind": "live", "platform": "twitch", "id": "", "title": str(live.get("title") or ""),
        "channel": str(ch.get("username") or login_name), "channel_slug": login_name,
        "channel_id": str(ch.get("id") or ""), "avatar": str(ch.get("avatar") or ""),
        "thumbnail": str(ch.get("banner") or ""), "live": True, "viewers": live.get("viewers") or 0,
        "category": str(live.get("category") or ""), "verified": bool(ch.get("verified")),
        "chat": {"channel": {
            "slug": login_name, "login": login_name, "username": str(ch.get("username") or login_name),
            "id": str(ch.get("id") or ""), "title": str(live.get("title") or ""), "chat_modes": [],
        }},
    }


def vod_item_tw(ch: dict, vod: dict) -> dict:
    login_name = str(ch.get("login") or "")
    return {
        "kind": "vod", "platform": "twitch", "id": str(vod.get("id") or ""),
        "title": str(vod.get("title") or "Sem título"), "channel": str(ch.get("username") or login_name),
        "channel_slug": login_name, "channel_id": str(ch.get("id") or ""), "avatar": str(ch.get("avatar") or ""),
        "thumbnail": str(vod.get("thumbnail") or ""), "live": False, "viewers": vod.get("views") or 0,
        "duration": float(vod.get("length_seconds") or 0),
        "published": format_datetime_pt(vod.get("published_at") or "", "%d/%m/%Y"),
        "category": str(vod.get("category") or ""),
    }


class TwitchWorkspace(PlatformWorkspace):
    def __init__(self, adapter: TwitchAdapter, loader, parent: QWidget | None = None) -> None:
        self.twitch = adapter
        self._explore_loaded = False
        self._explore_gen = 0
        self._categories_loaded = False
        self._categories_gen = 0
        self._cat_streams_gen = 0
        self._current_cat: dict | None = None
        self._following_gen = 0
        self._following_loading = False
        self._following_loaded = False
        self._following_dirty = True
        self._following_logins: set[str] = set()
        self._search_gen = 0
        self._channel_gen = 0
        self._channel: dict | None = None
        self._channel_login = ""
        self._channel_following = False
        self._channel_vod_rows: list[VideoRow] = []
        self._following_rows: list[QWidget] = []
        self._search_rows: list[QWidget] = []
        self._follow_busy = False
        super().__init__(adapter, loader, parent)

    # ======================================================================
    def nav_items(self) -> list[tuple[str, str, str]]:
        return [
            ("explore", "Em alta", "trending"),
            ("categories", "Categorias", "grid"),
            ("following", "Seguindo", "heart"),
        ]

    def _build_pages(self) -> None:
        self.register_page("explore", self._build_explore_page())
        self.register_page("categories", self._build_categories_page())
        self.register_page("following", self._build_following_page())
        self.register_page("search", self._build_search_page())
        self.register_page("channel", self._build_channel_page())
        self.show_page("explore")

    # ---- Explorar -------------------------------------------------------
    def _build_explore_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        self.explore_refresh = QPushButton("Atualizar")
        self.explore_refresh.setIcon(icon("refresh", "#efeff1", 15))
        self.explore_refresh.setIconSize(QSize(15, 15))
        self.explore_refresh.setCursor(Qt.PointingHandCursor)
        self.explore_refresh.clicked.connect(self._load_explore)
        head, _ = page_header("Explorar", "Lives em destaque na Twitch agora", right_widgets=[self.explore_refresh])
        lay.addWidget(head)
        self.explore_status = QLabel("")
        self.explore_status.setObjectName("mutedSmall")
        lay.addWidget(self.explore_status)
        self.explore_grid = CardGrid(self.loader, show_channel_btn=True)
        self.explore_grid.playRequested.connect(lambda item: self.play_item(item))
        self.explore_grid.multiRequested.connect(lambda item: self.play_item(item, multiview=True))
        self.explore_grid.channelRequested.connect(lambda item: self.open_channel(str(item.get("channel_slug") or "")))
        lay.addWidget(self.explore_grid, 1)
        return page

    def _load_explore(self) -> None:
        self._explore_gen += 1
        gen = self._explore_gen
        self.explore_refresh.setEnabled(False)
        if not self.explore_grid.items():
            self.explore_status.setText("Carregando lives em destaque…")
            self.explore_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.twitch.top_streams(),
                  on_done=lambda items, g=gen: self._on_explore(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_explore_error(msg, g))

    def _on_explore(self, items: list[dict], gen: int) -> None:
        if gen != self._explore_gen:
            return
        self.explore_refresh.setEnabled(True)
        self._explore_loaded = True
        norm = [live_item_from_stream(it) for it in (items or []) if it.get("login")]
        self.explore_grid.set_items(norm, empty_text="Nenhuma live em destaque encontrada agora.")
        if norm:
            from datetime import datetime

            self.explore_status.setText(f"{len(norm)} lives em destaque · atualizado às {datetime.now().strftime('%H:%M')}")
            self.explore_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.explore_status.setText("Nenhuma live em destaque encontrada agora.")
            self.explore_status.setStyleSheet("color: #ff9a1f; font-size: 12px;")

    def _on_explore_error(self, message: str, gen: int) -> None:
        if gen != self._explore_gen:
            return
        self.explore_refresh.setEnabled(True)
        self.explore_status.setText(f"Não foi possível carregar as lives da Twitch: {message}")
        self.explore_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        self.explore_status.setWordWrap(True)

    def _on_show_explore(self) -> None:
        if not self._explore_loaded and not self.explore_grid.items():
            self._load_explore()

    # ---- Categorias -----------------------------------------------------
    def _build_categories_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        self.cat_stack = QStackedWidget()

        # view 0: grade de categorias
        cats_host = QWidget()
        cl = QVBoxLayout(cats_host)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(8)
        self.cat_refresh = QPushButton("Atualizar")
        self.cat_refresh.setIcon(icon("refresh", "#efeff1", 15))
        self.cat_refresh.setIconSize(QSize(15, 15))
        self.cat_refresh.setCursor(Qt.PointingHandCursor)
        self.cat_refresh.clicked.connect(self._load_categories)
        head, _ = page_header("Categorias", "Categorias mais vistas na Twitch agora",
                              right_widgets=[self.cat_refresh])
        cl.addWidget(head)
        self.cat_status = QLabel("")
        self.cat_status.setObjectName("mutedSmall")
        cl.addWidget(self.cat_status)
        self.cat_grid = CategoryGrid(self.loader)
        self.cat_grid.categoryClicked.connect(self._on_category_clicked)
        cl.addWidget(self.cat_grid, 1)
        self.cat_stack.addWidget(cats_host)

        # view 1: lives da categoria selecionada
        streams_host = QWidget()
        sl = QVBoxLayout(streams_host)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)
        top = QHBoxLayout()
        self.cat_back = QPushButton("  Categorias")
        self.cat_back.setObjectName("ghostBtn")
        self.cat_back.setIcon(icon("chevron_left", "#efeff1", 16))
        self.cat_back.setIconSize(QSize(16, 16))
        self.cat_back.setCursor(Qt.PointingHandCursor)
        self.cat_back.clicked.connect(lambda: self.cat_stack.setCurrentIndex(0))
        top.addWidget(self.cat_back, 0, Qt.AlignLeft)
        self.cat_title = QLabel("Categoria")
        self.cat_title.setStyleSheet("font-size: 18px; font-weight: 800; color: #efeff1;")
        top.addWidget(self.cat_title)
        top.addStretch(1)
        self.cat_streams_refresh = QPushButton("Atualizar")
        self.cat_streams_refresh.setIcon(icon("refresh", "#efeff1", 15))
        self.cat_streams_refresh.setIconSize(QSize(15, 15))
        self.cat_streams_refresh.setCursor(Qt.PointingHandCursor)
        self.cat_streams_refresh.clicked.connect(
            lambda: self._load_category_streams(str((self._current_cat or {}).get("slug") or "")))
        top.addWidget(self.cat_streams_refresh)
        sl.addLayout(top)
        self.cat_streams_status = QLabel("")
        self.cat_streams_status.setObjectName("mutedSmall")
        sl.addWidget(self.cat_streams_status)
        self.cat_streams_grid = CardGrid(self.loader, show_channel_btn=True)
        self.cat_streams_grid.playRequested.connect(lambda item: self.play_item(item))
        self.cat_streams_grid.multiRequested.connect(lambda item: self.play_item(item, multiview=True))
        self.cat_streams_grid.channelRequested.connect(
            lambda item: self.open_channel(str(item.get("channel_slug") or "")))
        sl.addWidget(self.cat_streams_grid, 1)
        self.cat_stack.addWidget(streams_host)

        lay.addWidget(self.cat_stack, 1)
        return page

    def _on_show_categories(self) -> None:
        if not self._categories_loaded and not self.cat_grid.items():
            self._load_categories()

    def _load_categories(self) -> None:
        self._categories_gen += 1
        gen = self._categories_gen
        self.cat_refresh.setEnabled(False)
        if not self.cat_grid.items():
            self.cat_status.setText("Carregando categorias…")
            self.cat_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.twitch.top_categories(48),
                  on_done=lambda items, g=gen: self._on_categories(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_categories_error(msg, g))

    def _on_categories(self, items: list[dict], gen: int) -> None:
        if gen != self._categories_gen:
            return
        self.cat_refresh.setEnabled(True)
        self._categories_loaded = True
        self.cat_grid.set_items(items or [], empty_text="Nenhuma categoria encontrada.")
        if items:
            self.cat_status.setText(f"{len(items)} categorias mais vistas agora")
            self.cat_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.cat_status.setText("Nenhuma categoria encontrada.")
            self.cat_status.setStyleSheet("color: #ff9a1f; font-size: 12px;")

    def _on_categories_error(self, message: str, gen: int) -> None:
        if gen != self._categories_gen:
            return
        self.cat_refresh.setEnabled(True)
        self.cat_status.setText(f"Não foi possível carregar as categorias: {message}")
        self.cat_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        self.cat_status.setWordWrap(True)

    def _on_category_clicked(self, cat: dict) -> None:
        self._current_cat = cat
        self.cat_title.setText(str(cat.get("name") or "Categoria"))
        self.cat_streams_grid.set_items([])
        self.cat_stack.setCurrentIndex(1)
        self._load_category_streams(str(cat.get("slug") or ""))

    def _load_category_streams(self, slug: str) -> None:
        if not slug:
            return
        self._cat_streams_gen += 1
        gen = self._cat_streams_gen
        self.cat_streams_refresh.setEnabled(False)
        self.cat_streams_status.setText("Carregando lives desta categoria…")
        self.cat_streams_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.twitch.category_streams(slug, 30),
                  on_done=lambda items, g=gen: self._on_category_streams(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_category_streams_error(msg, g))

    def _on_category_streams(self, items: list[dict], gen: int) -> None:
        if gen != self._cat_streams_gen:
            return
        self.cat_streams_refresh.setEnabled(True)
        norm = [live_item_from_stream(it) for it in (items or []) if it.get("login")]
        self.cat_streams_grid.set_items(norm, empty_text="Nenhuma live ao vivo nesta categoria agora.")
        if norm:
            self.cat_streams_status.setText(f"{len(norm)} lives ao vivo")
            self.cat_streams_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.cat_streams_status.setText("Nenhuma live ao vivo nesta categoria agora.")
            self.cat_streams_status.setStyleSheet("color: #ff9a1f; font-size: 12px;")

    def _on_category_streams_error(self, message: str, gen: int) -> None:
        if gen != self._cat_streams_gen:
            return
        self.cat_streams_refresh.setEnabled(True)
        self.cat_streams_status.setText(f"Não foi possível carregar as lives: {message}")
        self.cat_streams_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        self.cat_streams_status.setWordWrap(True)

    # ---- Seguindo -------------------------------------------------------
    def _build_following_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        self.following_refresh = QPushButton("Atualizar")
        self.following_refresh.setIcon(icon("refresh", "#efeff1", 15))
        self.following_refresh.setIconSize(QSize(15, 15))
        self.following_refresh.setCursor(Qt.PointingHandCursor)
        self.following_refresh.clicked.connect(lambda: self._load_following(force=True))
        head, _ = page_header("Seguindo", "Canais que você segue na Twitch (ao vivo primeiro)", right_widgets=[self.following_refresh])
        lay.addWidget(head)
        self.following_status = QLabel("")
        self.following_status.setObjectName("mutedSmall")
        self.following_status.setWordWrap(True)
        lay.addWidget(self.following_status)
        self.following_stack = QStackedWidget()
        self.following_list_host = QWidget()
        self.following_list_layout = QVBoxLayout(self.following_list_host)
        self.following_list_layout.setContentsMargins(0, 2, 4, 10)
        self.following_list_layout.setSpacing(6)
        self.following_list_layout.addStretch(1)
        self.following_stack.addWidget(make_scroll(self.following_list_host))
        cta, self.following_login_btn = _cta_panel(
            "Entre na sua conta Twitch para ver os canais que você segue.", "Entrar na Twitch")
        self.following_login_btn.clicked.connect(lambda: self.loginRequested.emit("twitch"))
        self.following_stack.addWidget(cta)
        lay.addWidget(self.following_stack, 1)
        return page

    def _clear_rows(self, layout, rows: list[QWidget]) -> None:
        for w in rows:
            layout.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        rows.clear()

    def _load_following(self, *, force: bool = False) -> None:
        if not self.account:
            self.following_stack.setCurrentIndex(1)
            self.following_status.setText("")
            self.following_refresh.setEnabled(False)
            return
        self.following_refresh.setEnabled(True)
        self.following_stack.setCurrentIndex(0)
        if self._following_loading or (self._following_loaded and not force and not self._following_dirty):
            return
        self._following_loading = True
        self._following_gen += 1
        gen = self._following_gen
        if not self._following_rows:
            self.following_status.setText("Carregando canais seguidos…")
            self.following_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.twitch.get_followed(),
                  on_done=lambda items, g=gen: self._on_following(items, g),
                  on_error=lambda msg, tb, g=gen: self._on_following_error(msg, g))

    def _on_following(self, items: list[dict], gen: int) -> None:
        if gen != self._following_gen:
            return
        self._following_loading = False
        self._following_loaded = True
        self._following_dirty = False
        self._following_logins = {str(c.get("login") or "") for c in items}
        self._clear_rows(self.following_list_layout, self._following_rows)
        live_count = sum(1 for c in items if c.get("is_live"))
        if not items:
            self.following_status.setText("Você ainda não segue nenhum canal na Twitch. Use Explorar ou Buscar e clique em Seguir.")
            self.following_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        else:
            self.following_status.setText(
                f"{len(items)} canal(is) seguido(s)" + (f" · {live_count} ao vivo" if live_count else "")
                + (" · mostrando os 100 primeiros (a Twitch limita a listagem completa)" if getattr(self.twitch.client, "followed_truncated", False) else "")
            )
            self.following_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        for it in items:
            login_name = str(it.get("login") or "")
            item = live_item_from_followed(it)
            row = ChannelRow(item, self.loader)
            row.openRequested.connect(lambda _i, s=login_name: self.open_channel(s))
            row.playRequested.connect(lambda it2: self.play_item(it2))
            row.multiRequested.connect(lambda it2: self.play_item(it2, multiview=True))
            self.following_list_layout.insertWidget(self.following_list_layout.count() - 1, row)
            self._following_rows.append(row)
        self._update_channel_follow_ui()

    def _on_following_error(self, message: str, gen: int) -> None:
        if gen != self._following_gen:
            return
        self._following_loading = False
        self.following_status.setText(f"Não foi possível carregar os canais seguidos: {message}")
        self.following_status.setStyleSheet("color: #ff8080; font-size: 12px;")
        if _is_auth_error(message):
            self.authInvalid.emit("twitch", message)

    def _on_show_following(self) -> None:
        self._load_following(force=False)

    # ---- Buscar ---------------------------------------------------------
    def _build_search_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 12, 20, 8)
        lay.setSpacing(8)
        head, _ = page_header("Buscar canais", "Encontre streamers e canais da Twitch pelo nome")
        lay.addWidget(head)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Nome do canal ou streamer…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(38)
        self.search_edit.returnPressed.connect(self._run_search)
        row.addWidget(self.search_edit, 1)
        self.search_btn = QPushButton("Buscar")
        self.search_btn.setObjectName("accentBtn")
        self.search_btn.setIcon(icon("search", "#ffffff", 16))
        self.search_btn.setIconSize(QSize(16, 16))
        self.search_btn.setMinimumHeight(38)
        self.search_btn.setCursor(Qt.PointingHandCursor)
        self.search_btn.clicked.connect(self._run_search)
        row.addWidget(self.search_btn)
        lay.addLayout(row)
        self.search_status = QLabel("Digite o nome de um canal e pressione Enter para buscar.")
        self.search_status.setObjectName("muted")
        self.search_status.setWordWrap(True)
        lay.addWidget(self.search_status)
        self.search_list_host = QWidget()
        self.search_list_layout = QVBoxLayout(self.search_list_host)
        self.search_list_layout.setContentsMargins(0, 2, 4, 10)
        self.search_list_layout.setSpacing(6)
        self.search_list_layout.addStretch(1)
        lay.addWidget(make_scroll(self.search_list_host), 1)
        return page

    def _on_show_search(self) -> None:
        self.search_edit.setFocus()

    def _run_search(self) -> None:
        query = self.search_edit.text().strip()
        if not query:
            self.search_status.setText("Digite o nome de um canal para buscar.")
            return
        self._search_gen += 1
        gen = self._search_gen
        self._clear_rows(self.search_list_layout, self._search_rows)
        self.search_btn.setEnabled(False)
        self.search_status.setText(f"Buscando por “{query}”…")
        self.search_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        run_async(lambda: self.twitch.search(query),
                  on_done=lambda items, g=gen, q=query: self._on_search(items, g, q),
                  on_error=lambda msg, tb, g=gen, q=query: self._on_search_error(msg, g, q))

    def _on_search(self, items: list[dict], gen: int, query: str) -> None:
        if gen != self._search_gen:
            return
        self.search_btn.setEnabled(True)
        self._clear_rows(self.search_list_layout, self._search_rows)
        if not items:
            self.search_status.setText(f"Nenhum canal encontrado para “{query}”.")
            self.search_status.setStyleSheet("color: #ff9a1f; font-size: 12px;")
            return
        self.search_status.setText(f"{len(items)} canal(is) encontrado(s) para “{query}”")
        self.search_status.setStyleSheet("color: #9a9aa5; font-size: 12px;")
        for it in items[:60]:
            login_name = str(it.get("login") or "")
            item = {
                "kind": "live", "platform": "twitch", "id": "", "title": "", "channel": str(it.get("display_name") or login_name),
                "channel_slug": login_name, "channel_id": str(it.get("channel_id") or ""), "avatar": str(it.get("avatar") or ""),
                "thumbnail": "", "live": bool(it.get("is_live")), "viewers": it.get("viewers"),
                "category": str(it.get("category") or ""), "verified": False,
                "subtitle": f"{format_count(it.get('followers'))} seguidores · twitch.tv/{login_name}",
            }
            row = ChannelRow(item, self.loader)
            row.openRequested.connect(lambda _i, s=login_name: self.open_channel(s))
            row.playRequested.connect(lambda it2: self.play_item(it2))
            row.multiRequested.connect(lambda it2: self.play_item(it2, multiview=True))
            self.search_list_layout.insertWidget(self.search_list_layout.count() - 1, row)
            self._search_rows.append(row)

    def _on_search_error(self, message: str, gen: int, query: str) -> None:
        if gen != self._search_gen:
            return
        self.search_btn.setEnabled(True)
        self.search_status.setText(f"Falha na busca: {message}")
        self.search_status.setStyleSheet("color: #ff8080; font-size: 12px;")

    # ---- Canal ----------------------------------------------------------
    def _build_channel_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 10, 20, 8)
        lay.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        self.ch_back_btn = QPushButton()
        self.ch_back_btn.setObjectName("iconBtn")
        self.ch_back_btn.setIcon(icon("back", "#adadb8", 19))
        self.ch_back_btn.setIconSize(QSize(19, 19))
        self.ch_back_btn.setFixedSize(32, 32)
        self.ch_back_btn.setToolTip("Voltar")
        self.ch_back_btn.setCursor(Qt.PointingHandCursor)
        self.ch_back_btn.clicked.connect(lambda: self.show_page("explore" if self._explore_loaded else "following"))
        hdr.addWidget(self.ch_back_btn, 0, Qt.AlignVCenter)

        self.ch_avatar = AvatarWidget(48)
        hdr.addWidget(self.ch_avatar, 0, Qt.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(1)
        nrow = QHBoxLayout()
        nrow.setSpacing(6)
        self.ch_name = QLabel("Carregando…")
        self.ch_name.setObjectName("channelName")
        self.ch_name.setTextFormat(Qt.PlainText)
        nrow.addWidget(self.ch_name)
        self.ch_verified = QLabel()
        self.ch_verified.setPixmap(icon("check", "#ff7a1a", 15).pixmap(15, 15))
        self.ch_verified.setToolTip("Canal parceiro/verificado")
        self.ch_verified.setVisible(False)
        nrow.addWidget(self.ch_verified)
        self.ch_live_pill = QLabel("● AO VIVO")
        self.ch_live_pill.setObjectName("livePill")
        self.ch_live_pill.setVisible(False)
        nrow.addWidget(self.ch_live_pill)
        self.ch_offline_pill = QLabel("OFFLINE")
        self.ch_offline_pill.setObjectName("offlinePill")
        self.ch_offline_pill.setVisible(False)
        nrow.addWidget(self.ch_offline_pill)
        nrow.addStretch(1)
        info.addLayout(nrow)
        self.ch_sub = QLabel("")
        self.ch_sub.setObjectName("mutedSmall")
        self.ch_sub.setTextFormat(Qt.PlainText)
        info.addWidget(self.ch_sub)
        hdr.addLayout(info, 1)

        self.ch_watch_btn = QPushButton("Assistir")
        self.ch_watch_btn.setObjectName("accentBtn")
        self.ch_watch_btn.setIcon(icon("play", "#ffffff", 15))
        self.ch_watch_btn.setIconSize(QSize(15, 15))
        self.ch_watch_btn.setCursor(Qt.PointingHandCursor)
        self.ch_watch_btn.setToolTip("Assistir à live na tela selecionada do player")
        self.ch_watch_btn.clicked.connect(self._watch_live)
        self.ch_watch_btn.setVisible(False)
        hdr.addWidget(self.ch_watch_btn, 0, Qt.AlignVCenter)

        self.ch_multi_btn = chip_button("Multiview", "plus", tip="Adicionar a live em outra tela do multiview")
        self.ch_multi_btn.clicked.connect(self._multi_live)
        self.ch_multi_btn.setVisible(False)
        hdr.addWidget(self.ch_multi_btn, 0, Qt.AlignVCenter)

        self.ch_follow_btn = QPushButton("Seguir")
        self.ch_follow_btn.setCursor(Qt.PointingHandCursor)
        self.ch_follow_btn.setMinimumWidth(96)
        self.ch_follow_btn.clicked.connect(self._toggle_follow)
        self.ch_follow_btn.setVisible(False)
        hdr.addWidget(self.ch_follow_btn, 0, Qt.AlignVCenter)

        self.ch_refresh_btn = chip_button("Atualizar", "refresh", tip="Atualizar dados do canal, da live e dos VODs")
        self.ch_refresh_btn.clicked.connect(lambda: self.open_channel(self._channel_login, reload=True))
        hdr.addWidget(self.ch_refresh_btn, 0, Qt.AlignVCenter)
        lay.addLayout(hdr)

        self.ch_title = QLabel("")
        self.ch_title.setWordWrap(True)
        self.ch_title.setTextFormat(Qt.PlainText)
        self.ch_title.setStyleSheet("font-size: 13px; font-weight: 700; color: #efeff1;")
        self.ch_title.setVisible(False)
        lay.addWidget(self.ch_title)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(2)
        self.ch_tab_buttons: dict[int, QPushButton] = {}
        for idx, label in enumerate(("Ao Vivo", "VODs", "Sobre")):
            btn = QPushButton(label)
            btn.setObjectName("tabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, i=idx: self._channel_set_tab(i))
            tabs_row.addWidget(btn)
            self.ch_tab_buttons[idx] = btn
        tabs_row.addStretch(1)
        self.ch_tab_status = QLabel("")
        self.ch_tab_status.setObjectName("mutedSmall")
        tabs_row.addWidget(self.ch_tab_status)
        lay.addLayout(tabs_row)

        self.ch_tab_stack = QStackedWidget()
        live_tab = QWidget()
        lt = QVBoxLayout(live_tab)
        lt.setContentsMargins(2, 8, 6, 6)
        lt.setSpacing(4)
        self.ch_live_title = QLabel("")
        self.ch_live_title.setWordWrap(True)
        self.ch_live_title.setTextFormat(Qt.PlainText)
        self.ch_live_title.setStyleSheet("font-size: 13px; font-weight: 700;")
        lt.addWidget(self.ch_live_title)
        self.ch_live_meta = QLabel("")
        self.ch_live_meta.setObjectName("muted")
        self.ch_live_meta.setWordWrap(True)
        self.ch_live_meta.setTextFormat(Qt.PlainText)
        lt.addWidget(self.ch_live_meta)
        lt.addStretch(1)
        self.ch_tab_stack.addWidget(make_scroll(live_tab))

        vods_tab = QWidget()
        vl = QVBoxLayout(vods_tab)
        vl.setContentsMargins(0, 6, 4, 0)
        vl.setSpacing(4)
        self.ch_vods_status = QLabel("")
        self.ch_vods_status.setObjectName("mutedSmall")
        vl.addWidget(self.ch_vods_status)
        self.ch_vods_host = QWidget()
        self.ch_vods_layout = QVBoxLayout(self.ch_vods_host)
        self.ch_vods_layout.setContentsMargins(0, 0, 4, 8)
        self.ch_vods_layout.setSpacing(6)
        self.ch_vods_layout.addStretch(1)
        vl.addWidget(make_scroll(self.ch_vods_host), 1)
        self.ch_tab_stack.addWidget(vods_tab)

        about_tab = QWidget()
        al = QVBoxLayout(about_tab)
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
        self.ch_tab_stack.addWidget(make_scroll(about_tab))
        lay.addWidget(self.ch_tab_stack, 1)
        self._channel_set_tab(0)
        return page

    def _channel_set_tab(self, idx: int) -> None:
        if idx not in self.ch_tab_buttons:
            return
        for i, btn in self.ch_tab_buttons.items():
            btn.setChecked(i == idx)
        self.ch_tab_stack.setCurrentIndex(idx)

    def open_channel(self, login_name: str, *, reload: bool = False) -> None:
        login_name = (login_name or "").strip().lower()
        if not login_name:
            return
        # Ao entrar no canal (mesmo que já seja o aberto), todas as abas são recarregadas:
        # Ao Vivo (canal + live), VODs e Sobre — sem esperar o botão Atualizar.
        self._channel_gen += 1
        gen = self._channel_gen
        self._channel_login = login_name
        self._channel = None
        self._channel_following = login_name in self._following_logins
        self._clear_rows(self.ch_vods_layout, self._channel_vod_rows)
        self.ch_name.setText(login_name)
        self.ch_verified.setVisible(False)
        self.ch_live_pill.setVisible(False)
        self.ch_offline_pill.setVisible(False)
        self.ch_avatar.set_avatar("", login_name, self.loader)
        self.ch_sub.setText("Carregando canal…")
        self.ch_title.setVisible(False)
        self.ch_watch_btn.setVisible(False)
        self.ch_multi_btn.setVisible(False)
        self.ch_follow_btn.setVisible(False)
        self.ch_live_title.setText("")
        self.ch_live_meta.setText("")
        self.ch_bio.setText("")
        self.ch_about_meta.setText("")
        self.ch_vods_status.setText("Carregando VODs…")
        self.ch_tab_status.setText("")
        self.ch_tab_buttons[0].setText("Ao Vivo")
        self.ch_tab_buttons[1].setText("VODs")
        self.ch_tab_buttons[2].setText("Sobre")
        self._channel_set_tab(0)
        self.show_page("channel")
        run_async(lambda l=login_name: self.twitch.get_channel(l),
                  on_done=lambda ch, g=gen: self._on_channel(ch, g),
                  on_error=lambda msg, tb, g=gen: self._on_channel_error(msg, g))
        if self.account and not self._following_loaded and not self._following_loading:
            self._load_following(force=False)

    def _on_channel_error(self, message: str, gen: int) -> None:
        if gen != self._channel_gen:
            return
        self.ch_sub.setText("Não foi possível carregar este canal.")
        self.ch_live_title.setText("Canal indisponível")
        self.ch_live_meta.setText(message)
        self.ch_vods_status.setText("")
        self.ch_tab_buttons[1].setText("VODs")
        self.ch_tab_status.setText("")
        self.toastRequested.emit(f"Não foi possível carregar {self._channel_login}: {message}")

    def _on_channel(self, ch: dict, gen: int) -> None:
        if gen != self._channel_gen:
            return
        self._channel = ch
        self._channel_login = str(ch.get("login") or self._channel_login)
        self._channel_following = self._channel_login in self._following_logins
        username = str(ch.get("username") or self._channel_login)
        self.ch_name.setText(username)
        self.ch_verified.setVisible(bool(ch.get("verified")))
        self.ch_avatar.set_avatar(ch.get("avatar") or "", username, self.loader)
        live = ch.get("live")
        is_live = bool(ch.get("is_live") and live)
        parts = [f"{format_count(ch.get('followers'))} seguidores"]
        if is_live:
            self.ch_live_pill.setVisible(True)
            self.ch_offline_pill.setVisible(False)
            if live.get("viewers") is not None:
                parts.append(f"{format_count(live['viewers'])} assistindo")
            if live.get("category"):
                parts.append(str(live["category"]))
        else:
            self.ch_live_pill.setVisible(False)
            self.ch_offline_pill.setVisible(True)
        self.ch_sub.setText(" · ".join(parts))
        self.ch_watch_btn.setVisible(is_live)
        self.ch_multi_btn.setVisible(is_live)
        if is_live:
            title = str(live.get("title") or "Sem título")
            self.ch_title.setText(title)
            self.ch_title.setVisible(True)
            self.ch_live_title.setText(title)
            meta_bits = []
            if live.get("category"):
                meta_bits.append(str(live["category"]))
            if live.get("viewers") is not None:
                meta_bits.append(f"{format_count(live['viewers'])} assistindo")
            clock = format_datetime_pt(live.get("start_time") or "", "%H:%M")
            if clock:
                meta_bits.append(f"iniciada às {clock}")
            self.ch_live_meta.setText(" · ".join(meta_bits))
        else:
            self.ch_title.setVisible(False)
            self.ch_live_title.setText(f"{username} está offline no momento")
            self.ch_live_meta.setText("Assista a uma gravação na aba VODs ou volte quando o canal entrar ao vivo.")
        bio = str(ch.get("bio") or "")
        self.ch_bio.setText(bio if bio else "Este canal não tem descrição.")
        self.ch_bio.setStyleSheet(
            "font-size: 13px; color: #dcdce0;" if bio else "font-size: 13px; color: #7a7a85; font-style: italic;"
        )
        about = [f"Canal: {username}", f"Seguidores: {format_count(ch.get('followers'))}"]
        if ch.get("created_at"):
            about.append(f"Criado em: {format_datetime_pt(ch.get('created_at'), '%d/%m/%Y')}")
        if ch.get("is_partner"):
            about.append("Parceiro da Twitch")
        about.append(f"twitch.tv/{self._channel_login}")
        self.ch_about_meta.setText("\n".join(about))
        self._update_channel_follow_ui()
        run_async(lambda l=self._channel_login: self.twitch.get_channel_videos(l),
                  on_done=lambda vods, g=gen: self._on_vods(vods, g),
                  on_error=lambda msg, tb, g=gen: self._on_vods_error(msg, g))

    def _on_vods(self, vods: list[dict], gen: int) -> None:
        if gen != self._channel_gen or self._channel is None:
            return
        self._clear_rows(self.ch_vods_layout, self._channel_vod_rows)
        n = len(vods or [])
        self.ch_tab_buttons[1].setText(f"VODs ({n})" if n else "VODs")
        self.ch_vods_status.setText("" if n else "Nenhum VOD encontrado para este canal.")
        for vod in vods or []:
            item = vod_item_tw(self._channel, vod)
            row = VideoRow(item, self.loader, show_channel_btn=False)
            row.playRequested.connect(lambda it: self.play_item(it))
            row.multiRequested.connect(lambda it: self.play_item(it, multiview=True))
            self.ch_vods_layout.insertWidget(self.ch_vods_layout.count() - 1, row)
            self._channel_vod_rows.append(row)

    def _on_vods_error(self, message: str, gen: int) -> None:
        if gen != self._channel_gen:
            return
        self.ch_tab_buttons[1].setText("VODs")
        self.ch_vods_status.setText(f"Não foi possível carregar os VODs: {message}")

    def _update_channel_follow_ui(self) -> None:
        ch = self._channel
        if ch is None:
            self.ch_follow_btn.setVisible(False)
            return
        self.ch_follow_btn.setVisible(True)
        logged = self.account is not None
        if self._channel_following:
            self.ch_follow_btn.setText("Seguindo ✓")
            self.ch_follow_btn.setObjectName("")
            self.ch_follow_btn.setToolTip("Você segue este canal. Clique para deixar de seguir.")
            self.ch_follow_btn.setEnabled(logged and not self._follow_busy)
        else:
            self.ch_follow_btn.setText("Seguir")
            self.ch_follow_btn.setObjectName("accentBtn")
            self.ch_follow_btn.setToolTip("Seguir este canal" if logged else "Entre na sua conta para seguir canais")
            self.ch_follow_btn.setEnabled(not self._follow_busy)
        self.ch_follow_btn.style().unpolish(self.ch_follow_btn)
        self.ch_follow_btn.style().polish(self.ch_follow_btn)

    def _toggle_follow(self) -> None:
        ch = self._channel
        if ch is None or self._follow_busy:
            return
        if self.account is None:
            self.loginRequested.emit("twitch")
            return
        target_id = str(ch.get("id") or "")
        login_name = self._channel_login
        do_follow = not self._channel_following
        self._follow_busy = True
        self.ch_follow_btn.setText("Seguindo…" if do_follow else "Removendo…")
        self.ch_follow_btn.setEnabled(False)
        gen = self._channel_gen

        def work():
            if do_follow:
                self.twitch.follow(target_id)
            else:
                self.twitch.unfollow(target_id)

        def done(_res) -> None:
            self._follow_busy = False
            if do_follow:
                self._following_logins.add(login_name)
            else:
                self._following_logins.discard(login_name)
            if gen == self._channel_gen and self._channel_login == login_name:
                self._channel_following = do_follow
                self._update_channel_follow_ui()
            self._following_dirty = True
            if self._current_page == "following":
                self._load_following(force=True)
            self.followedChanged.emit()
            name = str((self._channel or {}).get("username") or login_name)
            self.toastRequested.emit(f"Agora você segue {name}." if do_follow else f"Você deixou de seguir {name}.")

        def fail(message: str, _tb: str) -> None:
            self._follow_busy = False
            if gen == self._channel_gen:
                self._update_channel_follow_ui()
            self.toastRequested.emit(f"Não foi possível atualizar o seguimento: {message}")
            if _is_auth_error(message):
                self.authInvalid.emit("twitch", message)

        run_async(work, on_done=done, on_error=fail)

    def _live_item(self) -> dict | None:
        ch = self._channel
        if not ch or not ch.get("is_live"):
            return None
        return live_item_from_channel(ch)

    def _watch_live(self) -> None:
        item = self._live_item()
        if item is not None:
            self.play_item(item)

    def _multi_live(self) -> None:
        item = self._live_item()
        if item is not None:
            self.play_item(item, multiview=True)

    # ======================================================================
    def _on_account_changed(self) -> None:
        self._following_loaded = False
        self._following_dirty = True
        self._following_logins.clear()
        self._clear_rows(self.following_list_layout, self._following_rows)
        if self.account:
            self._load_following(force=False)
        else:
            self._update_channel_follow_ui()
            if self._current_page == "following":
                self._load_following(force=False)

    def open_deep_link(self, value: str) -> None:
        value = (value or "").strip().strip("/")
        if not value:
            return
        if value.lower().startswith(("http://", "https://")):
            part = value.split("twitch.tv/", 1)[-1].split("?")[0].split("/")[0]
            self.open_channel(part)
            return
        self.open_channel(value.lower())
