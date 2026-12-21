"""Barra lateral no estilo TeleSpec: logo + avatar (menu de contas), seletor de plataforma
(Twitch | Kick | YouTube em um único controle segmentado), busca, navegação, canais seguidos
(ao vivo primeiro, com "+" para abrir junto no multiview e "Canal ›" para a página do canal)
e o bloco "Tocando agora" quando o player está minimizado.
"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPolygonF
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .util import format_count
from .widgets import AvatarWidget, ClickableFrame, ElidedLabel, set_title_tooltip

PLATFORM_ORDER = ("twitch", "kick", "youtube")
PLATFORM_NAMES = {"twitch": "Twitch", "kick": "Kick", "youtube": "YouTube"}
PLATFORM_COLORS = {"twitch": "#9146ff", "kick": "#53fc18", "youtube": "#ff0033"}
PLATFORM_HOVER = {"twitch": "#a970ff", "kick": "#7cff4a", "youtube": "#ff3355"}
PLATFORM_FG = {"twitch": "#ffffff", "kick": "#0e0e10", "youtube": "#ffffff"}
APP_ACCENT = "#ff7a1a"
APP_ACCENT_HOVER = "#ff963f"
FOLLOWED_TITLES = {"twitch": "CANAIS SEGUIDOS", "kick": "CANAIS SEGUIDOS", "youtube": "INSCRIÇÕES DO YOUTUBE"}
SEARCH_PLACEHOLDERS = {"twitch": "Buscar na Twitch", "kick": "Buscar na Kick", "youtube": "Buscar no YouTube"}


class LogoBadge(QWidget):
    """Quadrado laranja do app com o triângulo de play opticamente centralizado."""

    def __init__(self, size: int = 30, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ff7a1a"))
        s = float(self.width())
        p.drawRoundedRect(self.rect(), s * 0.23, s * 0.23)
        p.setBrush(QColor("#ffffff"))
        # triângulo com centro de massa no centro do quadrado (alinhamento óptico)
        tri = QPolygonF([
            QPointF(s * 0.385, s * 0.285),
            QPointF(s * 0.715, s * 0.500),
            QPointF(s * 0.385, s * 0.715),
        ])
        p.drawPolygon(tri)
        p.end()


class AvatarButton(QPushButton):
    """Avatar do topo da barra lateral (abre o menu de contas)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sideAvatarBtn")
        self.setFixedSize(34, 34)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Contas e configurações")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(1, 1, 1, 1)
        self.avatar = AvatarWidget(32)
        lay.addWidget(self.avatar, 0, Qt.AlignCenter)

    def set_avatar(self, url: str, name: str, loader) -> None:
        self.avatar.set_avatar(url or "", name or "?", loader)


class SideChannelRow(ClickableFrame):
    """Linha compacta de canal seguido/inscrição (46 px), ao vivo primeiro."""

    playClicked = Signal(object)
    addClicked = Signal(object)
    channelClicked = Signal(object)

    def __init__(self, entry: dict, loader, *, can_add: bool, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.entry = entry
        self.item = entry.get("item") or {}
        self.live = bool(entry.get("live"))
        self.platform = str(entry.get("platform") or "")
        self._can_add = bool(can_add)
        self._hover = False
        self._active = bool(entry.get("active"))
        self.setObjectName("followedRowActive" if self._active else "followedRow")
        self.setFixedHeight(46)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 6, 5)
        lay.setSpacing(9)

        av = AvatarWidget(30)
        av.set_avatar(entry.get("avatar") or "", entry.get("channel") or "?", loader)
        lay.addWidget(av)

        col = QVBoxLayout()
        col.setSpacing(0)
        name = ElidedLabel(str(entry.get("channel") or entry.get("channel_slug") or ""))
        name.setStyleSheet(
            f"font-weight: 600; font-size: 13px; background: transparent; color: {'#efeff1' if self.live else '#7a7a85'};"
        )
        col.addWidget(name)
        sub_text = str(entry.get("sub") or "")
        if sub_text:
            sub = ElidedLabel(sub_text)
            sub.setStyleSheet("color: #adadb8; font-size: 11px; background: transparent;")
            col.addWidget(sub)
        lay.addLayout(col, 1)

        # lado direito: espectadores (normal) ou ações (com o mouse em cima, ao vivo)
        self.viewers_box = QWidget()
        self.viewers_box.setStyleSheet("background: transparent;")
        vb = QHBoxLayout(self.viewers_box)
        vb.setContentsMargins(0, 0, 0, 0)
        vb.setSpacing(4)
        dot = QLabel("●")
        dot.setStyleSheet("color: #eb0400; font-size: 10px; background: transparent;")
        vb.addWidget(dot)
        viewers = entry.get("viewers")
        vtxt = format_count(viewers) if isinstance(viewers, (int, float)) and viewers else "ao vivo"
        vl = QLabel(vtxt)
        vl.setStyleSheet("color: #adadb8; font-size: 12px; background: transparent;")
        vb.addWidget(vl)
        lay.addWidget(self.viewers_box)

        self.hover_box = QWidget()
        self.hover_box.setStyleSheet("background: transparent;")
        hb = QHBoxLayout(self.hover_box)
        hb.setContentsMargins(0, 0, 0, 0)
        hb.setSpacing(4)
        color = PLATFORM_COLORS.get(self.platform, "#9146ff")
        self.channel_btn = QPushButton("Canal ›")
        self.channel_btn.setCursor(Qt.PointingHandCursor)
        self.channel_btn.setStyleSheet(
            "QPushButton { background: #26262c; border: 1px solid #2f2f35; border-radius: 5px; padding: 2px 7px;"
            " color: #adadb8; font-size: 11px; font-weight: 600; }"
            f" QPushButton:hover {{ background: {color}; border-color: {color}; color: #ffffff; }}"
        )
        self.channel_btn.setToolTip("Ver a página do canal (vídeos, VODs, ao vivo)")
        self.channel_btn.clicked.connect(lambda: self.channelClicked.emit(self.entry))
        hb.addWidget(self.channel_btn)
        self.add_btn = QPushButton("+")
        self.add_btn.setObjectName("sideAddBtn")
        self.add_btn.setStyleSheet(
            "QPushButton#sideAddBtn { background: #26262c; border: none; border-radius: 5px;"
            f" color: #efeff1; font-size: 15px; font-weight: 700; padding: 0px; }}"
            f" QPushButton#sideAddBtn:hover {{ background: {color}; color: {PLATFORM_FG.get(self.platform, '#ffffff')}; }}"
        )
        self.add_btn.setFixedSize(24, 24)
        self.add_btn.setCursor(Qt.PointingHandCursor)
        self.add_btn.setToolTip("Abrir junto no player (multiview, até 4 telas)")
        self.add_btn.clicked.connect(lambda: self.addClicked.emit(self.entry))
        hb.addWidget(self.add_btn)
        lay.addWidget(self.hover_box)

        self.clicked.connect(lambda: self.playClicked.emit(self.entry))
        if self.live:
            live_title = str(self.item.get("title") or "").strip()
            if live_title:
                bits = []
                if self.entry.get("channel") and str(self.entry.get("channel")).lower() not in live_title.lower():
                    bits.append(str(self.entry.get("channel")))
                bits.append("AO VIVO")
                v = self.entry.get("viewers")
                if isinstance(v, (int, float)) and v > 0:
                    bits.append(f"{format_count(v)} assistindo")
                set_title_tooltip(self, lambda t=live_title, b=" · ".join(bits): (t, b))
        self._apply_right()

    def _apply_right(self) -> None:
        show_hover = bool(self.live and self._hover)
        self.viewers_box.setVisible(bool(self.live and not show_hover))
        self.hover_box.setVisible(show_hover)
        self.add_btn.setVisible(self._can_add)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self._apply_right()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self._apply_right()
        super().leaveEvent(event)

    def set_active(self, active: bool) -> None:
        if self._active == bool(active):
            return
        self._active = bool(active)
        self.setObjectName("followedRowActive" if self._active else "followedRow")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def set_can_add(self, can_add: bool) -> None:
        self._can_add = bool(can_add)
        self._apply_right()


class Sidebar(QFrame):
    platformChanged = Signal(str)
    connectRequested = Signal(str)
    searchSubmitted = Signal(str)
    navRequested = Signal(str)
    refreshRequested = Signal()
    playRequested = Signal(object)
    addRequested = Signal(object)
    channelRequested = Signal(object)
    nowPlayingClicked = Signal()
    stopAllClicked = Signal()
    avatarClicked = Signal(QPoint)
    collapseRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setFixedWidth(260)
        self._platform = "kick"
        self._accounts: dict[str, dict | None] = {"twitch": None, "kick": None, "youtube": None}
        self._followed_rows: list[SideChannelRow] = []
        self._nav_buttons: dict[str, QPushButton] = {}
        self._nav_keys: list[str] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(6)

        # ---- cabeçalho: logo, ocultar barra, avatar ---------------------------------
        head = QHBoxLayout()
        head.setSpacing(8)
        head.setContentsMargins(0, 0, 0, 4)
        logo_box = LogoBadge(30)
        head.addWidget(logo_box)
        logo = QLabel("<span style='color:#ff7a1a;'>Live</span><span style='color:#efeff1;'>View</span>")
        logo.setTextFormat(Qt.RichText)
        logo.setStyleSheet("font-size: 17px; font-weight: 700; background: transparent;")
        head.addWidget(logo, 1)
        self.collapse_btn = QPushButton()
        self.collapse_btn.setObjectName("iconBtn")
        self.collapse_btn.setIcon(icon("chevron_left", "#adadb8", 18))
        self.collapse_btn.setIconSize(QSize(18, 18))
        self.collapse_btn.setFixedSize(30, 30)
        self.collapse_btn.setToolTip("Ocultar a barra lateral (Ctrl+B)")
        self.collapse_btn.setCursor(Qt.PointingHandCursor)
        self.collapse_btn.clicked.connect(self.collapseRequested.emit)
        head.addWidget(self.collapse_btn)
        self.avatar_btn = AvatarButton()
        self.avatar_btn.clicked.connect(
            lambda: self.avatarClicked.emit(self.avatar_btn.mapToGlobal(QPoint(0, self.avatar_btn.height() + 4)))
        )
        head.addWidget(self.avatar_btn)
        root.addLayout(head)

        # ---- seletor de plataforma (um único controle segmentado) -------------------
        seg = QFrame()
        seg.setFixedHeight(34)
        seg.setStyleSheet(
            "QFrame { background: #1f1f23; border: 1px solid #2f2f35; border-radius: 8px; }"
        )
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(3)
        self.platform_group = QButtonGroup(self)
        self.platform_group.setExclusive(True)
        self._plat_buttons: dict[str, QPushButton] = {}
        self._plat_layout = sl
        for pid in PLATFORM_ORDER:
            btn = QPushButton("")
            btn.setObjectName("platTabBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setToolTip(PLATFORM_NAMES[pid])
            btn.setIconSize(QSize(16, 16))
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            btn.clicked.connect(lambda _c=False, p=pid: self._on_platform_clicked(p))
            self.platform_group.addButton(btn)
            sl.addWidget(btn)
            self._plat_buttons[pid] = btn
        root.addWidget(seg)

        # ---- aviso de "sem conta" -----------------------------------------------------
        self.connect_banner = QFrame()
        self.connect_banner.setStyleSheet(
            "QFrame { background: #1f1f23; border: 1px solid #ff7a1a; border-radius: 7px; }"
        )
        cb = QHBoxLayout(self.connect_banner)
        cb.setContentsMargins(8, 6, 8, 6)
        cb.setSpacing(8)
        self.connect_label = QLabel("")
        self.connect_label.setWordWrap(True)
        self.connect_label.setStyleSheet("color: #adadb8; font-size: 12px; border: none; background: transparent;")
        cb.addWidget(self.connect_label, 1)
        self.connect_btn = QPushButton("Conectar")
        self.connect_btn.setObjectName("accentBtn")
        self.connect_btn.setCursor(Qt.PointingHandCursor)
        self.connect_btn.clicked.connect(lambda: self.connectRequested.emit(self._platform))
        cb.addWidget(self.connect_btn)
        self.connect_banner.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.connect_banner.setVisible(False)
        root.addWidget(self.connect_banner)

        # ---- busca ----------------------------------------------------------------------
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("sideSearch")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumHeight(36)
        self.search_edit.returnPressed.connect(self._on_search)
        root.addWidget(self.search_edit)

        # ---- navegação ------------------------------------------------------------------
        self.nav_host = QWidget()
        self.nav_host.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.nav_layout = QVBoxLayout(self.nav_host)
        self.nav_layout.setContentsMargins(0, 0, 0, 0)
        self.nav_layout.setSpacing(2)
        root.addWidget(self.nav_host)

        # ---- cabeçalho da lista de seguidos ---------------------------------------------
        sec_row = QHBoxLayout()
        sec_row.setContentsMargins(4, 10, 0, 0)
        sec_row.setSpacing(4)
        self.section_title = QLabel("CANAIS SEGUIDOS")
        self.section_title.setObjectName("sectionTitle")
        self.section_title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        sec_row.addWidget(self.section_title, 1)
        self.refresh_btn = QPushButton()
        self.refresh_btn.setObjectName("iconBtn")
        self.refresh_btn.setIcon(icon("refresh", "#7a7a85", 15))
        self.refresh_btn.setIconSize(QSize(15, 15))
        self.refresh_btn.setFixedSize(24, 24)
        self.refresh_btn.setToolTip("Atualizar a lista")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refreshRequested.emit)
        sec_row.addWidget(self.refresh_btn)
        root.addLayout(sec_row)

        # ---- lista (ao vivo primeiro) ---------------------------------------------------
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_host = QWidget()
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 4)
        self.list_layout.setSpacing(1)
        self.list_layout.addStretch(1)
        self.scroll.setWidget(self.list_host)
        root.addWidget(self.scroll, 1)
        self.empty_label = QLabel("")
        self.empty_label.setWordWrap(True)
        self.empty_label.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.empty_label.setStyleSheet("color: #7a7a85; font-size: 12px; padding: 14px 6px; background: transparent;")
        self.empty_label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.empty_label.setVisible(False)
        self.list_layout.insertWidget(0, self.empty_label)

        # ---- "tocando agora" (quando o player está minimizado) --------------------------
        self.now_playing = ClickableFrame()
        self.now_playing.setObjectName("followedRow")
        self.now_playing.setFixedHeight(56)
        self.now_playing.setStyleSheet(
            "QFrame { background: #26262c; border: 1px solid #ff7a1a; border-radius: 8px; }"
        )
        np = QHBoxLayout(self.now_playing)
        np.setContentsMargins(8, 6, 6, 6)
        np.setSpacing(8)
        self.np_avatar = AvatarWidget(36)
        np.addWidget(self.np_avatar)
        ncol = QVBoxLayout()
        ncol.setSpacing(0)
        self.np_title = QLabel("Tocando agora")
        self.np_title.setStyleSheet("color: #ff9a3c; font-size: 11px; font-weight: 700; background: transparent; border: none;")
        ncol.addWidget(self.np_title)
        self.np_name = ElidedLabel("")
        self.np_name.setStyleSheet("color: #efeff1; font-size: 13px; font-weight: 700; background: transparent; border: none;")
        ncol.addWidget(self.np_name)
        np.addLayout(ncol, 1)
        self.np_close = QPushButton()
        self.np_close.setObjectName("iconBtn")
        self.np_close.setIcon(icon("close", "#adadb8", 14))
        self.np_close.setIconSize(QSize(14, 14))
        self.np_close.setFixedSize(24, 24)
        self.np_close.setToolTip("Fechar todas as transmissões")
        self.np_close.setCursor(Qt.PointingHandCursor)
        self.np_close.clicked.connect(self.stopAllClicked.emit)
        np.addWidget(self.np_close)
        self.now_playing.setVisible(False)
        self.now_playing.clicked.connect(self.nowPlayingClicked.emit)
        self.np_close.clicked.connect(lambda: None)  # consome o clique (não abre o player)
        root.addWidget(self.now_playing)

        self._restyle_platform_buttons()

    # ------------------------------------------------------------------ plataforma
    def _on_platform_clicked(self, pid: str) -> None:
        if pid == self._platform:
            # clicar na plataforma já ativa apenas garante que está marcada
            self._plat_buttons[pid].setChecked(True)
            return
        self.platformChanged.emit(pid)

    def set_platform(self, pid: str) -> None:
        if pid not in PLATFORM_NAMES:
            return
        self._platform = pid
        self._restyle_platform_buttons()
        self.search_edit.setPlaceholderText(SEARCH_PLACEHOLDERS[pid])
        self.section_title.setText(FOLLOWED_TITLES[pid])
        self._update_connect_banner()

    def _restyle_platform_buttons(self) -> None:
        for pid, btn in self._plat_buttons.items():
            sel = pid == self._platform
            color = PLATFORM_COLORS[pid]
            btn.setChecked(sel)
            btn.setText(("  " + PLATFORM_NAMES[pid]) if sel else "")
            btn.setIcon(icon(f"badge_{pid}", color, 16))
            # a opção escolhida estica e mostra o nome; as outras ficam só com o selo
            idx = self._plat_layout.indexOf(btn)
            self._plat_layout.setStretch(idx, 3 if sel else 1)
            btn.setStyleSheet(
                "QPushButton#platTabBtn { padding: 0px 8px; font-size: 13px; font-weight: 700;"
                " color: #efeff1; background: transparent; border: 1px solid transparent; border-radius: 6px;"
                " text-align: center; }"
                " QPushButton#platTabBtn:hover { background: #ffffff14; }"
                + (f" QPushButton#platTabBtn {{ background: #26262c; border: 1px solid {color}; }}" if sel else "")
            )

    # ------------------------------------------------------------------ conta
    def set_account(self, pid: str, account: dict | None) -> None:
        self._accounts[pid] = account if isinstance(account, dict) and account else None
        self._update_connect_banner()
        self._update_avatar()

    def _update_avatar(self) -> None:
        # usa a conta da plataforma atual se conectada; senão a primeira conectada
        order = [self._platform] + [p for p in PLATFORM_ORDER if p != self._platform]
        loader = getattr(self, "_loader", None)
        for pid in order:
            acc = self._accounts.get(pid)
            if acc:
                name = str(acc.get("name") or acc.get("username") or acc.get("handle") or acc.get("login") or "Conta")
                self.avatar_btn.set_avatar(str(acc.get("avatar") or ""), name, loader)
                return
        self.avatar_btn.set_avatar("", "?", loader)

    def set_loader(self, loader) -> None:
        self._loader = loader

    def _update_connect_banner(self) -> None:
        pid = self._platform
        if self._accounts.get(pid):
            self.connect_banner.setVisible(False)
            return
        name = PLATFORM_NAMES[pid]
        of_plat = "do YouTube" if pid == "youtube" else f"da {name}"
        self.connect_label.setText(f"Sem conta {of_plat} conectada")
        pcol = PLATFORM_COLORS[pid]
        self.connect_btn.setStyleSheet(
            f"QPushButton {{ background: {pcol}; color: {PLATFORM_FG.get(pid, '#ffffff')}; border: none; border-radius: 6px;"
            " padding: 5px 10px; font-weight: 700; font-size: 12px; }"
            f" QPushButton:hover {{ background: {PLATFORM_COLORS[pid]}; color: {PLATFORM_FG.get(pid, '#ffffff')};"
            " border: 1px solid #ffffff; }"
        )
        self.connect_banner.setStyleSheet(
            f"QFrame {{ background: #1f1f23; border: 1px solid {PLATFORM_COLORS[pid]}; border-radius: 7px; }}"
        )
        self.connect_banner.setVisible(True)

    # ------------------------------------------------------------------ busca
    def _on_search(self) -> None:
        text = self.search_edit.text().strip()
        if text:
            self.searchSubmitted.emit(text)

    # ------------------------------------------------------------------ navegação
    def set_nav_items(self, items: list[tuple[str, str, str]], current: str = "") -> None:
        while self.nav_layout.count():
            it = self.nav_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._nav_buttons = {}
        self._nav_keys = [k for k, _l, _i in items]
        for key, label, icon_name in items:
            btn = QPushButton("   " + label)
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setIcon(icon(icon_name, "#adadb8", 17))
            btn.setIconSize(QSize(17, 17))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _c=False, k=key: self.navRequested.emit(k))
            self.nav_layout.addWidget(btn)
            self._nav_buttons[key] = btn
        self.set_nav_current(current)

    def set_nav_current(self, key: str) -> None:
        for k, btn in self._nav_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(k == key)
            btn.blockSignals(False)

    # ------------------------------------------------------------------ seguidos
    def set_followed(self, entries: list[dict], *, state: str = "ok", message: str = "", can_add: bool = True) -> None:
        """entries: [{platform, item, channel, channel_slug, avatar, live, viewers, sub, active}]"""
        self._clear_followed()
        if state != "ok" or not entries:
            self.scroll.setVisible(True)
            self.empty_label.setText(message or "Nada por aqui.")
            self.empty_label.setVisible(bool(message))
            return
        self.scroll.setVisible(True)
        self.empty_label.setVisible(False)
        for entry in entries:
            row = SideChannelRow(entry, self._loader, can_add=can_add)
            row.playClicked.connect(self.playRequested.emit)
            row.addClicked.connect(self.addRequested.emit)
            row.channelClicked.connect(self.channelRequested.emit)
            self.list_layout.insertWidget(self.list_layout.count() - 1, row)
            self._followed_rows.append(row)

    def _clear_followed(self) -> None:
        for row in self._followed_rows:
            self.list_layout.removeWidget(row)
            row.setParent(None)
            row.deleteLater()
        self._followed_rows = []

    def set_can_add(self, can_add: bool) -> None:
        for row in self._followed_rows:
            row.set_can_add(can_add)

    def set_active_channel(self, platform: str, channel_slug: str, channel: str = "") -> None:
        """Marca na lista a linha do canal que está tocando no player (None limpa)."""
        target_slug = (channel_slug or "").lower()
        target_name = (channel or "").lower()
        for row in self._followed_rows:
            same = False
            if row.platform == platform and (target_slug or target_name):
                slugs = {str(row.entry.get("channel_slug") or "").lower()}
                names = {str(row.entry.get("channel") or "").lower()}
                same = (target_slug and target_slug in slugs) or (not target_slug and target_name in names)
            row.set_active(bool(same))

    # ------------------------------------------------------------------ tocando agora
    def set_now_playing(self, count: int, name: str = "", avatar: str = "", visible: bool = False) -> None:
        if not visible or count <= 0:
            self.now_playing.setVisible(False)
            return
        self.np_title.setText("Tocando agora" if count == 1 else f"Tocando agora · {count} lives")
        self.np_name.setText(name or "")
        self.np_name.setToolTip(name or "")
        self.np_avatar.set_avatar(avatar or "", name or "?", self._loader)
        self.now_playing.setVisible(True)
