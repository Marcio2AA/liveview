"""Cartões e linhas reutilizáveis (Kick, Twitch, YouTube): lives, vídeos/VODs, canais e busca.

Os widgets são “burros”: recebem um dicionário `item` normalizado e emitem sinais
com esse mesmo dicionário. Campos usados (todos opcionais exceto kind/title):
    kind: "live" | "vod" | "video"
    platform, id, title, channel, channel_slug, avatar, thumbnail,
    live (bool), viewers (int|None), category, verified (bool),
    duration (s), duration_text, published, description, later (bool), extra (dict)
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .util import ellipsis, format_count, format_duration
from .widgets import AvatarWidget, ClickableFrame, CoverLabel, ElidedLabel, HorizontalScroll

PLATFORM_COLORS = {"kick": "#53fc18", "twitch": "#9146ff", "youtube": "#ff0033"}
PLATFORM_NAMES = {"kick": "KICK", "twitch": "TWITCH", "youtube": "YOUTUBE"}


class AsyncCover(CoverLabel):
    """CoverLabel com carregamento assíncrono de uma URL."""

    def __init__(self, parent: QWidget | None = None, radius: int = 10) -> None:
        super().__init__(parent, radius=radius)
        self._url = ""
        self._loader = None
        self._connected = False

    def set_source(self, url: str | None, loader, initial: str = "") -> None:
        new_url = (url or "").strip()
        self.set_initial(initial)
        if new_url == self._url and loader is self._loader and (self._connected or loader is None):
            return  # mesma origem: não limpa nem re-agenda a imagem já carregada
        self._url = new_url
        if loader is not None and not self._connected:
            loader.loaded.connect(self._on_loaded)
            self._connected = True
        self._loader = loader
        img = None
        if loader is not None and self._url:
            img = loader.get(self._url)
        self.set_image(img)

    def _on_loaded(self, url: str, image: QImage) -> None:
        if url and url == self._url:
            self.set_image(image)


class ThumbView(AsyncCover):
    """Miniatura 16:9 com selos desenhados (AO VIVO, duração, categoria, espectadores)."""

    def __init__(self, parent: QWidget | None = None, radius: int = 9) -> None:
        super().__init__(parent, radius=radius)
        self._live_text = ""
        self._duration_text = ""
        self._category_text = ""
        self._category_right = False
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    def set_badges(self, *, live_text: str = "", duration_text: str = "", category_text: str = "",
                   category_right: bool = False) -> None:
        self._live_text = live_text or ""
        self._duration_text = duration_text or ""
        self._category_text = category_text or ""
        self._category_right = bool(category_right)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not (self._live_text or self._duration_text or self._category_text):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        font = QFont(self.font())
        font.setPixelSize(10)
        font.setBold(True)
        painter.setFont(font)
        fm = painter.fontMetrics()
        pad_x, pill_h = 6, 18

        def draw_pill(text: str, x: float, y: float, bg: QColor, fg: str) -> None:
            tw = fm.horizontalAdvance(text)
            rect = QRectF(x, y, tw + pad_x * 2, pill_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(bg)
            painter.drawRoundedRect(rect, 4, 4)
            painter.setPen(QColor(fg))
            painter.drawText(rect, Qt.AlignCenter, text)

        if self._live_text:
            draw_pill(self._live_text, 6, 6, QColor("#eb0400"), "#ffffff")
        if self._duration_text:
            tw = fm.horizontalAdvance(self._duration_text)
            draw_pill(self._duration_text, w - tw - pad_x * 2 - 6, h - pill_h - 6, QColor(0, 0, 0, 200), "#ffffff")
        if self._category_text:
            shown = ellipsis(self._category_text, 20)
            tw = fm.horizontalAdvance(shown)
            x = 6 if not self._category_right else w - tw - pad_x * 2 - 6
            draw_pill(shown, x, h - pill_h - 6, QColor(15, 18, 24, 215), "#efeff1")
        painter.end()


def chip_button(text: str, icon_name: str = "", *, object_name: str = "chipBtn", tip: str = "") -> QPushButton:
    btn = QPushButton(f" {text}" if text else "")
    btn.setObjectName(object_name)
    if icon_name:
        btn.setIcon(icon(icon_name, "#efeff1", 13))
        btn.setIconSize(QSize(13, 13))
    btn.setCursor(Qt.PointingHandCursor)
    if tip:
        btn.setToolTip(tip)
    btn.setFixedHeight(26)
    return btn


def _platform_chip(item: dict) -> QLabel:
    platform = str(item.get("platform") or "")
    lbl = QLabel(PLATFORM_NAMES.get(platform, platform.upper()))
    lbl.setStyleSheet(
        f"font-size: 9px; font-weight: 800; color: {PLATFORM_COLORS.get(platform, '#9aa4b2')};"
    )
    return lbl


def _item_tooltip(item: dict) -> tuple[str, str]:
    """(título, subtítulo) exibidos no tooltip ao passar o mouse sobre uma live/vídeo."""
    title = str(item.get("title") or item.get("channel") or "Sem título").strip()
    if item.get("short"):
        bits = ["Shorts"]
        views = str(item.get("category") or item.get("views_text") or "").strip()
        if views:
            bits.append(views)
        return title, " · ".join(bits)
    bits: list[str] = []
    channel = str(item.get("channel") or "").strip()
    if channel:
        bits.append(channel)
    is_live = bool(item.get("live") or item.get("kind") == "live")
    if is_live:
        bits.append("AO VIVO")
        viewers = item.get("viewers")
        if isinstance(viewers, (int, float)) and viewers > 0:
            bits.append(f"{format_count(viewers)} assistindo")
    category = str(item.get("category") or "").strip()
    if category:
        bits.append(category)
    if not is_live:
        dur = item.get("duration_text") or (format_duration(item.get("duration")) if item.get("duration") else "")
        if dur:
            bits.append(str(dur))
    published = str(item.get("published") or "").strip()
    if published:
        bits.append(published)
    return title, " · ".join(bits)


# ---------------------------------------------------------------------------
# Cartão de live/vídeo (grade)
# ---------------------------------------------------------------------------

class LiveCard(ClickableFrame):
    playRequested = Signal(dict)
    multiRequested = Signal(dict)
    channelRequested = Signal(dict)
    laterToggled = Signal(dict)

    BODY_HEIGHT = 70
    MAX_WIDTH = 360

    @staticmethod
    def thumb_height_for(width: int) -> int:
        w = max(140, int(width) - 16)
        return max(120, min(280, int(round(w * 9 / 16))))

    @classmethod
    def height_for(cls, width: int) -> int:
        """Altura do cartão para uma largura (miniatura 16:9 + corpo + margens)."""
        return 8 + cls.thumb_height_for(width) + 8 + cls.BODY_HEIGHT + 8

    def __init__(self, item: dict, loader, parent: QWidget | None = None,
                 *, show_channel_btn: bool = True, show_later: bool = False) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("card")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMaximumWidth(self.MAX_WIDTH)
        self._hover = False
        self._thumb_h = 160
        self.setFixedHeight(8 + self._thumb_h + 8 + self.BODY_HEIGHT + 8)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        # miniatura 16:9 com ações rápidas sobrepostas (aparecem no hover)
        self.thumb_wrap = QWidget(self)
        tg = QGridLayout(self.thumb_wrap)
        tg.setContentsMargins(0, 0, 0, 0)
        tg.setSpacing(0)
        self.thumb = ThumbView(radius=10)
        self.thumb.setFixedHeight(self._thumb_h)
        self.thumb.set_source(item.get("thumbnail") or "", loader, (item.get("channel") or "?")[:1])
        live = bool(item.get("live") or item.get("kind") == "live")
        dur_txt = item.get("duration_text") or (format_duration(item.get("duration")) if item.get("duration") else "")
        live_txt = ""
        if live:
            live_txt = "● AO VIVO"
            if item.get("viewers") is not None:
                live_txt += f" · {format_count(item.get('viewers'))}"
        self.thumb.set_badges(
            live_text=live_txt,
            duration_text="" if live else dur_txt,
        )
        tg.addWidget(self.thumb, 0, 0)

        self.action_bar = QWidget(self.thumb_wrap)
        self.action_bar.setObjectName("thumbActionBar")
        ab = QHBoxLayout(self.action_bar)
        ab.setContentsMargins(0, 8, 8, 0)
        ab.setSpacing(6)
        self.play_btn = self._action_button(
            "play", self._play_tip(item), "thumbPlayBtn", 38, 18, "#0e0e10")
        self.play_btn.clicked.connect(lambda: self.playRequested.emit(self.item))
        ab.addWidget(self.play_btn)
        self.multi_btn = self._action_button(
            "plus", "Adicionar em outra tela do multiview (até 4 telas)", "thumbActionBtn", 34, 18)
        self.multi_btn.clicked.connect(lambda: self.multiRequested.emit(self.item))
        ab.addWidget(self.multi_btn)
        self.later_btn: QPushButton | None = None
        if show_later:
            self.later_btn = self._action_button(
                "check" if item.get("later") else "watch_later",
                "Remover de Assistir mais tarde" if item.get("later") else "Salvar em Assistir mais tarde",
                "thumbActionBtn", 34, 18,
            )
            self.later_btn.setCheckable(True)
            self.later_btn.setChecked(bool(item.get("later")))
            self.later_btn.clicked.connect(lambda _c=False: self.laterToggled.emit(self.item))
            ab.addWidget(self.later_btn)
        self.channel_btn: QPushButton | None = None
        if show_channel_btn:
            self.channel_btn = self._action_button(
                "external", "Abrir a página do canal", "thumbActionBtn", 34, 18)
            self.channel_btn.clicked.connect(lambda: self.channelRequested.emit(self.item))
            ab.addWidget(self.channel_btn)
        # ações no canto superior direito: não cobrem o selo de duração (canto inferior direito)
        tg.addWidget(self.action_bar, 0, 0, Qt.AlignTop | Qt.AlignRight)
        self.action_bar.setVisible(False)
        lay.addWidget(self.thumb_wrap)

        # informações: avatar + título (até 2 linhas) + canal + metadados
        row = QHBoxLayout()
        row.setSpacing(10)
        avatar = AvatarWidget(34)
        avatar.set_avatar(item.get("avatar") or "", item.get("channel") or item.get("title") or "?", loader)
        row.addWidget(avatar, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setSpacing(2)
        title = QLabel(item.get("title") or "Sem título")
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        title.setObjectName("cardTitle")
        title.setFixedHeight(34)
        title.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        col.addWidget(title)

        ch_line = QHBoxLayout()
        ch_line.setSpacing(4)
        ch_name = ElidedLabel(item.get("channel") or item.get("channel_slug") or "")
        ch_name.setObjectName("cardChannel")
        ch_line.addWidget(ch_name, 1)
        if item.get("verified"):
            check = QLabel()
            check.setPixmap(icon("check", "#ff7a1a", 11).pixmap(11, 11))
            check.setObjectName("cardVerified")
            ch_line.addWidget(check, 0)
        col.addLayout(ch_line)

        meta_parts: list[str] = []
        if item.get("category"):
            meta_parts.append(str(item["category"]))
        if item.get("published"):
            meta_parts.append(str(item["published"]))
        if meta_parts:
            meta = ElidedLabel(" · ".join(meta_parts))
            meta.setObjectName("cardMeta")
            col.addWidget(meta)
        row.addLayout(col, 1)
        lay.addLayout(row)

        # garante que o hover do cartão funcione também sobre miniatura, textos e botões
        for child in self.findChildren(QWidget):
            child.installEventFilter(self)
        self.installEventFilter(self)

        self.clicked.connect(lambda: self.playRequested.emit(self.item))

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Enter, QEvent.Leave, QEvent.HoverEnter, QEvent.HoverLeave):
            QTimer.singleShot(0, self._sync_hover)
        return super().eventFilter(obj, event)

    @staticmethod
    def _action_button(icon_name: str, tip: str, object_name: str, size: int, icon_size: int,
                       icon_color: str = "#ffffff") -> QPushButton:
        btn = QPushButton()
        btn.setObjectName(object_name)
        btn.setFixedSize(size, size)
        btn.setIcon(icon(icon_name, icon_color, icon_size))
        btn.setIconSize(QSize(icon_size, icon_size))
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tip)
        btn.setFocusPolicy(Qt.NoFocus)
        return btn

    @staticmethod
    def _play_tip(item: dict) -> str:
        kind = item.get("kind")
        if kind == "live":
            return "Assistir ao vivo na tela selecionada"
        if kind == "video":
            return "Assistir ao vídeo na tela selecionada"
        return "Assistir ao VOD na tela selecionada"

    def enterEvent(self, event) -> None:  # noqa: N802
        super().enterEvent(event)
        self._hover = True
        self.action_bar.setVisible(True)

    def leaveEvent(self, event) -> None:  # noqa: N802
        super().leaveEvent(event)
        QTimer.singleShot(0, self._sync_hover)

    def _sync_hover(self) -> None:
        inside = self.rect().contains(self.mapFromGlobal(QCursor.pos()))
        self._hover = inside
        self.action_bar.setVisible(inside)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        th = self.thumb_height_for(self.width())
        if th != self._thumb_h:
            self._thumb_h = th
            self.thumb.setFixedHeight(th)
            self.setFixedHeight(self.height_for(self.width()))

    def set_later(self, later: bool) -> None:
        if self.later_btn is None:
            return
        later = bool(later)
        self.later_btn.blockSignals(True)
        self.later_btn.setChecked(later)
        self.later_btn.blockSignals(False)
        self.later_btn.setIcon(icon("check" if later else "watch_later", "#ffffff", 16))
        self.later_btn.setToolTip("Remover de Assistir mais tarde" if later else "Salvar em Assistir mais tarde")


# ---------------------------------------------------------------------------
# Linha de vídeo / VOD
# ---------------------------------------------------------------------------

class VideoRow(ClickableFrame):
    playRequested = Signal(dict)
    multiRequested = Signal(dict)
    channelRequested = Signal(dict)
    laterToggled = Signal(dict)
    removeRequested = Signal(dict)

    def __init__(self, item: dict, loader, parent: QWidget | None = None,
                 *, show_channel_btn: bool = False, show_later: bool = False,
                 show_remove: bool = False) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("vodRow")
        self.setFixedHeight(100)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(9, 8, 9, 8)
        lay.setSpacing(11)

        thumb = ThumbView(radius=7)
        thumb.setFixedSize(148, 83)
        thumb.set_source(item.get("thumbnail") or "", loader, "VOD")
        live = bool(item.get("live") or item.get("kind") == "live")
        dur_txt = item.get("duration_text") or (format_duration(item.get("duration")) if item.get("duration") else "")
        thumb.set_badges(
            live_text=("● AO VIVO" + (f" · {format_count(item.get('viewers'))}" if item.get("viewers") is not None else "")) if live else "",
            duration_text="" if live else dur_txt,
        )
        lay.addWidget(thumb)

        col = QVBoxLayout()
        col.setSpacing(2)
        title = QLabel(item.get("title") or "Sem título")
        title.setWordWrap(True)
        title.setTextFormat(Qt.PlainText)
        title.setStyleSheet("font-weight: 700; font-size: 13px;")
        title.setFixedHeight(36)
        title.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        col.addWidget(title)

        meta_parts = []
        if item.get("channel"):
            meta_parts.append(str(item["channel"]))
        if item.get("published"):
            meta_parts.append(str(item["published"]))
        if item.get("viewers") is not None and not live:
            meta_parts.append(f"{format_count(item['viewers'])} visualizações")
        elif item.get("viewers") is not None and live:
            meta_parts.append(f"{format_count(item['viewers'])} assistindo")
        if item.get("duration") and not live and not item.get("duration_text"):
            meta_parts.append(format_duration(item["duration"]))
        if item.get("category"):
            meta_parts.append(str(item["category"]))
        meta = QLabel(" · ".join(meta_parts))
        meta.setObjectName("mutedSmall")
        meta.setTextFormat(Qt.PlainText)
        col.addWidget(meta)
        desc = item.get("description") or ""
        if desc:
            d = ElidedLabel(str(desc).replace("\n", " "))
            d.setObjectName("mutedSmall")
            col.addWidget(d)
        col.addStretch(1)
        lay.addLayout(col, 1)

        btns = QVBoxLayout()
        btns.setSpacing(3)
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        play_btn = chip_button("Assistir", "play", tip="Assistir na tela selecionada")
        play_btn.clicked.connect(lambda: self.playRequested.emit(self.item))
        row1.addWidget(play_btn)
        multi_btn = chip_button("", "plus", tip="Adicionar em outra tela do multiview")
        multi_btn.setFixedWidth(28)
        multi_btn.clicked.connect(lambda: self.multiRequested.emit(self.item))
        row1.addWidget(multi_btn)
        btns.addLayout(row1)
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        if show_later:
            later = bool(item.get("later"))
            self.later_btn = chip_button("No Depois" if later else "Depois", "check" if later else "watch_later",
                                         tip="Remover de Assistir mais tarde" if later else "Salvar em Assistir mais tarde")
            self.later_btn.clicked.connect(lambda: self.laterToggled.emit(self.item))
            row2.addWidget(self.later_btn)
        else:
            self.later_btn = None
        if show_remove:
            rm = chip_button("Remover", "close", object_name="dangerChipBtn", tip="Remover deste item")
            rm.clicked.connect(lambda: self.removeRequested.emit(self.item))
            row2.addWidget(rm)
        if show_channel_btn:
            ch = chip_button("Canal", "", tip="Abrir a página do canal")
            ch.clicked.connect(lambda: self.channelRequested.emit(self.item))
            row2.addWidget(ch)
        if row2.count():
            btns.addLayout(row2)
        btns.addStretch(1)
        lay.addLayout(btns)
        self.clicked.connect(lambda: self.playRequested.emit(self.item))

    def set_later(self, later: bool) -> None:
        if self.later_btn is None:
            return
        self.later_btn.setText(" No Depois" if later else " Depois")
        self.later_btn.setIcon(icon("check" if later else "watch_later", "#efeff1", 13))


# ---------------------------------------------------------------------------
# Linha de canal (busca / seguindo / inscrições)
# ---------------------------------------------------------------------------

class ChannelRow(ClickableFrame):
    openRequested = Signal(dict)
    playRequested = Signal(dict)
    multiRequested = Signal(dict)

    def __init__(self, item: dict, loader, parent: QWidget | None = None,
                 *, show_play: bool = True, show_multi: bool = True) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("searchRow")
        self.setFixedHeight(72)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(11)

        avatar = AvatarWidget(46)
        avatar.set_avatar(item.get("avatar") or "", item.get("channel") or item.get("channel_slug") or "?", loader)
        lay.addWidget(avatar)

        col = QVBoxLayout()
        col.setSpacing(2)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        if item.get("platform"):
            name_row.addWidget(_platform_chip(item))
        name = ElidedLabel(item.get("channel") or item.get("channel_slug") or "")
        name.setStyleSheet("font-weight: 700; font-size: 14px;")
        name.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)
        name_row.addWidget(name)
        if item.get("verified"):
            check = QLabel()
            check.setPixmap(icon("check", "#ff7a1a", 14).pixmap(14, 14))
            check.setToolTip("Canal verificado")
            name_row.addWidget(check)
        if item.get("live"):
            pill = QLabel("● AO VIVO")
            pill.setObjectName("livePill")
            name_row.addWidget(pill)
        name_row.addStretch(1)
        col.addLayout(name_row)

        meta_parts = []
        if item.get("viewers") is not None and item.get("live"):
            meta_parts.append(f"{format_count(item['viewers'])} assistindo")
        if item.get("title"):
            meta_parts.append(str(item["title"]))
        if item.get("category"):
            meta_parts.append(str(item["category"]))
        if not meta_parts and item.get("subtitle"):
            meta_parts.append(str(item["subtitle"]))
        meta = ElidedLabel(" · ".join(meta_parts) or (item.get("subtitle") or ""))
        meta.setObjectName("muted")
        col.addWidget(meta)
        lay.addLayout(col, 1)

        if show_play and item.get("live"):
            play_btn = chip_button("Assistir", "play", tip="Assistir ao vivo na tela selecionada")
            play_btn.clicked.connect(lambda: self.playRequested.emit(self.item))
            lay.addWidget(play_btn)
        if show_multi and item.get("live"):
            multi_btn = chip_button("Multiview", "plus", tip="Adicionar em outra tela do multiview")
            multi_btn.clicked.connect(lambda: self.multiRequested.emit(self.item))
            lay.addWidget(multi_btn)
        open_lbl = QLabel("Abrir canal →")
        open_lbl.setStyleSheet("color: #ff7a1a; font-weight: 700; font-size: 12px;")
        lay.addWidget(open_lbl)
        self.clicked.connect(lambda: self.openRequested.emit(self.item))


# ---------------------------------------------------------------------------
# Grade responsiva de cartões com rolagem
# ---------------------------------------------------------------------------

class CardGrid(QWidget):
    """Grade responsiva de `LiveCard` dentro de uma área de rolagem.

    Os cartões são criados sob demanda para a área visível (+ uma linha de folga),
    mantendo o custo de abrir uma lista grande proporcional à tela e não ao total.
    Cada cartão é posicionado pelo próprio índice: num QGridLayout as linhas ainda não
    criadas teriam altura zero e os cartões visíveis subiriam para o topo da lista.
    """

    playRequested = Signal(dict)
    multiRequested = Signal(dict)
    channelRequested = Signal(dict)
    laterToggled = Signal(dict)
    nearEnd = Signal()  # a rolagem está perto do fim (hora de carregar mais)

    MARGIN_TOP = 6
    MARGIN_RIGHT = 8
    MARGIN_BOTTOM = 18
    H_SPACING = 16
    V_SPACING = 18

    def __init__(self, loader, parent: QWidget | None = None, *, show_channel_btn: bool = True,
                 show_later: bool = False, later_mode: bool = False, min_col_width: int = 250,
                 max_cols: int = 4) -> None:
        super().__init__(parent)
        self.loader = loader
        self.show_channel_btn = show_channel_btn
        self.show_later = show_later
        self.later_mode = later_mode
        self.min_col_width = min_col_width
        self.max_cols = max_cols
        self._cards: list[LiveCard] = []
        self._built: dict[int, LiveCard] = {}
        self._items: list[dict] = []
        self._cols = 0
        self._row_h = LiveCard.height_for(LiveCard.MAX_WIDTH) + self.V_SPACING
        self._empty_text = "Nada encontrado."
        self._empty_label: QLabel | None = None
        self._suppress_later = False
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(0)
        self._relayout_timer.timeout.connect(self._relayout)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget()
        self.grid = QGridLayout(self.host)
        self.grid.setContentsMargins(0, self.MARGIN_TOP, self.MARGIN_RIGHT, self.MARGIN_BOTTOM)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll, 1)
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        self.scroll.viewport().installEventFilter(self)  # a barra de rolagem muda a largura útil

    @staticmethod
    def _item_key(item: dict):
        return (item.get("platform"), item.get("id"), item.get("channel_slug"), item.get("title"))

    @staticmethod
    def _item_signature(item: dict):
        return (
            item.get("kind"), item.get("thumbnail"), item.get("channel"), item.get("channel_slug"),
            item.get("avatar"), item.get("title"), bool(item.get("live")), item.get("viewers"),
            item.get("duration"), item.get("duration_text"), item.get("category"),
            item.get("published"), bool(item.get("verified")),
        )

    def set_items(self, items: list[dict], *, empty_text: str = "Nada encontrado.") -> None:
        new_items = list(items or [])
        self._empty_text = empty_text
        kept: dict[int, LiveCard] = {}
        for idx, card in list(self._built.items()):
            if idx >= len(new_items):
                self._discard_card(card)
                continue
            new_item = new_items[idx]
            if (self._item_key(card.item) == self._item_key(new_item)
                    and self._item_signature(card.item) == self._item_signature(new_item)):
                card.item = new_item
                kept[idx] = card
            else:
                self._discard_card(card)
        self._built = kept
        self._items = new_items
        if self._empty_label is not None:
            self.grid.removeWidget(self._empty_label)
            self._empty_label.hide()
            self._empty_label.deleteLater()
            self._empty_label = None
        if not self._items:
            for card in list(self._built.values()):
                self._discard_card(card)
            self._built = {}
            self._cards = []
            self._cols = 0
            self.host.setMinimumHeight(0)
            self._empty_label = QLabel(self._empty_text)
            self._empty_label.setObjectName("muted")
            self._empty_label.setWordWrap(True)
            self._empty_label.setStyleSheet("padding: 28px 8px;")
            self.grid.addWidget(self._empty_label, 0, 0)
            return
        self._cols = 0
        self._relayout(force=True)
        self._sync_visible(force=True)

    def append_items(self, items: list[dict]) -> None:
        """Acrescenta itens no fim sem recriar os cartões nem mexer na rolagem."""
        new_items = list(items or [])
        if not new_items:
            return
        if not self._items:
            self.set_items(new_items, empty_text=self._empty_text)
            return
        self._items.extend(new_items)
        self._relayout(force=True)

    def scroll_to_top(self) -> None:
        self.scroll.verticalScrollBar().setValue(0)

    def is_near_end(self) -> bool:
        """True se faltam menos de duas linhas para o fim (ou se nem enche a tela)."""
        if not self._items:
            return True
        bottom = self.scroll.verticalScrollBar().value() + self._visible_height()
        return bottom >= self._content_height() - 2 * self._row_h

    def items(self) -> list[dict]:
        return list(self._items)

    def _discard_card(self, card: LiveCard) -> None:
        # hide() e não setParent(None): um cartão recém-criado tem um "mostrar" agendado e,
        # sem pai, apareceria por um instante como janela solta
        card.hide()
        card.deleteLater()

    def _new_card(self, item: dict) -> LiveCard:
        card = LiveCard(item, self.loader, self.host, show_channel_btn=self.show_channel_btn,
                        show_later=self.show_later)
        card.playRequested.connect(self.playRequested.emit)
        card.multiRequested.connect(self.multiRequested.emit)
        card.channelRequested.connect(self.channelRequested.emit)
        card.laterToggled.connect(self._on_later_clicked)
        return card

    def _on_later_clicked(self, item: dict) -> None:
        # atualiza o estado visual do cartão imediatamente (o workspace confirma/recarrega)
        item["later"] = not bool(item.get("later"))
        for card in self._cards:
            if card.item is item or card.item.get("id") == item.get("id"):
                card.item["later"] = item["later"]
                card.set_later(bool(card.item.get("later")))
        self.laterToggled.emit(item)

    def set_later_for(self, video_id: str, later: bool) -> None:
        vid = str(video_id or "")
        for item in self._items:
            if str(item.get("id") or "") == vid:
                item["later"] = bool(later)
        for card in self._cards:
            if str(card.item.get("id") or "") == vid:
                card.item["later"] = bool(later)
                card.set_later(bool(later))

    def _cols_for_width(self) -> int:
        w = max(300, self.scroll.viewport().width() - 10)
        return max(1, min(self.max_cols, w // self.min_col_width))

    def _cell_width(self, cols: int) -> int:
        usable = self.scroll.viewport().width() - self.MARGIN_RIGHT - self.H_SPACING * (cols - 1)
        return max(1, usable // cols)

    def _content_height(self) -> int:
        cols = self._cols or 1
        rows = (len(self._items) + cols - 1) // cols
        return self.MARGIN_TOP + rows * self._row_h - self.V_SPACING + self.MARGIN_BOTTOM

    def _place_card(self, idx: int, card: LiveCard) -> None:
        r, c = divmod(idx, self._cols)
        cell = self._cell_width(self._cols)
        width = min(cell, LiveCard.MAX_WIDTH)
        x = c * (cell + self.H_SPACING) + (cell - width) // 2
        card.setGeometry(x, self.MARGIN_TOP + r * self._row_h, width, LiveCard.height_for(width))

    def _relayout(self, force: bool = False) -> None:
        if not self._items:
            return
        cols = self._cols_for_width()
        row_h = LiveCard.height_for(min(self._cell_width(cols), LiveCard.MAX_WIDTH)) + self.V_SPACING
        bar = self.scroll.verticalScrollBar()
        # ao redimensionar, mantém no topo da tela o mesmo item que estava lá
        anchor = (bar.value() / self._row_h) * self._cols if self._cols else 0.0
        changed = bool(self._cols) and (cols != self._cols or row_h != self._row_h)
        self._cols = cols
        self._row_h = row_h
        self.host.setMinimumHeight(self._content_height())
        for idx, card in self._built.items():
            self._place_card(idx, card)
        if changed and bar.value() > 0:
            bar.setValue(int(anchor / cols * row_h))
        self._sync_visible(force=force)
        if self.is_near_end():
            self.nearEnd.emit()

    def _on_scrolled(self, *_args) -> None:
        self._sync_visible()
        if self._items and self.is_near_end():
            self.nearEnd.emit()

    def _visible_height(self) -> int:
        try:
            h = self.scroll.viewport().height()
        except RuntimeError:
            h = 0
        return h if h > 40 else 720

    def _sync_visible(self, *_args, force: bool = False) -> None:
        if not self._items:
            return
        if not self._cols:
            self._cols = self._cols_for_width()
        cols = self._cols
        n = len(self._items)
        top = max(0, self.scroll.verticalScrollBar().value())
        h = self._visible_height()
        first_row = max(0, top // self._row_h - 1)
        last_row = (top + h) // self._row_h + 1
        first = min(n - 1, first_row * cols)
        last = min(n - 1, (last_row + 1) * cols - 1)
        wanted = set(range(first, last + 1))
        if not force and wanted == set(self._built):
            return
        for idx in list(self._built):
            if idx not in wanted:
                self._discard_card(self._built.pop(idx))
        for idx in sorted(wanted):
            if idx in self._built:
                continue
            card = self._new_card(self._items[idx])
            self._built[idx] = card
            self._place_card(idx, card)
            card.show()
        self._cards = [self._built[i] for i in sorted(self._built)]

    def _schedule_relayout(self) -> None:
        if self._items and not self._relayout_timer.isActive():
            self._relayout_timer.start()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Resize and obj is self.scroll.viewport():
            self._schedule_relayout()
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._schedule_relayout()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._items:
            self._sync_visible(force=True)


# ---------------------------------------------------------------------------
# Shorts (cartões verticais 9:16 + prateleira horizontal)
# ---------------------------------------------------------------------------

def _wrap_title_lines(fm, text: str, width: float, max_lines: int = 2) -> list[str]:
    text = " ".join(str(text or "").split())
    if not text:
        return []
    if fm.horizontalAdvance(text) <= width:
        return [text]
    words = text.split(" ")
    lines: list[str] = []
    cur = ""
    i = 0
    while i < len(words) and len(lines) < max_lines:
        w = words[i]
        cand = w if not cur else f"{cur} {w}"
        if fm.horizontalAdvance(cand) <= width:
            cur = cand
            i += 1
        elif cur:
            lines.append(cur)
            cur = ""
        else:
            lines.append(fm.elidedText(w, Qt.ElideRight, int(width)))
            i += 1
            break
    if cur:
        if len(lines) < max_lines:
            lines.append(cur)
        else:
            lines[-1] = fm.elidedText(lines[-1] + " " + cur, Qt.ElideRight, int(width))
    if i < len(words) and lines:
        tail = " ".join(words[i:])
        lines[-1] = fm.elidedText(lines[-1] + " " + tail, Qt.ElideRight, int(width))
    return lines[:max_lines]


class ShortThumb(AsyncCover):
    """Miniatura vertical 9:16 do Short com degradê, título e visualizações sobrepostos."""

    def __init__(self, parent: QWidget | None = None, radius: int = 10) -> None:
        super().__init__(parent, radius=radius)
        self._title = ""
        self._views = ""

    def set_content(self, title: str, views: str) -> None:
        self._title = title or ""
        self._views = views or ""
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        w, h = self.width(), self.height()
        if w <= 0 or h <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), 10, 10)
        painter.setClipPath(path)
        grad = QLinearGradient(0, h * 0.42, 0, h)
        grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        grad.setColorAt(0.55, QColor(0, 0, 0, 135))
        grad.setColorAt(1.0, QColor(0, 0, 0, 235))
        painter.fillRect(self.rect(), grad)
        pad = 10
        ya = h - pad - 14
        if self._views:
            font = QFont(self.font())
            font.setPixelSize(10)
            font.setBold(False)
            painter.setFont(font)
            fm = painter.fontMetrics()
            txt = fm.elidedText(self._views, Qt.ElideRight, max(20, w - pad * 2))
            painter.setPen(QColor("#d7d7de"))
            painter.drawText(QRectF(pad, ya, w - pad * 2, 14), Qt.AlignLeft | Qt.AlignVCenter, txt)
            ya -= 17
        if self._title:
            font = QFont(self.font())
            font.setPixelSize(12)
            font.setBold(True)
            painter.setFont(font)
            fm = painter.fontMetrics()
            lines = _wrap_title_lines(fm, self._title, max(30, w - pad * 2), 2)
            painter.setPen(QColor("#ffffff"))
            top = ya - len(lines) * 16
            for i, line in enumerate(lines):
                painter.drawText(QRectF(pad, top + i * 16, w - pad * 2, 16), Qt.AlignLeft | Qt.AlignVCenter, line)
        painter.end()


class ShortCard(ClickableFrame):
    """Cartão vertical de Short (9:16) clicável; abre o vídeo no player."""

    playRequested = Signal(dict)

    def __init__(self, item: dict, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("shortCard")
        self.setFixedSize(160, 284)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(0)
        thumb = ShortThumb(radius=10)
        thumb.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        thumb.set_source(item.get("thumbnail") or "", loader, "")
        views = str(item.get("category") or item.get("views_text") or "")
        thumb.set_content(str(item.get("title") or ""), views)
        lay.addWidget(thumb)
        self.clicked.connect(lambda: self.playRequested.emit(self.item))


class ShortsShelf(QWidget):
    """Prateleira horizontal de Shorts com setas e rolagem por roda do mouse."""

    playRequested = Signal(dict)

    def __init__(self, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.loader = loader
        self._cards: list[ShortCard] = []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setFixedHeight(326)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 6, 0, 2)
        root.setSpacing(7)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(8)
        badge = QLabel()
        badge.setAttribute(Qt.WA_StyledBackground, True)
        badge.setFixedSize(24, 24)
        badge.setAlignment(Qt.AlignCenter)
        badge.setPixmap(icon("play", "#ffffff", 12).pixmap(12, 12))
        badge.setStyleSheet("background: #ff0033; border-radius: 7px; padding: 0px;")
        head.addWidget(badge)
        title = QLabel("Shorts")
        title.setStyleSheet("font-size: 16px; font-weight: 800; color: #efeff1; background: transparent;")
        head.addWidget(title)
        self.count_label = QLabel("")
        self.count_label.setObjectName("mutedSmall")
        head.addWidget(self.count_label)
        head.addStretch(1)
        self.left_btn = QPushButton()
        self.left_btn.setObjectName("iconBtn")
        self.left_btn.setFixedSize(28, 28)
        self.left_btn.setIconSize(QSize(18, 18))
        self.left_btn.setCursor(Qt.PointingHandCursor)
        self.left_btn.setToolTip("Rolar os Shorts para a esquerda")
        self.left_btn.clicked.connect(lambda: self._scroll(-360))
        head.addWidget(self.left_btn)
        self.right_btn = QPushButton()
        self.right_btn.setObjectName("iconBtn")
        self.right_btn.setFixedSize(28, 28)
        self.right_btn.setIconSize(QSize(18, 18))
        self.right_btn.setCursor(Qt.PointingHandCursor)
        self.right_btn.setToolTip("Rolar os Shorts para a direita")
        self.right_btn.clicked.connect(lambda: self._scroll(360))
        head.addWidget(self.right_btn)
        root.addLayout(head)

        self.scroll = HorizontalScroll(spacing=12)
        self.scroll.setFixedHeight(290)
        root.addWidget(self.scroll)
        bar = self.scroll.horizontalScrollBar()
        bar.valueChanged.connect(self._update_arrows)
        bar.rangeChanged.connect(lambda _a, _b: self._update_arrows())
        self.setVisible(False)
        self._update_arrows()

    @staticmethod
    def _short_signature(item: dict) -> tuple:
        return (
            item.get("id"), item.get("platform"), item.get("thumbnail"),
            item.get("title"), item.get("category"), item.get("views_text"),
        )

    def _discard_short(self, card: ShortCard) -> None:
        self.scroll.lay.removeWidget(card)
        card.setParent(None)
        card.deleteLater()

    def set_items(self, items: list[dict], loader=None) -> None:
        items = [it for it in (items or []) if isinstance(it, dict)]
        loader_changed = loader is not None and loader is not self.loader
        if loader is not None:
            self.loader = loader
        if loader_changed:
            for card in self._cards:
                self._discard_short(card)
            self._cards = []
        if not items:
            for card in self._cards:
                self._discard_short(card)
            self._cards = []
            self.setVisible(False)
            self._update_arrows()
            return
        # reaproveita o prefixo inalterado (atualização de curtidas/histórico não recria capas)
        keep = 0
        old = self._cards
        while (keep < len(old) and keep < len(items)
               and self._short_signature(old[keep].item) == self._short_signature(items[keep])):
            old[keep].item = items[keep]
            keep += 1
        for card in old[keep:]:
            self._discard_short(card)
        cards = old[:keep]
        for it in items[keep:]:
            card = ShortCard(it, self.loader, self.scroll.host)
            card.playRequested.connect(self.playRequested.emit)
            self.scroll.lay.insertWidget(self.scroll.lay.count() - 1, card)
            cards.append(card)
        changed = len(cards) != len(old) or keep != len(items)
        self._cards = cards
        self.count_label.setText(f"{len(items)}")
        self.setVisible(True)
        if changed or not self.isVisible():
            QTimer.singleShot(0, self._update_arrows)

    def _scroll(self, dx: int) -> None:
        self.scroll.scroll_by(dx)
        QTimer.singleShot(0, self._update_arrows)

    def _update_arrows(self) -> None:
        bar = self.scroll.horizontalScrollBar()
        overflow = bar.maximum() > bar.minimum()
        left, right = self.scroll.can_scroll()
        self.left_btn.setVisible(overflow)
        self.right_btn.setVisible(overflow)
        self.left_btn.setEnabled(overflow and left)
        self.right_btn.setEnabled(overflow and right)
        self.left_btn.setIcon(icon("chevron_left", "#efeff1" if (overflow and left) else "#5a5a65", 18))
        self.right_btn.setIcon(icon("chevron_right", "#efeff1" if (overflow and right) else "#5a5a65", 18))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        QTimer.singleShot(0, self._update_arrows)


# ---------------------------------------------------------------------------
# Utilidades para páginas
# ---------------------------------------------------------------------------

def page_header(title: str, subtitle: str = "", *, right_widgets: list[QWidget] | None = None) -> tuple[QWidget, QVBoxLayout]:
    """Cabeçalho padrão de página: título + subtítulo + widgets à direita."""
    host = QWidget()
    outer = QVBoxLayout(host)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(6)
    row = QHBoxLayout()
    row.setSpacing(8)
    col = QVBoxLayout()
    col.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("title")
    col.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setObjectName("pageSubtitle")
        s.setWordWrap(True)
        col.addWidget(s)
    row.addLayout(col, 1)
    for w in right_widgets or []:
        row.addWidget(w, 0, Qt.AlignTop)
    outer.addLayout(row)
    return host, outer


# ---------------------------------------------------------------------------
# Categorias (Kick/Twitch): grade de box art clicável
# ---------------------------------------------------------------------------

class CategoryCard(ClickableFrame):
    """Cartão de categoria: box art + nome + espectadores. Emite `clicked`."""

    CARD_W = 150
    COVER_H = 200

    def __init__(self, item: dict, loader, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.item = item
        self.setObjectName("categoryCard")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedWidth(self.CARD_W)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(5)
        self.cover = AsyncCover(radius=10)
        self.cover.setFixedSize(self.CARD_W, self.COVER_H)
        self.cover.set_source(str(item.get("box_art") or ""), loader, initial=str(item.get("name") or ""))
        lay.addWidget(self.cover)
        name = ElidedLabel(str(item.get("name") or ""))
        name.setStyleSheet("font-size: 13px; font-weight: 700; color: #efeff1;")
        lay.addWidget(name)
        viewers = item.get("viewers")
        sub = QLabel(f"{format_count(viewers)} espectadores" if viewers else "")
        sub.setObjectName("mutedSmall")
        lay.addWidget(sub)


class CategoryGrid(QWidget):
    """Grade responsiva de `CategoryCard` numa área de rolagem."""

    categoryClicked = Signal(dict)
    nearEnd = Signal()  # a rolagem está perto do fim (hora de carregar mais)

    def __init__(self, loader, parent: QWidget | None = None, *, max_cols: int = 7) -> None:
        super().__init__(parent)
        self.loader = loader
        self.max_cols = max_cols
        self._items: list[dict] = []
        self._cards: list[CategoryCard] = []
        self._cols = 0
        self._empty_label: QLabel | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget()
        self.grid = QGridLayout(self.host)
        self.grid.setContentsMargins(0, 6, 8, 18)
        self.grid.setHorizontalSpacing(16)
        self.grid.setVerticalSpacing(16)
        self.grid.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.scroll.setWidget(self.host)
        lay.addWidget(self.scroll, 1)
        bar = self.scroll.verticalScrollBar()
        bar.valueChanged.connect(self._check_end)
        bar.rangeChanged.connect(self._check_end)

    def is_near_end(self) -> bool:
        if not self._cards:
            return True
        # altura pelo nº de linhas: o máximo da barra só atualiza depois do próximo layout
        cols = max(1, self._cols)
        rows = (len(self._cards) + cols - 1) // cols
        row_h = self._cards[0].sizeHint().height() + self.grid.verticalSpacing()
        bottom = self.scroll.verticalScrollBar().value() + self.scroll.viewport().height()
        return bottom >= (rows - 2) * row_h

    def _check_end(self, *_args) -> None:
        if self._items and self.is_near_end():
            self.nearEnd.emit()

    def scroll_to_top(self) -> None:
        self.scroll.verticalScrollBar().setValue(0)

    def items(self) -> list[dict]:
        return list(self._items)

    def set_items(self, items: list[dict], *, empty_text: str = "Nenhuma categoria encontrada.") -> None:
        for c in self._cards:
            self.grid.removeWidget(c)
            c.hide()
            c.deleteLater()
        self._cards = []
        if self._empty_label is not None:
            self.grid.removeWidget(self._empty_label)
            self._empty_label.hide()
            self._empty_label.deleteLater()
            self._empty_label = None
        self._items = list(items or [])
        self._cols = 0
        if not self._items:
            self._empty_label = QLabel(empty_text)
            self._empty_label.setObjectName("muted")
            self._empty_label.setWordWrap(True)
            self._empty_label.setStyleSheet("padding: 28px 8px;")
            self.grid.addWidget(self._empty_label, 0, 0)
            return
        self._add_cards(self._items)
        self._relayout()

    def append_items(self, items: list[dict]) -> None:
        """Acrescenta categorias no fim sem recriar os cartões existentes."""
        new_items = list(items or [])
        if not new_items:
            return
        if not self._items:
            self.set_items(new_items)
            return
        first = len(self._cards)
        self._items.extend(new_items)
        self._add_cards(new_items)
        cols = max(1, self._cols)
        for i in range(first, len(self._cards)):
            self.grid.addWidget(self._cards[i], i // cols, i % cols)

    def _add_cards(self, items: list[dict]) -> None:
        for it in items:
            card = CategoryCard(it, self.loader)
            card.clicked.connect(lambda _=None, data=it: self.categoryClicked.emit(data))
            self._cards.append(card)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def _relayout(self) -> None:
        if not self._cards:
            return
        step = CategoryCard.CARD_W + 16
        width = self.scroll.viewport().width() or self.width()
        cols = max(1, min(self.max_cols, (width + 16) // step))
        if cols == self._cols:
            return
        self._cols = cols
        for i, card in enumerate(self._cards):
            self.grid.addWidget(card, i // cols, i % cols)
