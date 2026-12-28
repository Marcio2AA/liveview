"""Player central (multiview): até 4 telas de vídeo (mpv embutido), de qualquer plataforma,
com som apenas da tela selecionada e barra de controles única.

Layout no estilo TeleSpec: as telas ocupadas são organizadas automaticamente em retângulos
16:9 que maximizam o tamanho do vídeo (1 tela = área toda; 2 = lado a lado ou empilhadas;
3–4 = grade 2x2, com opção "destaque": a selecionada grande à esquerda e as demais numa
coluna à direita). Clicar numa tela seleciona (som + controles); clique duplo alterna tela
cheia. O mpv não tem UI própria (sem menu de contexto/atalhos): tudo é controlado pelo app.

Os widgets de vídeo ficam na área de vídeo com os controles numa barra abaixo (não
sobrepostos) e a borda da tela selecionada é desenhada na volta. No Linux o mpv externo
desenha numa janela nativa X11 (`--wid`); no Windows/macOS o libmpv em processo pinta no
próprio widget Qt (veja `video.py`/`libmpv_backend.py`).
"""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import config, keep_awake
from .buttons import ActionButton
from .icons import icon
from .pip import PipWindow
from .platforms.base import AindaNaoComecou, PlaybackPlan, StreamRequest
from .video import VideoFrame, create_mpv_controller
from .util import format_count, format_duration
from .workers import run_async

MAX_SLOTS = 4
RELEASE_DELAY_MS = 15_000  # tela fechada: espera antes de encerrar o player (trocar de vídeo logo em seguida reaproveita)
SPEED_OPTIONS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)

PLATFORM_COLORS = {"kick": "#53fc18", "twitch": "#9146ff", "youtube": "#ff0033"}
PLATFORM_NAMES = {"kick": "KICK", "twitch": "TWITCH", "youtube": "YOUTUBE"}
APP_ACCENT = "#ff7a1a"
ESPERA_FALHAS = 5          # consultas seguidas sem resposta (internet fora) antes de desistir da espera


def proxima_consulta(inicio: float | None, agora: float) -> float:
    """Segundos até perguntar de novo se a live agendada começou.

    Longe do horário pergunta pouco (ele pode ser antecipado ou adiado), perto dele a cada 30 s
    e, se atrasar, vai espaçando até 5 min."""
    if inicio is None:
        return 60.0
    falta = inicio - agora
    return max(30.0, min(falta / 2, 1800.0)) if falta > 0 else max(30.0, min(-falta / 5, 300.0))


def contador(inicio: float | None, agora: float) -> str:
    """Contagem regressiva: “09:41”, “4:49:10”, “3 dias 01:00:00”; vazio sem horário ou depois dele."""
    falta = math.ceil(inicio - agora) if inicio is not None else 0
    if falta <= 0:
        return ""
    dias, resto = divmod(falta, 86400)
    h, m, seg = resto // 3600, resto % 3600 // 60, resto % 60
    if dias:
        return f"{dias} dia{'s' if dias > 1 else ''} {h:02}:{m:02}:{seg:02}"
    return f"{h}:{m:02}:{seg:02}" if h else f"{m:02}:{seg:02}"


def texto_da_espera(inicio: float | None, agora: float) -> str:
    """O horário marcado, na hora local: “Começa hoje às 21:00.”"""
    if inicio is None:
        return "Deve começar a qualquer momento."
    if inicio <= agora:
        return "Já passou do horário marcado: deve começar a qualquer momento."
    quando, hoje = time.localtime(inicio), time.localtime(agora)
    dia = "hoje" if quando[:3] == hoje[:3] else time.strftime("em %d/%m" if quando[0] == hoje[0] else "em %d/%m/%Y", quando)
    return f"Começa {dia} às {time.strftime('%H:%M', quando)}."


# ---------------------------------------------------------------------------
# Uma tela (vaga) do player
# ---------------------------------------------------------------------------

class StreamSlot(QFrame):
    """Uma tela do player: vídeo nativo (mpv) + placeholder de status. Sem cabeçalho."""

    activated = Signal(int)
    doubleClicked = Signal(int)
    statusChanged = Signal(int, str)
    streamEnded = Signal(int, str)
    errorRaised = Signal(int, str)
    pipReturnRequested = Signal()

    def __init__(self, idx: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.idx = idx
        self.setObjectName("slotFrame")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)

        # estado
        self.request: StreamRequest | None = None
        self.plan: PlaybackPlan | None = None
        self.occupied = False
        self.selected = False
        self.focused_border = False
        self.status = "empty"      # empty | resolving | loading | waiting | playing | paused | error | ended
        self.variant_id: str | None = None
        self.audio_id: str | None = None
        self.speed = 1.0
        self.generation = 0
        self.last_error = ""
        self.espera: AindaNaoComecou | None = None     # live ou estreia agendada que esta tela aguarda
        self.consulta_em = 0.0                         # hora (epoch) da próxima consulta; inf = consultando
        self.consultas_falhas = 0
        self._started = False
        # beacon de histórico: requisição em reprodução, segundos assistidos, última posição
        self.watched_request: StreamRequest | None = None
        self._watched = 0.0
        self._watch_pos = 0.0
        self._watch_emit = 0.0

        self.player = create_mpv_controller(self)
        self.player.fileLoaded.connect(self._on_file_loaded)
        self.player.endOfFile.connect(self._on_eof)
        self.player.errorOccurred.connect(self._on_player_error)
        self.player.processDied.connect(self._on_process_died)
        self.player.pauseChanged.connect(self._on_pause)
        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.setInterval(RELEASE_DELAY_MS)
        self._release_timer.timeout.connect(self._release_player)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.stack.setStyleSheet("background: #000000;")
        self._layout.addWidget(self.stack)

        # página 0: vídeo nativo
        self.video_page = QWidget()
        vp = QVBoxLayout(self.video_page)
        vp.setContentsMargins(0, 0, 0, 0)
        self.video_frame = VideoFrame(self.video_page)
        self.video_frame.clicked.connect(lambda: self.activated.emit(self.idx))
        self.video_frame.doubleClicked.connect(lambda: self.doubleClicked.emit(self.idx))
        vp.addWidget(self.video_frame)
        self.stack.addWidget(self.video_page)

        # página 1: placeholder / status
        self.placeholder_page = QWidget()
        self.placeholder_page.setObjectName("slotPlaceholder")
        self.placeholder_page.setAttribute(Qt.WA_StyledBackground, True)
        pp = QVBoxLayout(self.placeholder_page)
        pp.setContentsMargins(14, 10, 14, 10)
        pp.setSpacing(6)
        pp.addStretch(1)
        self.ph_title = QLabel("")
        self.ph_title.setAlignment(Qt.AlignCenter)
        self.ph_title.setWordWrap(True)
        self.ph_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #efeff1;")
        pp.addWidget(self.ph_title)
        self.ph_contador = QLabel("")              # contagem regressiva da live ou estreia agendada
        self.ph_contador.setAlignment(Qt.AlignCenter)
        self.ph_contador.setStyleSheet(f"font-size: 34px; font-weight: 700; color: {APP_ACCENT};")
        self.ph_contador.hide()
        pp.addWidget(self.ph_contador)
        self.ph_sub = QLabel("")
        self.ph_sub.setAlignment(Qt.AlignCenter)
        self.ph_sub.setWordWrap(True)
        self.ph_sub.setStyleSheet("font-size: 12px; color: #adadb8;")
        pp.addWidget(self.ph_sub)
        pp.addStretch(1)
        self.stack.addWidget(self.placeholder_page)
        for w in (self.ph_title, self.ph_contador, self.ph_sub):           # no PiP, o ponteiro sobre o texto também mostra a barra
            w.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        # aviso no lugar do vídeo enquanto ele está no picture-in-picture
        self.detached = False
        self._abrindo = self._segue_pausado = False
        self.pip_page = QWidget()
        self.pip_page.setObjectName("slotPlaceholder")
        self.pip_page.setAttribute(Qt.WA_StyledBackground, True)
        dp = QVBoxLayout(self.pip_page)
        dp.setSpacing(10)
        dp.addStretch(1)
        note = QLabel("Reproduzindo em picture-in-picture")
        note.setAlignment(Qt.AlignCenter)
        note.setWordWrap(True)
        note.setStyleSheet("font-size: 15px; font-weight: 700; color: #efeff1;")
        dp.addWidget(note)
        back = QPushButton("Trazer de volta")
        back.setCursor(Qt.PointingHandCursor)
        back.clicked.connect(lambda *_a: self.pipReturnRequested.emit())
        dp.addWidget(back, 0, Qt.AlignHCenter)
        dp.addStretch(1)
        self.pip_page.hide()
        self._layout.addWidget(self.pip_page)

    # -- picture-in-picture ----------------------------------------------------
    def detach_to(self, window: PipWindow) -> None:
        """Empresta a pilha de vídeo para a janela flutuante."""
        self.detached = True
        self._layout.removeWidget(self.stack)
        window.attach(self.stack, self.video_frame, self.placeholder_page)
        self.pip_page.show()

    def attach_from(self, window: PipWindow) -> None:
        window.detach()
        self.pip_page.hide()
        self._layout.insertWidget(0, self.stack)
        self.stack.show()
        self.detached = False
        self.sync_layout()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # O vídeo trata os próprios cliques; aqui chegam os dos avisos que ficam no lugar dele
        # (vídeo concluído, carregando, erro e picture-in-picture).
        if self.occupied and event.button() == Qt.LeftButton:
            self.activated.emit(self.idx)
            event.accept()
            return
        super().mousePressEvent(event)

    # -- aparência -----------------------------------------------------------
    def set_focused(self, focused: bool, multi: bool) -> None:
        """Borda na cor do app (laranja) na tela selecionada quando há várias telas."""
        self.selected = bool(focused)
        show_border = bool(focused and multi and self.occupied)
        if show_border:
            self.setStyleSheet(f"QFrame#slotFrame {{ border: 2px solid {APP_ACCENT}; background: #000000; }}")
            self._layout.setContentsMargins(2, 2, 2, 2)
        else:
            self.setStyleSheet("QFrame#slotFrame { border: none; background: #000000; }")
            self._layout.setContentsMargins(0, 0, 0, 0)
        self.sync_layout()

    def sync_layout(self) -> None:
        """Força o layout interno ( pilha -> página -> VideoFrame ) a acompanhar o tamanho da tela."""
        try:
            self._layout.activate()
            if self.detached:  # quem dimensiona o vídeo é a janela flutuante
                self.video_frame.sync_native_children()
                return
            m = self._layout.contentsMargins()
            r = self.rect().adjusted(m.left(), m.top(), -m.right(), -m.bottom())
            if r.width() < 1 or r.height() < 1:
                return
            self.stack.setGeometry(r)
            cur = self.stack.currentWidget()
            if isinstance(cur, QWidget):
                cur.setGeometry(self.stack.rect())
            self.video_page.setGeometry(self.stack.rect()) if self.stack.currentWidget() is self.video_page else None
            if self.video_page.layout() is not None:
                self.video_page.layout().activate()
            self.video_frame.sync_native_children()
        except Exception:  # noqa: BLE001
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.sync_layout()

    def _show_placeholder(self, title: str, subtitle: str = "", tone: str = "normal", contagem: str = "") -> None:
        self.ph_title.setText(title)
        self.ph_title.setStyleSheet(
            "font-size: 15px; font-weight: 700; color: " + ("#ff8080" if tone == "error" else "#efeff1") + ";"
        )
        self.ph_contador.setText(contagem)
        self.ph_contador.setVisible(bool(contagem))
        self.ph_sub.setText(subtitle)
        self.ph_sub.setVisible(bool(subtitle))
        self.stack.setCurrentWidget(self.placeholder_page)

    def _show_video(self) -> None:
        self.stack.setCurrentWidget(self.video_page)

    def set_status(self, status: str, text: str = "") -> None:
        self.status = status
        try:
            self.statusChanged.emit(self.idx, status)
        except RuntimeError:
            pass

    # -- ciclo de vida do stream --------------------------------------------
    def _run_cleanups(self) -> None:
        plan = self.plan
        if plan is None:
            return
        for fn in list(getattr(plan, "cleanup", None) or []):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def reset(self) -> None:
        self.generation += 1
        self._abrindo = self._segue_pausado = False
        self._run_cleanups()
        try:
            if self._started:
                self.player.stop()
        except Exception:  # noqa: BLE001
            pass
        self.request = None
        self.plan = None
        self.occupied = False
        self.variant_id = None
        self.audio_id = None
        self.speed = 1.0  # a velocidade é da mídia, não da tela: a próxima (talvez uma live) abre em 1x
        self.last_error = ""
        self.espera = None
        self.consultas_falhas = 0
        self.watched_request = None
        self._watched = 0.0
        self._watch_pos = 0.0
        self._watch_emit = 0.0
        self.set_status("empty", "")
        self._show_placeholder("", "")
        self.set_focused(False, False)
        if self._started:
            self._release_timer.start()

    def _release_player(self) -> None:
        """Encerra o player da tela fechada: parado ele ainda segura mais de 100 MB."""
        if not self.occupied and self._started:
            self.shutdown()

    def begin_resolve(self, request: StreamRequest, *, initial: bool) -> None:
        if initial:
            self.reset()
            self._release_timer.stop()
            self.request = request
            self.occupied = True
        self.set_status("resolving", "")
        title = request.channel or request.channel_slug or request.title or "Carregando…"
        self._show_placeholder("Carregando…", title)

    def aguarda(self, espera: AindaNaoComecou) -> None:
        """Fica na tela até a live ou estreia agendada começar."""
        if espera.inicio is None and self.espera is not None:
            espera.inicio = self.espera.inicio       # passada a hora, o YouTube para de informar o horário
        self.espera = espera
        self.consultas_falhas = 0
        self.consulta_em = time.time() + proxima_consulta(espera.inicio, time.time())
        self.mostra_espera()
        if self.status != "waiting":
            self.set_status("waiting", "")

    def mostra_espera(self) -> None:
        if self.espera is not None:
            agora = time.time()
            self._show_placeholder(str(self.espera), f"{texto_da_espera(self.espera.inicio, agora)}\n"
                                   "Deixe a tela aberta: o vídeo entra sozinho.", contagem=contador(self.espera.inicio, agora))

    def apply_plan(self, plan: PlaybackPlan, *, initial: bool, start_pos: float = 0.0) -> None:
        if self.plan is not None and self.plan is not plan:
            for fn in list(getattr(self.plan, "cleanup", None) or []):
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
        self.plan = plan
        self.espera = None
        if initial:
            self.variant_id = plan.selected_variant or None
            self.audio_id = plan.selected_audio or None
        # acompanha a reprodução para o beacon de histórico (só VOD do YouTube; sem live)
        try:
            req = self.request
            if req is not None and not plan.is_live and getattr(req, "platform", "") == "youtube" and getattr(req, "kind", "") == "video":
                if self.watched_request is not req or initial:
                    self.watched_request = req
                    self._watched = 0.0
                    self._watch_pos = 0.0
                    self._watch_emit = 0.0
        except Exception:  # noqa: BLE001
            pass
        # trocar a qualidade ou recarregar não tira o vídeo da pausa
        if not self._abrindo:
            self._segue_pausado = bool(not initial and self._started and self.player.paused)
        self._abrindo = True
        self.set_status("loading", "")
        if initial or self.stack.currentWidget() is not self.video_page:
            title = plan.title or (self.request.title if self.request else "") or "Carregando…"
            self._show_placeholder("Carregando…", title)
        try:
            target = self.video_frame.prepare_for_player()
            self.player.start(
                target, user_agent=plan.user_agent or "Mozilla/5.0",
                referrer=plan.referrer or "", headers=plan.headers or None,
            )
            self._started = True
        except Exception as exc:  # noqa: BLE001
            self._fail(str(exc))
            return
        try:
            self.player.set_volume(100)
            self.player.set_speed(self.speed)
            # carrega pausado: o som só começa quando a imagem já está na tela (_on_file_loaded)
            self.player.load(plan.url, start=float(start_pos or 0.0), pause=True, audio_url=plan.audio_url or "")
        except Exception as exc:  # noqa: BLE001
            self._fail(str(exc))

    def _fail(self, message: str) -> None:
        if self.status in ("error", "empty"):
            return
        self.last_error = message or "Falha na reprodução."
        self.set_status("error", "")
        self._show_placeholder("Não foi possível reproduzir", self.last_error, tone="error")
        try:
            self.errorRaised.emit(self.idx, self.last_error)
        except RuntimeError:
            pass

    # -- sinais do mpv -------------------------------------------------------
    def _on_file_loaded(self) -> None:
        self.last_error = ""
        self.set_status("playing", "")
        self._show_video()
        self.sync_layout()
        self._abrindo = False
        self.player.set_pause(self._segue_pausado)
        QTimer.singleShot(120, self.video_frame.sync_native_children)
        QTimer.singleShot(400, self.video_frame.sync_native_children)

    def _on_eof(self) -> None:
        if self.status in ("error", "empty", "ended"):
            return
        if self.plan is not None and not self.plan.is_live:
            self.set_status("ended", "")
            self._show_placeholder("Vídeo concluído", "Use o botão ▶ (ou o botão de rever) para assistir de novo.")
        else:
            self.set_status("ended", "")
            self._show_placeholder("A live terminou", "Esta transmissão foi encerrada.")
            try:
                self.streamEnded.emit(self.idx, "A live terminou.")
            except RuntimeError:
                pass

    def replay(self, pos: float = 0.0) -> None:
        """Volta a tocar (do início ou de `pos`) após o fim, voltando à página de vídeo (o áudio sozinho era um bug)."""
        if not self.occupied or self.plan is None or self.plan.is_live or not self._started:
            return
        self.last_error = ""
        self._show_video()
        self.set_status("playing", "")
        self.sync_layout()
        self.video_frame.sync_native_children()
        QTimer.singleShot(80, self.video_frame.sync_native_children)
        QTimer.singleShot(250, self.video_frame.sync_native_children)
        self.player.replay()
        if pos > 0:
            self.player.seek(pos)

    def _on_player_error(self, message: str) -> None:
        self._fail(message)

    def _on_process_died(self) -> None:
        if self.player._stopping:
            return
        self._started = False
        if self.occupied:
            self._fail("O player foi encerrado inesperadamente. Recarregue a tela.")

    def _on_pause(self, _paused: bool) -> None:
        if self.occupied and self.status == "paused":
            self.set_status("playing", "")
        elif self.occupied and self.status == "playing":
            self.set_status("playing", "")

    def shutdown(self) -> None:
        self._release_timer.stop()
        try:
            self.player.shutdown()
        except Exception:  # noqa: BLE001
            pass
        self._started = False


# ---------------------------------------------------------------------------
# Área de vídeo com layout automático das telas
# ---------------------------------------------------------------------------

class VideoArea(QWidget):
    """Fundo preto onde as telas ocupadas são posicionadas em retângulos 16:9."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background: #000000;")
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.slots: list[StreamSlot] = []
        self.mode = "grid"          # "grid" | "focus" (destaque quando há 3+ telas)
        self.focus_idx = 0

    def set_mode(self, mode: str) -> None:
        self.mode = "focus" if mode == "focus" else "grid"
        self.relayout()

    def relayout(self) -> None:
        used = [i for i, s in enumerate(self.slots) if s.occupied]
        for i, s in enumerate(self.slots):
            s.setVisible(i in used)
        if not used:
            self.update()
            return
        n = len(used)
        w, h = max(1, self.width()), max(1, self.height())
        gap = 3
        focus = (self.mode == "focus" and n >= 3 and self.focus_idx in used)
        order = used
        if focus:
            order = [self.focus_idx] + [i for i in used if i != self.focus_idx]
        for pos, idx in enumerate(order):
            x, y, tw, th = self._tile_rect(pos, n, w, h, focus, gap)
            slot = self.slots[idx]
            slot.setGeometry(int(round(x)), int(round(y)), max(1, int(round(tw))), max(1, int(round(th))))
        for idx in used:
            self.slots[idx].sync_layout()
        self.update()

    @staticmethod
    def _tile_rect(pos: int, n: int, w: float, h: float, focus: bool, g: float) -> tuple[float, float, float, float]:
        if n <= 1:
            return 0.0, 0.0, float(w), float(h)
        if focus and n >= 3:
            # destaque: 1 grande à esquerda + coluna com as demais à direita
            k = max(1, n - 1)
            sw = min(w * 0.28, ((h - g * (k - 1)) / k) * 16 / 9)
            sh = sw * 9 / 16
            mw = min(w - sw - g, h * 16 / 9)
            mh = mw * 9 / 16
            fleft = (w - (mw + g + sw)) / 2
            ftop = (h - (sh * k + g * (k - 1))) / 2
            if pos == 0:
                return fleft, (h - mh) / 2, mw, mh
            return fleft + mw + g, ftop + (pos - 1) * (sh + g), sw, sh
        # grade: testa 1..4 colunas e fica com a que deixa o vídeo maior
        v1 = min(w, (h - g * (n - 1)) / n * 16 / 9)
        r2 = math.ceil(n / 2)
        v2 = min((w - g) / 2, (h - g * (r2 - 1)) / r2 * 16 / 9)
        r3 = math.ceil(n / 3)
        v3 = min((w - g * 2) / 3, (h - g * (r3 - 1)) / r3 * 16 / 9)
        v4 = min((w - g * 3) / 4, h * 16 / 9)
        cols, vw = 1, v1
        if n >= 2 and v2 > vw + 0.5:
            cols, vw = 2, v2
        if n >= 3 and v3 > vw + 0.5:
            cols, vw = 3, v3
        if n >= 4 and v4 > vw + 0.5:
            cols, vw = 4, v4
        rows = math.ceil(n / cols)
        vh = vw * 9 / 16
        top = (h - (rows * vh + g * (rows - 1))) / 2
        row = pos // cols
        col = pos % cols
        in_row = min(cols, n - row * cols)
        left = (w - (in_row * vw + g * (in_row - 1))) / 2
        return left + col * (vw + g), top + row * (vh + g), vw, vh

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.relayout()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#000000"))
        if not any(s.occupied for s in self.slots):
            painter.setPen(QColor("#adadb8"))
            font = QFont(self.font())
            font.setPixelSize(18)
            painter.setFont(font)
            painter.drawText(self.rect(), Qt.AlignCenter, "Nenhuma live aberta")
        painter.end()


# ---------------------------------------------------------------------------
# Player completo (vídeo + barra de controles)
# ---------------------------------------------------------------------------

class MultiViewWidget(QWidget):
    """Multiview de 1..4 telas (qualquer plataforma) + barra de controles da tela selecionada."""

    selectionChanged = Signal(int)
    loadStarted = Signal(int, object)             # idx, StreamRequest (começou a carregar)
    streamStarted = Signal(int, object, object)   # idx, StreamRequest, PlaybackPlan
    streamReloaded = Signal(int, object)          # idx, PlaybackPlan
    slotClosed = Signal(int)                      # idx
    streamEnded = Signal(int, str)                # idx, motivo
    streamError = Signal(int, str)                # idx, mensagem
    slotClosedByUser = Signal(int, object, float) # idx, request, segundos assistidos (fechou a tela)
    slotVideoFinished = Signal(int, object, float) # idx, request, segundos assistidos (VOD chegou ao fim)
    playbackProgress = Signal(int, object, float)  # idx, request, segundos assistidos (periódico)
    emptyChanged = Signal(bool)
    toastRequested = Signal(str)
    openChannelRequested = Signal(object)         # StreamRequest
    fullscreenRequested = Signal()
    chatToggleRequested = Signal()
    sidebarToggleRequested = Signal()
    statsRequested = Signal()
    pipChanged = Signal(bool)
    pipReturned = Signal()                        # o usuário pediu o vídeo de volta no app

    def __init__(self, adapter, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.adapter = adapter
        self._selected = 0
        self._volume = 100
        self._muted = False
        self._syncing = False
        self._dragging = False
        self._empty = True
        self._chat_visible = True
        self._pip: PipWindow | None = None
        self._pip_idx = -1
        self._dividers: list[QFrame] = []

        # contagem das lives e estreias agendadas; só anda enquanto alguma tela espera
        self._relogio_espera = QTimer(self)
        self._relogio_espera.setInterval(1000)
        self._relogio_espera.timeout.connect(self._anda_espera)

        # Auto-hide da barra de controles inferior (opcional, lembrado nas configs).
        self._autohide_enabled = bool(config.load_settings().get("controls_autohide", False))
        self._autohide_idle_ms = 0
        self._bar_shown = True
        self._last_cursor: QPoint | None = None
        self._autohide_timer = QTimer(self)
        self._autohide_timer.setInterval(250)
        self._autohide_timer.timeout.connect(self._on_autohide_tick)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ---- área de vídeo (telas posicionadas manualmente pelo layout 16:9) ----
        self.video_area = VideoArea(self)
        self.slots: list[StreamSlot] = []
        for i in range(MAX_SLOTS):
            slot = StreamSlot(i, self.video_area)
            slot.activated.connect(self._on_tile_activated)
            slot.doubleClicked.connect(lambda _idx: self.fullscreenRequested.emit())
            slot.statusChanged.connect(self._on_slot_status)
            slot.streamEnded.connect(self._on_slot_stream_ended)
            slot.pipReturnRequested.connect(self._return_from_pip)
            slot.errorRaised.connect(self._on_slot_error)
            slot.player.positionChanged.connect(lambda pos, dur, s=slot: self._on_slot_position(s, pos, dur))
            slot.player.durationChanged.connect(lambda dur, s=slot: self._on_slot_duration(s, dur))
            slot.player.pauseChanged.connect(lambda _p, s=slot: self._on_slot_pause(s))
            slot.player.volumeChanged.connect(lambda v, s=slot: self._on_slot_volume(s, v))
            slot.player.muteChanged.connect(lambda _m, s=slot: self._on_slot_mute(s))
            self.slots.append(slot)
        self.video_area.slots = self.slots
        root.addWidget(self.video_area, 1)

        # ---- barra de controles (tela selecionada) ----------------------------
        self.bar = QFrame()
        self.bar.setObjectName("playerBar")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        self.bar.setFixedHeight(46)
        cb = QHBoxLayout(self.bar)
        cb.setContentsMargins(10, 5, 10, 5)
        cb.setSpacing(5)

        self.play_btn = self._bar_button("play", "Pausar", "Reproduzir/Pausar a tela selecionada (espaço)")
        self.play_btn.clicked.connect(self._toggle_play)
        cb.addWidget(self.play_btn)

        self.replay_btn = self._bar_button("replay", "Rever", "Rever do início (R)")
        self.replay_btn.clicked.connect(self._replay_selected)
        self.replay_btn.setVisible(False)
        cb.addWidget(self.replay_btn)

        self.mute_btn = self._bar_button("volume", "Som", "Silenciar a tela selecionada (M)")
        self.mute_btn.clicked.connect(self._toggle_mute)
        cb.addWidget(self.mute_btn)

        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(self._volume)
        self.volume_slider.setFixedWidth(96)
        self.volume_slider.setToolTip("Volume da tela selecionada")
        self.volume_slider.valueChanged.connect(self._on_volume_slider)
        cb.addWidget(self.volume_slider)

        self.live_pill = QLabel("AO VIVO")
        self.live_pill.setObjectName("livePill")
        self.live_pill.setAlignment(Qt.AlignCenter)
        self.live_pill.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        cb.addWidget(self.live_pill)

        self.time_label = QLabel("0:00 / 0:00")
        self.time_label.setObjectName("mutedSmall")
        self.time_label.setMinimumWidth(88)
        cb.addWidget(self.time_label)

        self.seek_slider = QSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.seek_slider.setMinimumWidth(90)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)
        cb.addWidget(self.seek_slider, 3)

        self.info_label = QLabel("")
        self.info_label.setStyleSheet("color: #adadb8; font-size: 12px;")
        self.info_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.info_label.setMinimumWidth(30)
        cb.addWidget(self.info_label, 1)

        self.layout_btn = self._bar_button("grid", "Grade", "Alternar grade / destaque (3 ou 4 telas)")
        self.layout_btn.clicked.connect(self._toggle_layout_mode)
        self.layout_btn.setVisible(False)
        cb.addWidget(self.layout_btn)

        self.quality_combo = QComboBox()
        self.quality_combo.setFixedWidth(112)
        self.quality_combo.setToolTip("Qualidade do vídeo (inclui 1440p/2160p quando disponível)")
        self.quality_combo.currentIndexChanged.connect(self._on_quality_changed)
        cb.addWidget(self.quality_combo)

        self.speed_combo = QComboBox()
        self.speed_combo.setFixedWidth(82)
        self.speed_combo.setToolTip("Velocidade de reprodução")
        for rate in SPEED_OPTIONS:
            self.speed_combo.addItem(f"{rate:g}x", rate)
        self.speed_combo.setCurrentIndex(SPEED_OPTIONS.index(1.0))
        self.speed_combo.currentIndexChanged.connect(self._on_speed_changed)
        cb.addWidget(self.speed_combo)

        self.audio_combo = QComboBox()
        self.audio_combo.setFixedWidth(150)
        self.audio_combo.setToolTip("Faixa de áudio (idioma / dublagem por IA do YouTube)")
        self.audio_combo.currentIndexChanged.connect(self._on_audio_changed)
        self.audio_combo.setVisible(False)
        cb.addWidget(self.audio_combo)

        cb.addWidget(self._bar_divider())
        # painéis que abrem e fecham ao redor do vídeo
        self.chat_btn = self._bar_button("chat", "Chat", "Mostrar/ocultar o chat (C)")
        self.chat_btn.clicked.connect(self.chatToggleRequested.emit)
        cb.addWidget(self.chat_btn)

        self.sidebar_btn = self._bar_button("sidebar", "Canais", "Mostrar/ocultar a barra de canais (Ctrl+B)")
        self.sidebar_btn.clicked.connect(self.sidebarToggleRequested.emit)
        cb.addWidget(self.sidebar_btn)

        self.stats_btn = self._bar_button("stats", "Dados", "Estatísticas nerds da tela selecionada (N)")
        self.stats_btn.clicked.connect(self.statsRequested.emit)
        cb.addWidget(self.stats_btn)

        cb.addWidget(self._bar_divider())
        # a própria tela
        self.autohide_btn = self._bar_button("autohide", "Ocultar", "Auto-ocultar esta barra")
        self.autohide_btn.setCheckable(True)
        self.autohide_btn.clicked.connect(self._toggle_autohide)
        cb.addWidget(self.autohide_btn)

        self.pip_btn = self._bar_button("pip", "PiP", "Picture-in-picture: vídeo numa janela flutuante (P)")
        self.pip_btn.clicked.connect(self.toggle_pip)
        cb.addWidget(self.pip_btn)

        self.fullscreen_btn = self._bar_button("fullscreen", "Tela cheia", "Tela cheia (F / Esc para sair)")
        self.fullscreen_btn.clicked.connect(self.fullscreenRequested.emit)
        cb.addWidget(self.fullscreen_btn)

        self.close_btn = self._bar_button("close", "Fechar", "Fechar a tela selecionada")
        self.close_btn.clicked.connect(self._close_selected)
        cb.addWidget(self.close_btn)
        self.set_chat_visible(self._chat_visible)

        root.addWidget(self.bar)

        self._apply_audio_routing()
        self._apply_autohide()
        self._sync_controls()

    # -- helpers de UI -------------------------------------------------------
    def _bar_divider(self) -> QFrame:
        line = QFrame()
        self._dividers.append(line)
        line.setFixedSize(1, 22)
        line.setStyleSheet("background: #3f3f46; border: none;")
        return line

    @staticmethod
    def _bar_button(icon_name: str, label: str, tip: str) -> ActionButton:
        return ActionButton(icon_name, label, tip, kind="bar", icon_only=True)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        for line in self._dividers:  # em janela estreita o espaço vai para os botões
            line.setVisible(self.width() >= 900)

    # -- estado --------------------------------------------------------------
    def stream_count(self) -> int:
        return sum(1 for s in self.slots if s.occupied)

    def occupied_slots(self) -> list[int]:
        return [i for i, s in enumerate(self.slots) if s.occupied]

    def first_empty_slot(self) -> int | None:
        for i, s in enumerate(self.slots):
            if not s.occupied:
                return i
        return None

    def is_empty(self) -> bool:
        return not any(s.occupied for s in self.slots)

    @property
    def selected(self) -> int:
        return self._selected

    def selected_slot(self) -> StreamSlot:
        return self.slots[self._selected]

    def selected_request(self) -> StreamRequest | None:
        s = self.slots[self._selected]
        return s.request if s.occupied else None

    def request_for_slot(self, idx: int) -> StreamRequest | None:
        if 0 <= idx < MAX_SLOTS and self.slots[idx].occupied:
            return self.slots[idx].request
        return None

    def find_slot_for_request(self, request: StreamRequest) -> int | None:
        key = request.key()
        for i, s in enumerate(self.slots):
            if s.occupied and s.request is not None and s.request.key() == key:
                return i
        return None

    def _update_empty_state(self) -> None:
        empty = self.is_empty()
        if empty != self._empty:
            self._empty = empty
            self.emptyChanged.emit(empty)
            # Sem telas a barra fica sempre visível; com telas, retoma o auto-hide.
            self._apply_autohide()

    # -- seleção / áudio -------------------------------------------------------
    def _on_tile_activated(self, idx: int) -> None:
        self.select_slot(idx)

    def select_slot(self, idx: int) -> None:
        if idx < 0 or idx >= MAX_SLOTS or not self.slots[idx].occupied:
            return
        changed = idx != self._selected
        self._selected = idx
        self._refresh_focus()
        self._apply_audio_routing()
        self._sync_controls()
        if changed:
            self.selectionChanged.emit(idx)

    def _refresh_focus(self) -> None:
        multi = self.stream_count() > 1
        for i, s in enumerate(self.slots):
            s.set_focused(i == self._selected, multi)
        self.video_area.focus_idx = self._selected
        self.video_area.relayout()

    def _apply_audio_routing(self) -> None:
        """Som somente da tela selecionada; as demais ficam mudas."""
        for i, s in enumerate(self.slots):
            if not s._started:
                continue
            if i == self._selected:
                s.player.set_volume(self._volume)
                s.player.set_mute(bool(self._muted))
            else:
                s.player.set_mute(True)

    # -- picture-in-picture ----------------------------------------------------
    def pip_active(self) -> bool:
        return self._pip is not None

    def toggle_pip(self) -> None:
        if self._pip is not None:
            self._return_from_pip()
        elif self.selected_slot().occupied:
            self._open_pip(self._selected)

    def _open_pip(self, idx: int) -> None:
        s = self.slots[idx]
        win = PipWindow()
        win.returnRequested.connect(self._return_from_pip)
        win.closeRequested.connect(lambda: self.close_slot(self._pip_idx))
        win.playRequested.connect(self._pip_toggle_play)
        win.muteRequested.connect(self._pip_toggle_mute)
        self._pip, self._pip_idx = win, idx
        self._move_surface(s, lambda: s.detach_to(win))
        win.open_near(self.window())
        self._sync_controls()
        self.pipChanged.emit(True)

    def close_pip(self) -> None:
        """Devolve o vídeo para a tela de origem e fecha a janela flutuante."""
        win = self._pip
        if win is None:
            return
        s = self.slots[self._pip_idx]
        self._pip, self._pip_idx = None, -1
        self._move_surface(s, lambda: s.attach_from(win))
        win.finish()
        self.video_area.relayout()
        self._sync_controls()
        self.pipChanged.emit(False)

    def _move_surface(self, s: StreamSlot, move) -> None:
        """Troca a superfície de janela; se o sistema a recriar, religa o player nela."""
        before = s.video_frame.prepare_for_player()
        move()
        if s._started and s.video_frame.prepare_for_player() != before:
            self.reload_slot(s.idx, variant_id=s.variant_id, audio_id=s.audio_id)

    def _return_from_pip(self) -> None:
        if self._pip is None:
            return
        idx = self._pip_idx
        self.close_pip()
        self.select_slot(idx)
        self.pipReturned.emit()

    def _pip_toggle_play(self) -> None:
        self._play_or_pause(self.slots[self._pip_idx])

    def _pip_toggle_mute(self) -> None:
        if self._pip_idx != self._selected:  # muda por não ser a selecionada: passa o som para ela
            self._muted = False
            self.select_slot(self._pip_idx)
            return
        self._toggle_mute()

    def _sync_pip(self) -> None:
        self.pip_btn.setEnabled(self._pip is not None or self.selected_slot().occupied)
        self.pip_btn.set_state(
            active=self._pip is not None,
            tip="Trazer o vídeo de volta para o app (P)" if self._pip is not None
            else "Picture-in-picture: vídeo numa janela flutuante (P)")
        if self._pip is None:
            return
        s = self.slots[self._pip_idx]
        req = s.request
        title = (s.plan.title if s.plan else "") or (req and (req.title or req.channel or req.channel_slug)) or ""
        self._pip.set_state(paused=bool(s.player.paused or self._slot_is_ended(s)),
                            muted=bool(self._muted or self._pip_idx != self._selected), title=title)

    # -- carregar / fechar streams ---------------------------------------------
    def load_stream(self, request: StreamRequest, slot: int | None = None) -> int | None:
        """Toca `request` na tela selecionada (substituindo o que estiver nela).

        Se a mesma transmissão já estiver aberta em outra tela, apenas seleciona-a.
        """
        existing = self.find_slot_for_request(request)
        if existing is not None and slot is None:
            self.select_slot(existing)
            if self.slots[existing].status not in ("error", "ended"):
                return existing
            slot = existing                  # falhou ou terminou: abre de novo na mesma tela
        if slot is None:
            sel = self.slots[self._selected]
            slot = self._selected if (sel.occupied or not self.is_empty()) else (self.first_empty_slot() or 0)
        slot = max(0, min(MAX_SLOTS - 1, int(slot)))
        s = self.slots[slot]
        was_empty = not s.occupied
        had_streams = not self.is_empty()
        s.begin_resolve(request, initial=True)
        if was_empty and not had_streams:
            # primeira transmissão: vira a selecionada
            self._selected = slot
        self.video_area.relayout()
        QTimer.singleShot(0, self.video_area.relayout)
        self._update_empty_state()
        self._refresh_focus()
        self._apply_audio_routing()
        self._sync_controls()
        gen = s.generation
        self.loadStarted.emit(slot, request)
        self._run_resolve(slot, gen, request, None, None, initial=True, start_pos=0.0)
        return slot

    def add_to_multiview(self, request: StreamRequest) -> int | None:
        """Abre `request` em outra tela (até 4) sem substituir a tela selecionada."""
        existing = self.find_slot_for_request(request)
        if existing is not None:
            return self.load_stream(request)
        empty = self.first_empty_slot()
        if empty is None:
            self.toastRequested.emit("Máximo de 4 lives abertas. Feche uma tela para adicionar outra.")
            return None
        return self.load_stream(request, slot=empty)

    def _run_resolve(self, idx: int, gen: int, request: StreamRequest, variant_id, audio_id,
                     *, initial: bool, start_pos: float) -> None:
        adapter = self.adapter
        s = self.slots[idx]
        if not initial:
            s.set_status("resolving", "")

        def work() -> PlaybackPlan | AindaNaoComecou:
            try:
                return adapter.resolve(request, variant_id=variant_id, audio_id=audio_id)
            except AindaNaoComecou as espera:
                return espera

        def done(plan, g=gen, i=idx, init=initial, pos=start_pos, req=request, aid=audio_id) -> None:
            self._on_plan(i, g, req, plan, initial=init, start_pos=pos, audio_id=aid)

        def fail(message: str, _tb: str, g=gen, i=idx, init=initial, req=request) -> None:
            self._on_resolve_error(i, g, req, message, initial=init)

        run_async(work, on_done=done, on_error=fail)

    def _on_plan(self, idx: int, gen: int, request: StreamRequest, plan: PlaybackPlan, *,
                 initial: bool, start_pos: float, audio_id) -> None:
        s = self.slots[idx]
        if gen != s.generation or not s.occupied:
            for fecha in getattr(plan, "cleanup", None) or []:      # a tela fechou antes: ninguém mais faria isso
                try:
                    fecha()
                except Exception:  # noqa: BLE001
                    pass
            return
        if isinstance(plan, AindaNaoComecou) and initial:
            request.title = request.title or plan.titulo
            request.channel = request.channel or plan.canal
            s.aguarda(plan)
            self._relogio_espera.start()
            return
        if not isinstance(plan, PlaybackPlan) or not plan.url:
            self._on_resolve_error(idx, gen, request, "A plataforma não retornou um link de reprodução.", initial=initial)
            return
        # o plano diz a qualidade que vai tocar de fato; vazio = Automática
        s.variant_id = plan.selected_variant or None
        if initial:
            s.audio_id = plan.selected_audio or None
        elif audio_id is not None:
            s.audio_id = audio_id
        if plan.title and not request.title:
            request.title = plan.title
        # No YouTube o yt-dlp é quem confirma se o vídeo é uma live agora. A lista pode estar
        # velha (live que acabou de terminar, ou que começou depois do feed): reconcilia o
        # pedido com o plano real antes de abrir chat, registrar histórico ou checar a live.
        if request.platform == "youtube" and request.kind in ("live", "video"):
            request.kind = "live" if plan.is_live else "video"
            request.live = bool(plan.is_live)
        elif request.kind == "live":
            request.live = bool(plan.is_live)
        s.apply_plan(plan, initial=initial, start_pos=start_pos)
        self._apply_audio_routing()
        self._sync_quality_combo(s)
        self._sync_audio_combo(s)
        self._sync_controls()
        if initial:
            self._refresh_focus()
            self.streamStarted.emit(idx, request, plan)
        else:
            self.streamReloaded.emit(idx, plan)

    def _on_resolve_error(self, idx: int, gen: int, request: StreamRequest, message: str, *, initial: bool) -> None:
        s = self.slots[idx]
        if gen != s.generation:
            return
        msg = message or "Falha ao carregar a transmissão."
        if s.espera is not None and s.consultas_falhas < ESPERA_FALHAS:
            s.consultas_falhas += 1              # a internet pode ter caído: a espera continua
            s.consulta_em = time.time() + 60
            return
        s.espera = None
        if initial and request.kind == "live":
            # live indisponível (offline/removida): libera a tela e fecha o chat
            s.last_error = msg
            self.close_slot(idx, reason="offline", end_reason=msg)
            self.streamError.emit(idx, msg)
            return
        if initial:
            s.last_error = msg
            s.set_status("error", "")
            s._show_placeholder("Não foi possível carregar", msg, tone="error")
            self.streamError.emit(idx, msg)
        else:
            self.toastRequested.emit(f"Não foi possível ajustar a reprodução: {msg}")
            s.set_status("playing", "")
            self._sync_quality_combo(s)
            self._sync_audio_combo(s)
            self._sync_controls()

    def _anda_espera(self) -> None:
        """A cada segundo: atualiza a contagem e, na hora, pergunta se a live começou."""
        esperando = [s for s in self.slots if s.occupied and s.status == "waiting" and s.espera is not None]
        if not esperando:
            self._relogio_espera.stop()
            return
        for s in esperando:
            s.mostra_espera()
            if time.time() >= s.consulta_em:         # hora do relógio: vale também depois de suspender o computador
                s.consulta_em = math.inf
                self._run_resolve(s.idx, s.generation, s.request, None, None, initial=True, start_pos=0.0)

    def reload_slot(self, idx: int, *, variant_id: str | None, audio_id: str | None,
                    variant_changed: bool = False, audio_changed: bool = False) -> None:
        s = self.slots[idx]
        if not s.occupied or s.request is None or s.plan is None:
            return
        if s.status in ("error", "ended"):
            return
        keep_pos = 0.0
        if not s.plan.is_live:
            try:
                keep_pos = float(s.player.time_pos or 0.0)
            except Exception:  # noqa: BLE001
                keep_pos = 0.0
        s.generation += 1
        gen = s.generation
        want_variant = variant_id if variant_changed else s.variant_id
        want_audio = audio_id if audio_changed else s.audio_id
        self._run_resolve(idx, gen, s.request, want_variant, want_audio, initial=False, start_pos=keep_pos)

    def close_slot(self, idx: int, *, reason: str = "user", end_reason: str = "") -> None:
        """Fecha a tela (usuário, fim de live ou erro de live)."""
        if idx < 0 or idx >= MAX_SLOTS:
            return
        s = self.slots[idx]
        was_occupied = s.occupied
        req = s.watched_request
        watched = float(getattr(s, "_watched", 0.0) or 0.0)
        if idx == self._pip_idx:
            self.close_pip()
        s.reset()
        if was_occupied and req is not None:
            try:
                self.slotClosedByUser.emit(idx, req, watched)
            except Exception:  # noqa: BLE001
                pass
        if was_occupied and idx == self._selected:
            for j, other in enumerate(self.slots):
                if j != idx and other.occupied:
                    self._selected = j
                    break
        self.video_area.relayout()
        QTimer.singleShot(0, self.video_area.relayout)
        self._update_empty_state()
        self._refresh_focus()
        self._apply_audio_routing()
        self._sync_controls()
        if was_occupied:
            if reason in ("user", "layout"):
                self.slotClosed.emit(idx)
            else:
                self.streamEnded.emit(idx, end_reason or "A live terminou.")
                self.slotClosed.emit(idx)
            self.selectionChanged.emit(self._selected)

    def end_live_slot(self, idx: int, reason: str = "A live terminou.") -> None:
        if 0 <= idx < MAX_SLOTS and self.slots[idx].occupied:
            self.close_slot(idx, reason="ended", end_reason=reason)

    def close_all(self) -> None:
        self.close_pip()
        for s in self.slots:
            s.reset()
        self._selected = 0
        self.video_area.relayout()
        self._update_empty_state()
        self._sync_controls()

    def _sync_keep_awake(self) -> None:
        keep_awake.set_active(any(s.occupied and s.status == "playing" and not s.player.paused for s in self.slots))

    def _on_slot_status(self, idx: int, status: str) -> None:
        self._sync_keep_awake()
        if idx == self._pip_idx:
            self._sync_pip()
        if status == "ended" and 0 <= idx < MAX_SLOTS:
            self._on_slot_ended_tracked(self.slots[idx])
        if idx == self._selected:
            self._sync_controls()

    def _on_slot_stream_ended(self, idx: int, reason: str) -> None:
        self.end_live_slot(idx, reason)

    def _on_slot_error(self, idx: int, message: str) -> None:
        if idx == self._selected:
            self._sync_controls()
        self.streamError.emit(idx, message)

    def _toggle_layout_mode(self) -> None:
        self.video_area.set_mode("grid" if self.video_area.mode == "focus" else "focus")
        self._sync_layout_button()

    def _sync_layout_button(self) -> None:
        n = self.stream_count()
        self.layout_btn.setVisible(n >= 3)
        if n >= 3:
            focus = self.video_area.mode == "focus"
            self.layout_btn.set_state(
                icon_name="grid" if focus else "focus_layout", label="Grade" if focus else "Destaque",
                tip="Layout em grade" if focus else "Layout destaque (tela selecionada grande)")

    def set_chat_visible(self, visible: bool) -> None:
        self._chat_visible = bool(visible)
        self.chat_btn.set_state(active=self._chat_visible)

    def set_sidebar_visible(self, visible: bool) -> None:
        self.sidebar_btn.set_state(
            active=bool(visible),
            tip=("Ocultar a barra de canais (Ctrl+B)" if visible else "Mostrar a barra de canais (Ctrl+B)"),
        )

    def sync_native_video(self) -> None:
        """Recalcula o layout e reposiciona as janelas nativas do mpv (X11) na tela."""
        self.video_area.relayout()
        for s in self.slots:
            if s.occupied:
                try:
                    s.sync_layout()
                    s.video_frame.sync_native_children()
                except Exception:  # noqa: BLE001
                    pass

    def shutdown(self) -> None:
        self._relogio_espera.stop()
        self.close_pip()
        for s in self.slots:
            s.shutdown()
        keep_awake.set_active(False)

    # -- notificações internas dos slots ---------------------------------------
    def _on_slot_ended_tracked(self, s: StreamSlot) -> None:
        if s.plan is not None and not s.plan.is_live:
            self._on_slot_video_finished(s)

    def _on_slot_pause(self, s: StreamSlot) -> None:
        self._sync_keep_awake()
        if s.idx == self._pip_idx:
            self._sync_pip()
        if s.idx != self._selected:
            return
        self._sync_play_button()

    def _on_slot_volume(self, s: StreamSlot, volume: int) -> None:
        if s.idx != self._selected:
            return
        self._syncing = True
        try:
            self.volume_slider.setValue(int(volume))
        finally:
            self._syncing = False

    def _on_slot_mute(self, s: StreamSlot) -> None:
        if s.idx != self._selected:
            return
        self._sync_mute_button()

    def _on_slot_position(self, s: StreamSlot, pos: float, dur: float) -> None:
        self._track_watched(s, pos)
        if s.idx != self._selected:
            return
        plan = s.plan
        if plan is None or plan.is_live:
            return
        dur_i = int(dur) if dur and dur > 0 else 0
        if self.seek_slider.maximum() != dur_i:
            self.seek_slider.setRange(0, dur_i)
            self.seek_slider.setPageStep(max(1, dur_i // 20))
            self.seek_slider.setSingleStep(max(1, dur_i // 200))
        if not self._dragging:
            self.seek_slider.setValue(int(pos))
            self.time_label.setText(f"{format_duration(pos)} / {format_duration(dur)}")

    def _track_watched(self, s: StreamSlot, pos: float) -> None:
        """Acumula o tempo assistido de um slot (para o beacon de histórico do YouTube)."""
        try:
            pos = float(pos or 0.0)
        except (TypeError, ValueError):
            pos = 0.0
        if pos < 0:
            return
        prev = float(getattr(s, "_watch_pos", 0.0) or 0.0)
        delta = pos - prev
        # seek para frente/trás: só conta o trecho realmente tocado (limitado a 2 s por atualização)
        if 0 < delta <= 4.0:
            s._watched = float(getattr(s, "_watched", 0.0) or 0.0) + delta
        s._watch_pos = pos
        now = time.monotonic()
        last_emit = float(getattr(s, "_watch_emit", 0.0) or 0.0)
        watched = float(getattr(s, "_watched", 0.0) or 0.0)
        # emite a cada ~15 s (ou a cada 5 s assistidos quando o relógio de parede não avançou,
        # ex.: relógio congelado/simulado)
        if s.watched_request is not None and watched >= 5.0 and (
            (now - last_emit) >= 15.0 or (watched - float(getattr(s, "_watch_emit_at", 0.0) or 0.0)) >= 5.0
        ):
            s._watch_emit = now
            s._watch_emit_at = watched
            try:
                self.playbackProgress.emit(s.idx, s.watched_request, watched)
            except Exception:  # noqa: BLE001
                pass

    def _on_slot_video_finished(self, s: StreamSlot) -> None:
        """VOD chegou ao fim: avisa o workspace para encerrar o registro no histórico."""
        req = s.watched_request
        if req is None:
            return
        try:
            self.slotVideoFinished.emit(s.idx, req, float(getattr(s, "_watched", 0.0) or 0.0))
        except Exception:  # noqa: BLE001
            pass

    def _on_slot_duration(self, s: StreamSlot, dur: float) -> None:
        if s.idx != self._selected:
            return
        plan = s.plan
        if plan is None or plan.is_live or dur <= 0:
            return
        self.seek_slider.setRange(0, int(dur))
        self.time_label.setText(f"{format_duration(s.player.time_pos)} / {format_duration(dur)}")

    # -- sincronização da barra de controles ------------------------------------
    def _sync_controls(self) -> None:
        s = self.selected_slot()
        n = self.stream_count()
        active = bool(s.occupied and s.plan is not None and s.status not in ("error", "resolving"))
        self.play_btn.setEnabled(bool(s.occupied and s.plan is not None and s.status != "error"))
        self.close_btn.setEnabled(bool(s.occupied))
        is_video = bool(s.occupied and s.plan is not None and not s.plan.is_live)
        self.replay_btn.setVisible(is_video)
        self.replay_btn.setEnabled(bool(is_video and s._started and s.status not in ("error", "resolving", "loading")))
        self.mute_btn.setEnabled(self.play_btn.isEnabled())
        self.volume_slider.setEnabled(self.play_btn.isEnabled())
        self.quality_combo.setEnabled(self.play_btn.isEnabled() and self.quality_combo.count() > 1)
        self.speed_combo.setEnabled(self.play_btn.isEnabled())
        self.audio_combo.setEnabled(self.play_btn.isEnabled() and self.audio_combo.count() > 1)
        self.seek_slider.setEnabled(self.play_btn.isEnabled() and s.plan is not None and not s.plan.is_live)
        self._sync_play_button()
        self._sync_mute_button()
        self._sync_controls_labels()
        self._sync_info_label()
        self._sync_layout_button()
        self._syncing = True
        try:
            self.volume_slider.setValue(int(self._volume))
            rate = float(s.speed or 1.0)
            idx = min(range(len(SPEED_OPTIONS)), key=lambda i: abs(SPEED_OPTIONS[i] - rate))
            self.speed_combo.setCurrentIndex(idx)
        finally:
            self._syncing = False
        self._sync_quality_combo(s)
        self._sync_audio_combo(s)
        self._apply_audio_routing()
        self._sync_pip()

    def _sync_controls_labels(self) -> None:
        s = self.selected_slot()
        plan = s.plan
        live = bool(plan and plan.is_live)
        self.live_pill.setVisible(live and s.occupied)
        self.seek_slider.setVisible(not live)
        self.time_label.setVisible(not live)
        self.seek_slider.setMinimumWidth(90)
        if live:
            self.time_label.setText("AO VIVO")
        elif plan is None:
            self.time_label.setText("0:00 / 0:00")
            self.seek_slider.setRange(0, 0)

    def _sync_info_label(self) -> None:
        s = self.selected_slot()
        if not s.occupied or s.request is None:
            self.info_label.setText("")
            return
        req = s.request
        name = req.channel or req.channel_slug or req.title or ""
        extra = ""
        if req.kind == "live" and s.status in ("resolving", "loading"):
            extra = " · carregando…"
        elif s.status == "waiting":
            extra = " · aguardando começar"
        elif s.status == "error":
            extra = " · erro"
        self.info_label.setText(f"{name}{extra}")

    @staticmethod
    def _slot_is_ended(s: StreamSlot) -> bool:
        return bool(s.plan is not None and not s.plan.is_live
                    and (s.status == "ended" or s.player.eof))

    def _sync_play_button(self) -> None:
        s = self.selected_slot()
        ended = self._slot_is_ended(s)
        # No fim do vídeo o botão de play continua sendo play/pause; o botão
        # externo de "rever do início" é o único com o ícone de replay.
        # Enquanto carrega, o player fica pausado só à espera da imagem: não é uma pausa do usuário.
        paused = bool(s.plan is not None and s.status not in ("resolving", "loading")
                      and (s.player.paused or s.status == "paused"))
        if ended:
            self.play_btn.set_state(icon_name="play", label="Reproduzir", tip="Reproduzir do início (espaço)")
            self.play_btn.setEnabled(True)
            return
        self.play_btn.set_state(
            icon_name="play" if paused else "pause", label="Reproduzir" if paused else "Pausar",
            tip="Reproduzir a tela selecionada (espaço)" if paused else "Pausar a tela selecionada (espaço)")
        self.play_btn.setEnabled(bool(s.occupied and s.plan is not None and s.status != "error"))

    def _sync_mute_button(self) -> None:
        muted = bool(self._muted)
        self.mute_btn.set_state(
            icon_name="mute" if muted else "volume", label="Mudo" if muted else "Som", color="#ff8080" if muted else "",
            tip="Reativar som da tela selecionada (M)" if muted else "Silenciar a tela selecionada (M)")
        if self._pip is not None:
            self._sync_pip()

    def _sync_quality_combo(self, s: StreamSlot) -> None:
        plan = s.plan
        variants = list(plan.variants) if plan else []
        if s.idx != self._selected:
            return
        self._syncing = True
        try:
            self.quality_combo.clear()
            auto_label = "Auto" if any(v.id != "auto" for v in variants) else "Melhor"
            self.quality_combo.addItem(auto_label, None)
            for v in variants:
                self.quality_combo.addItem(v.label, v.id)
            sel = 0
            if s.variant_id:
                for i in range(1, self.quality_combo.count()):
                    if self.quality_combo.itemData(i) == s.variant_id:
                        sel = i
                        break
            self.quality_combo.setCurrentIndex(sel)
        finally:
            self._syncing = False
        self.quality_combo.setEnabled(bool(s.occupied and plan is not None and self.quality_combo.count() > 1 and s.status not in ("error",)))

    def _sync_audio_combo(self, s: StreamSlot) -> None:
        plan = s.plan
        tracks = list(plan.audio_tracks) if plan else []
        if s.idx != self._selected:
            return
        self._syncing = True
        try:
            self.audio_combo.clear()
            for tr in tracks:
                self.audio_combo.addItem(tr.label, tr.id)
            if tracks:
                sel = 0
                wanted = s.audio_id or (plan.selected_audio if plan else "") or ""
                if wanted:
                    for i in range(self.audio_combo.count()):
                        if self.audio_combo.itemData(i) == wanted:
                            sel = i
                            break
                self.audio_combo.setCurrentIndex(sel)
        finally:
            self._syncing = False
        self.audio_combo.setVisible(len(tracks) > 1)
        self.audio_combo.setEnabled(bool(self.audio_combo.count() > 1 and s.occupied and plan is not None))

    # -- ações da barra de controles -------------------------------------------
    def _close_selected(self) -> None:
        if self.selected_slot().occupied:
            self.close_slot(self._selected)

    def _toggle_play(self) -> None:
        self._play_or_pause(self.selected_slot())

    def _play_or_pause(self, s: StreamSlot) -> None:
        if not s.occupied or not s._started:
            return
        if self._slot_is_ended(s):
            s.replay()
            self._sync_controls()
            return
        s.player.toggle_pause()

    def _replay_selected(self) -> None:
        s = self.selected_slot()
        if not s.occupied or not s._started or s.plan is None or s.plan.is_live:
            return
        s.replay()
        self._sync_controls()

    def _toggle_mute(self) -> None:
        s = self.selected_slot()
        if not s.occupied or not s._started:
            return
        self._muted = not self._muted
        self._apply_audio_routing()
        self._sync_mute_button()

    def _on_volume_slider(self, value: int) -> None:
        if self._syncing:
            return
        self._volume = int(value)
        if self._volume > 0 and self._muted:
            self._muted = False
        self._apply_audio_routing()
        self._sync_mute_button()

    def _on_seek_pressed(self) -> None:
        self._dragging = True

    def _on_seek_moved(self, value: int) -> None:
        if self._dragging:
            s = self.selected_slot()
            self.time_label.setText(f"{format_duration(value)} / {format_duration(s.player.duration)}")

    def _on_seek_released(self) -> None:
        self._dragging = False
        s = self.selected_slot()
        if s.occupied and s._started:
            self.seek_slot(s, float(self.seek_slider.value()))

    def _on_quality_changed(self, index: int) -> None:
        if self._syncing or index < 0:
            return
        s = self.selected_slot()
        if not s.occupied or s.plan is None:
            return
        new_id = self.quality_combo.itemData(index)
        if new_id == s.variant_id:
            return
        self.reload_slot(s.idx, variant_id=new_id, audio_id=s.audio_id, variant_changed=True)

    def _on_speed_changed(self, index: int) -> None:
        if self._syncing or index < 0:
            return
        rate = self.speed_combo.itemData(index)
        try:
            rate = float(rate)
        except (TypeError, ValueError):
            return
        s = self.selected_slot()
        s.speed = rate
        if s.occupied and s._started:
            s.player.set_speed(rate)

    def _on_audio_changed(self, index: int) -> None:
        if self._syncing or index < 0:
            return
        s = self.selected_slot()
        if not s.occupied or s.plan is None:
            return
        new_id = self.audio_combo.itemData(index)
        if new_id == s.audio_id:
            return
        self.reload_slot(s.idx, variant_id=s.variant_id, audio_id=new_id, audio_changed=True)

    # -- teclado ---------------------------------------------------------------
    def handle_key(self, key: int, modifiers=None) -> bool:
        """Atalhos do player (chamado pelo MainWindow quando não há campo de texto focado)."""
        mods = modifiers if modifiers is not None else Qt.NoModifier
        shift = bool(mods & Qt.ShiftModifier)
        # 1..4 (e Shift+1..4 → !@#$ em teclados US/ABNT2): seleciona a n-ésima tela aberta
        digit_map = {
            Qt.Key_1: 0, Qt.Key_Exclam: 0, Qt.Key_2: 1, Qt.Key_At: 1,
            Qt.Key_3: 2, Qt.Key_NumberSign: 2, Qt.Key_4: 3, Qt.Key_Dollar: 3,
        }
        if key in digit_map:
            pos = digit_map[key]
            used = self.occupied_slots()
            if pos < len(used):
                self.select_slot(used[pos])
            return True
        if key == Qt.Key_Space:
            self._toggle_play()
            return True
        if key == Qt.Key_R:
            self._replay_selected()
            return True
        if key == Qt.Key_M:
            self._toggle_mute()
            return True
        if key == Qt.Key_F:
            self.fullscreenRequested.emit()
            return True
        if key == Qt.Key_P:
            self.toggle_pip()
            return True
        if key == Qt.Key_C:
            self.chatToggleRequested.emit()
            return True
        if key == Qt.Key_N:
            self.statsRequested.emit()
            return True
        if key == Qt.Key_Left:
            self._seek_relative(-10.0)
            return True
        if key == Qt.Key_Right:
            self._seek_relative(10.0)
            return True
        if key == Qt.Key_Up:
            self._change_volume(5)
            return True
        if key == Qt.Key_Down:
            self._change_volume(-5)
            return True
        return False

    def _seek_relative(self, delta: float) -> None:
        s = self.selected_slot()
        if not s.occupied or not s._started or s.plan is None or s.plan.is_live:
            return
        self.seek_slot(s, float(s.player.time_pos or 0.0) + delta)

    @staticmethod
    def seek_slot(s: StreamSlot, target: float) -> None:
        """Vai para `target` sem passar de 1 s antes do fim: além disso o mpv congela no último
        quadro sem avisar que o vídeo terminou."""
        dur = float(s.player.duration or 0.0)
        target = max(0.0, min(dur - 1.0, target) if dur else target)
        if s.status == "ended":
            s.replay(target)
        else:
            s.player.seek(target)

    def _change_volume(self, delta: int) -> None:
        s = self.selected_slot()
        if not s.occupied or not s._started:
            return
        self._volume = max(0, min(100, int(self._volume) + int(delta)))
        self._muted = False
        self._apply_audio_routing()
        self._syncing = True
        try:
            self.volume_slider.setValue(self._volume)
        finally:
            self._syncing = False
        self._sync_mute_button()

    def set_fullscreen_state(self, on: bool) -> None:
        self.fullscreen_btn.set_state(
            icon_name="fullscreen_exit" if on else "fullscreen", label="Sair" if on else "Tela cheia",
            tip="Sair da tela cheia (Esc / F)" if on else "Tela cheia (F / Esc para sair)")

    # -- auto-hide da barra de controles ----------------------------------------
    def _toggle_autohide(self) -> None:
        self.set_autohide(not self._autohide_enabled)

    def set_autohide(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._autohide_enabled and self.autohide_btn.isChecked() == enabled:
            self._apply_autohide()
            return
        self._autohide_enabled = enabled
        settings = config.load_settings()
        settings["controls_autohide"] = enabled
        config.save_settings(settings)
        self._apply_autohide()

    def autohide_enabled(self) -> bool:
        return self._autohide_enabled

    def _apply_autohide(self) -> None:
        on = self._autohide_enabled
        self.autohide_btn.setChecked(on)
        self.autohide_btn.set_state(
            active=on,
            tip="Auto-ocultar a barra: ativado (mova o mouse para mostrar)"
            if on else "Auto-ocultar esta barra",
        )
        self._autohide_idle_ms = 0
        self._last_cursor = None
        if on and not self._empty:
            self._set_bar_visible(True)
            self._autohide_timer.start()
        else:
            self._autohide_timer.stop()
            self._set_bar_visible(True)

    def _set_bar_visible(self, visible: bool) -> None:
        if self._bar_shown != visible:
            self._bar_shown = visible
            self.bar.setVisible(visible)

    def _on_autohide_tick(self) -> None:
        from PySide6.QtGui import QCursor

        try:
            local = self.mapFromGlobal(QCursor.pos())
        except Exception:  # noqa: BLE001
            return
        self._autohide_step(local)

    def _autohide_step(self, local: QPoint) -> None:
        """Decide mostrar/ocultar a barra a partir da posição local do cursor."""
        if not self._autohide_enabled or self._empty:
            self._autohide_timer.stop()
            self._set_bar_visible(True)
            return
        inside = self.rect().contains(local)
        moved = self._last_cursor is None or (local - self._last_cursor).manhattanLength() > 2
        self._last_cursor = local
        over_bar = self._bar_shown and self.bar.geometry().contains(local)
        # Também revela ao aproximar do rodapé (faixa de 64px acima da barra).
        near_bottom = inside and local.y() >= self.height() - (self.bar.height() + 64)
        if inside and (moved or over_bar or near_bottom):
            self._autohide_idle_ms = 0
            self._set_bar_visible(True)
        else:
            self._autohide_idle_ms += self._autohide_timer.interval()
            if self._autohide_idle_ms >= 2500:
                self._set_bar_visible(False)
