"""Widgets reutilizáveis: imagens com recorte, avatares e frames clicáveis."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)


class CoverLabel(QWidget):
    """Desenha uma imagem preenchendo o widget (recorte central) com cantos arredondados."""

    def __init__(self, parent: QWidget | None = None, radius: int = 10, placeholder: str = "") -> None:
        super().__init__(parent)
        self._image: QImage | None = None
        self._pixmap: QPixmap | None = None
        self._pixmap_key = None
        self._radius = radius
        self._round = False
        self._placeholder = placeholder
        self._initial = ""
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(1, 1)

    def set_round(self, value: bool = True) -> None:
        self._round = value
        self.update()

    def set_initial(self, text: str) -> None:
        self._initial = (text or "").strip()[:1].upper()
        if self._image is None:
            self.update()

    def set_image(self, image: QImage | None) -> None:
        image = image if (image is not None and not image.isNull()) else None
        if image is self._image or (image is not None and self._image is not None
                                    and image.cacheKey() == self._image.cacheKey()):
            self.update()
            return
        self._image = image
        self._pixmap = None
        self._pixmap_key = None
        self.update()

    def _cover_pixmap(self, w: int, h: int) -> QPixmap | None:
        """Miniatura já recortada/escalada para o tamanho atual (evita reescalar a cada paint)."""
        img = self._image
        if img is None or w <= 0 or h <= 0:
            return None
        iw, ih = img.width(), img.height()
        if iw <= 0 or ih <= 0:
            return None
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        key = (img.cacheKey(), w, h, round(dpr * 100))
        if self._pixmap is not None and self._pixmap_key == key:
            return self._pixmap
        tw, th = max(1, int(round(w * dpr))), max(1, int(round(h * dpr)))
        scale = max(tw / iw, th / ih)
        sw, sh = max(1, int(round(iw * scale))), max(1, int(round(ih * scale)))
        scaled = img.scaled(sw, sh, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        if scaled.width() > tw or scaled.height() > th:
            scaled = scaled.copy(max(0, (scaled.width() - tw) // 2),
                                 max(0, (scaled.height() - th) // 2), tw, th)
        pix = QPixmap.fromImage(scaled)
        pix.setDevicePixelRatio(dpr)
        self._pixmap = pix
        self._pixmap_key = key
        return pix

    def has_image(self) -> bool:
        return self._image is not None

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        rect = self.rect()
        w, h = rect.width(), rect.height()
        if w <= 0 or h <= 0:
            return
        radius = min(w, h) / 2.0 if self._round else float(self._radius)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        painter.setClipPath(path)
        if self._image is not None:
            pix = self._cover_pixmap(w, h)
            if pix is not None:
                painter.drawPixmap(0, 0, pix)
        else:
            grad = QLinearGradient(0, 0, w, h)
            grad.setColorAt(0.0, QColor("#1b2230"))
            grad.setColorAt(1.0, QColor("#27303f"))
            painter.fillRect(rect, grad)
            text = self._initial or self._placeholder
            if text:
                font = QFont(self.font())
                font.setBold(True)
                font.setPixelSize(max(10, int(min(w, h) * 0.42)))
                painter.setFont(font)
                painter.setPen(QColor("#8fa3c0"))
                painter.drawText(rect, Qt.AlignCenter, text[:2])
        painter.end()


class AvatarWidget(CoverLabel):
    """Avatar circular com carregamento assíncrono e inicial como placeholder."""

    def __init__(self, size: int = 36, parent: QWidget | None = None) -> None:
        super().__init__(parent, radius=0)
        self.set_round(True)
        self._size = size
        self._url = ""
        self._loader = None
        self._connected = False
        self.setFixedSize(size, size)

    def set_avatar(self, url: str | None, name: str | None, loader) -> None:
        new_url = url or ""
        self.set_initial(name or "?")
        if new_url == self._url and loader is self._loader and (self._connected or loader is None):
            return
        self._url = new_url
        if loader is not None and not self._connected:
            loader.loaded.connect(self._on_loaded)
            self._connected = True
        self._loader = loader
        img = None
        if self._loader is not None and self._url:
            img = self._loader.get(self._url)
        self.set_image(img)

    def _on_loaded(self, url: str, image: QImage) -> None:
        if url and url == self._url:
            self.set_image(image)


class ClickableFrame(QFrame):
    """QFrame clicável com cursor de mão e suporte a :hover no QSS."""

    clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setAttribute(Qt.WA_StyledBackground, True)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


def make_scroll(widget: QWidget, *, horizontal_off: bool = True) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.NoFrame)
    area.setWidget(widget)
    if horizontal_off:
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    area.viewport().setAutoFillBackground(False)
    widget.setAutoFillBackground(False)
    return area


class HorizontalScroll(QScrollArea):
    """Área de rolagem horizontal sem barra visível, com roda do mouse e rolagem por botões."""

    def __init__(self, parent: QWidget | None = None, *, spacing: int = 12) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setObjectName("horizontalScroll")
        self.spacing = int(spacing)
        self.host = QWidget()
        self.host.setObjectName("horizontalScrollHost")
        self.lay = QHBoxLayout(self.host)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(self.spacing)
        self.lay.addStretch(1)
        self.setWidget(self.host)

    def wheelEvent(self, event) -> None:  # noqa: N802
        d = event.angleDelta().y() or event.angleDelta().x()
        if d:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - d)
            event.accept()
            return
        super().wheelEvent(event)

    def scroll_by(self, dx: int) -> None:
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() + int(dx))

    def can_scroll(self) -> tuple[bool, bool]:
        bar = self.horizontalScrollBar()
        return bar.value() > bar.minimum(), bar.value() < bar.maximum()


class TitleTooltipPopup(QWidget):
    """Cartão flutuante de título (tooltip) com tema do app, sombra e quebra de linha."""

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(9, 9, 9, 12)
        outer.setSpacing(0)
        self.card = QFrame()
        self.card.setObjectName("titleTooltip")
        self.card.setStyleSheet(
            "#titleTooltip { background: #1f1f23; border: 1px solid #3f3f46; border-radius: 9px; }"
        )
        shadow = QGraphicsDropShadowEffect(self.card)
        shadow.setBlurRadius(26)
        shadow.setOffset(0, 5)
        shadow.setColor(QColor(0, 0, 0, 175))
        self.card.setGraphicsEffect(shadow)
        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(12, 9, 12, 10)
        lay.setSpacing(3)
        self.title_label = QLabel("")
        self.title_label.setWordWrap(True)
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setStyleSheet("color: #efeff1; font-size: 13px; font-weight: 600; background: transparent;")
        lay.addWidget(self.title_label)
        self.sub_label = QLabel("")
        self.sub_label.setWordWrap(True)
        self.sub_label.setTextFormat(Qt.PlainText)
        self.sub_label.setStyleSheet("color: #adadb8; font-size: 11px; background: transparent;")
        lay.addWidget(self.sub_label)
        outer.addWidget(self.card)

    def set_content(self, title: str, subtitle: str = "") -> None:
        self.title_label.setText(title)
        self.sub_label.setText(subtitle or "")
        self.sub_label.setVisible(bool(subtitle))
        fm_t = self.title_label.fontMetrics()
        fm_s = self.sub_label.fontMetrics()
        natural = fm_t.horizontalAdvance(title)
        if subtitle:
            natural = max(natural, fm_s.horizontalAdvance(subtitle))
        width = max(170, min(390, natural + 6))
        self.title_label.setFixedWidth(width)
        self.sub_label.setFixedWidth(width)
        self.adjustSize()

    def show_near(self, pos) -> None:
        self.adjustSize()
        scr = QApplication.screenAt(pos) or QApplication.primaryScreen()
        x, y = pos.x() + 16, pos.y() + 20
        if scr is not None:
            av = scr.availableGeometry()
            if x + self.width() > av.right() - 8:
                x = pos.x() - self.width() - 12
            if y + self.height() > av.bottom() - 8:
                y = pos.y() - self.height() - 14
            x = max(av.left() + 8, min(x, av.right() - self.width() - 8))
            y = max(av.top() + 8, min(y, av.bottom() - self.height() - 8))
        self.move(int(x), int(y))
        self.show()
        self.raise_()


class HoverTitleTooltip(QObject):
    """Gerenciador único de tooltips de título: atraso de leitura, sem bloquear cliques,
    acompanha o mouse entre widgets e some ao clicar/rolar/sair."""

    _instance: "HoverTitleTooltip | None" = None
    DELAY_MS = 420

    @classmethod
    def instance(cls) -> "HoverTitleTooltip":
        app = QApplication.instance()
        if cls._instance is None or cls._instance._app is not app:
            cls._instance = cls(app)
        return cls._instance

    def __init__(self, app) -> None:
        super().__init__(app)
        self._app = app
        self._popup = TitleTooltipPopup()
        self._target = None
        self._suppressed = None
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.setInterval(self.DELAY_MS)
        self._delay.timeout.connect(self._show_pending)
        self._event_timer = QTimer(self)
        self._event_timer.setSingleShot(True)
        self._event_timer.setInterval(0)
        self._event_timer.timeout.connect(self._poll_tick)
        # Fallback lento só no Linux/X11 (onde o mpv externo consome o mouse);
        # nos demais backends e com o app ativo os eventos disparam a checagem.
        self._poll = QTimer(self)
        self._poll.setInterval(300)
        self._poll.timeout.connect(self._poll_tick)
        if app is not None:
            app.installEventFilter(self)
        self._sync_watchdog()

    @staticmethod
    def _find_target(widget):
        w = widget
        if isinstance(w, QAbstractButton) and w.toolTip():
            return None
        while w is not None:
            if getattr(w, "_lv_title_provider", None) is not None:
                return w
            w = w.parentWidget()
        return None

    def _poll_tick(self) -> None:
        pos = QCursor.pos()
        w = QApplication.widgetAt(pos)
        if w is not None and (w is self._popup or self._popup.isAncestorOf(w)):
            return
        actual = self._find_target(w) if w is not None else None
        if self._suppressed is not None and actual is not self._suppressed:
            self._suppressed = None
        target = None if actual is self._suppressed else actual
        if target is self._target:
            return
        self._hide_popup()
        self._target = target
        if target is not None:
            try:
                if target.isVisible():
                    self._delay.start()
                else:
                    self._target = None
            except RuntimeError:
                self._target = None

    def _show_pending(self) -> None:
        target = self._target
        if target is None:
            return
        pos = QCursor.pos()
        w = QApplication.widgetAt(pos)
        try:
            if self._find_target(w) is not target or not target.isVisible():
                return
            provider = getattr(target, "_lv_title_provider")
            data = provider() if callable(provider) else provider
        except Exception:  # noqa: BLE001
            return
        if not data:
            return
        if isinstance(data, (tuple, list)):
            title = data[0] if len(data) > 0 else ""
            subtitle = data[1] if len(data) > 1 else ""
        else:
            title, subtitle = data, ""
        title = str(title or "").strip()
        if not title:
            return
        self._popup.set_content(title, str(subtitle or "").strip())
        self._popup.show_near(pos)

    def _hide_popup(self) -> None:
        self._delay.stop()
        if self._popup.isVisible():
            self._popup.hide()

    def hide_now(self) -> None:
        self._hide_popup()
        self._target = None

    def _sync_watchdog(self) -> None:
        try:
            from .video import use_libmpv_backend

            needs_poll = not use_libmpv_backend()
        except Exception:  # noqa: BLE001
            needs_poll = True
        active = False
        try:
            active = self._app is not None and self._app.activeWindow() is not None
        except Exception:  # noqa: BLE001
            active = False
        if needs_poll and active:
            if not self._poll.isActive():
                self._poll.start()
        elif self._poll.isActive():
            self._poll.stop()

    def _schedule_tick(self) -> None:
        if not self._event_timer.isActive():
            self._event_timer.start()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        t = event.type()
        if t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.Wheel, QEvent.KeyPress,
                 QEvent.ApplicationDeactivate, QEvent.WindowDeactivate):
            if self._target is not None and t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.Wheel):
                self._suppressed = self._target
            self._hide_popup()
            if t in (QEvent.ApplicationDeactivate, QEvent.WindowDeactivate, QEvent.KeyPress):
                self._target = None
            if t in (QEvent.ApplicationDeactivate, QEvent.WindowDeactivate):
                if self._poll.isActive():
                    self._poll.stop()
            elif t in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.Wheel):
                self._schedule_tick()
        elif t in (QEvent.MouseMove, QEvent.HoverMove, QEvent.Enter, QEvent.Leave):
            self._schedule_tick()
        elif t in (QEvent.ApplicationActivate, QEvent.WindowActivate):
            self._sync_watchdog()
            self._schedule_tick()
        return False


def set_title_tooltip(widget: QWidget, provider) -> None:
    """Registra um tooltip de título (texto ou callable -> (título, subtítulo)) no widget."""
    widget._lv_title_provider = provider
    HoverTitleTooltip.instance()


class ElidedLabel(QLabel):
    """QLabel de uma linha que elide o texto com '…' conforme a largura disponível."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = text
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.setMinimumWidth(10)
        super().setText(text)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text or ""
        self._apply_elide()

    def fullText(self) -> str:  # noqa: N802
        return self._full_text

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        fm = self.fontMetrics()
        avail = max(10, self.width())
        super().setText(fm.elidedText(self._full_text, Qt.ElideRight, avail))
