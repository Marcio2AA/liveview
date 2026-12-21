"""Overlays flutuantes sobre o vídeo nativo (mpv): ícone de escudo do anti-anúncio da Twitch."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QObject, QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget


def _gradient_shield_pixmap(logical: int = 18) -> QPixmap:
    """Escudo com gradiente laranja → branco (renderizado em 2x para ficar nítido)."""
    size = int(logical) * 2
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
        '<stop offset="0" stop-color="#ff7a1a"/>'
        '<stop offset="0.55" stop-color="#ffb066"/>'
        '<stop offset="1" stop-color="#ffffff"/>'
        '</linearGradient></defs>'
        '<path fill="url(#g)" d="M12 1L3 5v6c0 5.55 3.84 10.74 9 12 '
        '5.16-1.26 9-6.45 9-12V5l-9-4z"/>'
        '</svg>'
    )
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    pix = QPixmap(size, size)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    renderer.render(p, QRectF(0, 0, size, size))
    p.end()
    return pix


class AdBlockBadge(QWidget):
    """Pequeno selo flutuante (escudo + spinner) exibido no canto superior direito da live
    enquanto um anúncio da Twitch está sendo desviado/cortado pelo proxy local."""

    SIZE = 34

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAccessibleName("Bloqueando anúncio")
        self._angle = 0
        self._shield_size = 18
        self._shield = _gradient_shield_pixmap(self._shield_size)
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)

    def start_spin(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop_spin(self) -> None:
        self._timer.stop()

    def _tick(self) -> None:
        self._angle = (self._angle - 24) % 360
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(QPen(QColor(255, 122, 26, 115), 1))
        p.setBrush(QColor(14, 14, 16, 205))
        p.drawRoundedRect(QRectF(1, 1, self.SIZE - 2, self.SIZE - 2), 9, 9)
        pen = QPen(QColor("#ff9a3c"), 2.2)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawArc(QRectF(4, 4, self.SIZE - 8, self.SIZE - 8), int(self._angle * 16), int(105 * 16))
        off = (self.SIZE - self._shield_size) / 2.0
        p.drawPixmap(
            QRectF(off, off, self._shield_size, self._shield_size),
            self._shield,
            QRectF(0, 0, self._shield.width(), self._shield.height()),
        )
        p.end()


class AdBlockBadgeManager(QObject):
    """Mantém um AdBlockBadge sobre cada tela da Twitch que está com anúncio sendo bloqueado."""

    def __init__(self, controller) -> None:
        super().__init__(controller)
        self.controller = controller
        self._badges: dict[int, AdBlockBadge] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.sync)
        self._timer.start()
        mv = controller.mv
        for sig in (mv.slotClosed, mv.streamStarted, mv.streamReloaded, mv.selectionChanged, mv.emptyChanged):
            try:
                sig.connect(lambda *_a: QTimer.singleShot(0, self.sync))
            except Exception:  # noqa: BLE001
                pass

    def sync(self) -> None:
        mv = self.controller.mv
        try:
            win = mv.window()
            visible = mv.isVisible() and win.isVisible() and not win.isMinimized()
        except Exception:  # noqa: BLE001
            visible = False
        active: set[int] = set()
        if visible:
            for i, slot in enumerate(mv.slots):
                if not slot.occupied or slot.plan is None:
                    continue
                extra = slot.plan.extra if isinstance(slot.plan.extra, dict) else {}
                sess = extra.get("adblock_session")
                if sess is None:
                    continue
                try:
                    blocking = bool(sess.is_blocking_ad())
                except Exception:  # noqa: BLE001
                    blocking = False
                if not blocking:
                    continue
                try:
                    if not slot.video_frame.isVisible():
                        continue
                except Exception:  # noqa: BLE001
                    continue
                active.add(i)
                badge = self._badges.get(i)
                if badge is None:
                    badge = AdBlockBadge()
                    self._badges[i] = badge
                    badge.show()
                vf = slot.video_frame
                pos = vf.mapToGlobal(QPoint(max(4, vf.width() - badge.width() - 10), 10))
                moved = badge.pos() != pos
                if moved:
                    badge.move(pos)
                if not badge.isVisible():
                    badge.show()
                if moved:
                    badge.raise_()
                badge.start_spin()
        for i in list(self._badges):
            if i not in active:
                badge = self._badges.pop(i)
                badge.stop_spin()
                badge.hide()
                badge.deleteLater()

    def shutdown(self) -> None:
        self._timer.stop()
        for badge in self._badges.values():
            badge.stop_spin()
            badge.hide()
            badge.deleteLater()
        self._badges.clear()
