"""Overlays flutuantes sobre o vídeo nativo (mpv): ícone de escudo do anti-anúncio da Twitch
e botões de curtir/não gostar do YouTube exibidos ao passar o mouse sobre o vídeo."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QPushButton,
    QWidget,
)

from .icons import icon
from .workers import run_async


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


class YouTubeLikeOverlay(QWidget):
    """Botões de texto “Gostar”/“Não gostei” flutuando dentro do vídeo do YouTube."""

    likeRequested = Signal()
    dislikeRequested = Signal()

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet(
            "QPushButton { background-color: rgba(16, 16, 20, 205); color: #efeff1;"
            " border: 1px solid rgba(255, 255, 255, 45); border-radius: 15px;"
            " padding: 5px 11px; font-size: 12px; font-weight: 700; }"
            "QPushButton:hover { background-color: rgba(42, 42, 50, 235);"
            " border-color: rgba(255, 255, 255, 90); }"
            "QPushButton:checked { color: #ff6b81; border-color: #ff0033;"
            " background-color: rgba(255, 0, 51, 55); }"
            "QPushButton:disabled { color: #8f8f99; }"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.like_btn = QPushButton("Gostar")
        self.like_btn.setCheckable(True)
        self.like_btn.setFocusPolicy(Qt.NoFocus)
        self.like_btn.setCursor(Qt.PointingHandCursor)
        self.like_btn.setIcon(icon("thumb_up", "#efeff1", 14))
        self.like_btn.clicked.connect(self.likeRequested.emit)
        lay.addWidget(self.like_btn)
        self.dislike_btn = QPushButton("Não gostei")
        self.dislike_btn.setCheckable(True)
        self.dislike_btn.setFocusPolicy(Qt.NoFocus)
        self.dislike_btn.setCursor(Qt.PointingHandCursor)
        self.dislike_btn.setIcon(icon("thumb_down", "#efeff1", 14))
        self.dislike_btn.clicked.connect(self.dislikeRequested.emit)
        lay.addWidget(self.dislike_btn)

    def set_state(self, liked: bool, disliked: bool, count: str = "", *, busy: bool = False) -> None:
        self.like_btn.blockSignals(True)
        self.dislike_btn.blockSignals(True)
        try:
            self.like_btn.setChecked(bool(liked))
            self.dislike_btn.setChecked(bool(disliked))
        finally:
            self.like_btn.blockSignals(False)
            self.dislike_btn.blockSignals(False)
        self.like_btn.setIcon(icon("thumb_up", "#ff6b81" if liked else "#efeff1", 14))
        self.dislike_btn.setIcon(icon("thumb_down", "#ff6b81" if disliked else "#efeff1", 14))
        label = "Gostei" if liked else "Gostar"
        count = str(count or "").strip()
        if count:
            label += f"  {count}"
        self.like_btn.setText(label)
        self.like_btn.setEnabled(not busy)
        self.dislike_btn.setEnabled(not busy)
        self.adjustSize()


class YouTubeLikeOverlayManager(QObject):
    """Mostra o overlay de curtir/não gostar enquanto o mouse está sobre um vídeo/live do YouTube."""

    def __init__(self, controller) -> None:
        super().__init__(controller)
        self.controller = controller
        self.overlay = YouTubeLikeOverlay()
        self.overlay.likeRequested.connect(self._on_like)
        self.overlay.dislikeRequested.connect(self._on_dislike)
        self._states: dict[str, dict] = {}   # video_id -> {like_status, like_count}
        self._loading: set[str] = set()
        self._busy: set[str] = set()
        self._current_vid = ""
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self.sync)
        self._timer.start()
        mv = controller.mv
        for sig in (mv.slotClosed, mv.emptyChanged, mv.loadStarted):
            try:
                sig.connect(lambda *_a: self._hide_current())
            except Exception:  # noqa: BLE001
                pass

    def invalidate(self) -> None:
        """Login/logout mudou: descarta os estados em cache e recarrega o vídeo atual."""
        self._states.clear()
        self._loading.clear()
        vid = self._current_vid
        if vid:
            self._load_state(vid)
            self._apply_overlay(vid)

    def _yt(self):
        try:
            return self.controller.adapters.get("youtube")
        except Exception:  # noqa: BLE001
            return None

    def _hide_current(self) -> None:
        self._current_vid = ""
        try:
            self.overlay.hide()
        except RuntimeError:
            pass

    def _hovered_target(self):
        """Retorna (video_id, QRect global do vídeo) da tela do YouTube sob o cursor."""
        mv = self.controller.mv
        try:
            win = mv.window()
            if not mv.isVisible() or not win.isVisible() or win.isMinimized():
                return None
        except Exception:  # noqa: BLE001
            return None
        active = QApplication.activeWindow()
        if active is not None and active is not self.overlay and active.window() is not win:
            return None
        cursor = QCursor.pos()
        for slot in mv.slots:
            if not slot.occupied or slot.request is None:
                continue
            req = slot.request
            if req.platform != "youtube" or not req.id:
                continue
            if slot.status not in ("playing", "paused"):
                continue
            vf = slot.video_frame
            try:
                if not vf.isVisible():
                    continue
                rect = QRect(vf.mapToGlobal(QPoint(0, 0)), vf.size())
            except Exception:  # noqa: BLE001
                continue
            if rect.contains(cursor):
                return str(req.id), rect
        return None

    def sync(self) -> None:
        target = self._hovered_target()
        if target is None:
            self._hide_current()
            return
        vid, rect = target
        self._current_vid = vid
        if vid not in self._states and vid not in self._loading:
            self._load_state(vid)
        self._apply_overlay(vid)
        self.overlay.adjustSize()
        w, h = self.overlay.width(), self.overlay.height()
        x = rect.left() + 10
        y = rect.top() + 10
        if x + w > rect.right() - 4:
            x = max(rect.left() + 4, rect.right() - w - 4)
        if y + h > rect.bottom() - 4:
            y = max(rect.top() + 4, rect.bottom() - h - 4)
        geom = QRect(x, y, w, h)
        if self.overlay.geometry() != geom:
            self.overlay.setGeometry(geom)
        if not self.overlay.isVisible():
            self.overlay.show()
        self.overlay.raise_()

    def _load_state(self, vid: str) -> None:
        yt = self._yt()
        if yt is None:
            return
        self._loading.add(vid)

        def work():
            return yt.video_details(vid)

        def done(info) -> None:
            self._loading.discard(vid)
            st = self._states.setdefault(vid, {"like_status": "INDIFFERENT", "like_count": ""})
            if isinstance(info, dict):
                st["like_status"] = str(info.get("like_status") or "INDIFFERENT")
                st["like_count"] = str(info.get("like_count") or "")
            if self._current_vid == vid:
                self._apply_overlay(vid)

        def fail(_message: str, _tb: str) -> None:
            self._loading.discard(vid)
            self._states.setdefault(vid, {"like_status": "INDIFFERENT", "like_count": ""})
            if self._current_vid == vid:
                self._apply_overlay(vid)

        run_async(work, on_done=done, on_error=fail)

    def _apply_overlay(self, vid: str) -> None:
        st = self._states.get(vid) or {}
        liked = str(st.get("like_status") or "") == "LIKE"
        disliked = str(st.get("like_status") or "") == "DISLIKE"
        busy = vid in self._busy or vid in self._loading
        self.overlay.set_state(liked, disliked, str(st.get("like_count") or ""), busy=busy)

    def _can_rate(self) -> bool:
        yt = self._yt()
        if yt is None:
            return False
        client = getattr(yt, "client", None)
        logged = bool(getattr(client, "logged_in", False))
        if not logged:
            self.controller.toastRequested.emit("Entre na sua conta YouTube para curtir ou descurtir vídeos.")
            self.controller.loginRequested.emit("youtube")
            return False
        return True

    def _on_like(self) -> None:
        vid = self._current_vid
        if not vid or vid in self._busy or vid in self._loading:
            return
        if not self._can_rate():
            self._apply_overlay(vid)
            return
        st = self._states.get(vid) or {}
        action = "none" if st.get("like_status") == "LIKE" else "like"
        self._send_rating(vid, action)

    def _on_dislike(self) -> None:
        vid = self._current_vid
        if not vid or vid in self._busy or vid in self._loading:
            return
        if not self._can_rate():
            self._apply_overlay(vid)
            return
        st = self._states.get(vid) or {}
        action = "none" if st.get("like_status") == "DISLIKE" else "dislike"
        self._send_rating(vid, action)

    def _send_rating(self, vid: str, action: str) -> None:
        yt = self._yt()
        if yt is None:
            return
        self._busy.add(vid)
        self._apply_overlay(vid)
        expected = {"like": "LIKE", "dislike": "DISLIKE", "none": "INDIFFERENT"}[action]

        def work():
            yt.set_rating(vid, action)
            import time as _time
            last = None
            for attempt in range(4):
                if attempt:
                    _time.sleep(0.6)
                try:
                    last = yt.video_details(vid)
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(last, dict) and str(last.get("like_status") or "") == expected:
                    return last
            if isinstance(last, dict):
                last = dict(last)
                last["like_status"] = expected
                return last
            return {"like_status": expected}

        def done(info) -> None:
            self._busy.discard(vid)
            st = self._states.setdefault(vid, {"like_status": "INDIFFERENT", "like_count": ""})
            st["like_status"] = expected
            if isinstance(info, dict):
                if info.get("like_status"):
                    st["like_status"] = str(info.get("like_status"))
                if info.get("like_count") not in (None, ""):
                    st["like_count"] = str(info.get("like_count"))
            if self._current_vid == vid:
                self._apply_overlay(vid)

        def fail(message: str, _tb: str) -> None:
            self._busy.discard(vid)
            if self._current_vid == vid:
                self._apply_overlay(vid)
            self.controller.toastRequested.emit(f"Não foi possível avaliar o vídeo: {message}")
            low = (message or "").lower()
            if "conta" in low or "login" in low or "401" in low:
                self.controller.loginRequested.emit("youtube")

        run_async(work, on_done=done, on_error=fail)

    def shutdown(self) -> None:
        self._timer.stop()
        try:
            self.overlay.hide()
            self.overlay.deleteLater()
        except RuntimeError:
            pass
