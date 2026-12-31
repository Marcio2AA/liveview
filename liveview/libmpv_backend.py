"""Backend de vídeo com libmpv em processo (render API por software).

Usado no Windows 11 e no macOS ARM64 (onde o mpv não aceita `--wid` para
embutir vídeo numa janela do app). O Linux continua usando o mpv externo via
X11 (`player.MpvController`), preservando tudo o que já funcionava.

O libmpv é carregado via ctypes (libmpv-2.dll / libmpv.2.dylib / libmpv.so.2) e
o vídeo é renderizado com `MPV_RENDER_API_TYPE_SW` num QWidget comum — assim os
overlays (escudo do adblock, tooltip, abas) e o clique nas telas funcionam de
forma natural em qualquer sistema operacional, sem janelas nativas sobrepostas.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import locale
import os
import sys
import threading
import time
from ctypes import (
    CFUNCTYPE,
    POINTER,
    Structure,
    Union,
    byref,
    c_char_p,
    c_double,
    c_int,
    c_int64,
    c_size_t,
    c_uint32,
    c_uint64,
    c_void_p,
    cast,
)

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QImage, QPainter

from .platform_support import IS_MACOS, IS_WINDOWS, bundle_dirs, find_bundled_file

# Cache de rede por tela, usado também pelo mpv externo (player.py). O padrão do mpv é
# 150 + 50 MiB, e com 4 telas passaria de 800 MB. Em 4K (~25 Mb/s) sobram uns 20 s à frente
# e 10 s para trás, o bastante para a tecla ← voltar sem baixar de novo.
MPV_CACHE_OPTIONS = {
    "demuxer-max-bytes": "64MiB",
    "demuxer-max-back-bytes": "32MiB",
}

# ---------------------------------------------------------------------------
# Tipos da API C do libmpv (client.h / render.h)
# ---------------------------------------------------------------------------

MPV_FORMAT_NONE = 0
MPV_FORMAT_STRING = 1
MPV_FORMAT_FLAG = 3
MPV_FORMAT_INT64 = 4
MPV_FORMAT_DOUBLE = 5
MPV_FORMAT_NODE = 6
MPV_FORMAT_NODE_ARRAY = 7
MPV_FORMAT_NODE_MAP = 8
MPV_FORMAT_BYTE_ARRAY = 9

MPV_EVENT_NONE = 0
MPV_EVENT_SHUTDOWN = 1
MPV_EVENT_LOG_MESSAGE = 2
MPV_EVENT_END_FILE = 7
MPV_EVENT_FILE_LOADED = 8
MPV_EVENT_PROPERTY_CHANGE = 22

MPV_END_FILE_REASON_EOF = 0
MPV_END_FILE_REASON_STOP = 2
MPV_END_FILE_REASON_QUIT = 3
MPV_END_FILE_REASON_ERROR = 4

MPV_RENDER_PARAM_API_TYPE = 1
MPV_RENDER_PARAM_SW_SIZE = 17
MPV_RENDER_PARAM_SW_FORMAT = 18
MPV_RENDER_PARAM_SW_STRIDE = 19
MPV_RENDER_PARAM_SW_POINTER = 20
MPV_RENDER_UPDATE_FRAME = 1

_RENDER_CB = CFUNCTYPE(None, c_void_p)


class _RenderParam(Structure):
    _fields_ = [("type", c_int), ("data", c_void_p)]


class _Event(Structure):
    _fields_ = [
        ("event_id", c_int),
        ("error", c_int),
        ("reply_userdata", c_uint64),
        ("data", c_void_p),
    ]


class _EventProperty(Structure):
    _fields_ = [("name", c_char_p), ("format", c_int), ("data", c_void_p)]


class _EventEndFile(Structure):
    _fields_ = [
        ("reason", c_int),
        ("error", c_int),
        ("playlist_entry_id", c_int64),
        ("playlist_insert_id", c_int64),
        ("playlist_insert_num_entries", c_int),
    ]


class _Node(Structure):
    pass


class _NodeList(Structure):
    pass


class _NodeUnion(Union):
    _fields_ = [
        ("string", c_char_p),
        ("flag", c_int),
        ("int64", c_int64),
        ("double_", c_double),
        ("list", POINTER(_NodeList)),
        ("ba", c_void_p),
    ]


_Node._fields_ = [("u", _NodeUnion), ("format", c_int)]
_NodeList._fields_ = [("num", c_int), ("values", POINTER(_Node)), ("keys", POINTER(c_char_p))]


def _node_to_py(node: _Node):
    fmt = int(node.format)
    if fmt == MPV_FORMAT_NONE:
        return None
    if fmt == MPV_FORMAT_STRING:
        raw = node.u.string
        return raw.decode("utf-8", "replace") if raw else ""
    if fmt == MPV_FORMAT_FLAG:
        return bool(node.u.flag)
    if fmt == MPV_FORMAT_INT64:
        return int(node.u.int64)
    if fmt == MPV_FORMAT_DOUBLE:
        return float(node.u.double_)
    if fmt in (MPV_FORMAT_NODE_ARRAY, MPV_FORMAT_NODE_MAP):
        lst_ptr = node.u.list
        if not lst_ptr:
            return [] if fmt == MPV_FORMAT_NODE_ARRAY else {}
        lst = lst_ptr.contents
        n = max(0, int(lst.num))
        if fmt == MPV_FORMAT_NODE_ARRAY:
            return [_node_to_py(lst.values[i]) for i in range(n)]
        out: dict = {}
        for i in range(n):
            key = lst.keys[i].decode("utf-8", "replace") if lst.keys[i] else str(i)
            out[key] = _node_to_py(lst.values[i])
        return out
    if fmt == MPV_FORMAT_BYTE_ARRAY:
        return None
    return None


# ---------------------------------------------------------------------------
# Carregamento da biblioteca
# ---------------------------------------------------------------------------

_LIB = None


def _library_names() -> tuple[str, ...]:
    if IS_WINDOWS:
        return ("libmpv-2.dll", "mpv-2.dll", "libmpv.dll", "mpv.dll")
    if IS_MACOS:
        return ("libmpv.2.dylib", "libmpv.dylib", "libmpv.1.dylib", "libmpv.2.dylib")
    return ("libmpv.so.2", "libmpv.so.1", "libmpv.so")


def find_libmpv() -> str:
    """Procura a biblioteca libmpv: env, pasta do app/pacote, Homebrew/ldconfig."""
    env = os.environ.get("LIVEVIEW_LIBMPV", "").strip()
    if env:
        p = os.path.expanduser(env)
        if os.path.isdir(p):
            for name in _library_names():
                cand = os.path.join(p, name)
                if os.path.isfile(cand):
                    return cand
        elif os.path.isfile(p):
            return p

    bundled = find_bundled_file(_library_names())
    if bundled:
        return bundled

    # desenvolvimento (sem bundle): locais usuais
    extra_dirs: list[str] = []
    if IS_WINDOWS:
        for base in (os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")):
            if base:
                extra_dirs.append(os.path.join(base, "mpv"))
    elif IS_MACOS:
        extra_dirs += ["/opt/homebrew/lib", "/usr/local/lib", "/opt/local/lib"]
    for d in extra_dirs:
        for name in _library_names():
            cand = os.path.join(d, name)
            if os.path.isfile(cand):
                return cand

    found = ctypes.util.find_library("mpv")
    if found:
        return found
    for name in _library_names():
        if not IS_WINDOWS:
            # caminhos do ld cache (Linux) ou do sistema
            pass
    # último recurso: tenta carregar pelo nome (PATH no Windows / ld cache)
    for name in _library_names():
        try:
            if IS_WINDOWS:
                # não carrega ainda; só confirma existência no PATH
                import shutil

                hit = shutil.which(name)
                if hit:
                    return hit
            else:
                return name
        except Exception:  # noqa: BLE001
            continue
    return ""


def load_libmpv():
    """Carrega (uma vez) a libmpv e configura os protótipos ctypes."""
    global _LIB
    # exigência do libmpv: LC_NUMERIC precisa ser "C" (o Qt altera o locale ao iniciar)
    try:
        locale.setlocale(locale.LC_NUMERIC, "C")
    except Exception:  # noqa: BLE001
        pass
    if _LIB is not None:
        return _LIB
    path = find_libmpv()
    if not path:
        raise RuntimeError(
            "libmpv não encontrada. Instale o mpv/libmpv ou defina LIVEVIEW_LIBMPV=/caminho/da/libmpv."
        )
    if IS_WINDOWS and os.path.isfile(path):
        try:
            os.add_dll_directory(os.path.dirname(os.path.abspath(path)))
        except Exception:  # noqa: BLE001
            pass
    try:
        lib = ctypes.CDLL(path)
    except OSError as exc:
        cause = exc.__cause__ or exc
        raise RuntimeError(f"Não foi possível carregar a libmpv ({path}): {cause}") from exc

    lib.mpv_create.restype = c_void_p
    lib.mpv_create.argtypes = []
    lib.mpv_initialize.argtypes = [c_void_p]
    lib.mpv_initialize.restype = c_int
    lib.mpv_terminate_destroy.argtypes = [c_void_p]
    lib.mpv_terminate_destroy.restype = None
    lib.mpv_set_option_string.argtypes = [c_void_p, c_char_p, c_char_p]
    lib.mpv_set_option_string.restype = c_int
    lib.mpv_set_property_string.argtypes = [c_void_p, c_char_p, c_char_p]
    lib.mpv_set_property_string.restype = c_int
    lib.mpv_get_property_string.argtypes = [c_void_p, c_char_p]
    lib.mpv_get_property_string.restype = c_void_p
    lib.mpv_set_property.argtypes = [c_void_p, c_char_p, c_int, c_void_p]
    lib.mpv_set_property.restype = c_int
    lib.mpv_get_property.argtypes = [c_void_p, c_char_p, c_int, c_void_p]
    lib.mpv_get_property.restype = c_int
    lib.mpv_free.argtypes = [c_void_p]
    lib.mpv_free.restype = None
    lib.mpv_command.argtypes = [c_void_p, POINTER(c_char_p)]
    lib.mpv_command.restype = c_int
    lib.mpv_observe_property.argtypes = [c_void_p, c_uint64, c_char_p, c_int]
    lib.mpv_observe_property.restype = c_int
    lib.mpv_wait_event.argtypes = [c_void_p, c_double]
    lib.mpv_wait_event.restype = POINTER(_Event)
    lib.mpv_error_string.argtypes = [c_int]
    lib.mpv_error_string.restype = c_char_p
    lib.mpv_request_log_messages.argtypes = [c_void_p, c_char_p]
    lib.mpv_request_log_messages.restype = c_int

    lib.mpv_render_context_create.argtypes = [POINTER(c_void_p), c_void_p, POINTER(_RenderParam)]
    lib.mpv_render_context_create.restype = c_int
    lib.mpv_render_context_free.argtypes = [c_void_p]
    lib.mpv_render_context_free.restype = None
    lib.mpv_render_context_set_update_callback.argtypes = [c_void_p, c_void_p, c_void_p]
    lib.mpv_render_context_set_update_callback.restype = None
    lib.mpv_render_context_update.argtypes = [c_void_p]
    lib.mpv_render_context_update.restype = c_uint64
    lib.mpv_render_context_render.argtypes = [c_void_p, POINTER(_RenderParam)]
    lib.mpv_render_context_render.restype = c_int
    lib.mpv_render_context_report_swap.argtypes = [c_void_p]
    lib.mpv_render_context_report_swap.restype = None
    _LIB = lib
    return lib


def _err_str(lib, code: int) -> str:
    try:
        raw = lib.mpv_error_string(int(code))
        return raw.decode("utf-8", "replace") if raw else f"erro {code}"
    except Exception:  # noqa: BLE001
        return f"erro {code}"


# ---------------------------------------------------------------------------
# Controlador compatível com player.MpvController
# ---------------------------------------------------------------------------

class LibMpvController(QObject):
    """Controla o libmpv em processo e expõe a mesma interface do MpvController (X11)."""

    positionChanged = Signal(float, float)
    durationChanged = Signal(float)
    pauseChanged = Signal(bool)
    volumeChanged = Signal(int)
    muteChanged = Signal(bool)
    seekableChanged = Signal(bool)
    speedChanged = Signal(float)
    tracksChanged = Signal()
    fileLoaded = Signal()
    endOfFile = Signal()
    errorOccurred = Signal(str)
    processDied = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._lib = None
        self._ctx = None
        self._rctx = None
        self._surface = None
        self._so_audio = False
        self._connected = False
        self._stopping = False
        self._observing = False
        self._frame_event = threading.Event()
        self._update_cb = None
        self._pending_start_reset = False
        self._audio_url = ""
        self._cfg = ("Mozilla/5.0", "", ())
        self._aid = None
        self.audio_tracks: list[dict] = []
        # estado observado (mesmos nomes do player externo)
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
        # buffer de renderização SW (QImage apoia-se nesta memória)
        self._raw_buf = None
        self._aligned_view = None
        self._image: QImage | None = None
        self._buf_w = 0
        self._buf_h = 0
        self._buf_stride = 0
        self._aligned_addr = 0
        self.render_count = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._pump)

    # -- ciclo de vida -----------------------------------------------------
    def is_running(self) -> bool:
        return bool(self._connected and self._ctx and (self._rctx or self._so_audio))

    def start(self, target, *, user_agent: str = "Mozilla/5.0", referrer: str = "",
              headers: dict[str, str] | None = None, so_audio: bool = False) -> None:
        """Inicia o libmpv e associa a renderização ao widget `target` (LibMpvVideoSurface).

        Com `so_audio` (YouTube Music) não há imagem, e o `target` é ignorado."""
        if so_audio:
            target = None
        elif isinstance(target, int):
            raise RuntimeError("Backend libmpv precisa de um widget de vídeo (não de um XID).")
        widget = target
        cfg = (user_agent or "Mozilla/5.0", referrer or "", tuple(sorted((headers or {}).items())))
        if self.is_running() and self._surface is widget and self._cfg == cfg:
            self._observe_all()
            return
        self.shutdown()
        self._stopping = False
        self._cfg = cfg
        self._so_audio = so_audio

        lib = load_libmpv()
        ctx = lib.mpv_create()
        if not ctx:
            raise RuntimeError("Não foi possível criar o player libmpv.")
        self._lib = lib
        self._ctx = ctx

        def opt(name: str, value: str, *, required: bool = False) -> None:
            rc = lib.mpv_set_option_string(ctx, name.encode("utf-8"), value.encode("utf-8"))
            if rc < 0 and required:
                raise RuntimeError(f"libmpv recusou a opção {name}={value}: {_err_str(lib, rc)}")

        try:
            opt("config", "no", required=True)
            opt("vo", "null" if so_audio else "libmpv", required=True)
            if so_audio:
                opt("vid", "no", required=True)
            if os.environ.get("LIVEVIEW_SEM_SOM"):       # autoteste: o CI não tem placa de som
                opt("ao", "null", required=True)
            opt("hwdec", "auto-safe")
            opt("idle", "yes")
            opt("keep-open", "yes")
            opt("force-window", "no")
            opt("osc", "no")
            opt("osd-level", "0")
            opt("input-default-bindings", "no")
            opt("input-builtin-bindings", "no")
            opt("input-builtin-drag-and-drop", "no")
            opt("input-vo-keyboard", "no")
            opt("load-context-menu", "no")
            opt("terminal", "no")
            opt("msg-level", "all=warn")
            opt("network-timeout", "20")
            for name, value in MPV_CACHE_OPTIONS.items():
                opt(name, value)
            opt("user-agent", cfg[0])
            if cfg[1]:
                opt("referrer", cfg[1])
            if cfg[2]:
                fields = ",".join(f"{k}: {v}" for k, v in cfg[2])
                opt("http-header-fields", fields)
            rc = lib.mpv_initialize(ctx)
            if rc < 0:
                raise RuntimeError(f"Falha ao iniciar o libmpv: {_err_str(lib, rc)}")
        except Exception:
            try:
                lib.mpv_terminate_destroy(ctx)
            except Exception:  # noqa: BLE001
                pass
            self._ctx = None
            self._lib = None
            raise

        if not so_audio:
            self._cria_render(lib, ctx)

        self._surface = widget
        if hasattr(widget, "set_player"):
            widget.set_player(self)
        self._connected = True
        self._stopping = False
        self._observing = False
        self.has_media = False
        self.eof = False
        self.time_pos = 0.0
        self.duration = 0.0
        self._observe_all()
        self._timer.start()
        self._pump()

    def _cria_render(self, lib, ctx) -> None:
        """Contexto de renderização por software."""
        rctx = c_void_p()
        api = c_char_p(b"sw")
        params = (_RenderParam * 2)(
            _RenderParam(MPV_RENDER_PARAM_API_TYPE, cast(api, c_void_p)),
            _RenderParam(0, None),
        )
        rc = lib.mpv_render_context_create(byref(rctx), ctx, params)
        if rc < 0 or not rctx.value:
            lib.mpv_terminate_destroy(ctx)
            self._ctx = None
            self._lib = None
            raise RuntimeError(f"libmpv sem suporte ao render por software: {_err_str(lib, rc)}")
        self._rctx = rctx

        self._update_cb = _RENDER_CB(self._on_mpv_update)
        lib.mpv_render_context_set_update_callback(self._rctx, cast(self._update_cb, c_void_p), None)

    def _observe_all(self) -> None:
        if self._observing or not self._ctx or not self._lib:
            return
        self._observing = True
        props = (
            ("time-pos", MPV_FORMAT_DOUBLE),
            ("duration", MPV_FORMAT_DOUBLE),
            ("pause", MPV_FORMAT_FLAG),
            ("volume", MPV_FORMAT_DOUBLE),
            ("mute", MPV_FORMAT_FLAG),
            ("seekable", MPV_FORMAT_FLAG),
            ("eof-reached", MPV_FORMAT_FLAG),
            ("width", MPV_FORMAT_INT64),
            ("height", MPV_FORMAT_INT64),
            ("speed", MPV_FORMAT_DOUBLE),
            ("track-list", MPV_FORMAT_NODE),
            ("aid", MPV_FORMAT_NODE),
        )
        lib = self._lib
        try:
            for pid, (name, fmt) in enumerate(props, start=1):
                lib.mpv_observe_property(self._ctx, pid, name.encode("utf-8"), fmt)
        except Exception:  # noqa: BLE001
            pass

    def _on_mpv_update(self, _ctx) -> None:
        self._frame_event.set()

    def shutdown(self) -> None:
        self._stopping = True
        self._timer.stop()
        self._connected = False
        lib = self._lib
        rctx = self._rctx
        ctx = self._ctx
        self._rctx = None
        self._ctx = None
        surface = self._surface
        self._surface = None
        if surface is not None and hasattr(surface, "set_player"):
            try:
                surface.set_player(None)
            except Exception:  # noqa: BLE001
                pass
        if lib is not None:
            if rctx is not None:
                try:
                    lib.mpv_render_context_set_update_callback(rctx, None, None)
                except Exception:  # noqa: BLE001
                    pass
                try:
                    lib.mpv_render_context_free(rctx)
                except Exception:  # noqa: BLE001
                    pass
            if ctx is not None:
                try:
                    lib.mpv_terminate_destroy(ctx)
                except Exception:  # noqa: BLE001
                    pass
        self._update_cb = None
        self._lib = None
        self._observing = False
        self.has_media = False
        self.eof = False
        self.audio_tracks = []
        self._image = None
        self._aligned_view = None
        self._raw_buf = None
        self._buf_w = self._buf_h = self._buf_stride = self._aligned_addr = 0
        self._frame_event.clear()

    # -- bombeamento de eventos/render --------------------------------------
    def _pump(self) -> None:
        lib = self._lib
        ctx = self._ctx
        rctx = self._rctx
        if lib is None or not ctx or not self._connected:
            return
        try:
            for _ in range(400):
                ev_ptr = lib.mpv_wait_event(ctx, 0.0)
                if not ev_ptr:
                    break
                event_id = int(ev_ptr.contents.event_id)
                if event_id == MPV_EVENT_NONE:
                    break
                self._handle_event(lib, ctx, ev_ptr.contents)
                if self._ctx is None:
                    return
            if rctx is not None and self._rctx is not None:
                flags = int(lib.mpv_render_context_update(self._rctx))
                if flags & MPV_RENDER_UPDATE_FRAME:
                    self._frame_event.clear()
                    surface = self._surface
                    if surface is not None and not self._stopping:
                        # consome o quadro mesmo que o widget esteja oculto/minimizado
                        # (senão o mpv pode travar esperando o renderer)
                        w = int(surface.width()) if surface is not None else 0
                        h = int(surface.height()) if surface is not None else 0
                        if w < 2 or h < 2:
                            w, h = 640, 360
                        self._render_at(w, h)
                        try:
                            if surface.isVisible():
                                surface.update()
                        except RuntimeError:
                            pass
        except Exception:  # noqa: BLE001
            pass

    def _handle_event(self, lib, ctx, ev) -> None:
        event_id = int(ev.event_id)
        if event_id == MPV_EVENT_PROPERTY_CHANGE:
            if not ev.data:
                return
            prop = cast(ev.data, POINTER(_EventProperty)).contents
            name = prop.name.decode("utf-8", "replace") if prop.name else ""
            fmt = int(prop.format)
            if fmt == MPV_FORMAT_NONE or not prop.data:
                return
            try:
                if fmt == MPV_FORMAT_DOUBLE:
                    val = c_double.from_address(prop.data).value
                elif fmt == MPV_FORMAT_FLAG:
                    val = bool(c_int.from_address(prop.data).value)
                elif fmt == MPV_FORMAT_INT64:
                    val = int(c_int64.from_address(prop.data).value)
                elif fmt == MPV_FORMAT_STRING:
                    raw = cast(prop.data, POINTER(c_char_p)).contents.value
                    val = raw.decode("utf-8", "replace") if raw else ""
                elif fmt == MPV_FORMAT_NODE:
                    val = _node_to_py(cast(prop.data, POINTER(_Node)).contents)
                else:
                    return
            except Exception:  # noqa: BLE001
                return
            self._apply_property(name, val)
            return
        if event_id == MPV_EVENT_FILE_LOADED:
            self.has_media = True
            self.eof = False
            if self._pending_start_reset:
                self._pending_start_reset = False
                self.set_property("start", "none")
            self._safe_emit(self.fileLoaded)
            return
        if event_id == MPV_EVENT_END_FILE:
            if not ev.data:
                return
            ef = cast(ev.data, POINTER(_EventEndFile)).contents
            reason = int(ef.reason)
            if reason == MPV_END_FILE_REASON_ERROR:
                self.has_media = False
                detail = _err_str(lib, int(ef.error))
                self._safe_emit(self.errorOccurred, self._friendly_mpv_error(detail))
            elif reason in (MPV_END_FILE_REASON_EOF, MPV_END_FILE_REASON_STOP, MPV_END_FILE_REASON_QUIT):
                self.has_media = False
            return
        if event_id == MPV_EVENT_SHUTDOWN:
            self._connected = False
            if not self._stopping:
                self._safe_emit(self.processDied)
            return

    @staticmethod
    def _safe_emit(sig, *args) -> None:
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def _apply_property(self, name: str, val) -> None:
        try:
            if name == "time-pos":
                self.time_pos = float(val) if val is not None else 0.0
                self.positionChanged.emit(self.time_pos, self.duration)
            elif name == "duration":
                self.duration = float(val) if val is not None else 0.0
                self.durationChanged.emit(self.duration)
                self.positionChanged.emit(self.time_pos, self.duration)
            elif name == "pause":
                self.paused = bool(val)
                self.pauseChanged.emit(self.paused)
            elif name == "volume":
                self.volume = int(round(float(val))) if val is not None else 100
                self.volumeChanged.emit(self.volume)
            elif name == "mute":
                self.mute = bool(val)
                self.muteChanged.emit(self.mute)
            elif name == "seekable":
                self.seekable = bool(val)
                self.seekableChanged.emit(self.seekable)
            elif name == "eof-reached":
                self.eof = bool(val)
                if self.eof:
                    self.endOfFile.emit()
            elif name == "width":
                self.width = int(val or 0)
            elif name == "height":
                self.height = int(val or 0)
            elif name == "speed":
                self.speed = float(val) if val else 1.0
                self.speedChanged.emit(self.speed)
            elif name == "track-list":
                self._update_tracks(val if isinstance(val, list) else [])
            elif name == "aid":
                self._aid = val
        except Exception:  # noqa: BLE001
            pass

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
        self._safe_emit(self.tracksChanged)

    @staticmethod
    def _friendly_mpv_error(detail: str) -> str:
        low = (detail or "").lower()
        if "loading failed" in low or "failed to open" in low or "unrecognized file format" in low:
            return "Não foi possível carregar o vídeo (o link de reprodução pode ter expirado). Tente atualizar."
        if "403" in low:
            return "O servidor recusou a reprodução (HTTP 403). Atualize para gerar um novo link."
        if "404" in low:
            return "Transmissão não encontrada (HTTP 404). Ela pode ter sido encerrada."
        if "timeout" in low or "timed out" in low:
            return "Tempo esgotado ao carregar o vídeo. Verifique sua conexão e tente novamente."
        return f"Falha ao reproduzir o vídeo ({detail})."

    # -- renderização ------------------------------------------------------
    def _ensure_buffer(self, w: int, h: int) -> bool:
        stride = ((w * 4 + 63) // 64) * 64
        if self._image is not None and self._buf_w == w and self._buf_h == h:
            return True
        try:
            raw = ctypes.create_string_buffer(stride * h + 64)
            base = ctypes.addressof(raw)
            aligned = (base + 63) & ~63
            view = (ctypes.c_ubyte * (stride * h)).from_address(aligned)
            img = QImage(view, w, h, stride, QImage.Format_RGB32)
            self._raw_buf = raw
            self._aligned_view = view
            self._image = img
            self._aligned_addr = aligned
            self._buf_w, self._buf_h, self._buf_stride = w, h, stride
            return True
        except Exception:  # noqa: BLE001
            return False

    def _render_at(self, width: int, height: int) -> bool:
        """Renderiza o quadro atual do mpv no buffer interno (sem pintar em widget)."""
        if not self._rctx or not self._lib or width <= 0 or height <= 0:
            return False
        # limita o custo em telas Retina/HiDPI: renderiza no tamanho lógico (1x)
        w = max(1, min(int(width), 3840))
        h = max(1, min(int(height), 2160))
        if not self._ensure_buffer(w, h):
            return False
        size = (c_int * 2)(w, h)
        fmt = c_char_p(b"bgr0")
        stride = c_size_t(self._buf_stride)
        params = (_RenderParam * 5)(
            _RenderParam(MPV_RENDER_PARAM_SW_SIZE, cast(size, c_void_p)),
            _RenderParam(MPV_RENDER_PARAM_SW_FORMAT, cast(fmt, c_void_p)),
            _RenderParam(MPV_RENDER_PARAM_SW_STRIDE, cast(byref(stride), c_void_p)),
            _RenderParam(MPV_RENDER_PARAM_SW_POINTER, c_void_p(self._aligned_addr)),
            _RenderParam(0, None),
        )
        try:
            rc = self._lib.mpv_render_context_render(self._rctx, params)
        except Exception:  # noqa: BLE001
            return False
        if rc < 0:
            return False
        self.render_count += 1
        try:
            self._lib.mpv_render_context_report_swap(self._rctx)
        except Exception:  # noqa: BLE001
            pass
        return True

    def paint_current(self, painter: QPainter, rect) -> bool:
        """Desenha o último quadro já renderizado no widget (usado no paintEvent)."""
        img = self._image
        if img is None:
            return False
        painter.drawImage(rect, img)
        return True

    def render_into(self, painter: QPainter | None, width: int, height: int, dpr: float = 1.0) -> bool:
        """Renderiza agora e (se painter) desenha — usado pelo autoteste e por testes."""
        if not self._render_at(width, height):
            return False
        if painter is not None and self._image is not None:
            painter.drawImage(0, 0, self._image)
        return True

    # -- envio de comandos -------------------------------------------------
    def _command(self, *args, raise_on_error: bool = False) -> int:
        lib = self._lib
        ctx = self._ctx
        if lib is None or not ctx or not self._connected:
            if raise_on_error:
                raise RuntimeError("Player não está pronto.")
            return -1
        encoded = []
        for a in args:
            if isinstance(a, bytes):
                encoded.append(a)
            else:
                encoded.append(str(a).encode("utf-8"))
        arr = (c_char_p * (len(encoded) + 1))(*encoded, None)
        try:
            rc = int(lib.mpv_command(ctx, arr))
        except Exception as exc:  # noqa: BLE001
            if raise_on_error:
                raise RuntimeError(f"Falha ao enviar comando ao player: {exc}") from exc
            return -1
        if rc < 0 and raise_on_error:
            raise RuntimeError(_err_str(lib, rc))
        return rc

    def command(self, *args) -> None:
        self._command(*args, raise_on_error=False)

    def set_property(self, name: str, value) -> None:
        lib = self._lib
        ctx = self._ctx
        if lib is None or not ctx or not self._connected:
            return
        try:
            nb = name.encode("utf-8")
            if isinstance(value, (list, tuple)):
                self._set_property_list(lib, ctx, nb, [str(v) for v in value])
                return
            if isinstance(value, bool):
                v = c_int(1 if value else 0)
                lib.mpv_set_property(ctx, nb, MPV_FORMAT_FLAG, byref(v))
            elif isinstance(value, int):
                v64 = c_int64(value)
                lib.mpv_set_property(ctx, nb, MPV_FORMAT_INT64, byref(v64))
            elif isinstance(value, float):
                vd = c_double(value)
                lib.mpv_set_property(ctx, nb, MPV_FORMAT_DOUBLE, byref(vd))
            else:
                lib.mpv_set_property_string(ctx, nb, str(value).encode("utf-8"))
        except Exception:  # noqa: BLE001
            pass

    @staticmethod
    def _set_property_list(lib, ctx, name_b: bytes, values: list[str]) -> None:
        n = len(values)
        keep: list = []
        root = _Node()
        lst = _NodeList()
        if n == 0:
            lst.num = 0
            lst.values = None
            lst.keys = None
        else:
            nodes = (_Node * n)()
            for i, v in enumerate(values):
                raw = ctypes.create_string_buffer(v.encode("utf-8"))
                keep.append(raw)
                nodes[i].format = MPV_FORMAT_STRING
                nodes[i].u.string = cast(raw, c_char_p)
            keep.append(nodes)
            lst.num = n
            lst.values = cast(nodes, POINTER(_Node))
            lst.keys = None
        keep.append(lst)
        root.format = MPV_FORMAT_NODE_ARRAY
        root.u.list = ctypes.pointer(lst)
        keep.append(root)
        lib.mpv_set_property(ctx, name_b, MPV_FORMAT_NODE, byref(root))

    def get_properties(self, names: list[str], timeout: float = 0.45) -> dict:
        lib = self._lib
        ctx = self._ctx
        out: dict = {}
        if lib is None or not ctx or not self._connected:
            return {name: None for name in names}
        for name in names:
            try:
                ptr = lib.mpv_get_property_string(ctx, name.encode("utf-8"))
                if ptr:
                    raw = ctypes.string_at(ptr)
                    lib.mpv_free(ptr)
                    out[name] = raw.decode("utf-8", "replace")
                else:
                    out[name] = None
            except Exception:  # noqa: BLE001
                out[name] = None
        return out

    # -- comandos públicos (mesma API do player externo) --------------------
    def load(self, url: str, *, start: float = 0.0, pause: bool = False, audio_url: str = "") -> None:
        if not self._connected:
            raise RuntimeError("Player não está pronto.")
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
        self.set_property("pause", bool(pause))
        self.set_property("audio-files", [self._audio_url] if self._audio_url else [])
        self._command("loadfile", url, "replace", raise_on_error=True)

    def stop(self) -> None:
        self.has_media = False
        self.eof = False
        self.time_pos = 0.0
        self.duration = 0.0
        self.audio_tracks = []
        self.set_property("audio-files", [])
        self.command("stop")

    def set_speed(self, rate: float) -> None:
        r = max(0.25, min(4.0, float(rate)))
        self.speed = r
        self.set_property("speed", r)

    def select_audio_track(self, track_id) -> None:
        self._aid = track_id
        self.set_property("aid", str(track_id))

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
        self.set_property("volume", float(v))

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
