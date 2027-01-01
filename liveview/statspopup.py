"""Pop-up “Estatísticas nerds” da tela selecionada do player.

Junta dois grupos de dados:
  * transmissão (plataforma): espectadores, seguidores/inscritos, categoria, início da live e
    tempo no ar, idioma, tags, IDs — cada adaptador busca na API que a plataforma oferece
    (Kick API v2 `/api/v2/channels/{slug}`, Twitch GQL `user/stream`, YouTube InnerTube
    `player` + `next`);
  * vídeo/áudio/rede (mpv): resolução, FPS, codecs, bitrates, frames perdidos, aceleração por
    hardware, faixa de áudio, cache/buffer e velocidade de download — lidos do mpv via IPC.
"""

from __future__ import annotations

import html
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .icons import icon
from .util import format_count, format_duration, parse_datetime
from .workers import run_async

PLATFORM_COLORS = {"kick": "#53fc18", "twitch": "#9146ff", "youtube": "#ff0033"}
PLATFORM_NAMES = {"kick": "Kick", "twitch": "Twitch", "youtube": "YouTube"}
PLATFORM_FG = {"kick": "#0e0e10", "twitch": "#ffffff", "youtube": "#ffffff"}
APP_ACCENT = "#ff7a1a"


MPV_PROPS = [
    "width", "height", "dwidth", "dheight",
    "video-params/w", "video-params/h", "video-params/pixelformat",
    "video-params/primaries", "video-params/colormatrix",
    "video-codec", "video-codec-name", "video-bitrate",
    "audio-codec", "audio-codec-name", "audio-bitrate",
    "audio-channels", "audio-samplerate", "audio-params/channel-count", "audio-params/samplerate",
    "container-fps", "estimated-vf-fps", "display-fps",
    "frame-drop-count", "decoder-frame-drop-count", "dropped-frames",
    "hwdec-current", "current-vo", "current-ao", "file-format",
    "demuxer-cache-duration", "cache-buffering-state", "cache-speed",
    "time-pos", "duration",
]


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _fmt_bps(value) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    if v >= 1_000_000:
        return f"{v / 1_000_000:.2f} Mbps"
    if v >= 1_000:
        return f"{v / 1_000:.0f} kbps"
    return f"{v:.0f} bps"


def _fmt_rate(value) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    units = ("B/s", "KB/s", "MB/s", "GB/s")
    i = 0
    while v >= 1024 and i < len(units) - 1:
        v /= 1024.0
        i += 1
    return f"{v:.1f} {units[i]}"


def _fmt_uptime(seconds: float) -> str:
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        return ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m}min"
    if m:
        return f"{m}min {s}s"
    return f"{s}s"


def _fmt_int(value) -> str:
    try:
        n = int(float(str(value).replace(".", "").replace(",", "")))
    except (TypeError, ValueError):
        return ""
    return f"{n:,}".replace(",", ".")


def _short_codec(value) -> str:
    txt = str(value or "").strip()
    if not txt:
        return ""
    low = txt.lower()
    if "avc" in low or "h.264" in low or "h264" in low:
        return "H.264 / AVC"
    if "hevc" in low or "h.265" in low or "h265" in low:
        return "H.265 / HEVC"
    if "av1" in low or "av01" in low:
        return "AV1"
    if "vp9" in low or "vp09" in low:
        return "VP9"
    if "opus" in low:
        return "Opus"
    if "aac" in low or "mp4a" in low:
        return "AAC"
    if "mp3" in low or "mpga" in low:
        return "MP3"
    return txt.split("/")[0].strip()[:40]


def _host_of(url: str) -> str:
    try:
        return urlparse(str(url or "")).netloc or ""
    except Exception:  # noqa: BLE001
        return ""


class StatsPopup(QDialog):
    """Janela flutuante (não modal) com dados técnicos da tela selecionada."""

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint)
        self.controller = controller
        self.setObjectName("statsPopup")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setModal(False)
        self.setFixedWidth(486)
        self._drag_pos: QPoint | None = None
        self._current_key = ""
        self._platform_data: dict = {}
        self._platform_ts = 0.0
        self._platform_loading = False
        self._last_render = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 10)
        root.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(icon("stats", APP_ACCENT, 18).pixmap(18, 18))
        head.addWidget(ic)
        title = QLabel("Estatísticas nerds")
        title.setStyleSheet(f"color: #efeff1; font-size: 14px; font-weight: 800; background: transparent;")
        head.addWidget(title)
        self.platform_chip = QLabel("")
        self.platform_chip.setAlignment(Qt.AlignCenter)
        self.platform_chip.setVisible(False)
        head.addWidget(self.platform_chip)
        head.addStretch(1)
        self.close_btn = QPushButton()
        self.close_btn.setObjectName("iconBtn")
        self.close_btn.setIcon(icon("close", "#adadb8", 16))
        self.close_btn.setIconSize(QSize(16, 16))
        self.close_btn.setFixedSize(28, 28)
        self.close_btn.setToolTip("Fechar (Esc)")
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.clicked.connect(self.hide)
        head.addWidget(self.close_btn)
        root.addLayout(head)

        self.subtitle = QLabel("")
        self.subtitle.setWordWrap(True)
        self.subtitle.setStyleSheet("color: #adadb8; font-size: 12px; background: transparent;")
        root.addWidget(self.subtitle)

        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet("background: #2f2f35; border: none;")
        root.addWidget(line)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        hl = QVBoxLayout(host)
        hl.setContentsMargins(0, 2, 4, 2)
        hl.setSpacing(0)
        self.body = QLabel("")
        self.body.setTextFormat(Qt.RichText)
        self.body.setWordWrap(True)
        self.body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        # a altura depende da largura: com "Maximum" o rótulo parava antes do fim e cortava as últimas linhas
        tamanho = QSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        tamanho.setHeightForWidth(True)
        self.body.setSizePolicy(tamanho)
        self.body.setStyleSheet("color: #efeff1; font-size: 12px; background: transparent;")
        hl.addWidget(self.body)
        hl.addStretch(1)
        self.scroll.setWidget(host)
        root.addWidget(self.scroll, 1)

        self.footer = QLabel("")
        self.footer.setStyleSheet("color: #7a7a85; font-size: 10px; background: transparent;")
        root.addWidget(self.footer)

        self._timer = QTimer(self)
        self._timer.setInterval(1200)
        self._timer.timeout.connect(self._tick)
        self._apply_platform_chip("")
        self.resize(486, 560)

    # -- exibição --------------------------------------------------------------
    def show_for(self, main_window: QWidget) -> None:
        self._current_key = ""
        self._platform_data = {}
        self._platform_ts = 0.0
        self._platform_loading = False
        ph = min(640, max(380, main_window.height() - 120))
        self.resize(486, ph)
        x = main_window.x() + max(270, main_window.width() - 348 - self.width() - 24)
        y = main_window.y() + max(70, main_window.height() - 46 - self.height() - 14)
        try:
            scr = self.screen() or QGuiApplication.primaryScreen()
            if scr is not None:
                av = scr.availableGeometry()
                x = max(av.left() + 8, min(x, av.right() - self.width() - 8))
                y = max(av.top() + 8, min(y, av.bottom() - self.height() - 8))
        except Exception:  # noqa: BLE001
            pass
        self.move(int(x), int(y))
        self.show()
        self.raise_()
        self._timer.start()
        self._tick(force=True)

    def on_selection_changed(self) -> None:
        if not self.isVisible():
            return
        self._current_key = ""
        self._platform_data = {}
        self._platform_ts = 0.0
        self._platform_loading = False
        self._tick(force=True)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._timer.isActive():
            self._timer.start()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key_Escape:
            self.hide()
            event.accept()
            return
        super().keyPressEvent(event)

    # arrastar pelo cabeçalho (janela sem moldura)
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and event.position().y() < 48:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)

    # -- coleta de dados ---------------------------------------------------------
    def _apply_platform_chip(self, platform: str) -> None:
        if not platform:
            self.platform_chip.setVisible(False)
            return
        color = PLATFORM_COLORS.get(platform, "#3f3f46")
        fg = PLATFORM_FG.get(platform, "#ffffff")
        self.platform_chip.setText(PLATFORM_NAMES.get(platform, platform.upper()))
        self.platform_chip.setStyleSheet(
            f"background: {color}; color: {fg}; border-radius: 5px; padding: 2px 7px;"
            " font-size: 10px; font-weight: 800;"
        )
        self.platform_chip.setVisible(True)

    def _tick(self, force: bool = False) -> None:
        if not self.isVisible():
            return
        req = self.controller.selected_request()
        slot = self.controller.mv.selected_slot()
        if req is None or not slot.occupied:
            self.hide()
            return
        key = f"{req.platform}:{req.kind}:{req.id or req.channel_slug}"
        if key != self._current_key:
            self._current_key = key
            self._platform_data = {}
            self._platform_ts = 0.0
            self._platform_loading = False
            force = True
        now = time.time()
        if force or (not self._platform_loading and now - self._platform_ts > 6.0):
            self._fetch_platform(req, key)
        props: dict = {}
        try:
            props = slot.player.get_properties(MPV_PROPS, timeout=0.35)
        except Exception:  # noqa: BLE001
            props = {}
        self._render(req, slot, props, self._platform_data)
        self.footer.setText(
            f"Atualizado às {datetime.now().strftime('%H:%M:%S')} · dados da API {PLATFORM_NAMES.get(req.platform, req.platform)} + mpv IPC"
        )

    def _fetch_platform(self, req, key: str) -> None:
        adapter = self.controller.adapters.get(req.platform)
        if adapter is None:
            self._platform_ts = time.time()
            return
        self._platform_loading = True

        def on_done(data, k=key) -> None:
            self._platform_loading = False
            if k != self._current_key:
                return
            self._platform_ts = time.time()
            self._platform_data = dict(data) if isinstance(data, dict) else {}
            if self.isVisible():
                self._tick()

        def on_error(_msg, _tb, k=key) -> None:
            self._platform_loading = False
            if k == self._current_key:
                self._platform_ts = time.time()

        try:
            run_async(lambda: adapter.live_stats(req), on_done=on_done, on_error=on_error)
        except Exception:  # noqa: BLE001
            self._platform_loading = False
            self._platform_ts = time.time()

    # -- renderização ------------------------------------------------------------
    @staticmethod
    def _rows(rows: list[tuple[str, object]]) -> str:
        out = ['<table width="100%" cellspacing="0" cellpadding="3">']
        for label, value in rows:
            if value is None:
                continue
            txt = str(value).strip()
            if not txt:
                continue
            out.append(
                f'<tr><td width="42%" valign="top" style="color:#adadb8;">{_esc(label)}</td>'
                f'<td valign="top" style="color:#efeff1; font-weight:600;">{_esc(txt)}</td></tr>'
            )
        out.append("</table>")
        return "".join(out)

    @staticmethod
    def _section(title: str) -> str:
        return (
            f'<div style="color:{APP_ACCENT}; font-size:11px; font-weight:800; '
            f'letter-spacing:0.6px; margin-top:10px; margin-bottom:2px;">{_esc(title)}</div>'
        )

    def _render(self, req, slot, props: dict, pdata: dict) -> None:
        plan = slot.plan
        platform = req.platform
        self._apply_platform_chip(platform)
        channel = str(pdata.get("channel") or req.channel or req.channel_slug or "Canal")
        title = str(pdata.get("title") or (plan.title if plan else "") or req.title or "")
        self.subtitle.setText(f"{channel} — {title}" if title else channel)

        # ----- transmissão / plataforma -----
        is_live = bool(req.kind == "live")
        started = str(pdata.get("started_at") or "")
        uptime_txt = ""
        start_txt = ""
        dt = parse_datetime(started)
        if dt is not None:
            start_txt = dt.astimezone().strftime("%d/%m/%Y %H:%M:%S")
            if is_live:
                uptime_txt = _fmt_uptime((datetime.now(timezone.utc) - dt).total_seconds())
        viewers_txt = ""
        v = pdata.get("viewers")
        views_text = str(pdata.get("views_text") or "").strip()
        if isinstance(v, (int, float)) and v > 0:
            viewers_txt = f"{_fmt_int(v)} ({format_count(v)})"
        elif views_text:
            viewers_txt = views_text
        followers_txt = ""
        f = pdata.get("followers")
        if isinstance(f, (int, float)) and f > 0:
            followers_txt = f"{_fmt_int(f)} ({format_count(f)})"
        elif str(pdata.get("subscribers_text") or "").strip():
            followers_txt = str(pdata.get("subscribers_text")).strip()
        langs = str(pdata.get("language") or "").strip().upper()
        tags = ", ".join(str(t) for t in (pdata.get("tags") or []) if t)

        rows_stream: list[tuple[str, object]] = [
            ("Plataforma", pdata.get("platform_label") or PLATFORM_NAMES.get(platform, platform)),
            ("Canal", channel),
            ("Título", title),
            ("Categoria / jogo", pdata.get("category") or req.extra.get("category")),
            ("Espectadores agora", viewers_txt),
            ("Seguidores / inscritos", followers_txt),
            ("Curtidas", pdata.get("like_count")),
            ("Início da live", start_txt),
            ("Tempo no ar", uptime_txt),
            ("Idioma", langs),
            ("Tags", tags),
            ("Verificado", "Sim" if pdata.get("verified") else None),
            ("Conteúdo adulto", "Sim" if pdata.get("is_mature") else None),
            ("Canal criado em", parse_datetime(pdata.get("channel_created_at")).astimezone().strftime("%d/%m/%Y")
             if parse_datetime(pdata.get("channel_created_at")) is not None else pdata.get("channel_created_at")),
            ("ID do canal", pdata.get("channel_id") or req.channel_id),
            ("ID do vídeo", pdata.get("video_id") or (req.id if req.kind != "live" or platform == "youtube" else "")),
            ("Login / slug", req.channel_slug),
            ("Tipo", "AO VIVO" if is_live else ("VOD" if req.kind == "vod" else "Vídeo")),
            ("Protocolo", pdata.get("protocol") or ("HLS" if is_live else "DASH/HTTPS")),
            ("API / fonte dos dados", pdata.get("api")),
        ]

        # ----- qualidade / faixa / fonte -----
        sel_variant_label = "Auto (melhor disponível)"
        if slot.variant_id and plan is not None:
            for var in plan.variants:
                if var.id == slot.variant_id:
                    bits = [var.label]
                    if var.height:
                        bits.append(f"{var.height}p")
                    if var.fps and var.fps > 30:
                        bits.append(f"{var.fps:.0f} fps")
                    sel_variant_label = " · ".join(bits)
                    break
        audio_label = "—"
        if plan is not None and plan.audio_tracks:
            want = slot.audio_id or plan.selected_audio or ""
            for i, tr in enumerate(plan.audio_tracks):
                if tr.id == want:
                    audio_label = tr.label
                    if len(plan.audio_tracks) > 1:
                        audio_label += f"  ({i + 1}/{len(plan.audio_tracks)})"
                    break
            if audio_label == "—" and len(plan.audio_tracks) == 1:
                audio_label = plan.audio_tracks[0].label
        source_txt = ""
        if plan is not None:
            if plan.extra.get("adblock"):
                real_host = _host_of(str(plan.extra.get("variant_url") or ""))
                source_txt = "Proxy local anti-anúncio (TwitchAdSolutions)" + (f" → {real_host}" if real_host else "")
            else:
                host = _host_of(plan.url)
                source_txt = host or "local"
        rows_stream += [
            ("Qualidade selecionada", sel_variant_label),
            ("Qualidades disponíveis", str(len(plan.variants)) if plan is not None and plan.variants else None),
            ("Faixa de áudio", audio_label),
            ("Fonte do stream", source_txt),
        ]

        # ----- vídeo / mpv -----
        def pv(name):
            v = props.get(name)
            return v

        vw = pv("video-params/w") or pv("dwidth") or pv("width")
        vh = pv("video-params/h") or pv("dheight") or pv("height")
        res_txt = f"{int(vw)}×{int(vh)}" if vw and vh else ""
        screen_txt = f"{slot.video_frame.width()}×{slot.video_frame.height()}"
        vfps = pv("estimated-vf-fps") or pv("container-fps")
        fps_bits = []
        if vfps:
            try:
                fps_bits.append(f"{float(vfps):.2f} fps")
            except (TypeError, ValueError):
                pass
        cfps = pv("container-fps")
        if cfps:
            try:
                fps_bits.append(f"contêiner {float(cfps):.2f}")
            except (TypeError, ValueError):
                pass
        dfps = pv("display-fps")
        if dfps:
            try:
                fps_bits.append(f"tela {float(dfps):.0f} Hz")
            except (TypeError, ValueError):
                pass
        vcodec = _short_codec(pv("video-codec-name") or pv("video-codec"))
        acodec = _short_codec(pv("audio-codec-name") or pv("audio-codec"))
        hw = pv("hwdec-current")
        hw_txt = ""
        if hw is not None:
            hw_txt = "Não (software)" if str(hw).lower() in ("", "no", "none", "false") else str(hw)
        dropped = pv("decoder-frame-drop-count")
        fdropped = pv("frame-drop-count")
        drop_txt = ""
        if dropped is not None or fdropped is not None:
            drop_txt = f"decodificação {int(dropped or 0)} · exibição {int(fdropped or 0)}"
        pixel = " ".join(str(x) for x in (pv("video-params/pixelformat"), pv("video-params/primaries")) if x)
        rows_video: list[tuple[str, object]] = [
            ("Resolução decodificada", res_txt),
            ("Tamanho na tela", screen_txt),
            ("FPS", " · ".join(fps_bits)),
            ("Codec de vídeo", vcodec),
            ("Bitrate do vídeo", _fmt_bps(pv("video-bitrate"))),
            ("Pixel / HDR", pixel),
            ("Aceleração (hwdec)", hw_txt),
            ("Frames perdidos", drop_txt),
            ("Codec de áudio", acodec),
            ("Bitrate do áudio", _fmt_bps(pv("audio-bitrate"))),
            ("Canais de áudio", pv("audio-params/channel-count") or pv("audio-channels")),
            ("Taxa de amostragem", f"{int(pv('audio-params/samplerate') or pv('audio-samplerate'))} Hz"
             if (pv("audio-params/samplerate") or pv("audio-samplerate")) else ""),
            ("Saída de vídeo / áudio", " / ".join(str(x) for x in (pv("current-vo"), pv("current-ao")) if x)),
            ("Formato do arquivo", pv("file-format")),
        ]

        # ----- buffer / rede / reprodução -----
        cache_dur = pv("demuxer-cache-duration")
        cache_txt = ""
        try:
            if cache_dur is not None:
                cache_txt = f"{float(cache_dur):.2f} s"
        except (TypeError, ValueError):
            cache_txt = ""
        buf_state = pv("cache-buffering-state")
        buf_txt = ""
        try:
            if buf_state is not None:
                buf_txt = f"{float(buf_state):.0f}%"
        except (TypeError, ValueError):
            buf_txt = ""
        pos = pv("time-pos")
        dur = pv("duration")
        time_txt = ""
        if pos is not None and dur:
            try:
                time_txt = f"{format_duration(pos)} / {format_duration(dur)}"
            except Exception:  # noqa: BLE001
                time_txt = ""
        rows_net: list[tuple[str, object]] = [
            ("Buffer (mpv)", cache_txt),
            ("Estado do buffer", buf_txt),
            ("Velocidade de download", _fmt_rate(pv("cache-speed"))),
            ("Tempo em reprodução", time_txt),
            ("Velocidade", f"{slot.speed:g}x"),
            ("Volume / mudo", f"{int(slot.player.volume)}%{' · mudo' if slot.player.mute else ''}"),
            ("Pausado", "Sim" if slot.player.paused else "Não"),
        ]

        html_parts = [
            self._section("TRANSMISSÃO"),
            self._rows(rows_stream),
            self._section("VÍDEO (mpv)"),
            self._rows(rows_video),
            self._section("REDE, BUFFER E REPRODUÇÃO"),
            self._rows(rows_net),
        ]
        text = "".join(html_parts)
        if text != self._last_render:
            self._last_render = text
            self.body.setText(text)
