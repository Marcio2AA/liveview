"""Reprodutor de vídeo: mpv embutido via X11 (--wid) + Jackson IPC, com controles Qt.

Por que mpv? Testes ao vivo (20/12/2026) mostraram que o QtMultimedia não
renderiza o HLS ao vivo do Kick (recebe BufferedMedia mas 0 frames), enquanto o
mpv com `--vo=gpu --gpu-context=x11egl --wid=<id>` reproduz live e VOD.

Observações importantes:
- O mpv é iniciado com WAYLAND_DISPLAY/WAYLAND_SOCKET removidos (o --wid precisa
  de uma janela X11; o app roda com QT_QPA_PLATFORM=xcb).
- A janela de vídeo é um QFrame nativo; o mpv desenha dentro dela.
- URLs de reprodução são credenciais assinadas: nunca são gravadas em log.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .libmpv_backend import MPV_CACHE_OPTIONS
from .util import format_duration
from .video import VideoFrame, create_mpv_controller


class MpvController(QObject):
    """Controla um processo mpv via IPC (Unix socket) e expõe o estado por sinais Qt."""

    positionChanged = Signal(float, float)   # tempo atual, duração
    durationChanged = Signal(float)
    pauseChanged = Signal(bool)
    volumeChanged = Signal(int)
    muteChanged = Signal(bool)
    seekableChanged = Signal(bool)
    speedChanged = Signal(float)
    tracksChanged = Signal()                 # lista de faixas (áudio/vídeo) mudou
    fileLoaded = Signal()
    endOfFile = Signal()
    errorOccurred = Signal(str)              # falha de reprodução (end-file error)
    processDied = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._proc: subprocess.Popen | None = None
        self._sock: socket.socket | None = None
        self._reader: threading.Thread | None = None
        self._send_lock = threading.Lock()
        self._waiters: dict[int, tuple[str, threading.Event, dict]] = {}
        self._waiters_lock = threading.Lock()
        self._req_id = 0
        self._connected = False
        self._stopping = False
        self._wid = 0
        self._tmpdir = ""
        self._sock_path = ""
        self._log_path = ""
        self._pending_start_reset = False
        self._audio_url = ""
        self._cfg = ("Mozilla/5.0", "", ())   # user_agent, referrer, headers
        self._aid = None
        self.audio_tracks: list[dict] = []     # [{id, lang, title, external}]
        # estado observado (atualizado pela thread leitora)
        self.time_pos = 0.0
        self.duration = 0.0
        self.paused = False
        self.volume = 100
        self.mute = False
        self.seekable = False
        self.speed = 1.0
        self.eof = False
        self.has_media = False
        self.width = 0
        self.height = 0
        self._observing = False

    # -- ciclo de vida -----------------------------------------------------
    @staticmethod
    def find_mpv() -> str:
        custom = os.environ.get("LIVEVIEW_MPV", "").strip()
        if custom:
            return custom
        for name in ("mpv", "mpv-bundle", "/usr/bin/mpv", "/usr/local/bin/mpv"):
            found = shutil.which(name) if os.sep not in name else (name if os.path.exists(name) else None)
            if found:
                return found
        return ""

    def is_running(self) -> bool:
        return bool(self._connected and self._proc is not None and self._proc.poll() is None)

    def start(self, wid: int, *, user_agent: str = "Mozilla/5.0", referrer: str = "",
              headers: dict[str, str] | None = None, so_audio: bool = False) -> None:
        """Inicia o mpv embutido na janela X11 `wid`. Lança RuntimeError se falhar.

        O mpv é iniciado sem nenhuma interação própria: sem menu de contexto no
        botão direito, sem atalhos de teclado/mouse e sem OSC. Todo o controle
        (play/pause, volume, qualidade, velocidade) é feito pela UI do LiveView.
        Com `so_audio` (YouTube Music) não há janela nem imagem, e o `wid` é ignorado.
        """
        wid = 0 if so_audio else wid
        cfg = (user_agent or "Mozilla/5.0", referrer or "", tuple(sorted((headers or {}).items())))
        if self.is_running() and self._wid == int(wid) and self._cfg == cfg:
            self._ensure_observing()
            return
        self.shutdown()
        self._stopping = False
        self._wid = int(wid)
        self._cfg = cfg
        if not self._wid and not so_audio:
            raise RuntimeError("Janela de vídeo ainda não está pronta.")

        mpv_bin = self.find_mpv()
        if not mpv_bin:
            raise RuntimeError(
                "mpv não encontrado. Instale o mpv (ex.: sudo apt install mpv) ou defina LIVEVIEW_MPV=/caminho/do/mpv."
            )

        self._tmpdir = tempfile.mkdtemp(prefix="kv-")
        self._sock_path = os.path.join(self._tmpdir, "mpv.sock")
        self._log_path = os.path.join(self._tmpdir, "mpv.log")

        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "WAYLAND_SOCKET")}
        env["XDG_SESSION_TYPE"] = "x11"
        if not env.get("DISPLAY") and not so_audio:
            raise RuntimeError("DISPLAY não definido: o player embutido precisa de uma sessão X11/XWayland.")

        ua, referrer, hdr_items = cfg
        args = [
            mpv_bin,
            "--no-config",
            "--no-terminal",
            "--idle=yes",
            "--keep-open=yes",
            *(("--force-window=no", "--vid=no", "--audio-display=no") if so_audio else (
                "--force-window=yes", "--vo=gpu", "--gpu-context=x11egl", "--hwdec=auto-safe", f"--wid={self._wid}")),
            f"--input-ipc-server={self._sock_path}",
            f"--log-file={self._log_path}",
            "--msg-level=all=warn",
            f"--user-agent={ua}",
            "--network-timeout=20",
            *(f"--{name}={value}" for name, value in MPV_CACHE_OPTIONS.items()),
            # Nada de UI própria do mpv: somente a UI do LiveView controla a live.
            "--load-context-menu=no",
            "--input-default-bindings=no",
            "--input-builtin-bindings=no",
            "--input-builtin-drag-and-drop=no",
            "--input-vo-keyboard=no",
            "--osc=no",
            "--osd-level=0",
            "--title=LiveView",
        ]
        if referrer:
            args.append(f"--referrer={referrer}")
        if hdr_items:
            fields = ",".join(f"{k}: {v}" for k, v in hdr_items)
            args.append(f"--http-header-fields={fields}")
        try:
            self._proc = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                close_fds=True,
            )
        except OSError as exc:
            raise RuntimeError(f"Não foi possível iniciar o mpv: {exc}") from exc

        # O socket IPC leva alguns instantes para aparecer.
        sock = None
        last_err: Exception | None = None
        deadline = time.monotonic() + 12.0
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError("O mpv encerrou logo após iniciar (veja se há outro player/conflito de driver de vídeo).")
            try:
                s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                s.settimeout(3.0)
                s.connect(self._sock_path)
                sock = s
                break
            except OSError as exc:
                last_err = exc
                try:
                    s.close()
                except Exception:  # noqa: BLE001
                    pass
                time.sleep(0.08)
        if sock is None:
            self.shutdown()
            raise RuntimeError(f"Não foi possível conectar ao mpv ({last_err}).")

        sock.settimeout(None)
        self._sock = sock
        self._connected = True
        self._observing = False
        self.has_media = False
        self.eof = False
        self.time_pos = 0.0
        self.duration = 0.0
        self._reader = threading.Thread(target=self._reader_loop, name="liveview-mpv-ipc", daemon=True)
        self._reader.start()
        self._ensure_observing()

    def shutdown(self) -> None:
        self._stopping = True
        sock = self._sock
        proc = self._proc
        if sock is not None:
            # antes de marcar como desconectado: _send_raw não envia nada depois disso, e sem o
            # "quit" o mpv só saía à força, travando a interface por 1,5 s
            try:
                self._send_raw(["quit"], fire_and_forget=True)
            except Exception:  # noqa: BLE001
                pass
        self._connected = False
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self._sock = None
        with self._waiters_lock:
            for _rid, (_n, ev, _b) in list(self._waiters.items()):
                ev.set()
            self._waiters.clear()
        reader = self._reader
        if reader is not None and reader.is_alive() and reader is not threading.current_thread():
            reader.join(timeout=1.5)
        self._reader = None
        if proc is not None:
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:  # noqa: BLE001
                    try:
                        proc.kill()
                    except Exception:  # noqa: BLE001
                        pass
        self._proc = None
        self._observing = False
        if self._tmpdir:
            shutil.rmtree(self._tmpdir, ignore_errors=True)
        self._tmpdir = ""
        self._sock_path = ""
        self._log_path = ""

    # -- envio de comandos -------------------------------------------------
    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _send_raw(self, payload, *, fire_and_forget: bool = False, waiter=None) -> int:
        sock = self._sock
        if sock is None or not self._connected:
            if not fire_and_forget:
                raise RuntimeError("Player não está pronto.")
            return 0
        rid = self._next_id()
        if waiter is not None:
            with self._waiters_lock:
                self._waiters[rid] = waiter
        obj = payload if isinstance(payload, dict) else {"command": list(payload)}
        obj["request_id"] = rid
        line = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        try:
            with self._send_lock:
                sock.sendall(line)
        except OSError as exc:
            if waiter is not None:
                with self._waiters_lock:
                    self._waiters.pop(rid, None)
            if not fire_and_forget:
                raise RuntimeError(f"Falha ao enviar comando ao player: {exc}") from exc
        return rid

    def get_properties(self, names: list[str], timeout: float = 0.45) -> dict:
        """Consulta propriedades do mpv via IPC (usado pelo pop-up de estatísticas)."""
        if not self._connected or self._sock is None:
            return {}
        pending: list[tuple[str, int, threading.Event, dict]] = []
        for name in names:
            ev = threading.Event()
            box: dict = {}
            try:
                rid = self._send_raw({"command": ["get_property", name]}, waiter=(name, ev, box))
            except RuntimeError:
                continue
            pending.append((name, rid, ev, box))
        deadline = time.monotonic() + max(0.05, float(timeout))
        out: dict = {}
        for name, rid, ev, box in pending:
            remain = max(0.0, deadline - time.monotonic())
            if ev.wait(remain):
                out[name] = box.get(name)
            else:
                out[name] = None
                with self._waiters_lock:
                    self._waiters.pop(rid, None)
        return out

    def command(self, *args) -> None:
        try:
            self._send_raw(list(args))
        except RuntimeError:
            pass

    def set_property(self, name: str, value) -> None:
        self.command("set_property", name, value)

    def _ensure_observing(self) -> None:
        if self._observing or not self._connected:
            return
        self._observing = True
        for pid, prop in (
            (1, "time-pos"), (2, "duration"), (3, "pause"), (4, "volume"),
            (5, "mute"), (6, "seekable"), (7, "eof-reached"), (8, "width"), (9, "height"),
            (10, "speed"), (11, "track-list"),
        ):
            try:
                self._send_raw({"command": ["observe_property", pid, prop]})
            except RuntimeError:
                pass

    # -- thread leitora do IPC ---------------------------------------------
    def _reader_loop(self) -> None:
        sock = self._sock
        buf = b""
        try:
            while True:
                try:
                    chunk = sock.recv(65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line.decode("utf-8", "replace"))
                    except ValueError:
                        continue
                    if isinstance(msg, dict):
                        self._handle_message(msg)
        finally:
            was_connected = self._connected
            self._connected = False
            if was_connected and not self._stopping:
                try:
                    self.processDied.emit()
                except RuntimeError:
                    pass

    def _handle_message(self, msg: dict) -> None:
        event = msg.get("event")
        if event is None and "request_id" in msg:
            rid = msg.get("request_id")
            try:
                rid_i = int(rid)
            except (TypeError, ValueError):
                rid_i = -1
            with self._waiters_lock:
                waiter = self._waiters.pop(rid_i, None)
            if waiter is not None:
                name, ev, box = waiter
                if "error" in msg and msg.get("error") not in (None, "success"):
                    box[name] = None
                else:
                    box[name] = msg.get("data")
                ev.set()
            return
        if event == "property-change":
            name = msg.get("name")
            data = msg.get("data")
            try:
                if name == "time-pos":
                    self.time_pos = float(data) if data is not None else 0.0
                    self.positionChanged.emit(self.time_pos, self.duration)
                elif name == "duration":
                    self.duration = float(data) if data is not None else 0.0
                    self.durationChanged.emit(self.duration)
                    self.positionChanged.emit(self.time_pos, self.duration)
                elif name == "pause":
                    self.paused = bool(data)
                    self.pauseChanged.emit(self.paused)
                elif name == "volume":
                    self.volume = int(round(float(data))) if data is not None else 100
                    self.volumeChanged.emit(self.volume)
                elif name == "mute":
                    self.mute = bool(data)
                    self.muteChanged.emit(self.mute)
                elif name == "seekable":
                    self.seekable = bool(data)
                    self.seekableChanged.emit(self.seekable)
                elif name == "eof-reached":
                    self.eof = bool(data)
                    if self.eof:
                        self.endOfFile.emit()
                elif name == "width":
                    self.width = int(data or 0)
                elif name == "height":
                    self.height = int(data or 0)
                elif name == "speed":
                    self.speed = float(data) if data else 1.0
                    self.speedChanged.emit(self.speed)
                    return
                elif name == "track-list":
                    self._update_tracks(data if isinstance(data, list) else [])
                    return
                elif name == "aid":
                    self._aid = data
                    return
            except Exception:  # noqa: BLE001
                pass
            return
        if event == "file-loaded":
            self.has_media = True
            self.eof = False
            if self._pending_start_reset:
                self._pending_start_reset = False
                try:
                    self._send_raw({"command": ["set_property", "start", "none"]})
                except RuntimeError:
                    pass
            try:
                self.fileLoaded.emit()
            except RuntimeError:
                pass
            return
        if event == "end-file":
            reason = msg.get("reason") or ""
            err = msg.get("file_error") or msg.get("error") or ""
            if reason == "error":
                self.has_media = False
                detail = str(err) if err else "falha desconhecida"
                try:
                    self.errorOccurred.emit(self._friendly_mpv_error(detail))
                except RuntimeError:
                    pass
            elif reason in ("eof", "stop"):
                self.has_media = False
            return

    def _update_tracks(self, tracks: list) -> None:
        audio: list[dict] = []
        selected = None
        for tr in tracks:
            if not isinstance(tr, dict):
                continue
            if tr.get("type") == "audio":
                tid = tr.get("id")
                audio.append({
                    "id": tid,
                    "lang": tr.get("lang") or "",
                    "title": tr.get("title") or "",
                    "external": bool(tr.get("external")),
                    "selected": bool(tr.get("selected")),
                    "external_filename": tr.get("external-filename") or "",
                })
                if tr.get("selected"):
                    selected = tid
        self.audio_tracks = audio
        self._aid = selected
        try:
            self.tracksChanged.emit()
        except RuntimeError:
            pass

    @staticmethod
    def _friendly_mpv_error(detail: str) -> str:
        low = detail.lower()
        if "loading failed" in low or "failed to open" in low or "unrecognized file format" in low:
            return "Não foi possível carregar o vídeo (o link de reprodução pode ter expirado). Tente atualizar."
        if "403" in low:
            return "O servidor recusou a reprodução (HTTP 403). Atualize para gerar um novo link."
        if "404" in low:
            return "Transmissão não encontrada (HTTP 404). Ela pode ter sido encerrada."
        if "timeout" in low or "timed out" in low:
            return "Tempo esgotado ao carregar o vídeo. Verifique sua conexão e tente novamente."
        return f"Falha ao reproduzir o vídeo ({detail})."

    # -- comandos públicos -------------------------------------------------
    def load(self, url: str, *, start: float = 0.0, pause: bool = False, audio_url: str = "") -> None:
        """Carrega uma URL no mpv, opcionalmente começando em `start` segundos.

        `audio_url` (opcional) adiciona uma faixa de áudio externa — usado para
        vídeos do YouTube servidos em DASH (vídeo e áudio separados, inclusive
        as várias faixas de áudio/dublagens).
        """
        self.eof = False
        self.has_media = False
        self._audio_url = audio_url or ""
        if not url:
            raise RuntimeError("URL de reprodução vazia.")
        self._pending_start_reset = bool(start and start > 0.5)
        if start and start > 0.5:
            self.set_property("start", f"{start:.3f}")
        else:
            self.set_property("start", "none")
        if pause:
            self.set_property("pause", True)
        else:
            self.set_property("pause", False)
        try:
            self.set_property("audio-files", [self._audio_url] if self._audio_url else [])
        except RuntimeError:
            pass
        self.command("loadfile", url, "replace")

    def stop(self) -> None:
        self.has_media = False
        self.eof = False
        self.time_pos = 0.0
        self.duration = 0.0
        self.audio_tracks = []
        try:
            self.set_property("audio-files", [])
        except RuntimeError:
            pass
        self.command("stop")

    def set_speed(self, rate: float) -> None:
        r = max(0.25, min(4.0, float(rate)))
        self.speed = r
        self.set_property("speed", r)

    def select_audio_track(self, track_id) -> None:
        """Seleciona uma faixa de áudio pelo id do mpv (ex.: 1, 2, 'auto', 'no')."""
        self._aid = track_id
        self.set_property("aid", track_id)

    def toggle_pause(self) -> None:
        if not self._connected:
            return
        if self.eof and self.duration > 0:
            self.command("seek", 0, "absolute")
            self.eof = False
            self.set_property("pause", False)
            return
        self.set_property("pause", not self.paused)

    def replay(self) -> None:
        """Volta ao início e retoma a reprodução (usado após o fim de vídeos/VODs/Shorts)."""
        if not self._connected:
            return
        self.eof = False
        self.has_media = True
        self.time_pos = 0.0
        self.command("seek", 0, "absolute")
        self.set_property("pause", False)

    def set_pause(self, paused: bool) -> None:
        self.set_property("pause", bool(paused))

    def set_volume(self, volume: int) -> None:
        v = max(0, min(100, int(volume)))
        self.volume = v
        self.set_property("volume", v)

    def set_mute(self, muted: bool) -> None:
        self.mute = bool(muted)
        self.set_property("mute", bool(muted))

    def toggle_mute(self) -> None:
        self.set_mute(not self.mute)

    def seek(self, seconds: float) -> None:
        self.time_pos = max(0.0, float(seconds))
        self.command("seek", f"{self.time_pos:.3f}", "absolute")

    def seek_relative(self, delta: float) -> None:
        if self.duration > 0:
            target = max(0.0, min(self.duration, self.time_pos + delta))
            self.seek(target)


class PlayerWidget(QWidget):
    """Vídeo embutido + barra de controles (play/pause, volume, seek, qualidade, tela cheia)."""

    fullscreenRequested = Signal()
    qualityChanged = Signal(object)  # dict da variante ou None (Auto)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.player = create_mpv_controller(self)
        self._started = False
        self._is_live = False
        self._loaded_once = False
        self._variants: list[dict] = []
        self._preferred_quality: str | None = None
        self._dragging = False
        self._updating_combo = False
        self._current_title = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # -- área de vídeo + placeholder ----------------------------------
        self.video_container = QFrame()
        self.video_container.setObjectName("playerFrame")
        self.video_container.setMinimumHeight(240)
        self.video_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        vc_lay = QVBoxLayout(self.video_container)
        vc_lay.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(self.video_container)
        self.stack.setStyleSheet("background: #000000;")
        vc_lay.addWidget(self.stack)

        # página 0: janela nativa onde o mpv desenha
        self.video_page = QWidget()
        vp_lay = QVBoxLayout(self.video_page)
        vp_lay.setContentsMargins(0, 0, 0, 0)
        self.video_frame = VideoFrame(self.video_page)
        self.video_frame.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        vp_lay.addWidget(self.video_frame)
        self.stack.addWidget(self.video_page)

        # página 1: placeholder (carregando / erro / instrução)
        self.placeholder_page = QWidget()
        self.placeholder_page.setObjectName("placeholder")
        self.placeholder_page.setAttribute(Qt.WA_StyledBackground, True)
        ph_lay = QVBoxLayout(self.placeholder_page)
        ph_lay.setContentsMargins(24, 24, 24, 24)
        self.placeholder_icon = QLabel()
        self.placeholder_icon.setAlignment(Qt.AlignCenter)
        self.placeholder_icon.setPixmap(icon("tv", "#3d4859", 46).pixmap(46, 46))
        ph_lay.addWidget(self.placeholder_icon)
        self.placeholder_title = QLabel()
        self.placeholder_title.setAlignment(Qt.AlignCenter)
        self.placeholder_title.setWordWrap(True)
        self.placeholder_title.setStyleSheet("font-size: 15px; font-weight: 700; color: #adadb8;")
        ph_lay.addWidget(self.placeholder_title)
        self.placeholder_sub = QLabel()
        self.placeholder_sub.setAlignment(Qt.AlignCenter)
        self.placeholder_sub.setWordWrap(True)
        self.placeholder_sub.setObjectName("muted")
        ph_lay.addWidget(self.placeholder_sub)
        self.stack.addWidget(self.placeholder_page)
        root.addWidget(self.video_container, 1)

        # -- barra de controles -------------------------------------------
        self.bar = QFrame()
        self.bar.setObjectName("playerBar")
        self.bar.setAttribute(Qt.WA_StyledBackground, True)
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(10, 7, 10, 7)
        bar.setSpacing(8)

        self.play_btn = self._icon_button("play", "Reproduzir/Pausar (espaço)")
        self.play_btn.clicked.connect(self._toggle_play)
        bar.addWidget(self.play_btn)

        self.mute_btn = self._icon_button("volume", "Silenciar (M)")
        self.mute_btn.clicked.connect(self.player.toggle_mute)
        bar.addWidget(self.mute_btn)

        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(100)
        self.volume_slider.setFixedWidth(90)
        self.volume_slider.setToolTip("Volume")
        self.volume_slider.valueChanged.connect(self._on_volume_slider)
        bar.addWidget(self.volume_slider)

        self.live_pill = QLabel("● AO VIVO")
        self.live_pill.setObjectName("livePill")
        self.live_pill.setAlignment(Qt.AlignCenter)
        bar.addWidget(self.live_pill)

        self.time_label = QLabel("0:00 / 0:00")
        self.time_label.setObjectName("mutedSmall")
        self.time_label.setMinimumWidth(98)
        bar.addWidget(self.time_label)

        self.seek_slider = QSlider(Qt.Horizontal)
        self.seek_slider.setRange(0, 0)
        self.seek_slider.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.seek_slider.setMinimumWidth(120)
        self.seek_slider.sliderPressed.connect(self._on_seek_pressed)
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)
        bar.addWidget(self.seek_slider, 1)

        self.quality_combo = QComboBox()
        self.quality_combo.setFixedWidth(112)
        self.quality_combo.setToolTip("Qualidade do vídeo")
        self.quality_combo.addItem("Auto", None)
        self.quality_combo.currentIndexChanged.connect(self._on_quality_changed)
        bar.addWidget(self.quality_combo)

        self.fullscreen_btn = self._icon_button("fullscreen", "Tela cheia (F / Esc para sair)")
        self.fullscreen_btn.clicked.connect(self.fullscreenRequested.emit)
        bar.addWidget(self.fullscreen_btn)

        root.addWidget(self.bar)

        # -- sinais do mpv ------------------------------------------------
        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.pauseChanged.connect(self._on_pause)
        self.player.volumeChanged.connect(self._on_volume)
        self.player.muteChanged.connect(self._on_mute)
        self.player.fileLoaded.connect(self._on_file_loaded)
        self.player.errorOccurred.connect(self._on_player_error)
        self.player.processDied.connect(self._on_process_died)

        self._set_controls_enabled(False)
        self.show_placeholder(
            "Selecione uma transmissão",
            "Escolha uma live na página Explorar, Seguindo ou pela busca para começar a assistir.",
            "tv",
        )

    def _icon_button(self, name: str, tip: str):
        from PySide6.QtWidgets import QPushButton

        btn = QPushButton()
        btn.setObjectName("iconBtn")
        btn.setIcon(icon(name, "#efeff1", 20))
        btn.setIconSize(self._icon_size())
        btn.setFixedSize(34, 34)
        btn.setToolTip(tip)
        btn.setCursor(Qt.PointingHandCursor)
        return btn

    @staticmethod
    def _icon_size():
        from PySide6.QtCore import QSize

        return QSize(20, 20)

    def _set_controls_enabled(self, enabled: bool) -> None:
        self.play_btn.setEnabled(enabled)
        self.mute_btn.setEnabled(enabled)
        self.volume_slider.setEnabled(enabled)
        self.seek_slider.setEnabled(enabled)
        self.quality_combo.setEnabled(enabled)

    # -- placeholder -------------------------------------------------------
    def show_placeholder(self, title: str, subtitle: str = "", icon_name: str = "tv", tone: str = "normal") -> None:
        self.placeholder_title.setText(title)
        self.placeholder_title.setStyleSheet(
            "font-size: 15px; font-weight: 700; color: "
            + ("#ff8080" if tone == "error" else "#adadb8") + ";"
        )
        self.placeholder_sub.setText(subtitle)
        self.placeholder_sub.setVisible(bool(subtitle))
        color = "#ff8080" if tone == "error" else "#3d4859"
        self.placeholder_icon.setPixmap(icon(icon_name, color, 46).pixmap(46, 46))
        self.stack.setCurrentWidget(self.placeholder_page)

    def _show_video(self) -> None:
        self.stack.setCurrentWidget(self.video_page)

    # -- API usada pela ChannelPage ---------------------------------------
    def ensure_started(self) -> None:
        if self._started:
            return
        # garante que a janela já foi criada/exibida pelo menos uma vez
        target = self.video_frame.prepare_for_player()
        self.player.start(target)
        self._started = True

    def load_media(self, url: str, *, is_live: bool, title: str = "", start: float = 0.0) -> None:
        """Carrega live ou VOD. Em erro de inicialização do mpv, mostra no placeholder."""
        self._is_live = bool(is_live)
        self._current_title = title or ""
        try:
            self.ensure_started()
        except Exception as exc:  # noqa: BLE001
            self._show_start_error(str(exc))
            return
        self._configure_mode()
        self._set_controls_enabled(True)
        self.seek_slider.setRange(0, 0)
        self.time_label.setText("AO VIVO" if is_live else "0:00 / 0:00")
        if is_live:
            self.show_placeholder("Carregando transmissão ao vivo…", title, "play")
        else:
            self.show_placeholder("Carregando gravação…", title, "play")
        try:
            self.player.load(url, start=start)
        except Exception as exc:  # noqa: BLE001
            self._show_start_error(str(exc))

    def _show_start_error(self, message: str) -> None:
        self._set_controls_enabled(False)
        self.show_placeholder("Não foi possível iniciar o player", message, "tv", tone="error")

    def stop_media(self) -> None:
        if self._started:
            try:
                self.player.stop()
            except Exception:  # noqa: BLE001
                pass
        self._set_controls_enabled(False)
        self._configure_mode(force_idle=True)
        self.show_placeholder(
            "Selecione uma transmissão",
            "Escolha uma live na página Explorar, Seguindo ou pela busca para começar a assistir.",
            "tv",
        )

    def set_quality_options(self, variants: list[dict]) -> None:
        self._variants = list(variants or [])
        self._updating_combo = True
        try:
            self.quality_combo.clear()
            self.quality_combo.addItem("Auto", None)
            selected = 0
            for idx, v in enumerate(self._variants, start=1):
                label = v.get("label") or f"{v.get('height', 0)}p"
                # evita rótulos duplicados
                existing = {self.quality_combo.itemText(i) for i in range(self.quality_combo.count())}
                if label in existing:
                    label = f"{label} ({round((v.get('bandwidth') or 0) / 1_000_000, 1)} Mbps)"
                self.quality_combo.addItem(label, idx - 1)
                if self._preferred_quality and label == self._preferred_quality:
                    selected = idx
            self.quality_combo.setCurrentIndex(selected)
        finally:
            self._updating_combo = False

    def selected_variant(self) -> dict | None:
        """Variante escolhida atualmente no combo (None = Auto)."""
        data = self.quality_combo.currentData()
        if data is None:
            return None
        try:
            idx = int(data)
        except (TypeError, ValueError):
            return None
        if 0 <= idx < len(self._variants):
            return self._variants[idx]
        return None

    def set_fullscreen_state(self, on: bool) -> None:
        self.fullscreen_btn.setIcon(icon("fullscreen_exit" if on else "fullscreen", "#efeff1", 20))
        self.fullscreen_btn.setToolTip("Sair da tela cheia (Esc)" if on else "Tela cheia (F / Esc para sair)")

    def _configure_mode(self, force_idle: bool = False) -> None:
        live = self._is_live and not force_idle
        self.live_pill.setVisible(live)
        self.seek_slider.setVisible(not live)
        self.time_label.setVisible(not live)
        if live:
            self.time_label.setText("AO VIVO")

    # -- handlers de UI ----------------------------------------------------
    def _toggle_play(self) -> None:
        if not self._started:
            return
        self.player.toggle_pause()

    def _on_volume_slider(self, value: int) -> None:
        if self._started:
            self.player.set_volume(value)

    def _on_seek_pressed(self) -> None:
        self._dragging = True

    def _on_seek_moved(self, value: int) -> None:
        if self._dragging:
            dur = self.player.duration
            self.time_label.setText(f"{format_duration(value)} / {format_duration(dur)}")

    def _on_seek_released(self) -> None:
        self._dragging = False
        if self._started:
            self.player.seek(float(self.seek_slider.value()))

    def _on_quality_changed(self, index: int) -> None:
        if self._updating_combo or index < 0:
            return
        data = self.quality_combo.itemData(index)
        if data is None:
            self._preferred_quality = None
            variant = None
        else:
            label = self.quality_combo.itemText(index)
            self._preferred_quality = label
            variant = self._variants[data] if 0 <= data < len(self._variants) else None
        self.qualityChanged.emit(variant)

    # -- sinais do mpv -----------------------------------------------------
    def _on_position(self, pos: float, dur: float) -> None:
        if self._is_live:
            return
        dur_i = int(dur) if dur and dur > 0 else 0
        if self.seek_slider.maximum() != dur_i:
            self.seek_slider.setRange(0, dur_i)
            self.seek_slider.setPageStep(max(1, dur_i // 20))
            self.seek_slider.setSingleStep(max(1, dur_i // 200))
        if not self._dragging:
            self.seek_slider.setValue(int(pos))
            self.time_label.setText(f"{format_duration(pos)} / {format_duration(dur)}")

    def _on_duration(self, dur: float) -> None:
        if self._is_live or dur <= 0:
            return
        dur_i = int(dur)
        self.seek_slider.setRange(0, dur_i)
        self.time_label.setText(f"{format_duration(self.player.time_pos)} / {format_duration(dur)}")

    def _on_pause(self, paused: bool) -> None:
        self.play_btn.setIcon(icon("play" if paused else "pause", "#efeff1", 20))
        self.play_btn.setToolTip("Reproduzir (espaço)" if paused else "Pausar (espaço)")

    def _on_volume(self, volume: int) -> None:
        self.volume_slider.blockSignals(True)
        self.volume_slider.setValue(volume)
        self.volume_slider.blockSignals(False)

    def _on_mute(self, muted: bool) -> None:
        self.mute_btn.setIcon(icon("mute" if muted else "volume", "#ff8080" if muted else "#efeff1", 20))
        self.mute_btn.setToolTip("Reativar som (M)" if muted else "Silenciar (M)")

    def _on_file_loaded(self) -> None:
        self._loaded_once = True
        self._show_video()
        self.play_btn.setIcon(icon("pause", "#efeff1", 20))
        self.play_btn.setToolTip("Pausar (espaço)")
        self.play_btn.setEnabled(True)

    def _on_player_error(self, message: str) -> None:
        self._set_controls_enabled(False)
        self.show_placeholder("Falha na reprodução", message, "tv", tone="error")

    def _on_process_died(self) -> None:
        if self.player._stopping:
            return
        self._started = False
        self._set_controls_enabled(False)
        self.show_placeholder(
            "O player foi encerrado",
            "O processo do mpv parou inesperadamente. Abra o canal novamente para reiniciar.",
            "tv",
            tone="error",
        )
