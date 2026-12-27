"""Superfícies de vídeo e seleção de backend.

- Linux: mpv externo desenhando numa janela nativa X11 (`X11VideoSurface`),
  com clique atravessando a janela filha do mpv e sincronização de geometria.
- Windows/macOS: libmpv em processo no próprio widget Qt (`LibMpvVideoSurface`),
  usando o render API por software — sem janela nativa sobreposta.
"""

from __future__ import annotations

import ctypes
import os

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QFrame, QSizePolicy, QWidget

from .platform_support import IS_LINUX


def use_libmpv_backend() -> bool:
    """Backend libmpv em processo? (padrão em Windows/macOS; forçável por env no Linux)."""
    env = os.environ.get("LIVEVIEW_VIDEO_BACKEND", "").strip().lower()
    if env in ("libmpv", "sw", "software"):
        return True
    if env in ("x11", "mpv", "wid", "external"):
        return False
    return not IS_LINUX


def create_mpv_controller(parent: QWidget | None = None):
    """Cria o controlador de vídeo adequado ao SO atual."""
    if use_libmpv_backend():
        from .libmpv_backend import LibMpvController

        return LibMpvController(parent)
    from .player import MpvController

    return MpvController(parent)


# ---------------------------------------------------------------------------
# X11: cliques atravessam a janela do mpv e o tamanho dela acompanha a tela
# ---------------------------------------------------------------------------

_X11_LIBS = None


def _x11_load():
    """Carrega libX11/libXext sob demanda (retorna False se não houver X11)."""
    global _X11_LIBS
    if _X11_LIBS is not None:
        return _X11_LIBS
    if not IS_LINUX:
        _X11_LIBS = False
        return _X11_LIBS
    try:
        x = ctypes.CDLL("libX11.so.6")
        xe = ctypes.CDLL("libXext.so.6")
        x.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x.XOpenDisplay.restype = ctypes.c_void_p
        x.XQueryTree.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)),
            ctypes.POINTER(ctypes.c_uint),
        ]
        x.XGetGeometry.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ]
        x.XMoveResizeWindow.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.c_uint, ctypes.c_uint,
        ]
        x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        x.XDefaultRootWindow.restype = ctypes.c_ulong
        x.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
        ]
        x.XFlush.argtypes = [ctypes.c_void_p]
        x.XFree.argtypes = [ctypes.c_void_p]
        xe.XShapeCombineRectangles.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        dpy = x.XOpenDisplay(None)
        if not dpy:
            _X11_LIBS = False
        else:
            _X11_LIBS = (x, xe, dpy)
    except Exception:  # noqa: BLE001
        _X11_LIBS = False
    return _X11_LIBS


def _x11_children(x, dpy, wid: int) -> list[int]:
    root = ctypes.c_ulong()
    parent = ctypes.c_ulong()
    ch = ctypes.POINTER(ctypes.c_ulong)()
    n = ctypes.c_uint()
    if not x.XQueryTree(dpy, ctypes.c_ulong(int(wid)), ctypes.byref(root), ctypes.byref(parent), ctypes.byref(ch), ctypes.byref(n)):
        return []
    out = [int(ch[i]) for i in range(n.value)]
    if n.value:
        x.XFree(ch)
    return out


def to_native_rect(x: int, y: int, width: int, height: int, ratio: float) -> tuple[int, int, int, int]:
    """Converte medidas do Qt (lógicas) nos pixels físicos que o X11 usa.

    Com escala de tela diferente de 100%, mandar a medida lógica ao X11 encolhia a janela; o Qt
    lia o novo tamanho, dividia de novo pela escala, e o vídeo sumia num ciclo até 3x3 px.
    O arredondamento é o mesmo do Qt (metade para longe do zero), para um não corrigir o outro.
    """
    ratio = float(ratio or 1.0)

    def px(value: int) -> int:
        scaled = abs(value) * ratio
        return int(scaled + 0.5) * (1 if value >= 0 else -1)

    return px(x), px(y), px(width), px(height)


def _x11_move_window_local(wid: int, rel_x: int, rel_y: int, width: int, height: int) -> None:
    """Posiciona a janela X11 nativa em coordenadas relativas à janela de topo.

    A janela nativa da VideoFrame é filha direta da janela de topo do Qt
    (WA_DontCreateNativeAncestors), então XMoveResizeWindow usa coordenadas
    relativas a ela. Não dependemos de mapToGlobal(): durante um arrasto do
    gerenciador de janelas a posição global em cache no Qt pode ficar defasada
    e o sync acabava reancorando o vídeo na posição antiga do monitor.
    """
    libs = _x11_load()
    if not libs:
        return
    x, _xe, dpy = libs
    try:
        wid_i = int(wid)
        relx = int(rel_x)
        rely = int(rel_y)
        w = max(1, int(width))
        h = max(1, int(height))
        rr = ctypes.c_ulong()
        cx = ctypes.c_int()
        cy = ctypes.c_int()
        cw2 = ctypes.c_uint()
        ch2 = ctypes.c_uint()
        bw = ctypes.c_uint()
        depth = ctypes.c_uint()
        ok = x.XGetGeometry(dpy, ctypes.c_ulong(wid_i), ctypes.byref(rr), ctypes.byref(cx), ctypes.byref(cy),
                            ctypes.byref(cw2), ctypes.byref(ch2), ctypes.byref(bw), ctypes.byref(depth))
        if (not ok) or cx.value != relx or cy.value != rely or cw2.value != w or ch2.value != h:
            x.XMoveResizeWindow(dpy, ctypes.c_ulong(wid_i), relx, rely, ctypes.c_uint(w), ctypes.c_uint(h))
            x.XFlush(dpy)
    except Exception:  # noqa: BLE001
        pass


def _x11_sync_mpv_children(wid: int, width: int, height: int) -> None:
    """Torna a janela-filha do mpv transparente a cliques e a mantém do tamanho da VideoFrame.

    O mpv com `--wid` cria uma janela X11 filha própria por cima da VideoFrame. Sem isso,
    o clique real do mouse cai nela e nunca chega ao Qt (era preciso clicar duas vezes), e
    ao redimensionar a janela a saída de vídeo podia ficar no tamanho/posição antigos.
    """
    libs = _x11_load()
    if not libs:
        return
    x, xe, dpy = libs
    try:
        w, h = max(1, int(width)), max(1, int(height))
        for child in _x11_children(x, dpy, wid):
            # ShapeInput = 2, ShapeSet = 0, região vazia: cliques atravessam para a VideoFrame
            xe.XShapeCombineRectangles(dpy, ctypes.c_ulong(child), 2, 0, 0, None, 0, 0, 0)
            r = ctypes.c_ulong()
            cx = ctypes.c_int()
            cy = ctypes.c_int()
            cw = ctypes.c_uint()
            chh = ctypes.c_uint()
            bw = ctypes.c_uint()
            depth = ctypes.c_uint()
            ok = x.XGetGeometry(
                dpy, ctypes.c_ulong(child), ctypes.byref(r), ctypes.byref(cx), ctypes.byref(cy),
                ctypes.byref(cw), ctypes.byref(chh), ctypes.byref(bw), ctypes.byref(depth),
            )
            if ok and (cx.value != 0 or cy.value != 0 or cw.value != w or chh.value != h):
                x.XMoveResizeWindow(dpy, ctypes.c_ulong(child), 0, 0, w, h)
            for gc in _x11_children(x, dpy, child):
                xe.XShapeCombineRectangles(dpy, ctypes.c_ulong(gc), 2, 0, 0, None, 0, 0, 0)
        x.XFlush(dpy)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Superfície X11 (Linux: mpv externo com --wid)
# ---------------------------------------------------------------------------

class _ClickMixin:
    clicked = Signal()
    doubleClicked = Signal()

    def _init_clicks(self) -> None:
        self._pressed = False
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pressed = True
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and getattr(self, "_pressed", False):
            self._pressed = False
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._pressed = False
            self.doubleClicked.emit()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


class X11VideoSurface(_ClickMixin, QFrame):
    """Janela nativa X11 onde o mpv externo desenha (`--wid`)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: #000000;")
        self.setAttribute(Qt.WA_NativeWindow, True)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._init_clicks()
        # Observa a janela de topo: arrastar o app entre monitores não gera
        # moveEvent neste widget filho, só eventos na janela de topo.
        self._hooked_top = None
        self._hooked_handle = None
        # Watchdog lento só enquanto a superfície está visível; a sincronização
        # normal é disparada por eventos da janela de topo (mover/redimensionar,
        # mudar de monitor, minimizar/restaurar). O fallback cobre WMs que não
        # entregam showEvent ao widget filho ao restaurar.
        self._x_timer = QTimer(self)
        self._x_timer.setInterval(700)
        self._x_timer.timeout.connect(self.sync_native_children)

    def set_player(self, player) -> None:
        self._player = player

    def prepare_for_player(self):
        return int(self.winId())

    def _local_origin(self) -> tuple[int, int]:
        """Posição desejada da VideoFrame relativa à janela nativa que a contém (em geral a de
        topo), que é a referência do XMoveResizeWindow (sem cache global do Qt)."""
        win = self.nativeParentWidget() or self.window()
        dx = dy = 0
        wgt = self
        while wgt is not None and wgt is not win:
            p = wgt.pos()
            dx += p.x()
            dy += p.y()
            wgt = wgt.parentWidget()
        return dx, dy

    def _schedule_sync(self) -> None:
        for delay in (0, 80, 220, 500):
            QTimer.singleShot(delay, self.sync_native_children)

    def _install_screen_hook(self) -> None:
        """Observa a janela de topo para reagir quando o app muda de monitor."""
        win = self.window()
        if win is not self._hooked_top:
            if self._hooked_top is not None:
                try:
                    self._hooked_top.removeEventFilter(self)
                except RuntimeError:
                    pass
            self._hooked_top = win
            if win is not None:
                win.installEventFilter(self)
        handle = win.windowHandle() if win is not None else None
        if handle is not None and handle is not self._hooked_handle:
            self._hooked_handle = handle
            try:
                handle.screenChanged.connect(self._on_top_screen_changed)
            except (RuntimeError, TypeError):
                pass

    def _on_top_screen_changed(self, *_args) -> None:
        # O Qt já moveu a janela nativa ao mudar de tela; reagendar a
        # sincronização garante que a janela filha do mpv acompanhe.
        self._schedule_sync()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._hooked_top and event.type() in (
            QEvent.Type.ScreenChangeInternal,
            QEvent.Type.WindowStateChange,
            QEvent.Type.Move,
            QEvent.Type.Resize,
            QEvent.Type.Show,
            QEvent.Type.Hide,
        ):
            try:
                win = self._hooked_top
                visible = bool(win is not None and win.isVisible() and not win.isMinimized())
            except Exception:  # noqa: BLE001
                visible = False
            if visible:
                if self.isVisible() and not self._x_timer.isActive():
                    self._x_timer.start()
            elif self._x_timer.isActive():
                self._x_timer.stop()
            self._schedule_sync()
        return super().eventFilter(obj, event)

    def sync_native_children(self) -> None:
        try:
            if not self.isVisible():
                return
            win = self.window()
            if win is not None and win.isMinimized():
                return
            wid = int(self.winId())
            rx, ry, w, h = to_native_rect(*self._local_origin(), self.width(), self.height(),
                                          self.devicePixelRatioF())
            # o Qt às vezes não move a janela nativa quando só o pai alienígena se move
            _x11_move_window_local(wid, rx, ry, w, h)
            _x11_sync_mpv_children(wid, w, h)
        except Exception:  # noqa: BLE001
            pass

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._schedule_sync()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._schedule_sync()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._install_screen_hook()
        try:
            win = self.window()
            visible = bool(win is not None and win.isVisible() and not win.isMinimized())
        except Exception:  # noqa: BLE001
            visible = True
        if visible and not self._x_timer.isActive():
            self._x_timer.start()
        self._schedule_sync()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        # restauros por mudança de estado da janela de topo religam o timer em eventFilter
        if self._x_timer.isActive():
            self._x_timer.stop()


# ---------------------------------------------------------------------------
# Superfície libmpv (Windows/macOS: render API SW no próprio QWidget)
# ---------------------------------------------------------------------------

class LibMpvVideoSurface(_ClickMixin, QWidget):
    """Widget comum que pinta o quadro atual do libmpv (sem janela nativa sobreposta)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._player = None
        self.setStyleSheet("background: #000000;")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._init_clicks()

    def set_player(self, player) -> None:
        self._player = player
        self.update()

    def prepare_for_player(self):
        return self

    def sync_native_children(self) -> None:
        """No-op: no libmpv o vídeo é pintado pelo próprio Qt (sem janela filha)."""
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painted = False
        player = self._player
        if player is not None and self.width() > 0 and self.height() > 0:
            try:
                painted = bool(player.paint_current(painter, self.rect()))
            except Exception:  # noqa: BLE001
                painted = False
        if not painted:
            painter.fillRect(self.rect(), QColor("#000000"))
        elif self.window().windowFlags() & Qt.FramelessWindowHint:
            # O mpv deixa zerado o byte de transparência ("bgr0"). O macOS respeita esse byte em
            # janelas sem moldura: a PiP ficava transparente e os cliques passavam por ela.
            painter.setCompositionMode(QPainter.CompositionMode_DestinationOver)
            painter.fillRect(self.rect(), QColor("#000000"))
        painter.end()


VideoFrame = X11VideoSurface if not use_libmpv_backend() else LibMpvVideoSurface
