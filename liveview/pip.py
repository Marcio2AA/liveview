"""Janela flutuante do picture-in-picture.

Recebe emprestada a pilha de vídeo de uma tela do multiview (a mesma superfície que já está
tocando, sem abrir outro player) e a devolve depois. Não usa `Qt.Tool` de propósito: o macOS e
o KWin escondem janelas utilitárias quando o app perde o foco, justamente quando a PiP importa.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QVBoxLayout, QWidget

from . import config
from .buttons import ActionButton
from .video import use_libmpv_backend

RATIO = 16 / 9
MIN_WIDTH = 256
DEFAULT_WIDTH = 448
EDGE = 10            # faixa (px) das bordas que redimensiona em vez de mover
SCREEN_MARGIN = 24
BAR_IDLE_MS = 2500


def height_for(width: int) -> int:
    return max(1, int(round(width / RATIO)))


def edges_at(pos: QPoint, width: int, height: int) -> Qt.Edges:
    """Bordas da janela sob `pos` (vazio no miolo, onde o arrasto move a janela)."""
    edges = Qt.Edges()
    if pos.x() < EDGE:
        edges |= Qt.LeftEdge
    elif pos.x() >= width - EDGE:
        edges |= Qt.RightEdge
    if pos.y() < EDGE:
        edges |= Qt.TopEdge
    elif pos.y() >= height - EDGE:
        edges |= Qt.BottomEdge
    return edges


def resized(start: QRect, edges: Qt.Edges, delta: QPoint, max_width: int) -> QRect:
    """Novo retângulo 16:9 ao arrastar `edges`; o lado oposto fica parado."""
    if edges & (Qt.LeftEdge | Qt.RightEdge):
        width = start.width() + (-delta.x() if edges & Qt.LeftEdge else delta.x())
    else:
        width = round((start.height() + (-delta.y() if edges & Qt.TopEdge else delta.y())) * RATIO)
    width = max(MIN_WIDTH, min(max(MIN_WIDTH, max_width), int(width)))
    height = height_for(width)
    x = start.x() + start.width() - width if edges & Qt.LeftEdge else start.x()
    y = start.y() + start.height() - height if edges & Qt.TopEdge else start.y()
    return QRect(x, y, width, height)


def initial_geometry(saved, screens: list[QRect], home: QRect) -> QRect:
    """Última posição usada, se ainda couber em algum monitor; senão, canto inferior direito."""
    try:
        x, y, w = (int(v) for v in saved[:3])
        rect = QRect(x, y, max(MIN_WIDTH, w), height_for(max(MIN_WIDTH, w)))
        if any(s.contains(rect) for s in screens):
            return rect
    except (TypeError, ValueError):
        pass
    width = max(MIN_WIDTH, min(DEFAULT_WIDTH, home.width() - 2 * SCREEN_MARGIN))
    height = height_for(width)
    return QRect(home.x() + home.width() - width - SCREEN_MARGIN,
                 home.y() + home.height() - height - SCREEN_MARGIN, width, height)


class PipWindow(QWidget):
    returnRequested = Signal()
    closeRequested = Signal()
    playRequested = Signal()
    muteRequested = Signal()

    def __init__(self) -> None:
        super().__init__(None, Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setObjectName("pipWindow")
        self.setWindowTitle("Picture-in-picture — LiveView")
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#pipWindow { background: #000000; }")
        self.setMinimumSize(MIN_WIDTH, height_for(MIN_WIDTH))
        self.setMouseTracking(True)
        self._press: QPoint | None = None
        self._start = QRect()
        self._edges = Qt.Edges()
        self._dragging = False
        self._content: QWidget | None = None
        self._watched: list[tuple[QWidget, object, bool]] = []
        self._closing = False

        # A barra é nativa no Linux e o Qt torna nativos também os irmãos dela. O vídeo fica
        # dentro deste suporte para não ser um deles: se a pilha voltasse nativa para o app,
        # todos os painéis em volta virariam nativos e o vídeo sairia do lugar.
        self.holder = QWidget(self)
        self.holder.setMouseTracking(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.holder)
        self._layout = QVBoxLayout(self.holder)
        self._layout.setContentsMargins(0, 0, 0, 0)

        self.bar = QFrame(self)
        self.bar.setObjectName("playerBar")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        if not use_libmpv_backend():
            # o vídeo do mpv é uma janela X11 e cobriria um widget comum
            self.bar.setAttribute(Qt.WA_DontCreateNativeAncestors, True)
            self.bar.setAttribute(Qt.WA_NativeWindow, True)
        row = QHBoxLayout(self.bar)
        row.setContentsMargins(8, 4, 8, 4)
        row.setSpacing(4)
        self.play_btn = self._button("pause", "Pausar", self.playRequested)
        self.mute_btn = self._button("volume", "Silenciar", self.muteRequested)
        self.return_btn = self._button("pip_exit", "Voltar para o LiveView", self.returnRequested)
        self.close_btn = self._button("close", "Fechar o vídeo", self.closeRequested)
        row.addWidget(self.play_btn)
        row.addWidget(self.mute_btn)
        row.addStretch(1)
        row.addWidget(self.return_btn)
        row.addWidget(self.close_btn)
        self.bar.hide()
        for w in (self.bar, *self.bar.findChildren(QWidget)):
            w.setMouseTracking(True)
            w.installEventFilter(self)

        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.setInterval(BAR_IDLE_MS)
        self._idle.timeout.connect(self.bar.hide)

    @staticmethod
    def _button(icon_name: str, tip: str, signal) -> ActionButton:
        btn = ActionButton(icon_name, tip, tip, kind="bar", icon_only=True)
        btn.setFocusPolicy(Qt.NoFocus)
        btn.clicked.connect(lambda *_a: signal.emit())
        return btn

    # -- conteúdo --------------------------------------------------------------
    def attach(self, content: QWidget, *telas: QWidget) -> None:
        """`telas`: o que pode estar à mostra (o vídeo ou o aviso no lugar dele); todas respondem ao mouse."""
        self._content = content
        self.winId()  # a janela nativa precisa existir antes de receber o vídeo
        self._layout.addWidget(content)
        content.show()
        self._watched = [(w, w.cursor(), w.hasMouseTracking()) for w in telas]
        for w in telas:
            w.setMouseTracking(True)
            w.setCursor(Qt.ArrowCursor)
            w.installEventFilter(self)

    def detach(self) -> QWidget | None:
        for w, cursor, tracking in self._watched:
            w.removeEventFilter(self)
            w.setCursor(cursor)
            w.setMouseTracking(tracking)
        self._watched = []
        content, self._content = self._content, None
        if content is not None:
            self._layout.removeWidget(content)
        return content

    def open_near(self, main: QWidget) -> None:
        screens = [s.availableGeometry() for s in QGuiApplication.screens()]
        screen = main.screen() or QGuiApplication.primaryScreen()
        self.setGeometry(initial_geometry(
            config.load_settings().get("pip_geometry"), screens, screen.availableGeometry()))
        self.show()
        self.raise_()

    def finish(self) -> None:
        """Fecha de vez (o conteúdo já foi devolvido) e lembra a posição."""
        settings = config.load_settings()
        settings["pip_geometry"] = [self.x(), self.y(), self.width()]
        config.save_settings(settings)
        self._closing = True
        self._idle.stop()
        self.close()
        self.deleteLater()

    def set_state(self, *, paused: bool, muted: bool, title: str) -> None:
        self.play_btn.set_state(icon_name="play" if paused else "pause",
                                label="Reproduzir" if paused else "Pausar",
                                tip="Reproduzir" if paused else "Pausar")
        self.mute_btn.set_state(icon_name="mute" if muted else "volume",
                                label="Mudo" if muted else "Som", color="#ff8080" if muted else "",
                                tip="Ativar o som" if muted else "Silenciar")
        self.setWindowTitle(f"{title} — LiveView" if title else "Picture-in-picture — LiveView")

    # -- barra -----------------------------------------------------------------
    def _place_bar(self) -> None:
        h = max(40, self.bar.sizeHint().height())
        self.bar.setGeometry(0, self.height() - h, self.width(), h)

    def _reveal_bar(self) -> None:
        if not self.bar.isVisible():
            self._place_bar()
            self.bar.show()
            self.bar.raise_()
        self._idle.start()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._place_bar()

    # -- mouse: arrastar move, bordas redimensionam, clique duplo devolve --------
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.MouseMove, QEvent.Enter):
            self._reveal_bar()
        if any(obj is w for w, _c, _t in self._watched):
            return self._handle_mouse(event, obj)
        return super().eventFilter(obj, event)

    def event(self, event) -> bool:
        if self._handle_mouse(event, self):
            return True
        return super().event(event)

    def _handle_mouse(self, event, source: QWidget) -> bool:
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._press = event.globalPosition().toPoint()
            self._start = self.geometry()
            self._edges = edges_at(self._local(source, event), self.width(), self.height())
            self._dragging = False
            return True
        if kind == QEvent.MouseMove:
            self._reveal_bar()
            if self._press is None or not event.buttons() & Qt.LeftButton:
                self._press = None
                self._update_cursor(source, edges_at(self._local(source, event), self.width(), self.height()))
                return True
            self._drag(event.globalPosition().toPoint() - self._press)
            return True
        if kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton:
            self._press = None
            return True
        if kind == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            self._press = None
            self.returnRequested.emit()
            return True
        return False

    def _local(self, source: QWidget, event) -> QPoint:
        pos = event.position().toPoint()
        return pos if source is self else source.mapTo(self, pos)

    def _drag(self, delta: QPoint) -> None:
        if not self._dragging:
            if delta.manhattanLength() < QApplication.startDragDistance():
                return
            self._dragging = True
            # no Wayland nativo o app não pode se posicionar: quem move é o compositor
            handle = self.windowHandle()
            if handle is not None and QGuiApplication.platformName().startswith("wayland"):
                started = (handle.startSystemResize(self._edges) if self._edges
                           else handle.startSystemMove())
                if started:
                    self._press = None
                    return
        if self._edges:
            area = (self.screen() or QGuiApplication.primaryScreen()).availableGeometry()
            limit = min(area.width(), int(area.height() * RATIO))
            self.setGeometry(resized(self._start, self._edges, delta, limit))
        else:
            self.move(self._start.topLeft() + delta)

    @staticmethod
    def _update_cursor(source: QWidget, edges: Qt.Edges) -> None:
        if edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            shape = Qt.SizeFDiagCursor
        elif edges in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            shape = Qt.SizeBDiagCursor
        elif edges & (Qt.LeftEdge | Qt.RightEdge):
            shape = Qt.SizeHorCursor
        elif edges:
            shape = Qt.SizeVerCursor
        else:
            shape = Qt.ArrowCursor
        if source.cursor().shape() != shape:
            source.setCursor(shape)

    # -- teclado / fechar --------------------------------------------------------
    def keyPressEvent(self, event) -> None:  # noqa: N802
        actions = {Qt.Key_Space: self.playRequested, Qt.Key_M: self.muteRequested,
                   Qt.Key_P: self.returnRequested, Qt.Key_Escape: self.returnRequested}
        signal = actions.get(event.key())
        if signal is None:
            super().keyPressEvent(event)
            return
        event.accept()
        signal.emit()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._closing:
            super().closeEvent(event)
            return
        # Alt+F4 ou fechar pela barra de tarefas: o vídeo volta para o app
        event.ignore()
        QTimer.singleShot(0, self.returnRequested.emit)
