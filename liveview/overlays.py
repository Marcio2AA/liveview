"""Overlays flutuantes sobre o vídeo nativo (mpv): ícone de escudo do anti-anúncio da Twitch e
botões de curtir/não gostar do YouTube, exibidos ao passar o mouse sobre o vídeo."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QEvent, QObject, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRegion,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QWidget,
)

from .rating import RatingControl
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
    enquanto um anúncio da Twitch está sendo desviado/cortado pelo proxy local.

    É filho da própria tela de vídeo: como janela separada, aparecia para o sistema como outra
    janela do LiveView e mantinha docks e painéis ativos."""

    SIZE = 34

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        from .video import use_libmpv_backend

        self._nativo = not use_libmpv_backend()
        self.setFixedSize(self.SIZE, self.SIZE)
        if self._nativo:       # o mpv é uma janela X11: só outra janela nativa, irmã dela, fica por cima
            self.setAttribute(Qt.WA_NativeWindow, True)
            self.setAttribute(Qt.WA_OpaquePaintEvent, True)
            forma = QPainterPath()
            forma.addRoundedRect(QRectF(0, 0, self.SIZE, self.SIZE), 9, 9)
            self.setMask(QRegion(forma.toFillPolygon().toPolygon()))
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
        if self._nativo:       # sem transparência sobre o vídeo nativo
            p.fillRect(self.rect(), QColor(14, 14, 16))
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


class _OverlayWatchMixin:
    """Atualiza overlays por eventos (mouse/janela) com watchdog lento só no X11/estado externo."""

    _watch_interval_ms = 250
    _watch_active_only = True

    def _init_watch(self, interval_ms: int = 250, *, active_only: bool = True) -> None:
        self._watch_interval_ms = int(interval_ms)
        self._watch_active_only = bool(active_only)
        self._timer = QTimer(self)
        self._timer.setInterval(self._watch_interval_ms)
        self._timer.timeout.connect(self.sync)
        self._throttle = QTimer(self)
        self._throttle.setSingleShot(True)
        self._throttle.setInterval(12)
        self._throttle.timeout.connect(self.sync)
        self._watch_app = QApplication.instance()
        if self._watch_app is not None:
            try:
                self._watch_app.installEventFilter(self)
            except Exception:  # noqa: BLE001
                pass
        self._sync_watchdog()

    def _stop_watch(self) -> None:
        for t in (getattr(self, "_timer", None), getattr(self, "_throttle", None)):
            if t is not None:
                try:
                    t.stop()
                except RuntimeError:
                    pass
        app = getattr(self, "_watch_app", None)
        if app is not None:
            try:
                app.removeEventFilter(self)
            except Exception:  # noqa: BLE001
                pass
            self._watch_app = None

    def _watchdog_condition(self) -> bool:
        mv = self.controller.mv
        try:
            win = mv.window()
            if not mv.isVisible() or not win.isVisible() or win.isMinimized():
                return False
        except Exception:  # noqa: BLE001
            return False
        if self._watch_active_only:
            app = QApplication.instance()
            if app is not None:
                try:
                    if app.applicationState() == Qt.ApplicationState.ApplicationInactive:
                        return False
                except Exception:  # noqa: BLE001
                    pass
                aw = app.activeWindow()
                if aw is not None and aw.window() is not win:
                    return False
            try:
                from .video import use_libmpv_backend

                if use_libmpv_backend():
                    return False  # eventos de mouse chegam direto ao Qt
            except Exception:  # noqa: BLE001
                pass
        return True

    def _sync_watchdog(self) -> None:
        timer = getattr(self, "_timer", None)
        if timer is None:
            return
        try:
            need = self._watchdog_condition()
        except Exception:  # noqa: BLE001
            need = False
        if need:
            if not timer.isActive():
                timer.start()
        elif timer.isActive():
            timer.stop()

    def _schedule_watch_sync(self) -> None:
        th = getattr(self, "_throttle", None)
        if th is not None and not th.isActive():
            th.start()

    def _on_watch_deactivate(self) -> None:
        pass

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        t = event.type()
        if t in (QEvent.MouseMove, QEvent.HoverMove, QEvent.Enter, QEvent.Leave, QEvent.Wheel,
                 QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
            self._schedule_watch_sync()
        elif t in (QEvent.ApplicationActivate, QEvent.ApplicationDeactivate,
                   QEvent.WindowActivate, QEvent.WindowDeactivate):
            if t in (QEvent.ApplicationDeactivate, QEvent.WindowDeactivate):
                self._on_watch_deactivate()
            self._sync_watchdog()
            self._schedule_watch_sync()
        elif t in (QEvent.WindowStateChange, QEvent.ScreenChangeInternal):
            self._sync_watchdog()
            self._schedule_watch_sync()
        elif t in (QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide):
            if isinstance(obj, QWidget) and obj is obj.window():
                self._sync_watchdog()
                self._schedule_watch_sync()
        return False


class AdBlockBadgeManager(_OverlayWatchMixin, QObject):
    """Mantém um AdBlockBadge sobre cada tela da Twitch que está com anúncio sendo bloqueado."""

    def __init__(self, controller) -> None:
        QObject.__init__(self, controller)
        self.controller = controller
        self._badges: dict[int, AdBlockBadge] = {}
        self._init_watch(400, active_only=False)
        mv = controller.mv
        for sig in (mv.slotClosed, mv.streamStarted, mv.streamReloaded, mv.selectionChanged, mv.emptyChanged):
            try:
                sig.connect(lambda *_a: self.sync())
            except Exception:  # noqa: BLE001
                pass

    def _watchdog_condition(self) -> bool:
        mv = self.controller.mv
        try:
            win = mv.window()
            if not mv.isVisible() or not win.isVisible() or win.isMinimized():
                return False
            return mv.stream_count() > 0
        except Exception:  # noqa: BLE001
            return False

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
                    badge = self._badges[i] = AdBlockBadge(slot.video_page)
                vf = slot.video_frame
                pos = vf.pos() + QPoint(max(4, vf.width() - badge.width() - 10), 10)
                if badge.pos() != pos:
                    badge.move(pos)
                if badge.isHidden():
                    badge.show()
                    badge.raise_()
                badge.start_spin()
        for i in list(self._badges):
            if i not in active:
                badge = self._badges.pop(i)
                badge.stop_spin()
                badge.hide()
                badge.deleteLater()

    def shutdown(self) -> None:
        self._stop_watch()
        for badge in self._badges.values():
            badge.stop_spin()
            badge.hide()
            badge.deleteLater()
        self._badges.clear()


class YouTubeLikeOverlay(QWidget):
    """Controle flutuante “Gostar | Não gostei” exibido ao passar o mouse sobre o vídeo do YouTube."""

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
        self.rating = RatingControl(self, variant="overlay", focusable=False)
        self.like_btn = self.rating.like_btn
        self.dislike_btn = self.rating.dislike_btn
        self.rating.likeRequested.connect(self.likeRequested.emit)
        self.rating.dislikeRequested.connect(self.dislikeRequested.emit)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.rating)

    def set_state(self, liked: bool, disliked: bool, count: str = "", *, busy: bool = False) -> None:
        self.rating.set_state(liked, disliked, count, busy=busy)
        self.adjustSize()


class YouTubeLikeOverlayManager(_OverlayWatchMixin, QObject):
    """Mostra o overlay de curtir/não gostar enquanto o mouse está sobre um vídeo/live do YouTube."""

    rated = Signal(str, str, str)        # vídeo, situação, contagem

    def __init__(self, controller) -> None:
        QObject.__init__(self, controller)
        self.controller = controller
        self.overlay = YouTubeLikeOverlay()
        self.overlay.likeRequested.connect(self._on_like)
        self.overlay.dislikeRequested.connect(self._on_dislike)
        self._states: dict[str, dict] = {}   # video_id -> {like_status, like_count}
        self._loading: set[str] = set()
        self._busy: set[str] = set()
        self._rating_seq: dict[str, int] = {}
        self._current_vid = ""
        self._init_watch(220, active_only=True)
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
            if not slot.occupied or slot.request is None or getattr(slot, "detached", False):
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
        # o estado otimista aparece na hora; só o carregamento inicial bloqueia o controle
        busy = vid in self._loading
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
        st = self._states.setdefault(vid, {"like_status": "INDIFFERENT", "like_count": ""})
        prev_status = str(st.get("like_status") or "INDIFFERENT")
        expected = {"like": "LIKE", "dislike": "DISLIKE", "none": "INDIFFERENT"}[action]
        seq = self._rating_seq.get(vid, 0) + 1
        self._rating_seq[vid] = seq
        # atualização otimista: o botão confirma a ação imediatamente, sem esperar a rede
        st["like_status"] = expected
        self._apply_overlay(vid)
        self.rated.emit(vid, expected, st["like_count"])
        if action == "like":
            msg = "Você marcou “Gostei” neste vídeo."
        elif action == "dislike":
            msg = "Você marcou “Não gostei” neste vídeo."
        else:
            msg = "Curtida removida." if prev_status == "LIKE" else "Avaliação removida."
        self.controller.toastRequested.emit(msg)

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
            if self._rating_seq.get(vid) != seq:
                if self._current_vid == vid:
                    self._apply_overlay(vid)
                return
            st = self._states.setdefault(vid, {"like_status": "INDIFFERENT", "like_count": ""})
            st["like_status"] = expected
            if isinstance(info, dict):
                if info.get("like_status"):
                    st["like_status"] = str(info.get("like_status"))
                if info.get("like_count") not in (None, ""):
                    st["like_count"] = str(info.get("like_count"))
            self.rated.emit(vid, st["like_status"], st["like_count"])
            if self._current_vid == vid:
                self._apply_overlay(vid)

        def fail(message: str, _tb: str) -> None:
            self._busy.discard(vid)
            if self._rating_seq.get(vid) == seq:
                st2 = self._states.setdefault(vid, {"like_status": "INDIFFERENT", "like_count": ""})
                st2["like_status"] = prev_status
                self.rated.emit(vid, prev_status, st2["like_count"])
                if self._current_vid == vid:
                    self._apply_overlay(vid)
            self.controller.toastRequested.emit(f"Não foi possível avaliar o vídeo: {message}")
            low = (message or "").lower()
            if "conta" in low or "login" in low or "401" in low:
                self.controller.loginRequested.emit("youtube")

        run_async(work, on_done=done, on_error=fail)

    def _on_watch_deactivate(self) -> None:
        self._hide_current()

    def shutdown(self) -> None:
        self._stop_watch()
        self._hide_current()
        try:
            self.overlay.deleteLater()
        except RuntimeError:
            pass
