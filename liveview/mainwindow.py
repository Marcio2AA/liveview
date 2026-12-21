"""Janela principal do LiveView — layout estilo TeleSpec:

    [ barra lateral 260px ] [ centro: páginas de navegação OU player central (multiview) ] [ chat 348px ]

A barra lateral escolhe a plataforma (Twitch | Kick | YouTube, um único controle segmentado) e mostra
a busca, a navegação, os canais seguidos/inscrições e "Tocando agora". O player (até 4 telas) é ÚNICO
e compartilhado: as plataformas se misturam nele, e o chat à direita é o da tela selecionada.
"""

from __future__ import annotations

import re
import time

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import __version__, config
from .auth import LoginDialog
from .icons import icon
from .images import ImageLoader
from .playerpage import PlayerController
from .sidebar import PLATFORM_COLORS, PLATFORM_NAMES, PLATFORM_ORDER, Sidebar
from .theme import build_qss
from .workers import run_async

FOLLOWED_TTL = 60.0  # s


class MainWindow(QMainWindow):
    def __init__(self, *, startup_channel: str = "") -> None:
        super().__init__()
        self.loader = ImageLoader(self)
        self.setWindowTitle(f"LiveView {__version__}")
        self.setMinimumSize(1080, 660)
        self.resize(1480, 900)
        self.setStyleSheet(build_qss())

        self.adapters: dict = {}
        self.workspaces: dict = {}
        self._platform = "kick"
        self._in_player = False
        self._login_open = False
        self._sidebar_visible = True
        self._cinema = False
        self._window_state_before_cinema = None
        self._geometry_before_cinema = None
        self._followed: dict[str, dict] = {}
        self._followed_gen: dict[str, int] = {}
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)
        self._stats_popup = None

        self._build_adapters()
        self.player = PlayerController(self.adapters, self.loader, self)
        self._build_ui()
        self._connect_player()
        self._restore_geometry()
        self._restore_sidebar_pref()
        self._restore_platform()
        self._validate_saved_sessions()

        start = (startup_channel or "").strip()
        if start:
            QTimer.singleShot(350, lambda: self.open_deep_link(start))

    # ------------------------------------------------------------------ setup
    def _build_adapters(self) -> None:
        try:
            from .platforms.kick import KickAdapter

            self.adapters["kick"] = KickAdapter()
        except Exception as exc:  # noqa: BLE001
            print(f"[LiveView] Kick indisponível: {exc}")
        try:
            from .platforms.twitch import TwitchAdapter

            self.adapters["twitch"] = TwitchAdapter()
        except Exception as exc:  # noqa: BLE001
            print(f"[LiveView] Twitch indisponível: {exc}")
        try:
            from .platforms.youtube import YouTubeAdapter

            self.adapters["youtube"] = YouTubeAdapter()
        except Exception as exc:  # noqa: BLE001
            print(f"[LiveView] YouTube indisponível: {exc}")

    def _workspace_class(self, platform: str):
        if platform == "kick":
            from .workspace_kick import KickWorkspace

            return KickWorkspace
        if platform == "twitch":
            from .workspace_twitch import TwitchWorkspace

            return TwitchWorkspace
        if platform == "youtube":
            from .workspace_youtube import YouTubeWorkspace

            return YouTubeWorkspace
        return None

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(root)

        # ===== barra lateral ==============================================
        self.sidebar = Sidebar()
        self.sidebar.set_loader(self.loader)
        layout.addWidget(self.sidebar)

        # ===== centro: navegação OU player =================================
        self.center = QStackedWidget()
        layout.addWidget(self.center, 1)

        self.browse_host = QWidget()
        self.browse_host.setObjectName("browseHost")
        bl = QVBoxLayout(self.browse_host)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        self.browse_stack = QStackedWidget()
        bl.addWidget(self.browse_stack)
        self.center.addWidget(self.browse_host)
        self.center.addWidget(self.player.page)
        self.center.setCurrentWidget(self.browse_host)

        # toast flutuante
        self.toast = QLabel("", self)
        self.toast.setObjectName("toast")
        self.toast.setAlignment(Qt.AlignCenter)
        self.toast.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.toast.setVisible(False)

        # sinais da barra lateral
        self.sidebar.platformChanged.connect(self._on_sidebar_platform)
        self.sidebar.connectRequested.connect(lambda pid: self.open_login(pid))
        self.sidebar.searchSubmitted.connect(self._on_sidebar_search)
        self.sidebar.navRequested.connect(self._on_sidebar_nav)
        self.sidebar.refreshRequested.connect(lambda: self._load_followed(self._platform, force=True))
        self.sidebar.playRequested.connect(lambda entry: self._on_sidebar_play(entry, multiview=False))
        self.sidebar.addRequested.connect(lambda entry: self._on_sidebar_play(entry, multiview=True))
        self.sidebar.channelRequested.connect(self._on_sidebar_channel)
        self.sidebar.nowPlayingClicked.connect(self._show_player)
        self.sidebar.stopAllClicked.connect(self.player.close_all)
        self.sidebar.avatarClicked.connect(self._show_account_menu)
        self.sidebar.collapseRequested.connect(self._toggle_sidebar)

        # abre o menu de contas ao clicar no avatar (o Sidebar emite a posição global)

    def _connect_player(self) -> None:
        p = self.player
        p.playbackLoading.connect(self._on_playback_loading)
        p.playbackStarted.connect(self._on_playback_started)
        p.playbackEnded.connect(self._on_playback_ended)
        p.selectionChanged.connect(self._on_player_selection)
        p.emptyChanged.connect(self._on_player_empty)
        p.openChannelRequested.connect(self._open_channel_for_request)
        p.browseBackRequested.connect(self._show_browse)
        p.loginRequested.connect(lambda pid: self.open_login(pid))
        p.authInvalid.connect(self._on_auth_invalid)
        p.toastRequested.connect(self.show_toast)
        p.fullscreenRequested.connect(lambda _on=True: self._set_cinema(True))
        p.sidebarToggleRequested.connect(self._toggle_sidebar)
        p.statsRequested.connect(self._toggle_stats_popup)
        p.selectionChanged.connect(lambda _r: self._stats_popup_refresh_selection())
        p.emptyChanged.connect(lambda _e: self._stats_popup_refresh_selection())

    def _restore_sidebar_pref(self) -> None:
        val = config.load_settings().get("sidebar_visible")
        self._sidebar_visible = True if val is None else bool(val)
        self.sidebar.setVisible(self._sidebar_visible)
        self.player.set_sidebar_visible(self._sidebar_visible)

    def _restore_geometry(self) -> None:
        g = config.load_settings().get("geometry")
        if isinstance(g, list) and len(g) == 4 and all(isinstance(v, int) for v in g):
            x, y, w, h = g
            if w >= 900 and h >= 600:
                self.setGeometry(x, y, w, h)
                self._ensure_on_screen()

    def _ensure_on_screen(self) -> None:
        try:
            from PySide6.QtGui import QGuiApplication

            center = self.frameGeometry().center()
            for screen in QGuiApplication.screens():
                if screen.availableGeometry().contains(center):
                    return
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                avail = screen.availableGeometry()
                self.move(avail.x() + max(0, (avail.width() - self.width()) // 2),
                          avail.y() + max(0, (avail.height() - self.height()) // 2))
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------------- workspaces
    def _ensure_workspace(self, platform: str):
        if platform in self.workspaces:
            return self.workspaces[platform]
        adapter = self.adapters.get(platform)
        if adapter is None:
            return None
        cls = self._workspace_class(platform)
        if cls is None:
            return None
        ws = cls(adapter, self.loader, self.player)
        ws.pageChanged.connect(lambda key, pid=platform: self._on_ws_page_changed(pid, key))
        ws.loginRequested.connect(lambda pid: self.open_login(pid))
        ws.authInvalid.connect(self._on_auth_invalid)
        ws.toastRequested.connect(self.show_toast)
        ws.followedChanged.connect(lambda pid=platform: self._load_followed(pid, force=True))
        self.workspaces[platform] = ws
        self.browse_stack.addWidget(ws)
        return ws

    def _restore_platform(self) -> None:
        saved = str(config.load_settings().get("last_platform") or "")
        if saved not in self.adapters:
            saved = next((p for p in ("kick", "twitch", "youtube") if p in self.adapters), "kick")
        self._platform = saved
        # estados iniciais das contas na barra lateral
        for pid in PLATFORM_ORDER:
            ad = self.adapters.get(pid)
            if ad is not None:
                self.sidebar.set_account(pid, ad.account)
        self.sidebar.set_platform(saved)
        ws = self._activate_platform(saved, save=False, show_default=True)

    def _activate_platform(self, platform: str, *, save: bool = True, show_default: bool = True):
        """Ativa a plataforma na barra lateral (um workspace por vez no centro de navegação)."""
        if platform not in self.adapters:
            self.show_toast(f"A plataforma {PLATFORM_NAMES.get(platform, platform)} ainda não está disponível.")
            return None
        newly = platform not in self.workspaces
        self._platform = platform
        self.sidebar.set_platform(platform)
        ws = self._ensure_workspace(platform)
        if ws is None:
            return None
        if self.browse_stack.currentWidget() is not ws:
            self.browse_stack.setCurrentWidget(ws)
        nav = ws.nav_items()
        cur = ws.current_page() or ws.default_page()
        if newly or not cur:
            cur = ws.default_page()
        self.sidebar.set_nav_items(nav, cur)
        if not newly and show_default:
            ws.show_page(cur)
        self._show_browse()
        self._load_followed(platform, force=False)
        self._update_now_playing()
        if save:
            settings = config.load_settings()
            settings["last_platform"] = platform
            config.save_settings(settings)
        return ws

    def _on_sidebar_platform(self, pid: str) -> None:
        if self._cinema:
            self._set_cinema(False)
        self._activate_platform(pid)

    def _on_ws_page_changed(self, pid: str, key: str) -> None:
        if pid != self._platform:
            return
        ws = self.workspaces.get(pid)
        if ws is not None and self.browse_stack.currentWidget() is not ws:
            self.browse_stack.setCurrentWidget(ws)
        self.sidebar.set_nav_current(key if key in self.sidebar._nav_keys else "")
        self._show_browse()
        if key == "following":
            self._load_followed(pid, force=True)
        elif key == "subscriptions":
            self._load_followed(pid, force=True)
        self._update_now_playing()

    def _on_sidebar_nav(self, key: str) -> None:
        ws = self._ensure_workspace(self._platform)
        if ws is None or not ws.has_page(key):
            return
        if self._cinema:
            self._set_cinema(False)
        ws.show_page(key)

    def _on_sidebar_search(self, query: str) -> None:
        ws = self._ensure_workspace(self._platform)
        if ws is None:
            return
        if self._cinema:
            self._set_cinema(False)
        ws.search(query)

    # ---------------------------------------------------------------- player
    def _show_player(self) -> None:
        if self.player.is_empty():
            return
        self.center.setCurrentWidget(self.player.page)
        self._in_player = True
        self._update_now_playing()
        self._update_title()

    def _show_browse(self) -> None:
        if self._cinema:
            return
        self.center.setCurrentWidget(self.browse_host)
        self._in_player = False
        self._update_now_playing()
        self._update_title()

    def _on_playback_loading(self, request) -> None:
        self._show_player()
        self._refresh_sidebar_active()
        self._update_title()

    def _on_playback_started(self, request, plan) -> None:
        self._show_player()
        self._refresh_sidebar_active()
        self._update_title()
        self.player.page.refresh_top()
        ws = self.workspaces.get(request.platform)
        if ws is not None:
            ws.on_player_stream(request, plan)

    def _on_playback_ended(self, idx: int) -> None:
        self._refresh_sidebar_active()
        self._update_title()
        self._update_now_playing()

    def _on_player_selection(self, request) -> None:
        self._refresh_sidebar_active()
        self._update_title()
        self._update_now_playing()
        self.player.page.refresh_top()
        if request is not None:
            ws = self.workspaces.get(request.platform)
            if ws is not None:
                ws.on_player_selection(request)

    def _on_player_empty(self, empty: bool) -> None:
        if empty:
            self._in_player = False
            self.center.setCurrentWidget(self.browse_host)
            ws = self.workspaces.get(self._platform)
            if ws is not None:
                self.sidebar.set_nav_current(ws.current_page() if ws.current_page() in self.sidebar._nav_keys else "")
        self._refresh_sidebar_active()
        self._update_now_playing()
        self._update_title()

    def _open_channel_for_request(self, request) -> None:
        if request is None:
            return
        pid = request.platform
        ws = self._ensure_workspace(pid)
        if ws is None:
            return
        if self._cinema:
            self._set_cinema(False)
        opener = getattr(ws, "open_channel", None)
        if callable(opener):
            if pid == "youtube":
                ref = request.channel_id or request.channel_slug or request.channel
            else:
                ref = request.channel_slug or request.channel
            if ref:
                opener(str(ref))
        # a página do canal pode ser de outra plataforma que não a da barra lateral
        self.browse_stack.setCurrentWidget(ws)
        if self._platform != pid:
            self.sidebar.set_nav_current("")
        elif ws.current_page() in self.sidebar._nav_keys:
            self.sidebar.set_nav_current(ws.current_page())
        else:
            self.sidebar.set_nav_current("")
        self._show_browse()

    def _update_title(self) -> None:
        req = self.player.selected_request()
        if req is not None:
            name = req.channel or req.channel_slug or req.title or ""
            self.setWindowTitle(f"{name} — LiveView {__version__}" if name else f"LiveView {__version__}")
        else:
            self.setWindowTitle(f"LiveView {__version__}")

    # ---------------------------------------------------------------- barra lateral: seguidos
    def _on_sidebar_play(self, entry: dict, *, multiview: bool) -> None:
        if self._cinema:
            self._set_cinema(False)
        pid = str(entry.get("platform") or self._platform)
        adapter = self.adapters.get(pid)
        if adapter is None:
            return
        if not entry.get("live"):
            ws = self._ensure_workspace(pid)
            if ws is not None and hasattr(ws, "open_channel"):
                item = entry.get("item") or {}
                ref = item.get("channel_id") or item.get("channel_ref") or item.get("channel_slug") or item.get("login") or item.get("slug")
                if ref:
                    ws.open_channel(str(ref))
                self._open_channel_page(ws, pid)
            return
        try:
            request = adapter.request_from_item(entry.get("item") or {})
        except Exception as exc:  # noqa: BLE001
            self.show_toast(f"Não foi possível abrir este canal: {exc}")
            return
        slot = self.player.play(request, multiview=multiview)
        if slot is not None:
            # troca imediata para o player (mesmo que a transmissão já estivesse aberta)
            self._show_player()
            self._update_now_playing()

    def _on_sidebar_channel(self, entry: dict) -> None:
        if self._cinema:
            self._set_cinema(False)
        pid = str(entry.get("platform") or self._platform)
        ws = self._ensure_workspace(pid)
        if ws is None or not hasattr(ws, "open_channel"):
            return
        item = entry.get("item") or {}
        if pid == "youtube":
            ref = item.get("channel_id") or item.get("channel_ref") or item.get("channel_slug") or item.get("channel")
        else:
            ref = item.get("channel_slug") or item.get("login") or item.get("slug") or item.get("channel")
        if ref:
            ws.open_channel(str(ref))
        self._open_channel_page(ws, pid)

    def _open_channel_page(self, ws, pid: str) -> None:
        """Garante que o centro mostra a página do canal do workspace `ws` (de qualquer plataforma)."""
        self.browse_stack.setCurrentWidget(ws)
        if pid == self._platform:
            self.sidebar.set_nav_current(ws.current_page() if ws.current_page() in self.sidebar._nav_keys else "")
        self._show_browse()

    def _followed_state(self, pid: str) -> dict:
        return self._followed.setdefault(pid, {"items": [], "ts": 0.0, "loading": False, "error": "", "loaded": False})

    def _followed_hint(self, pid: str) -> str:
        adapter = self.adapters.get(pid)
        if adapter is None or not adapter.account:
            if pid == "youtube":
                return "Conecte o YouTube (botão Conectar acima) para ver suas inscrições."
            return f"Entre com a {PLATFORM_NAMES.get(pid, pid)} (botão Conectar acima) para ver quem você segue."
        return "Você ainda não segue ninguém aqui." if pid != "youtube" else "Nenhum canal inscrito recente."

    def _load_followed(self, pid: str, *, force: bool = False) -> None:
        adapter = self.adapters.get(pid)
        if adapter is None:
            return
        st = self._followed_state(pid)
        if not adapter.account:
            st.update({"items": [], "loading": False, "error": "", "loaded": False})
            if pid == self._platform:
                self.sidebar.set_followed([], state="empty", message=self._followed_hint(pid))
            return
        now = time.time()
        if st["loading"]:
            return
        if not force and st["loaded"] and now - st["ts"] < FOLLOWED_TTL:
            if pid == self._platform:
                self._render_followed(pid)
            return
        st["loading"] = True
        st["error"] = ""
        gen = self._followed_gen.get(pid, 0) + 1
        self._followed_gen[pid] = gen
        if pid == self._platform and not st["items"]:
            self.sidebar.set_followed([], state="loading", message="Carregando…")

        def work():
            if pid == "kick":
                return ("followed", adapter.get_followed())
            if pid == "twitch":
                return ("followed", adapter.get_followed())
            return ("yt_subs", adapter.subscriptions_feed())

        def done(res, g=gen) -> None:
            if self._followed_gen.get(pid) != g:
                return
            st["loading"] = False
            kind, raw = res if isinstance(res, tuple) and len(res) == 2 else ("followed", [])
            try:
                entries = self._build_followed_entries(pid, kind, raw or [])
            except Exception:  # noqa: BLE001
                entries = []
            st["items"] = entries
            st["ts"] = time.time()
            st["loaded"] = True
            if pid == self._platform:
                self._render_followed(pid)

        def fail(message: str, _tb: str, g=gen) -> None:
            if self._followed_gen.get(pid) != g:
                return
            st["loading"] = False
            st["error"] = message or "falha ao carregar"
            if pid == self._platform:
                self.sidebar.set_followed([], state="error", message=f"Não foi possível carregar a lista: {st['error']}")
            low = (message or "").lower()
            if ("sessão expirou" in low or "autenticad" in low or "unauth" in low or "forbidden" in low) and adapter.account:
                self._on_auth_invalid(pid, message)

        run_async(work, on_done=done, on_error=fail)

    def _build_followed_entries(self, pid: str, kind: str, raw: list) -> list[dict]:
        entries: list[dict] = []
        if pid in ("kick", "twitch"):
            items = [it for it in raw if isinstance(it, dict)]
            items.sort(key=lambda c: (0 if c.get("is_live") else 1, -(c.get("viewers") or 0)))
            for it in items:
                if pid == "kick":
                    slug = str(it.get("slug") or "")
                    if not slug:
                        continue
                    channel = str(it.get("username") or slug)
                    item = {
                        "kind": "live", "platform": "kick", "id": "", "title": str(it.get("title") or ""),
                        "channel": channel, "channel_slug": slug, "channel_id": it.get("channel_id") or "",
                        "avatar": str(it.get("avatar") or ""), "thumbnail": "", "live": bool(it.get("is_live")),
                        "viewers": it.get("viewers"), "category": str(it.get("category") or ""), "verified": False,
                    }
                else:
                    login = str(it.get("login") or "")
                    if not login:
                        continue
                    channel = str(it.get("display_name") or login)
                    item = {
                        "kind": "live", "platform": "twitch", "id": "", "title": str(it.get("title") or ""),
                        "channel": channel, "channel_slug": login, "channel_id": str(it.get("id") or ""),
                        "avatar": str(it.get("avatar") or ""), "thumbnail": "", "live": bool(it.get("is_live")),
                        "viewers": it.get("viewers"), "category": str(it.get("category") or ""), "verified": False,
                    }
                entries.append({
                    "platform": pid, "item": item, "channel": channel, "channel_slug": item["channel_slug"],
                    "avatar": item["avatar"], "live": bool(item["live"]), "viewers": it.get("viewers"),
                    "sub": str(it.get("category") or it.get("title") or ""), "active": False,
                })
            return entries

        # YouTube: canal por canal (ao vivo primeiro, com o vídeo da live para tocar; os demais abrem a página do canal)
        by_key: dict[str, dict] = {}
        for it in raw:
            if not isinstance(it, dict):
                continue
            ch_name = str(it.get("channel") or "")
            ch_ref = str(it.get("channel_ref") or "")
            ch_id = str(it.get("channel_id") or "")
            if not (ch_name or ch_ref or ch_id):
                continue
            key = (ch_id or ch_ref or ch_name).lower()
            entry = by_key.get(key)
            if entry is None:
                base_item = {
                    "kind": "video", "platform": "youtube", "id": "", "title": "", "channel": ch_name,
                    "channel_ref": ch_ref, "channel_slug": ch_ref or ch_id, "channel_id": ch_id,
                    "avatar": str(it.get("avatar") or ""), "thumbnail": "", "live": False,
                    "category": "", "published": "", "duration_text": "", "verified": False,
                }
                entry = {
                    "platform": "youtube", "item": base_item, "channel": ch_name or ch_ref or ch_id,
                    "channel_slug": ch_ref or ch_id, "avatar": base_item["avatar"], "live": False,
                    "viewers": None, "sub": "", "active": False,
                }
                by_key[key] = entry
            elif it.get("avatar") and not entry.get("avatar"):
                entry["avatar"] = str(it.get("avatar") or "")
                entry["item"]["avatar"] = entry["avatar"]
            if it.get("live") and not entry["live"] and it.get("video_id"):
                live_item = {
                    "kind": "live", "platform": "youtube", "id": str(it.get("video_id") or ""),
                    "title": str(it.get("title") or ""), "channel": ch_name, "channel_ref": ch_ref,
                    "channel_slug": ch_ref or ch_id, "channel_id": ch_id,
                    "avatar": str(it.get("avatar") or entry.get("avatar") or ""),
                    "thumbnail": str(it.get("thumbnail") or ""), "live": True, "verified": False,
                }
                entry["item"] = live_item
                entry["live"] = True
                if live_item["avatar"]:
                    entry["avatar"] = live_item["avatar"]
                entry["sub"] = str(it.get("title") or "")
        entries = list(by_key.values())
        entries.sort(key=lambda e: (0 if e["live"] else 1, str(e["channel"]).lower()))
        return entries

    def _mark_active(self, entries: list[dict]) -> None:
        req = self.player.selected_request()
        plat = req.platform if req is not None else ""
        slug = (req.channel_slug or "").lower() if req is not None else ""
        name = (req.channel or "").lower() if req is not None else ""
        for e in entries:
            same = False
            if plat and e.get("platform") == plat:
                es = str(e.get("channel_slug") or "").lower()
                en = str(e.get("channel") or "").lower()
                same = (bool(slug) and slug == es) or (bool(name) and name == en)
            e["active"] = same

    def _render_followed(self, pid: str) -> None:
        adapter = self.adapters.get(pid)
        st = self._followed_state(pid)
        if adapter is None or not adapter.account:
            self.sidebar.set_followed([], state="empty", message=self._followed_hint(pid))
            return
        if st["loading"] and not st["items"]:
            self.sidebar.set_followed([], state="loading", message="Carregando…")
            return
        if st["error"] and not st["items"]:
            self.sidebar.set_followed([], state="error", message=f"Não foi possível carregar a lista: {st['error']}")
            return
        entries = st["items"]
        if not entries:
            msg = self._followed_hint(pid)
            if pid == "twitch" and getattr(adapter.client, "followed_truncated", False):
                msg = "Nenhum canal seguido."
            self.sidebar.set_followed([], state="empty", message=msg)
            return
        self._mark_active(entries)
        n = self.player.stream_count()
        self.sidebar.set_followed(entries, state="ok", can_add=(0 < n < 4))

    def _refresh_sidebar_active(self) -> None:
        n = self.player.stream_count()
        self.sidebar.set_can_add(0 < n < 4)
        req = self.player.selected_request()
        if req is None:
            self.sidebar.set_active_channel("", "", "")
        else:
            self.sidebar.set_active_channel(req.platform, req.channel_slug or "", req.channel or "")

    def _update_now_playing(self) -> None:
        n = self.player.stream_count()
        req = self.player.selected_request()
        visible = bool(n > 0 and not self._in_player)
        name = ""
        avatar = ""
        if req is not None:
            name = req.channel or req.channel_slug or req.title or ""
            avatar = req.avatar or ""
        self.sidebar.set_now_playing(n, name, avatar, visible)

    # ---------------------------------------------------------------- cinema / barra lateral
    def _toggle_sidebar(self) -> None:
        if self._cinema:
            self._set_cinema(False)
            self._sidebar_visible = True
        else:
            self._sidebar_visible = not self._sidebar_visible
        self.sidebar.setVisible(self._sidebar_visible)
        self.player.set_sidebar_visible(self._sidebar_visible)
        settings = config.load_settings()
        settings["sidebar_visible"] = self._sidebar_visible
        config.save_settings(settings)

    def _toggle_stats_popup(self) -> None:
        if self.player.is_empty():
            self.show_toast("Abra uma live para ver as estatísticas nerds.")
            return
        popup = self._stats_popup
        if popup is not None and popup.isVisible():
            popup.hide()
            return
        if popup is None:
            from .statspopup import StatsPopup
            popup = StatsPopup(self.player, self)
            self._stats_popup = popup
        popup.show_for(self)

    def _stats_popup_refresh_selection(self) -> None:
        popup = self._stats_popup
        if popup is not None and popup.isVisible():
            popup.on_selection_changed()

    def _set_cinema(self, on: bool) -> None:
        if on:
            if self.player.is_empty():
                return
            self._cinema = True
            self._window_state_before_cinema = self.windowState()
            self._geometry_before_cinema = self.geometry()
            self.sidebar.setVisible(False)
            self.player.set_sidebar_visible(False)
            self._show_player()
            self.player.set_fullscreen(True)
            self.showFullScreen()
        else:
            if not self._cinema:
                return
            self._cinema = False
            self.showNormal()
            if self._window_state_before_cinema is not None and (self._window_state_before_cinema & Qt.WindowMaximized):
                self.showMaximized()
            elif self._geometry_before_cinema is not None:
                self.setGeometry(self._geometry_before_cinema)
            self.player.set_fullscreen(False)
            self.sidebar.setVisible(self._sidebar_visible)
            self.player.set_sidebar_visible(self._sidebar_visible)

    # ---------------------------------------------------------------- conta / login
    def _show_account_menu(self, pos: QPoint) -> None:
        menu = QMenu(self)
        for pid in PLATFORM_ORDER:
            adapter = self.adapters.get(pid)
            if adapter is None:
                continue
            name = PLATFORM_NAMES[pid]
            account = adapter.account
            if not account:
                act = QAction(f"Conectar a {name}…" if pid != "youtube" else "Conectar o YouTube…", menu)
                act.triggered.connect(lambda _c=False, p=pid: self.open_login(p))
                menu.addAction(act)
            else:
                sub = menu.addMenu(f"{name} — {adapter.display_name()}")
                if pid == "youtube":
                    a1 = QAction("Trocar conta / canal…", sub)
                    a1.triggered.connect(lambda _c=False: self.open_login("youtube"))
                    sub.addAction(a1)
                    if adapter.account_subtitle():
                        info = QAction(adapter.account_subtitle(), sub)
                        info.setEnabled(False)
                        sub.addAction(info)
                else:
                    a1 = QAction("Trocar de conta…", sub)
                    a1.triggered.connect(lambda _c=False, p=pid: self.open_login(p))
                    sub.addAction(a1)
                sub.addSeparator()
                a2 = QAction(f"Sair da {name}" if pid != "youtube" else "Sair do YouTube", sub)
                a2.triggered.connect(lambda _c=False, p=pid: self.logout(p))
                sub.addAction(a2)
        menu.addSeparator()
        act_side = QAction("Ocultar barra lateral (Ctrl+B)", menu)
        act_side.triggered.connect(self._toggle_sidebar)
        menu.addAction(act_side)
        menu.exec(pos)

    def open_login(self, platform: str | None = None, *_args, notice: str = "") -> None:
        pid = platform if isinstance(platform, str) and platform in self.adapters else self._platform
        adapter = self.adapters.get(pid)
        if adapter is None or self._login_open:
            return
        if self._cinema:
            self._set_cinema(False)
        spec = adapter.login_spec()
        self._login_open = True
        dialog = None
        try:
            dialog = LoginDialog(spec, self, notice=notice, loader=self.loader)
            dialog.authenticated.connect(self._on_login_authenticated)
            dialog.exec()
        except Exception as exc:  # noqa: BLE001
            self.show_toast(f"Não foi possível abrir a janela de login do {adapter.name}: {exc}")
        finally:
            self._login_open = False
            if dialog is not None:
                try:
                    dialog.deleteLater()
                except Exception:  # noqa: BLE001
                    pass

    def _on_login_authenticated(self, platform: str, credentials: dict, account: dict) -> None:
        adapter = self.adapters.get(platform)
        if adapter is None or not isinstance(account, dict) or not account:
            self.show_toast("Não foi possível concluir o login.")
            return
        try:
            adapter.apply_login(credentials, account)
        except Exception as exc:  # noqa: BLE001
            self.show_toast(f"Login aceito, mas não foi possível salvar a sessão: {exc}")
        self._apply_account(platform)
        extra = ""
        if platform == "youtube" and adapter.account_subtitle():
            extra = f" · {adapter.account_subtitle()}"
        self.show_toast(f"Conectado ao {adapter.name} como {adapter.display_name()}{extra}")

    def _apply_account(self, platform: str) -> None:
        adapter = self.adapters[platform]
        self.sidebar.set_account(platform, adapter.account)
        ws = self.workspaces.get(platform)
        if ws is not None:
            ws.set_account_ui(adapter.account)
        self.player.on_account_changed(platform)
        st = self._followed_state(platform)
        st.update({"items": [], "loaded": False, "ts": 0.0, "loading": False, "error": ""})
        self._followed_gen[platform] = self._followed_gen.get(platform, 0) + 1
        if platform == self._platform:
            self._load_followed(platform, force=True)
        self._refresh_sidebar_active()
        self._update_now_playing()

    def logout(self, platform: str | None = None) -> None:
        pid = platform if isinstance(platform, str) and platform in self.adapters else self._platform
        adapter = self.adapters.get(pid)
        if adapter is None:
            return
        adapter.logout()
        self._apply_account(pid)
        self.show_toast(f"Você saiu da conta {PLATFORM_NAMES.get(pid, pid)}.")

    def _on_auth_invalid(self, platform: str, _message: str) -> None:
        adapter = self.adapters.get(platform)
        if adapter is None or not adapter.account:
            return
        adapter.logout()
        self._apply_account(platform)
        self.show_toast(f"Sua sessão do {adapter.name} expirou. Entre na sua conta novamente.")

    def _validate_saved_sessions(self) -> None:
        for pid, adapter in self.adapters.items():
            if adapter.account is None:
                continue

            def done(account, p=pid) -> None:
                ad = self.adapters.get(p)
                if ad is None:
                    return
                if isinstance(account, dict) and account:
                    ad.account = account
                    self._apply_account(p)
                else:
                    ad.logout()
                    self._apply_account(p)
                    self.show_toast(f"Sua sessão do {ad.name} expirou. Entre na sua conta novamente.")

            def fail(_msg, _tb, p=pid) -> None:
                pass

            run_async(lambda a=adapter: a.validate_session(), on_done=done, on_error=fail)

    # ---------------------------------------------------------------- deep link
    def open_deep_link(self, value: str) -> None:
        value = (value or "").strip().lstrip("@/")
        if not value:
            return
        platform = ""
        target = value
        for p in PLATFORM_ORDER:
            if value.lower().startswith(p + ":"):
                platform = p
                target = value[len(p) + 1:]
                break
        low = value.lower()
        if not platform:
            if "twitch.tv" in low:
                platform = "twitch"
                target = low.split("twitch.tv/", 1)[-1].split("?")[0].strip("/")
            elif "youtube.com" in low or "youtu.be" in low:
                platform = "youtube"
                target = value
            elif "kick.com" in low:
                platform = "kick"
                target = low.split("kick.com/", 1)[-1].split("?")[0].split("/")[0]
            elif re.search(r"(?:watch\?v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", value) or re.match(r"^[A-Za-z0-9_-]{11}$", value):
                platform = "youtube"
            else:
                platform = "kick"
        if platform not in self.adapters:
            return
        if platform != self._platform:
            self._activate_platform(platform, show_default=False)
        ws = self._ensure_workspace(platform)
        if ws is None:
            return
        target = target.strip().strip("/")
        opener = getattr(ws, "open_deep_link", None)
        if platform in ("kick", "twitch"):
            if target:
                ws.open_channel(target.lower() if platform == "twitch" else target)
        elif callable(opener):
            opener(target)

    # ---------------------------------------------------------------- teclado
    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        mods = event.modifiers()
        if self._cinema:
            if key in (Qt.Key_Escape, Qt.Key_F):
                self._set_cinema(False)
                event.accept()
                return
        if key == Qt.Key_B and (mods & Qt.ControlModifier):
            self._toggle_sidebar()
            event.accept()
            return
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit, QTextEdit)):
            super().keyPressEvent(event)
            return
        if self._in_player or self._cinema:
            if not self.player.is_empty() and self.player.handle_key(event):
                event.accept()
                return
        super().keyPressEvent(event)

    # ---------------------------------------------------------------- toast
    def show_toast(self, text: str, ms: int = 4200) -> None:
        self.toast.setText(text)
        self.toast.adjustSize()
        if self.toast.width() > max(320, self.width() - 80):
            self.toast.setWordWrap(True)
            self.toast.setFixedWidth(max(320, self.width() - 160))
            self.toast.adjustSize()
        self._position_toast()
        self.toast.setVisible(True)
        self.toast.raise_()
        self._toast_timer.start(ms)

    def _hide_toast(self) -> None:
        self.toast.setVisible(False)

    def _position_toast(self) -> None:
        w = self.toast.width()
        x = max(10, (self.width() - w) // 2)
        y = max(10, self.height() - self.toast.height() - 28)
        self.toast.move(x, y)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.toast.isVisible():
            self._position_toast()

    # ---------------------------------------------------------------- encerramento
    def shutdown(self) -> None:
        popup = self._stats_popup
        if popup is not None:
            try:
                popup.close()
            except Exception:  # noqa: BLE001
                pass
            self._stats_popup = None
        try:
            self.player.shutdown()
        except Exception:  # noqa: BLE001
            pass
        try:
            from .adblock import shutdown_proxy
            shutdown_proxy()
        except Exception:  # noqa: BLE001
            pass
        for ws in list(self.workspaces.values()):
            try:
                ws.shutdown()
            except Exception:  # noqa: BLE001
                pass

    def closeEvent(self, event) -> None:  # noqa: N802
        try:
            if self._cinema:
                self._set_cinema(False)
            g = self.geometry()
            settings = config.load_settings()
            settings["geometry"] = [int(g.x()), int(g.y()), int(g.width()), int(g.height())]
            settings["last_platform"] = self._platform
            settings["sidebar_visible"] = self._sidebar_visible
            config.save_settings(settings)
        except Exception:  # noqa: BLE001
            pass
        self.shutdown()
        super().closeEvent(event)
