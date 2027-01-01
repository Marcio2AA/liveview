"""Plataforma YouTube: InnerTube (Início, Inscrições, Assistir mais tarde, busca, canal, curtir),
reprodução via yt-dlp + mpv (qualidades até 4K+, velocidades, faixas de áudio/dublagens),
chat ao vivo (InnerTube live_chat), login por cookies do navegador com escolha de conta Google.

Pesquisa ao vivo e detalhes: docs/research/youtube.md.
"""

from __future__ import annotations

import base64
import hashlib
import html as html_mod
import json
import re
import tempfile
import threading
import time
import traceback
import unicodedata
import urllib.parse
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

import requests

from PySide6.QtCore import QObject, QTimer, Signal

from .base import (
    AindaNaoComecou,
    AudioTrack,
    ChatAdapter,
    LoginCandidate,
    LoginSpec,
    PlatformAdapter,
    PlaybackPlan,
    StreamRequest,
    Variant,
    texto_raid,
)
from .. import browsers, config, relatorio, yt_live
from ..chat_utils import body_from_parts, chips_html
from ..polls import POLL_TYPE_VIDEO, _count_votes, merge_poll, parse_poll_renderer, poll_from_action
from ..util import ellipsis
from ..workers import run_async

ACCENT = "#ff0033"
ORIGIN = "https://www.youtube.com"
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
FALLBACK_KEY = "AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8"
FALLBACK_CV = "2.20261217.11.00"
FALLBACK_STS = 20802001

COOKIE_NAMES = (
    "SAPISID", "__Secure-3PAPISID", "__Secure-1PAPISID", "SID", "HSID", "SSID", "APISID",
    "__Secure-3PSID", "__Secure-1PSID", "LOGIN_INFO", "__Secure-3PSIDTS", "__Secure-1PSIDTS",
    "SIDCC", "__Secure-3PSIDCC", "__Secure-1PSIDCC", "VISITOR_INFO1_LIVE", "PREF",
    "__Secure-3PSIDTS", "ACCOUNT_CHOOSER", "LSID",
)

TAB_VIDEOS = "EgZ2aWRlb3PyBgQKAjoA"
TAB_LIVE = "EgdzdHJlYW1z8gYECgJ6AA%3D%3D"
TAB_ABOUT = "EgVhYm91dLgBAJIDAPIGBgoCMgBKAA%3D%3D"

LANG_NAMES = {
    "en": "English", "pt": "Português", "es": "Español", "ja": "日本語", "pl": "Polski",
    "ru": "Русский", "tr": "Türkçe", "vi": "Tiếng Việt", "de": "Deutsch", "fr": "Français",
    "it": "Italiano", "ko": "한국어", "zh": "中文", "ar": "العربية", "hi": "हिन्दी",
    "id": "Bahasa Indonesia", "nl": "Nederlands", "uk": "Українська", "th": "ไทย",
}

_AUTHOR_COLORS = ["#ff7043", "#42a5f5", "#66bb6a", "#ab47bc", "#ffca28", "#26c6da",
                  "#ec407a", "#9ccc65", "#7e57c2", "#ffa726", "#5c6bc0", "#8d6e63"]


# respostas do YouTube para o que está agendado: "This live event will begin in 3 hours.", "Premieres in 2 days"…
AGENDADO = re.compile(r"live event will begin|premieres? (?:in|will begin)", re.I)
_UNIDADES = {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800, "month": 2592000, "year": 31536000}


def _inicio_do_texto(msg: str) -> float | None:
    """Horário aproximado pela frase do YouTube, para quando a data exata não vem."""
    m = re.search(r"\bin (\d+|an?) (second|minute|hour|day|week|month|year)s?\b", msg, re.I)
    if m is None:
        return None
    return time.time() + (int(m[1]) if m[1].isdigit() else 1) * _UNIDADES[m[2].lower()]


class YouTubeAPIError(Exception):
    def __init__(self, message: str, status: int | None = None, auth_error: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.auth_error = auth_error


# ---------------------------------------------------------------------------
# Utilidades de parsing do InnerTube
# ---------------------------------------------------------------------------

def _text(node) -> str:
    if not node:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if isinstance(node.get("simpleText"), str):
            return node["simpleText"]
        if isinstance(node.get("content"), str):
            return node["content"]
        if isinstance(node.get("runs"), list):
            return "".join(str(r.get("text") or "") for r in node["runs"] if isinstance(r, dict))
    return ""


def _find_key(obj, key: str):
    """Gera todos os valores de dicionários que contenham a chave `key` (busca em profundidade)."""
    stack = [obj]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            if key in cur:
                yield cur[key]
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            for v in cur:
                if isinstance(v, (dict, list)):
                    stack.append(v)


def _find_first(obj, key: str):
    for v in _find_key(obj, key):
        return v
    return None


def _proxima(data: dict) -> str:
    """Ficha da próxima página da lista principal: o último item dela (vazio = acabou)."""
    for caminho in ("continuationItems", "richGridRenderer", "sectionListRenderer"):
        for no in _find_key(data, caminho):
            lista = no.get("contents") if isinstance(no, dict) else no
            for item in reversed(lista if isinstance(lista, list) else []):
                if isinstance(item, dict) and isinstance(item.get("continuationItemRenderer"), dict):
                    return str(_find_first(item, "token") or "")
    return ""


def _badge_overlays(lv: dict) -> list[dict]:
    tv = (((lv.get("contentImage") or {}).get("thumbnailViewModel")) or {})
    out: list[dict] = []
    for ov in (tv.get("overlays") or []):
        if not isinstance(ov, dict):
            continue
        for b in (((ov.get("thumbnailBottomOverlayViewModel") or {}).get("badges")) or []):
            vm = (b or {}).get("thumbnailBadgeViewModel")
            if isinstance(vm, dict):
                out.append(vm)
    return out


def _find_avatar_url(obj) -> str:
    """Procura uma URL de avatar de canal em renderizações do YouTube (lockup, videoRenderer, etc.)."""
    if not isinstance(obj, (dict, list)):
        return ""
    for key in ("decoratedAvatarViewModel", "channelThumbnailWithLinkRenderer"):
        node = _find_first(obj, key)
        if isinstance(node, dict):
            srcs = ((((node.get("avatar") or {}).get("avatarViewModel") or {}).get("image") or {}).get("sources")) or []
            if srcs:
                return str(srcs[-1].get("url") or "")
            thumbs = (((node.get("thumbnail") or {}).get("thumbnails")) or [])
            if thumbs:
                return str(thumbs[-1].get("url") or "")
    stack = _find_first(obj, "avatarStackViewModel")
    if isinstance(stack, dict):
        for av in (stack.get("avatars") or []):
            if not isinstance(av, dict):
                continue
            srcs = (((av.get("avatarViewModel") or {}).get("image") or {}).get("sources")) or []
            if srcs:
                return str(srcs[-1].get("url") or "")
    return ""


def parse_lockup(lv: dict) -> dict | None:
    """Normaliza um `lockupViewModel` (cartões atuais do YouTube)."""
    if not isinstance(lv, dict):
        return None
    vid = str(lv.get("contentId") or "")
    ctype = str(lv.get("contentType") or "")
    is_short_type = ctype == "LOCKUP_CONTENT_TYPE_SHORTS"
    if ctype and ctype != "LOCKUP_CONTENT_TYPE_VIDEO" and not is_short_type:
        return None
    if not vid or len(vid) != 11:
        # alguns lockups de shorts/playlists não têm id de vídeo de 11 caracteres
        if not ((ctype or "").endswith("VIDEO") or is_short_type):
            return None
    md = (((lv.get("metadata") or {}).get("lockupMetadataViewModel")) or {})
    title = _text(md.get("title"))
    rows = ((((md.get("metadata") or {}).get("contentMetadataViewModel")) or {}).get("metadataRows")) or []
    texts: list[str] = []
    channel = ""
    channel_id = ""
    channel_ref = ""
    for row in rows:
        for part in ((row or {}).get("metadataParts") or []):
            t = ((part or {}).get("text")) or {}
            content = str(t.get("content") or _text(t) or "").strip()
            if content:
                texts.append(content)
            if not channel_id:
                for run in (t.get("commandRuns") or []):
                    cmd = (((run or {}).get("onTap") or {}).get("innertubeCommand") or {})
                    ep = cmd.get("browseEndpoint") or {}
                    bid = str(ep.get("browseId") or "")
                    if bid.startswith("UC"):
                        channel_id = bid
                        channel_ref = str(ep.get("canonicalBaseUrl") or "")
                        break
    if not channel_id:
        dec = ((md.get("image") or {}).get("decoratedAvatarViewModel") or {})
        cmd = (((((dec.get("rendererContext") or {}).get("commandContext") or {}).get("onTap") or {})
                .get("innertubeCommand")) or {})
        ep = cmd.get("browseEndpoint") or {}
        bid = str(ep.get("browseId") or "")
        if bid.startswith("UC"):
            channel_id = bid
            channel_ref = str(ep.get("canonicalBaseUrl") or "")
    if texts:
        channel = texts[0]
    views_text = texts[1] if len(texts) > 1 else ""
    published = texts[2] if len(texts) > 2 else ""
    tv = (((lv.get("contentImage") or {}).get("thumbnailViewModel")) or {})
    sources = (((tv.get("image") or {}).get("sources")) or [])
    thumb = str(sources[-1].get("url") or "") if sources else ""
    avatar = _find_avatar_url(md)
    live = False
    dur_text = ""
    for b in _badge_overlays(lv):
        style = str(b.get("badgeStyle") or "")
        txt = str(b.get("text") or "")
        if "LIVE" in style or txt.upper() in ("LIVE", "AO VIVO", "UPCOMING"):
            live = "UPCOMING" not in txt.upper()
            if txt.upper() in ("UPCOMING", "EM BREVE"):
                live = False
            continue
        if re.match(r"^\d+:\d{2}(:\d{2})?$", txt):
            dur_text = txt
    # link do watch
    on_tap = _find_first(lv, "watchEndpoint")
    if not vid and isinstance(on_tap, dict):
        vid = str(on_tap.get("videoId") or "")
    if not vid:
        return None
    # O avatar do canal ganha um selo "AO VIVO" quando o canal está transmitindo agora.
    # Isso não significa que este item seja a live: VODs de lives encerradas e vídeos
    # normais do mesmo canal também carregam esse selo. Só usa o avatar como fallback
    # quando o alvo dele é exatamente este vídeo; com duração na miniatura, nunca é live.
    if not live and not dur_text:
        badge = ((md.get("image") or {}).get("decoratedAvatarViewModel") or {})
        badge = badge if isinstance(badge, dict) else {}
        live_data = badge.get("liveData") if isinstance(badge.get("liveData"), dict) else {}
        if live_data.get("liveBadgeText"):
            cmd = (((((badge.get("rendererContext") or {}).get("commandContext") or {}).get("onTap") or {})
                    .get("innertubeCommand")) or {})
            we = cmd.get("watchEndpoint") if isinstance(cmd, dict) else None
            target = str((we or {}).get("videoId") or "") if isinstance(we, dict) else ""
            if target and target == vid:
                live = True
    return {
        "video_id": vid, "title": title or "Sem título", "channel": channel,
        "channel_id": channel_id, "channel_ref": channel_ref, "thumbnail": thumb,
        "avatar": avatar,
        "live": live, "short": is_short_type,
        "duration_text": dur_text, "views_text": views_text, "published": published,
        "set_video_id": "", "later": False,
    }


def _channel_items(items: list[dict], channel: str) -> list[dict]:
    """Na página do canal os cartões vêm sem o nome dele: as visualizações ocupam o lugar."""
    for it in items:
        if channel and it.get("channel") != channel and not it.get("published"):
            if it.get("channel"):
                it["published"], it["views_text"] = it.get("views_text") or "", it["channel"]
            it["channel"] = channel
    return items


def _selected_tab_url(data: dict) -> str:
    tabs = (((data.get("contents") or {}).get("twoColumnBrowseResultsRenderer")) or {}).get("tabs") or []
    for tab in tabs:
        r = (tab or {}).get("tabRenderer") or {}
        if r.get("selected"):
            meta = ((r.get("endpoint") or {}).get("commandMetadata") or {}).get("webCommandMetadata") or {}
            return str(meta.get("url") or "")
    return ""


def parse_video_renderer(v: dict) -> dict | None:
    """Normaliza `videoRenderer`/`gridVideoRenderer` (resultados de busca e layouts antigos)."""
    if not isinstance(v, dict):
        return None
    vid = str(v.get("videoId") or "")
    if not vid:
        return None
    title = _text(v.get("title"))
    owner = (v.get("ownerText") or v.get("shortBylineText") or v.get("longBylineText") or {})
    channel = ""
    channel_id = ""
    channel_ref = ""
    if isinstance(owner, dict) and owner.get("runs"):
        r0 = owner["runs"][0] if isinstance(owner["runs"][0], dict) else {}
        channel = str(r0.get("text") or "")
        be = (((r0.get("navigationEndpoint") or {}).get("browseEndpoint")) or {})
        channel_id = str(be.get("browseId") or "")
        channel_ref = str(be.get("canonicalBaseUrl") or "")
    thumbs = (((v.get("thumbnail") or {}).get("thumbnails")) or [])
    thumb = str(thumbs[-1].get("url") or "") if thumbs else ""
    live = False
    for b in (v.get("badges") or []):
        mr = (b or {}).get("metadataBadgeRenderer") or {}
        if mr.get("style") == "BADGE_STYLE_TYPE_LIVE_NOW" or str(mr.get("label") or "").upper() in ("LIVE", "AO VIVO"):
            live = True
    views_text = _text(v.get("viewCountText"))
    if not views_text and isinstance(v.get("shortViewCountText"), dict):
        views_text = _text(v.get("shortViewCountText"))
    dur = _text(v.get("lengthText"))
    avatar = _find_avatar_url(v)
    if not avatar:
        othumbs = ((v.get("owner") or {}).get("thumbnail") or {}).get("thumbnails") if isinstance(v.get("owner"), dict) else None
        if othumbs:
            avatar = str(othumbs[-1].get("url") or "")
    return {
        "video_id": vid, "title": title or "Sem título", "channel": channel,
        "channel_id": channel_id, "channel_ref": channel_ref, "thumbnail": thumb,
        "avatar": avatar,
        "live": live, "duration_text": dur, "views_text": views_text,
        "published": _text(v.get("publishedTimeText")), "set_video_id": "", "later": False,
    }


def parse_playlist_video(pv: dict) -> dict | None:
    if not isinstance(pv, dict):
        return None
    vid = str(pv.get("videoId") or "")
    if not vid:
        return None
    thumbs = (((pv.get("thumbnail") or {}).get("thumbnails")) or [])
    thumb = str(thumbs[-1].get("url") or "") if thumbs else ""
    title = _text(pv.get("title"))
    if not title and isinstance(pv.get("title"), dict):
        title = _text(pv["title"])
    byline = _text(pv.get("shortBylineText")) or ""
    channel_ref = ""
    channel_id = ""
    owner = pv.get("shortBylineText") or {}
    if isinstance(owner, dict) and owner.get("runs"):
        r0 = owner["runs"][0] if isinstance(owner["runs"][0], dict) else {}
        be = (((r0.get("navigationEndpoint") or {}).get("browseEndpoint")) or {})
        channel_id = str(be.get("browseId") or "")
        channel_ref = str(be.get("canonicalBaseUrl") or "")
    avatar = _find_avatar_url(pv)
    return {
        "video_id": vid, "title": title or "Sem título", "channel": byline,
        "channel_id": channel_id, "channel_ref": channel_ref, "thumbnail": thumb,
        "avatar": avatar,
        "live": False, "duration_text": _text(pv.get("lengthText")), "views_text": "",
        "published": "", "set_video_id": str(pv.get("setVideoId") or ""), "later": False,
    }


def parse_channel_renderer(c: dict) -> dict | None:
    if not isinstance(c, dict):
        return None
    cid = str(c.get("channelId") or "")
    if not cid:
        return None
    title = _text(c.get("title"))
    handle = _text(c.get("subscriberCountText"))  # não é handle; mantido separado abaixo
    handle_txt = _text(c.get("videoCountText"))
    subscriber_text = _text(c.get("subscriberCountText"))
    thumbs = (((c.get("thumbnail") or {}).get("thumbnails")) or [])
    thumb = str(thumbs[-1].get("url") or "") if thumbs else ""
    if thumb.startswith("//"):
        thumb = "https:" + thumb
    return {
        "channel_id": cid, "title": title or "Canal", "channel": title or "Canal",
        "handle": "", "subscriber_text": subscriber_text, "video_count_text": handle_txt,
        "avatar": thumb, "description": _text(c.get("descriptionSnippet")),
    }


def parse_shorts(sv: dict) -> dict | None:
    """Normaliza `shortsLockupViewModel` (Short do YouTube)."""
    if not isinstance(sv, dict):
        return None
    tap = sv.get("onTap") if isinstance(sv.get("onTap"), dict) else {}
    rw = _find_first(tap, "reelWatchEndpoint")
    vid = ""
    if isinstance(rw, dict):
        vid = str(rw.get("videoId") or "")
    if not vid:
        ent = str(sv.get("entityId") or "")
        if "-" in ent:
            cand = ent.rsplit("-", 1)[-1]
            if len(cand) == 11:
                vid = cand
    if not vid:
        # fallback pela URL /shorts/<id>
        sjson = json.dumps(sv, ensure_ascii=False)
        m = re.search(r"/shorts/([A-Za-z0-9_-]{11})", sjson)
        if m:
            vid = m.group(1)
    if not vid:
        return None
    ov = sv.get("overlayMetadata") if isinstance(sv.get("overlayMetadata"), dict) else {}
    primary = ov.get("primaryText")
    title = str(primary.get("content") or _text(primary) or "") if isinstance(primary, dict) else _text(primary)
    if not title:
        acc = str(sv.get("accessibilityText") or "")
        title = acc.split(" - ver o Shorts")[0].split(",")[0].strip() if acc else "Shorts"
    views_text = ""
    second = ov.get("secondRow") if isinstance(ov.get("secondRow"), dict) else {}
    for part in (second.get("metadataParts") or []):
        txt = _text((part or {}).get("text")) if isinstance(part, dict) else ""
        if txt:
            views_text = txt
            break
    thumb = ""
    tv = ((sv.get("thumbnailViewModel") or {}).get("thumbnailViewModel") or {}).get("image") or {}
    srcs = tv.get("sources") or []
    if srcs:
        thumb = str((srcs[-1] or {}).get("url") or "")
    if not thumb and isinstance(rw, dict):
        th = ((rw.get("thumbnail") or {}).get("thumbnails")) or []
        if th:
            thumb = str((th[-1] or {}).get("url") or "")
    return {
        "video_id": vid, "title": title or "Shorts", "channel": "Shorts",
        "channel_id": "", "channel_ref": "", "thumbnail": thumb, "avatar": "",
        "live": False, "short": True, "duration_text": "Shorts",
        "views_text": views_text, "published": "", "set_video_id": "", "later": False,
    }


def walk_items(obj) -> list[dict]:
    """Extrai todos os vídeos/lives (lockup/videoRenderer/playlistVideoRenderer) de uma resposta."""
    out: list[dict] = []
    seen: set[str] = set()

    def add(item: dict | None) -> None:
        if not item:
            return
        vid = item.get("video_id")
        if not vid or vid in seen:
            return
        seen.add(vid)
        out.append(item)

    def visit(node) -> None:
        if isinstance(node, dict):
            if "lockupViewModel" in node and isinstance(node["lockupViewModel"], dict):
                add(parse_lockup(node["lockupViewModel"]))
            for sk in ("shortsLockupViewModel", "shortLockupViewModel"):
                if sk in node and isinstance(node[sk], dict):
                    add(parse_shorts(node[sk]))
            if "videoRenderer" in node and isinstance(node["videoRenderer"], dict):
                add(parse_video_renderer(node["videoRenderer"]))
            if "gridVideoRenderer" in node and isinstance(node["gridVideoRenderer"], dict):
                add(parse_video_renderer(node["gridVideoRenderer"]))
            if "playlistVideoRenderer" in node and isinstance(node["playlistVideoRenderer"], dict):
                add(parse_playlist_video(node["playlistVideoRenderer"]))
            for k, v in node.items():
                if k in ("lockupViewModel", "videoRenderer", "gridVideoRenderer", "playlistVideoRenderer",
                         "shortsLockupViewModel", "shortLockupViewModel"):
                    continue
                if isinstance(v, (dict, list)):
                    visit(v)
        elif isinstance(node, list):
            for v in node:
                visit(v)

    visit(obj)
    return out


def _parse_channel_header(data: dict) -> dict:
    md = ((data.get("metadata") or {}).get("channelMetadataRenderer")) or {}
    header = data.get("header") or {}
    ph = header.get("pageHeaderRenderer") or {}
    title = str(md.get("title") or ph.get("pageTitle") or "")
    avatar = ""
    md_thumbs = ((md.get("avatar") or {}).get("thumbnails")) or []
    if md_thumbs:
        avatar = str(md_thumbs[-1].get("url") or "")
    handle = ""
    subscribers = ""
    rows = (((((ph.get("content") or {}).get("pageHeaderViewModel") or {}).get("metadata") or {})
             .get("contentMetadataViewModel") or {}).get("metadataRows")) or []
    for row in rows:
        for part in ((row or {}).get("metadataParts") or []):
            t = ((part or {}).get("text")) or {}
            txt = str(t.get("content") or _text(t) or "").strip()
            if txt.startswith("@") and not handle:
                handle = txt
            if ("inscrit" in txt.lower() or "subscriber" in txt.lower()) and not subscribers:
                subscribers = txt
    if not avatar:
        dec = ((((ph.get("content") or {}).get("pageHeaderViewModel") or {}).get("image") or {})
               .get("decoratedAvatarViewModel") or {})
        srcs = ((((dec.get("avatar") or {}).get("avatarViewModel") or {}).get("image") or {}).get("sources")) or []
        if srcs:
            avatar = str(srcs[-1].get("url") or "")
    vanity = str(md.get("vanityChannelUrl") or "")
    if not handle and "@" in vanity:
        handle = "@" + vanity.split("@", 1)[1].strip("/")
    return {
        "channel_id": str(md.get("externalId") or ""), "title": title, "handle": handle,
        "avatar": avatar, "description": str(md.get("description") or "").strip(),
        "subscriber_text": subscribers, "vanity_url": vanity,
    }


# ---------------------------------------------------------------------------
# Cliente InnerTube
# ---------------------------------------------------------------------------

class YouTubeClient:
    # o YouTube Music (`ytmusic.py`) fala o mesmo protocolo, com outro endereço e outro nome de cliente
    ORIGEM = ORIGIN
    CLIENTE, CLIENTE_ID = "WEB", "1"
    CV_RESERVA = FALLBACK_CV
    ARQUIVO_BOOT = "youtube_boot.json"

    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
        self._boot: dict | None = None
        self._avatar_cache: dict[str, str] = {}
        self._avatar_falhas: dict[str, float] = {}
        self.cookies: dict[str, str] = {}
        self.authuser = "0"
        self.page_id = ""
        # Renovação de cookies: o adaptador registra callbacks para persistir cookies
        # rotacionados pelo YouTube (Set-Cookie) e para tentar reler o navegador em 401/403.
        self.on_cookies_changed = None
        self.on_auth_refresh = None
        self._auth_lock = threading.RLock()

    # -- bootstrap (chave, versão do client, visitor, STS) -------------------------
    def _boot_file(self) -> Path:
        return config.cache_dir() / self.ARQUIVO_BOOT

    def _load_boot_cache(self) -> dict | None:
        try:
            data = json.loads(self._boot_file().read_text(encoding="utf-8"))
            if isinstance(data, dict) and time.time() - float(data.get("ts") or 0) < 6 * 3600 and data.get("key") \
                    and data.get("visitor") and isinstance((data.get("ctx") or {}).get("client"), dict):
                return data
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        return None

    def _boot_velho(self) -> bool:
        """A configuração de emergência (sem rede) só vale por um minuto."""
        return bool(self._boot.get("emergencia")) and time.time() - self._boot["ts"] > 60

    def boot(self, force: bool = False) -> dict:
        if self._boot is not None and not force and not self._boot_velho():
            return self._boot
        cached = None if force else self._load_boot_cache()
        if cached is not None:
            self._boot = cached
            return cached
        boot: dict = {}
        try:
            html = self.session.get(self.ORIGEM + "/?hl=pt-BR&gl=BR", timeout=25).text
            m = re.search(r"ytcfg\.set\((\{.*?\})\);", html)
            if m:
                cfg = json.loads(m.group(1))
                key = str(cfg.get("INNERTUBE_API_KEY") or "")
                cv = str(cfg.get("INNERTUBE_CLIENT_VERSION") or cfg.get("INNERTUBE_CONTEXT_CLIENT_VERSION") or "")
                if key and cv:
                    client_ctx = dict(((cfg.get("INNERTUBE_CONTEXT") or {}).get("client")) or {})
                    visitor = str(cfg.get("VISITOR_DATA") or client_ctx.get("visitorData") or "")
                    hl = str(cfg.get("INNERTUBE_CONTEXT_HL") or client_ctx.get("hl") or "pt")
                    gl = str(cfg.get("INNERTUBE_CONTEXT_GL") or client_ctx.get("gl") or "BR")
                    boot = {
                        "key": key, "cv": cv, "visitor": visitor,
                        "sts": int(cfg.get("STS") or FALLBACK_STS),
                        "ctx": {"client": {"hl": hl, "gl": gl, "visitorData": visitor,
                                           "clientName": self.CLIENTE, "clientVersion": cv}},
                        "ts": time.time(),
                    }
        except Exception:  # noqa: BLE001
            boot = {}
        if not boot:
            boot = {
                "key": FALLBACK_KEY, "cv": self.CV_RESERVA, "visitor": "", "sts": FALLBACK_STS,
                "ctx": {"client": {"hl": "pt", "gl": "BR", "visitorData": "", "clientName": self.CLIENTE,
                                   "clientVersion": self.CV_RESERVA}},
                "ts": time.time(), "emergencia": True,
            }
        self._boot = boot
        if boot.get("emergencia"):
            return boot                       # não vai para o disco
        try:
            self._boot_file().write_text(json.dumps(boot), encoding="utf-8")
        except OSError:
            pass
        return boot

    # -- autenticação por cookies ----------------------------------------------------
    def set_auth(self, cookies: dict | None, authuser: str = "0", page_id: str = "") -> None:
        clean: dict[str, str] = {}
        for k, v in (cookies or {}).items():
            if isinstance(k, str) and isinstance(v, str) and k in COOKIE_NAMES and v:
                clean[k] = v
        with self._auth_lock:
            self.cookies = clean
            self.authuser = str(authuser or "0")
            self.page_id = str(page_id or "")
        # Não deixa cookies de uma conta anterior no jar do requests (o header Cookie explícito
        # é quem autentica, mas o GET de bootstrap usa o jar).
        try:
            for c in list(self.session.cookies):
                dom = str(getattr(c, "domain", "") or "")
                if "youtube.com" in dom or "google.com" in dom:
                    self.session.cookies.clear(dom, getattr(c, "path", "/"), str(c.name))
        except Exception:  # noqa: BLE001
            pass

    def clear_auth(self) -> None:
        with self._auth_lock:
            self.cookies = {}
            self.authuser = "0"
            self.page_id = ""

    @property
    def logged_in(self) -> bool:
        with self._auth_lock:
            return bool(self.cookies.get("LOGIN_INFO") and (self.cookies.get("SAPISID") or self.cookies.get("__Secure-3PAPISID") or self.cookies.get("__Secure-1PAPISID")))

    def _cookie_header(self, cookies: dict[str, str] | None = None) -> str:
        src = self.cookies if cookies is None else cookies
        return "; ".join(f"{k}={v}" for k, v in src.items() if k in COOKIE_NAMES)

    def _auth_headers(self, authuser: str | None = None, page_id: str | None = None) -> dict:
        with self._auth_lock:
            cookies = dict(self.cookies)
            user = str(authuser if authuser is not None else self.authuser)
            pid = self.page_id if page_id is None else page_id
        ts = str(int(time.time()))
        parts: list[str] = []
        for prefix, name in (("SAPISIDHASH", "SAPISID"), ("SAPISID1PHASH", "__Secure-1PAPISID"), ("SAPISID3PHASH", "__Secure-3PAPISID")):
            val = cookies.get(name)
            if not val and name == "SAPISID":
                val = cookies.get("__Secure-3PAPISID") or cookies.get("__Secure-1PAPISID")
            if val:
                h = hashlib.sha1(f"{ts} {val} {self.ORIGEM}".encode("utf-8")).hexdigest()
                parts.append(f"{prefix} {ts}_{h}")
        headers = {
            "Authorization": " ".join(parts), "X-Origin": self.ORIGEM, "Origin": self.ORIGEM,
            "X-Goog-AuthUser": user,
            "Cookie": self._cookie_header(cookies), "X-Youtube-Bootstrap-Logged-In": "true",
        }
        if pid:
            headers["X-Goog-PageId"] = pid
        return headers

    def _merge_response_cookies(self, response) -> bool:
        """Aplica cookies rotacionados pelo YouTube (Set-Cookie) ao jar em memória."""
        try:
            jar = list(response.cookies)
        except Exception:  # noqa: BLE001
            return False
        if not jar:
            return False
        now = time.time()
        changed = False
        with self._auth_lock:
            for c in jar:
                name = str(getattr(c, "name", "") or "")
                if name not in COOKIE_NAMES:
                    continue
                val = str(getattr(c, "value", "") or "")
                expired = False
                try:
                    is_exp = getattr(c, "is_expired", None)
                    if callable(is_exp):
                        expired = bool(is_exp(now))
                    else:
                        exp = getattr(c, "expires", None)
                        expired = bool(exp and float(exp) <= now)
                except Exception:  # noqa: BLE001
                    exp = getattr(c, "expires", None)
                    try:
                        expired = bool(exp and float(exp) <= now)
                    except (TypeError, ValueError):
                        expired = False
                if not val or expired:
                    if self.cookies.pop(name, None) is not None:
                        changed = True
                elif self.cookies.get(name) != val:
                    self.cookies[name] = val
                    changed = True
            snapshot = dict(self.cookies)
        if changed and callable(self.on_cookies_changed):
            try:
                self.on_cookies_changed(snapshot)
            except Exception:  # noqa: BLE001
                pass
        return changed

    @staticmethod
    def _data_logged_out(data: dict) -> bool:
        if not isinstance(data, dict):
            return False
        ctx = data.get("responseContext")
        if not isinstance(ctx, dict):
            return False
        for track in ctx.get("serviceTrackingParams") or []:
            if not isinstance(track, dict):
                continue
            for p in track.get("params") or []:
                if (isinstance(p, dict) and p.get("key") == "logged_in"
                        and str(p.get("value")) == "0"):
                    return True
        return False

    @staticmethod
    def _response_looks_unauthenticated(response) -> bool:
        if getattr(response, "status_code", None) == 401:
            return True
        try:
            low = str(getattr(response, "text", "") or "").lower()
        except Exception:  # noqa: BLE001
            low = ""
        return any(m in low for m in (
            "unauthenticated", "login_required", "must be signed in", "not signed in",
            '"logged_in":0', '"logged_in": 0',
        ))

    @staticmethod
    def _response_is_permission_denied(response) -> bool:
        try:
            low = str(getattr(response, "text", "") or "").lower()
        except Exception:  # noqa: BLE001
            low = ""
        return any(m in low for m in (
            "permission_denied", "the caller does not have permission", "does not have permission",
        ))

    def _try_refresh_auth(self) -> bool:
        cb = self.on_auth_refresh
        if not callable(cb):
            return False
        try:
            return bool(cb())
        except Exception:  # noqa: BLE001
            return False

    def _context_for(self, page_id: str) -> dict:
        ctx = json.loads(json.dumps(self.boot()["ctx"]))
        if page_id:
            user = ctx.get("user") if isinstance(ctx.get("user"), dict) else {}
            user["onBehalfOfUser"] = page_id
            ctx["user"] = user
        return ctx

    def innertube(self, endpoint: str, body: dict, *, auth: bool = False, authuser: str | None = None,
                 referer: str | None = None, timeout: int | tuple = 25, page_id: str | None = None,
                 closed_poll_ok: bool = False) -> dict:
        boot = self.boot()
        pid = self.page_id if page_id is None else page_id
        url = f"{self.ORIGEM}/youtubei/v1/{endpoint}?key={boot['key']}&prettyPrint=false"
        refreshed = False
        while True:
            with self._auth_lock:
                has_cookies = bool(self.cookies)
            headers = {
                "Content-Type": "application/json", "Accept": "application/json",
                "X-YouTube-Client-Name": self.CLIENTE_ID, "X-YouTube-Client-Version": boot["cv"],
                "X-Goog-Visitor-Id": boot.get("visitor") or "", "Origin": self.ORIGEM,
                "Referer": referer or (self.ORIGEM + "/"), "X-Goog-Api-Format-Version": "1",
            }
            if auth and has_cookies:
                headers.update(self._auth_headers(authuser, page_id))
                if referer:
                    headers["Referer"] = referer
            # `onBehalfOfUser` (canal de marca) só faz sentido em chamadas autenticadas; em chamadas
            # anônimas o YouTube recusaria o contexto pedindo credenciais.
            ctx_pid = pid if (auth and has_cookies) else ""
            try:
                r = self.session.post(url, headers=headers, json={"context": self._context_for(ctx_pid), **body}, timeout=timeout)
            except requests.RequestException as exc:
                raise YouTubeAPIError(f"Falha de rede ao falar com o YouTube: {exc}") from exc
            if auth and has_cookies:
                self._merge_response_cookies(r)
            if r.status_code in (401, 403):
                if closed_poll_ok and not auth:
                    return {"_http_status": r.status_code}
                auth_failure = self._response_looks_unauthenticated(r)
                permission_denied = r.status_code == 403 and self._response_is_permission_denied(r)
                if (auth and has_cookies and not refreshed and not permission_denied
                        and (auth_failure or r.status_code == 403)):
                    refreshed = True
                    if self._try_refresh_auth():
                        continue
                if auth_failure:
                    raise YouTubeAPIError(
                        "Sessão do YouTube expirada ou sem permissão. Entre na sua conta novamente.",
                        status=r.status_code, auth_error=True,
                    )
                raise YouTubeAPIError(
                    f"O YouTube não permitiu esta ação (HTTP {r.status_code}).",
                    status=r.status_code, auth_error=False,
                )
            if r.status_code >= 400:
                if closed_poll_ok:
                    return {"_http_status": r.status_code}
                raise YouTubeAPIError(f"O YouTube recusou a requisição (HTTP {r.status_code}).", status=r.status_code)
            try:
                data = r.json()
            except ValueError as exc:
                if closed_poll_ok:
                    return {"_http_status": r.status_code, "_empty": True}
                raise YouTubeAPIError("Resposta inválida do YouTube.") from exc
            data = data if isinstance(data, dict) else {}
            # Sessão expirada também pode vir em HTTP 200 com logged_in=0 no responseContext.
            if (auth and has_cookies and not refreshed and self._data_logged_out(data)
                    and self._try_refresh_auth()):
                refreshed = True
                continue
            return data

    @staticmethod
    def _assert_logged_in(data: dict) -> None:
        if YouTubeClient._data_logged_out(data):
            raise YouTubeAPIError("Sua sessão do YouTube expirou. Entre na sua conta novamente.", status=401, auth_error=True)

    # -- leituras públicas -----------------------------------------------------------
    def search(self, query: str, *, live_only: bool = False) -> dict:
        body: dict = {"query": query}
        if live_only:
            body["params"] = "EgJAAQ%3D%3D"
        data = self.innertube("search", body)
        videos = walk_items(data)
        channels: list[dict] = []
        seen: set[str] = set()
        for cr in _find_key(data, "channelRenderer"):
            ch = parse_channel_renderer(cr if isinstance(cr, dict) else {})
            if ch and ch["channel_id"] not in seen:
                seen.add(ch["channel_id"])
                channels.append(ch)
        videos = self._fill_missing_avatars(videos, fetch=True)
        return {"videos": videos, "channels": channels, "cursor": _proxima(data)}

    def search_more(self, token: str) -> dict:
        """Página seguinte de uma busca: {"videos", "cursor"} (cursor vazio = acabou)."""
        data = self.innertube("search", {"continuation": token})
        return {"videos": self._fill_missing_avatars(walk_items(data), fetch=False), "cursor": _proxima(data)}

    def player_info(self, video_id: str, *, auth: bool = False) -> dict:
        """Metadados do `player` (sem URLs de mídia; usado para estado da live e estatísticas).

        Usa a sessão autenticada (`auth=True`) quando há login: sem os cookies o YouTube responde
        LOGIN_REQUIRED ("confirme que você não é um robô") e o estado da live viria vazio/falso.
        """
        boot = self.boot()
        data = self.innertube("player", {
            "videoId": video_id,
            "contentCheckOk": True, "racyCheckOk": True,
            "context": dict(boot["ctx"], client=dict(boot["ctx"]["client"])),
            "playbackContext": {"contentPlaybackContext": {"signatureTimestamp": boot.get("sts") or FALLBACK_STS}},
        }, auth=bool(auth))
        vd = data.get("videoDetails") or {}
        ps = data.get("playabilityStatus") or {}
        pm = ((data.get("microformat") or {}).get("playerMicroformatRenderer") or {})
        lbd = pm.get("liveBroadcastDetails") if isinstance(pm.get("liveBroadcastDetails"), dict) else {}
        sd = data.get("streamingData") if isinstance(data.get("streamingData"), dict) else {}
        status = str(ps.get("status") or "")
        is_live_content = "isLiveContent" in vd
        is_live = bool(vd.get("isLive"))
        if isinstance(lbd, dict) and lbd:
            if "isLiveNow" in lbd:
                is_live = bool(lbd.get("isLiveNow"))
            elif lbd.get("endTimestamp") and not lbd.get("startTimestamp"):
                is_live = False
        return {
            "video_id": video_id, "title": str(vd.get("title") or pm.get("title") or ""),
            "is_live": is_live,
            "is_live_content": bool(vd.get("isLiveContent")) if is_live_content else False,
            "live_now": (bool(lbd.get("isLiveNow")) if (isinstance(lbd, dict) and "isLiveNow" in lbd) else None),
            "status": status,
            "reason": str(ps.get("reason") or ""),
            "channel_id": str(vd.get("channelId") or pm.get("externalChannelId") or ""),
            "author": str(vd.get("author") or pm.get("ownerChannelName") or ""),
            "view_count": str(vd.get("viewCount") or pm.get("viewCount") or ""),
            "start_timestamp": str(lbd.get("startTimestamp") or "") if isinstance(lbd, dict) else "",
            "end_timestamp": str(lbd.get("endTimestamp") or "") if isinstance(lbd, dict) else "",
            "category": str(pm.get("category") or ""),
            "publish_date": str(pm.get("publishDate") or ""),
            "duration": int(vd.get("lengthSeconds") or 0),
            "hls_manifest_url": bool(sd.get("hlsManifestUrl")),
            "live_stream_offline": status == "LIVE_STREAM_OFFLINE",
            "playback_tracking": data.get("playbackTracking") if isinstance(data.get("playbackTracking"), dict) else {},
        }

    # e periodicamente (watchtime) — ver docs/research/youtube.md §1.12.
    def playback_tracking(self, video_id: str) -> dict:
        """URLs base do beacon de videostats para o vídeo (``playbackTracking`` do ``player``)."""
        info = self.player_info(video_id, auth=self.logged_in)
        pt = info.get("playback_tracking") if isinstance(info.get("playback_tracking"), dict) else {}
        out: dict = {}
        for key in ("videostatsPlaybackUrl", "videostatsWatchtimeUrl", "videostatsDelayplayUrl", "atrUrl", "ptrackingUrl"):
            node = pt.get(key)
            url = str((node or {}).get("baseUrl") or "") if isinstance(node, dict) else ""
            if url:
                out[key] = url
        return out

    @staticmethod
    def _stats_cpn() -> str:
        import random as _random
        import string as _string
        alphabet = _string.ascii_letters + _string.digits + "_-"
        return "".join(_random.choice(alphabet) for _ in range(16))

    def _stats_url(self, url: str, *, cpn: str, extra: dict | None = None) -> str:
        """Troca o host ``s.youtube.com`` por ``www.youtube.com`` (aceita cookies/POST) e completa os parâmetros."""
        if not url:
            return ""
        parts = urllib.parse.urlsplit(url)
        if parts.netloc.endswith("s.youtube.com"):
            parts = parts._replace(netloc="www.youtube.com")
        q = dict(urllib.parse.parse_qsl(parts.query, keep_blank_values=True))
        boot = self.boot()
        q.setdefault("ver", "2")
        q.setdefault("c", self.CLIENTE)
        q.setdefault("cver", boot["cv"])
        if cpn:
            q["cpn"] = cpn
        for k, v in (extra or {}).items():
            if v is not None and v != "":
                q[k] = str(v)
        return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(q)))

    def _stats_post(self, url: str, params: dict, *, authuser: str | None = None, page_id: str | None = None) -> bool:
        if not url:
            return False
        headers = {
            "User-Agent": UA, "Origin": self.ORIGEM, "Referer": self.ORIGEM + "/",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        data = dict(params)
        boot = self.boot()
        data.setdefault("ver", "2")
        data.setdefault("c", self.CLIENTE)
        data.setdefault("cver", boot["cv"])
        if self.cookies:
            # beacon autenticado: cookies + SAPISIDHASH (é o que liga o vídeo à conta/histórico)
            auth = self._auth_headers(authuser if authuser is not None else self.authuser,
                                      page_id if page_id is not None else self.page_id)
            cookie = auth.pop("Cookie", "")
            headers.update(auth)
            if cookie:
                headers["Cookie"] = cookie
        try:
            r = self.session.post(url, data=data, headers=headers, timeout=(4, 10), allow_redirects=False)
        except requests.RequestException:
            return False
        return r.status_code < 400

    def record_playback_start(self, video_id: str, *, seconds: float = 0.0) -> dict:
        """Envia ``/api/stats/playback`` + ``atr`` (início da reprodução). Devolve o contexto da sessão.

        O contexto (``cpn``, ``length``, ``plid``) é reutilizado nos ``watchtime`` seguintes.
        """
        if not (self.logged_in and video_id):
            return {}
        try:
            tracking = self.playback_tracking(video_id)
        except YouTubeAPIError:
            return {}
        if not tracking:
            return {}
        cpn = self._stats_cpn()
        now = int(time.time() * 1000)
        length = ""
        try:
            mm = urllib.parse.parse_qs(urllib.parse.urlsplit(tracking.get("videostatsPlaybackUrl") or "").query)
            length = (mm.get("len") or [""])[0]
        except Exception:  # noqa: BLE001
            length = ""
        session = {"cpn": cpn, "video_id": video_id, "length": length, "tracking": tracking, "started": now,
                   "last": 0.0, "authuser": self.authuser, "page_id": self.page_id}
        pb = self._stats_url(tracking.get("videostatsPlaybackUrl") or "", cpn=cpn, extra={
            "pbt": str(now), "bt": str(now), "et": str(now), "rt": str(int(seconds * 1000)),
            "rtn": "0", "state": "playing", "ve": "2"})
        self._stats_post(pb, {}, authuser=session["authuser"], page_id=session["page_id"])
        atr = self._stats_url(tracking.get("atrUrl") or "", cpn=cpn)
        if atr:
            self._stats_post(atr, {}, authuser=session["authuser"], page_id=session["page_id"])
        self._last_playback = session
        return session

    def record_playback_watchtime(self, session: dict, *, seconds: float, state: str = "playing",
                                  ended: bool = False) -> bool:
        """Envia ``/api/stats/watchtime`` (progresso) para o histórico da conta."""
        if not isinstance(session, dict) or not session.get("tracking") or not self.logged_in:
            return False
        now = int(time.time() * 1000)
        last_ms = int(float(session.get("last") or 0) * 1000)
        cur_ms = int(max(0.0, float(seconds or 0)) * 1000)
        if cur_ms <= last_ms and state == "playing" and not ended:
            return True
        extra = {
            "cpn": session.get("cpn") or "", "docid": session.get("video_id") or "",
            "len": session.get("length") or "", "el": "detailpage", "ns": "yt",
            "st": str(last_ms), "et": str(cur_ms), "state": state, "cmt": str(cur_ms),
            "final": "1" if ended else "0",
        }
        url = self._stats_url(session["tracking"].get("videostatsWatchtimeUrl") or "", cpn=str(session.get("cpn") or ""), extra=extra)
        ok = self._stats_post(url, {k: v for k, v in extra.items() if v != ""},
                              authuser=str(session.get("authuser") or self.authuser),
                              page_id=str(session.get("page_id") or ""))
        if ok:
            session["last"] = float(seconds or 0)
        return ok

    def record_playback_end(self, session: dict, *, seconds: float) -> bool:
        """Fecha a sessão: watchtime final (``state=ended``) para o vídeo entrar no histórico."""
        if not isinstance(session, dict) or not session.get("tracking"):
            return False
        ok = self.record_playback_watchtime(session, seconds=seconds, state="ended", ended=True)
        self._last_playback = None
        return ok

    def stream_live_state(self, video_id: str) -> bool | None:
        """True = ao vivo, False = encerrado/offline, None = incerto (não fechar a tela)."""
        try:
            info = self.player_info(video_id, auth=self.logged_in)
        except Exception:  # noqa: BLE001
            return None
        status = info.get("status") or ""
        if info.get("live_now") is not None:
            if info.get("live_now"):
                return True
            if status == "LIVE_STREAM_OFFLINE" or info.get("is_live_content") or info.get("end_timestamp"):
                return False
            return False if status == "OK" else None
        if status == "LIVE_STREAM_OFFLINE":
            return False
        if status == "OK":
            if info.get("is_live"):
                return True
            if info.get("is_live_content"):
                return False
            # não é mais uma live (ex.: virou vídeo comum) — para uma tela de live, encerrou
            return False if info.get("title") else None
        # LOGIN_REQUIRED / ERROR / UNPLAYABLE: o YouTube não confirmou nada
        if info.get("is_live"):
            return True
        return None

    @staticmethod
    def _parse_subscribed(owner: dict) -> bool:
        """Descobre se o usuário já é inscrito no canal a partir do bloco `videoOwnerRenderer`."""
        if not isinstance(owner, dict):
            return False
        sb = _find_first(owner, "subscribeButtonRenderer")
        if isinstance(sb, dict) and isinstance(sb.get("subscribed"), bool):
            return bool(sb["subscribed"])
        val = _find_first(owner, "subscribed")
        if isinstance(val, bool):
            return val
        # fallback pelos textos dos botões (pt-BR / en)
        texts: list[str] = []
        for key in ("buttonText", "subscribedButtonText", "unsubscribedButtonText"):
            for node in _find_key(owner, key):
                txt = _text(node).strip().lower()
                if txt:
                    texts.append(txt)
        for txt in texts:
            if any(k in txt for k in ("cancelar inscri", "inscrito", "unsubscribe", "subscribed")):
                return True
        for txt in texts:
            if any(k in txt for k in ("inscrever-se", "inscreva-se", "subscribe")):
                return False
        return False

    def set_subscription(self, channel_id: str, subscribe: bool) -> bool:
        """Inscreve-se (`subscribe=True`) ou cancela a inscrição no canal."""
        channel_id = (channel_id or "").strip()
        if not channel_id:
            raise YouTubeAPIError("Canal do YouTube inválido.")
        if not self.logged_in:
            raise YouTubeAPIError(
                "Entre na sua conta YouTube para se inscrever nos canais.", status=401, auth_error=True
            )
        endpoint = "subscription/subscribe" if subscribe else "subscription/unsubscribe"
        body = {
            "channelIds": [channel_id],
            "params": "EgIIAhgA" if subscribe else "CgIIAhgA",
        }
        data = self.innertube(endpoint, body, auth=True, referer=ORIGIN)
        for act in (data.get("actions") or []):
            if not isinstance(act, dict):
                continue
            upd = act.get("updateSubscribeButtonAction") or act.get("updateSubscriptionButtonAction")
            if isinstance(upd, dict) and isinstance(upd.get("subscribed"), bool):
                return bool(upd["subscribed"])
        sv = _find_first(data, "subscribed")
        if isinstance(sv, bool):
            return sv
        raw = json.dumps(data, ensure_ascii=False).lower()
        if '"error"' in raw or "status_failed" in raw:
            if "sign in" in raw or "login" in raw or "unauth" in raw:
                raise YouTubeAPIError(
                    "Entre na sua conta YouTube para se inscrever nos canais.", status=401, auth_error=True
                )
            raise YouTubeAPIError("O YouTube não permitiu atualizar a inscrição neste canal.")
        return bool(subscribe)

    def next_info(self, video_id: str, *, auth: bool | None = None) -> dict:
        """Informações da página de assistir: título, canal, curtidas, chat, relacionados."""
        use_auth = self.logged_in if auth is None else bool(auth)
        data = self.innertube("next", {"videoId": video_id}, auth=use_auth, referer=f"{ORIGIN}/watch?v={video_id}")
        info: dict = {
            "video_id": video_id, "title": "", "channel": "", "channel_id": "", "channel_ref": "",
            "avatar": "", "subscriber_text": "", "views_text": "", "published": "", "description": "",
            "is_live": False, "like_status": "INDIFFERENT", "like_count": "",
            "subscribed": False,
            "chat_continuation": "", "chat_replay": False, "chat_available": False, "chat_message": "",
            "related": [],
        }
        contents = data.get("contents") or {}
        twocol = contents.get("twoColumnWatchNextResults") or {}
        results = ((twocol.get("results") or {}).get("results") or {}).get("contents") or []
        primary = None
        secondary = None
        for c in results:
            if not isinstance(c, dict):
                continue
            if "videoPrimaryInfoRenderer" in c and primary is None:
                primary = c["videoPrimaryInfoRenderer"]
            if "videoSecondaryInfoRenderer" in c and secondary is None:
                secondary = c["videoSecondaryInfoRenderer"]
        if isinstance(primary, dict):
            info["title"] = _text(primary.get("title"))
            vcr = (((primary.get("viewCount") or {}).get("videoViewCountRenderer")) or {})
            info["views_text"] = _text(vcr.get("viewCount")) or ""
            info["is_live"] = bool(vcr.get("isLive"))
            info["published"] = _text(primary.get("relativeDateText")) or _text(primary.get("dateText"))
            ps = json.dumps(primary, ensure_ascii=False)
            ms = re.search(r'"likeStatus":\s*"(LIKE|DISLIKE|INDIFFERENT)"', ps)
            if ms:
                info["like_status"] = ms.group(1)
            mc = re.search(
                r'"(?:expandedLikeCountIfIndifferent|likeCountIfIndifferent|expandedLikeCountIfLiked|likeCountIfLiked'
                r'|expandedLikeCountIfDisliked|likeCountIfDisliked)":\s*(?:\{[^{}]*?"content":\s*)?"([^"]+)"', ps)
            if mc:
                info["like_count"] = mc.group(1)
        if isinstance(secondary, dict):
            owner = ((((secondary.get("owner") or {}).get("videoOwnerRenderer")) or {}))
            oruns = ((owner.get("title") or {}).get("runs")) or []
            if oruns and isinstance(oruns[0], dict):
                info["channel"] = str(oruns[0].get("text") or "")
                be = (((oruns[0].get("navigationEndpoint") or {}).get("browseEndpoint")) or {})
                info["channel_id"] = str(be.get("browseId") or "")
                info["channel_ref"] = str(be.get("canonicalBaseUrl") or "")
            othumbs = ((owner.get("thumbnail") or {}).get("thumbnails")) or []
            if othumbs:
                info["avatar"] = str(othumbs[-1].get("url") or "")
            info["subscriber_text"] = _text(owner.get("subscriberCountText"))
            info["subscribed"] = self._parse_subscribed(owner)
            desc = secondary.get("attributedDescription") or {}
            if isinstance(desc, dict) and desc.get("content"):
                info["description"] = str(desc.get("content") or "")
            elif isinstance(secondary.get("description"), dict):
                info["description"] = _text(secondary.get("description")) or ""
        # chat
        bar = twocol.get("conversationBar") or {}
        lcr = bar.get("liveChatRenderer") if isinstance(bar, dict) else None
        if isinstance(lcr, dict):
            conts = lcr.get("continuations") or []
            cont = ""
            if conts and isinstance(conts[0], dict):
                cont = str((((conts[0].get("reloadContinuationData") or {}).get("continuation"))) or "")
            if cont:
                info["chat_available"] = True
                info["chat_continuation"] = cont
                info["chat_replay"] = bool(lcr.get("isReplay"))
        elif isinstance(bar, dict) and bar.get("conversationBarRenderer"):
            msg = _find_first(bar, "messageRenderer")
            info["chat_message"] = _text(msg.get("text")) if isinstance(msg, dict) else ""
        # relacionados
        sec = ((twocol.get("secondaryResults") or {}).get("secondaryResults") or {})
        rel = walk_items(sec.get("results") or [])
        info["related"] = [r for r in rel if r.get("video_id") != video_id]
        return info

    # -- comentários de vídeos ---------------------------------------------------------
    @staticmethod
    def _truthy(v) -> bool:
        return v is True or (isinstance(v, str) and v.strip().lower() in ("true", "1"))

    @staticmethod
    def _comment_section_token(data: dict) -> str:
        for sec in _find_key(data, "itemSectionRenderer"):
            if isinstance(sec, dict) and str(sec.get("sectionIdentifier") or "") == "comment-item-section":
                tok = _find_first(sec, "token")
                if tok:
                    return str(tok)
        return ""

    def _parse_comments_page(self, data: dict) -> dict:
        """Traduz uma resposta de /next com comentários (porta da lógica do TeleSpec)."""
        page: dict = {"total": "", "comments": [], "next": "", "sorts": [], "create_params": "", "disabled": False}
        ents: dict[str, dict] = {}
        for muts in _find_key(data, "mutations"):
            if not isinstance(muts, list):
                continue
            for m in muts:
                if isinstance(m, dict) and m.get("entityKey"):
                    pl = m.get("payload")
                    if isinstance(pl, dict):
                        ents[str(m["entityKey"])] = pl

        def ent(key, kind):
            pl = ents.get(str(key or ""))
            if not isinstance(pl, dict):
                return None
            val = pl.get(kind)
            return val if isinstance(val, dict) else None

        def one(vm: dict, is_reply: bool, replies=None):
            e = ent(vm.get("commentKey"), "commentEntityPayload")
            if not e:
                return None
            p = e.get("properties") if isinstance(e.get("properties"), dict) else {}
            tb = e.get("toolbar") if isinstance(e.get("toolbar"), dict) else {}
            au = e.get("author") if isinstance(e.get("author"), dict) else {}
            likes = str(tb.get("likeCountNotliked") or "").strip()
            if not likes or not any(ch.isdigit() for ch in likes) or likes == "0":
                likes = ""
            surf = ent(vm.get("toolbarSurfaceKey"), "engagementToolbarSurfaceEntityPayload")
            reply_params = str(_find_first(surf or {}, "createReplyParams") or "")
            replies_token = ""
            reply_count = str(tb.get("replyCount") or "").strip()
            if isinstance(replies, dict):
                rr = replies.get("commentRepliesRenderer") if isinstance(replies.get("commentRepliesRenderer"), dict) else {}
                replies_token = str(_find_first(rr, "token") or _find_first(replies, "token") or "")
            return {
                "id": str(p.get("commentId") or vm.get("commentId") or ""),
                "author": str(au.get("displayName") or ""),
                "channel_id": str(au.get("channelId") or ""),
                "avatar": str(au.get("avatarThumbnailUrl") or ""),
                "text": _text(p.get("content")),
                "time": str(p.get("publishedTime") or ""),
                "likes": likes,
                "replies": reply_count if (reply_count and reply_count != "0") else "",
                "replies_token": replies_token,
                "reply_params": reply_params,
                "creator": self._truthy(au.get("isCreator")),
                "mine": self._truthy(au.get("isCurrentUser")),
                "is_reply": is_reply,
            }

        for items in _find_key(data, "continuationItems"):
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                if isinstance(it.get("commentsHeaderRenderer"), dict):
                    h = it["commentsHeaderRenderer"]
                    page["total"] = _text(h.get("countText"))
                    cr = h.get("createRenderer") if isinstance(h.get("createRenderer"), dict) else {}
                    page["create_params"] = str(_find_first(cr, "createCommentParams") or "")
                    for sub in _find_key(h, "subMenuItems"):
                        if not isinstance(sub, list):
                            continue
                        for sitem in sub:
                            if not isinstance(sitem, dict):
                                continue
                            tok = _find_first(sitem, "token")
                            if tok:
                                title = sitem.get("title")
                                title = _text(title) if not isinstance(title, str) else title
                                page["sorts"].append((title or str(title), str(tok)))
                elif isinstance(it.get("commentThreadRenderer"), dict):
                    t = it["commentThreadRenderer"]
                    vm = ((t.get("commentViewModel") or {}).get("commentViewModel")) if isinstance(t.get("commentViewModel"), dict) else {}
                    if isinstance(vm, dict):
                        c = one(vm, False, t.get("replies"))
                        if c:
                            page["comments"].append(c)
                elif isinstance(it.get("commentViewModel"), dict):
                    c = one(it["commentViewModel"], True, None)
                    if c:
                        page["comments"].append(c)
                elif isinstance(it.get("continuationItemRenderer"), dict):
                    tok = _find_first(it["continuationItemRenderer"], "token")
                    if tok:
                        page["next"] = str(tok)
        return page

    def comments_page(self, token: str) -> dict:
        data = self.innertube("next", {"continuation": token}, auth=bool(self.cookies))
        return self._parse_comments_page(data)

    def comments(self, video_id: str) -> dict:
        """Primeira página de comentários do vídeo (ordenação Principais)."""
        d = self.innertube("next", {"videoId": video_id}, auth=bool(self.cookies),
                           referer=f"{ORIGIN}/watch?v={video_id}")
        tok = self._comment_section_token(d)
        if not tok:
            return {"total": "", "comments": [], "next": "", "sorts": [], "create_params": "",
                    "disabled": True, "video_id": video_id}
        page = self.comments_page(tok)
        page["video_id"] = video_id
        return page

    def post_comment(self, video_id: str, text: str, create_params: str = "") -> dict:
        """Publica um comentário na conta conectada. Retorna {"id": ...}."""
        if not self.logged_in:
            raise YouTubeAPIError("Entre na sua conta YouTube para comentar.", status=401, auth_error=True)
        msg = (text or "").strip()
        if not msg:
            raise YouTubeAPIError("Escreva um comentário antes de enviar.")
        params = str(create_params or "")
        if not params:
            page = self.comments(video_id)
            params = str(page.get("create_params") or "")
        if not params:
            raise YouTubeAPIError("O YouTube não liberou comentar neste vídeo (comentários desativados ou restritos).")
        data = self.innertube(
            "comment/create_comment",
            {"createCommentParams": params, "commentText": msg},
            auth=True, referer=f"{ORIGIN}/watch?v={video_id}",
        )
        ok = False
        for key in ("commentThreadRenderer", "commentViewModel", "commentRenderer"):
            if _find_first(data, key) is not None:
                ok = True
                break
        if not ok:
            actions = data.get("actions")
            if isinstance(actions, list) and actions and _find_first(data, "errorMessage") is None:
                ok = True
        if not ok:
            err = _find_first(data, "errorMessage")
            detail = ""
            if isinstance(err, dict):
                detail = _text(err.get("message")) or _text(err)
            elif isinstance(err, str):
                detail = err
            if not detail:
                detail = _text(_find_first(data, "error")) or ""
            raise YouTubeAPIError(
                "O YouTube recusou o comentário" + (f": {ellipsis(detail, 160)}" if detail else "."),
                status=401 if "login" in detail.lower() or "sign in" in detail.lower() else None,
                auth_error=("login" in detail.lower() or "sign in" in detail.lower()),
            )
        cid = ""
        for payload in _find_key(data, "commentEntityPayload"):
            if isinstance(payload, dict):
                props = payload.get("properties") if isinstance(payload.get("properties"), dict) else {}
                cid = str(props.get("commentId") or "")
                if cid:
                    break
        if not cid:
            cid = "posted-" + uuid.uuid4().hex[:11]
        return {"id": cid}

    def resolve_channel_ref(self, ref: str) -> str:
        ref = (ref or "").strip()
        if re.match(r"^UC[0-9A-Za-z_-]{22}$", ref):
            return ref
        url = ref if ref.startswith("http") else f"{ORIGIN}/{ref.lstrip('/')}"
        try:
            data = self.innertube("navigation/resolve_url", {"url": url})
            bid = str((((data.get("endpoint") or {}).get("browseEndpoint")) or {}).get("browseId") or "")
            if bid.startswith("UC"):
                return bid
        except YouTubeAPIError:
            pass
        raise YouTubeAPIError("Canal do YouTube não encontrado.")

    def get_channel(self, channel_id: str, tab: str = "videos") -> dict:
        body: dict = {"browseId": channel_id}
        if tab == "videos":
            body["params"] = TAB_VIDEOS
        elif tab == "live":
            body["params"] = TAB_LIVE
        data = self.innertube("browse", body)
        header = _parse_channel_header(data)
        header["channel_id"] = header.get("channel_id") or channel_id
        items = _channel_items(walk_items(data), str(header.get("title") or ""))
        url = _selected_tab_url(data)
        if tab == "live" and url and not url.endswith("/streams"):
            # sem a aba de lives, o YouTube devolve a página inicial do canal: só serve o que está no ar
            items = [i for i in items if i.get("live")]
        header["items"] = items
        header["tab"] = tab
        return header

    def channel_avatar(self, ref: str) -> str:
        """Avatar do canal (cacheado): usado para completar listas que não trazem a imagem."""
        ref = (ref or "").strip()
        if not ref:
            return ""
        key = ref.lower()
        if self._avatar_cache.get(key) or time.monotonic() - self._avatar_falhas.get(key, -1e9) < 300:
            return self._avatar_cache.get(key, "")
        cid = ref
        try:
            if not re.match(r"^UC[0-9A-Za-z_-]{22}$", ref):
                cid = self.resolve_channel_ref(ref)
        except Exception:  # noqa: BLE001
            cid = ""
        avatar = ""
        if cid:
            try:
                data = self.innertube("browse", {"browseId": cid})
                header = _parse_channel_header(data)
                avatar = str(header.get("avatar") or "")
            except Exception:  # noqa: BLE001
                avatar = ""
        if not avatar:
            self._avatar_falhas[key] = time.monotonic()
            return ""
        self._avatar_cache[key] = avatar
        if cid:
            self._avatar_cache[str(cid).lower()] = avatar
        return avatar

    def _fill_missing_avatars(self, items: list[dict], *, fetch: bool = True) -> list[dict]:
        """Preenche `avatar` dos itens usando irmãos do mesmo canal e, se preciso, o canal no YouTube."""
        if not items:
            return items
        known: dict[str, str] = {}
        for it in items:
            av = str(it.get("avatar") or "")
            if not av:
                continue
            for k in (it.get("channel_id"), it.get("channel_ref"), it.get("channel")):
                kk = str(k or "").strip().lower()
                if kk:
                    known.setdefault(kk, av)
        for it in items:
            if it.get("avatar"):
                continue
            for k in (it.get("channel_id"), it.get("channel_ref"), it.get("channel")):
                kk = str(k or "").strip().lower()
                if kk and kk in known:
                    it["avatar"] = known[kk]
                    break
        if not fetch:
            return items
        missing: list[tuple[dict, str]] = []
        refs: set[str] = set()
        for it in items:
            if it.get("avatar"):
                continue
            ref = str(it.get("channel_id") or it.get("channel_ref") or "").strip()
            if ref:
                missing.append((it, ref))
                refs.add(ref)
        if not refs:
            return items
        fetched: dict[str, str] = {}
        try:
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=4) as ex:
                futs = {r: ex.submit(self.channel_avatar, r) for r in list(refs)[:24]}
                for r, fut in futs.items():
                    try:
                        fetched[r] = fut.result(timeout=8)
                    except Exception:  # noqa: BLE001
                        fetched[r] = ""
        except Exception:  # noqa: BLE001
            pass
        for it, ref in missing:
            av = fetched.get(ref) or self._avatar_cache.get(ref.lower(), "")
            if av:
                it["avatar"] = av
        return items

    # -- feeds autenticados -------------------------------------------------------------
    def _parse_home_chips(self, data: dict) -> list[dict]:
        chips: list[dict] = []
        seen: set[str] = set()
        for bar in _find_key(data, "feedFilterChipBarRenderer"):
            if not isinstance(bar, dict):
                continue
            for item in (bar.get("contents") or []):
                if not isinstance(item, dict):
                    continue
                r = item.get("chipCloudChipRenderer")
                if not isinstance(r, dict):
                    continue
                title = _text(r.get("text")).strip()
                if not title or title.lower() in seen:
                    continue
                seen.add(title.lower())
                tok = ""
                nav = r.get("navigationEndpoint") if isinstance(r.get("navigationEndpoint"), dict) else {}
                cc = nav.get("continuationCommand") if isinstance(nav.get("continuationCommand"), dict) else {}
                tok = str(cc.get("token") or _find_first(nav, "token") or "")
                chips.append({"title": title, "token": tok, "selected": bool(r.get("isSelected"))})
        if chips and not any(c.get("selected") for c in chips):
            chips[0]["selected"] = True
        return chips

    def home_bundle(self) -> dict:
        """Início do YouTube: chips de assuntos (puxados do perfil) + vídeos/lives/Shorts."""
        data = self.innertube("browse", {"browseId": "FEwhat_to_watch"}, auth=True)
        self._assert_logged_in(data)
        chips = self._parse_home_chips(data)
        items = self._fill_missing_avatars(walk_items(data), fetch=False)
        return {"chips": chips, "items": items, "cursor": _proxima(data)}

    def home_more(self, token: str) -> dict:
        """Continuação do Início: um assunto ou a página seguinte. {"items", "cursor"} (cursor vazio = acabou)."""
        data = self.innertube("browse", {"continuation": token}, auth=True)
        self._assert_logged_in(data)
        return {"items": self._fill_missing_avatars(walk_items(data), fetch=False), "cursor": _proxima(data)}

    def home_chip(self, token: str) -> list[dict]:
        """Feed filtrado por um chip de assunto do Início."""
        return self.home_more(token)["items"]

    def home(self) -> list[dict]:
        data = self.innertube("browse", {"browseId": "FEwhat_to_watch"}, auth=True)
        self._assert_logged_in(data)
        return self._fill_missing_avatars(walk_items(data), fetch=False)

    def subscriptions(self) -> list[dict]:
        data = self.innertube("browse", {"browseId": "FEsubscriptions"}, auth=True)
        self._assert_logged_in(data)
        return self._fill_missing_avatars(walk_items(data))

    def subscribed_channels(self) -> list[dict]:
        """Todos os canais inscritos, como no menu lateral do site, com o aviso de quem está ao vivo.

        O feed de inscrições só traz os vídeos recentes: uma live aberta há muitas horas, ou de um
        canal que não publicou nada nos últimos dias, fica de fora da primeira página.
        """
        data = self.innertube("guide", {}, auth=True)
        self._assert_logged_in(data)
        canais: dict[str, dict] = {}
        for g in _find_key(data, "guideEntryRenderer"):
            if not isinstance(g, dict) or not isinstance(g.get("badges"), dict):
                continue                              # Início, Histórico, "Mostrar mais"…
            destino = (g.get("navigationEndpoint") or {}).get("browseEndpoint") or {}
            cid = str(destino.get("browseId") or "")
            if not cid.startswith("UC"):
                continue
            canais[cid] = {
                "channel_id": cid, "channel": _text(g.get("formattedTitle")).strip(),
                "channel_ref": str(destino.get("canonicalBaseUrl") or "").strip("/"),
                "avatar": str((((g.get("thumbnail") or {}).get("thumbnails") or [{}])[-1]).get("url") or ""), "live": bool(g["badges"].get("liveBroadcasting")),
            }
        return list(canais.values())

    def history(self) -> list[dict]:
        """Histórico do YouTube (vídeos e Shorts assistidos anteriormente)."""
        data = self.innertube("browse", {"browseId": "FEhistory"}, auth=True)
        self._assert_logged_in(data)
        return self._fill_missing_avatars(walk_items(data), fetch=False)

    def watch_later(self) -> list[dict]:
        data = self.innertube("browse", {"browseId": "VLWL"}, auth=True)
        self._assert_logged_in(data)
        items = self._fill_missing_avatars(walk_items(data))
        for it in items:
            it["later"] = True
        return items

    def edit_watch_later(self, video_id: str, add: bool) -> bool:
        if not self.logged_in:
            raise YouTubeAPIError("Entre na sua conta YouTube para usar “Assistir mais tarde”.", status=401, auth_error=True)
        action = ({"action": "ACTION_ADD_VIDEO", "addedVideoId": video_id} if add
                  else {"action": "ACTION_REMOVE_VIDEO_BY_VIDEO_ID", "removedVideoId": video_id})
        data = self.innertube("browse/edit_playlist", {"playlistId": "WL", "actions": [action]}, auth=True)
        status = str(data.get("status") or "")
        if status == "STATUS_SUCCEEDED":
            return True
        s = json.dumps(data)
        if "sign" in s.lower() and ("login" in s.lower() or "signin" in s.lower()):
            raise YouTubeAPIError("Entre na sua conta YouTube para usar “Assistir mais tarde”.", status=401, auth_error=True)
        if status == "STATUS_FAILED":
            raise YouTubeAPIError("O YouTube não permitiu atualizar “Assistir mais tarde”.")
        return True

    def set_rating(self, video_id: str, action: str) -> bool:
        """action: 'like' | 'dislike' | 'none'."""
        if not self.logged_in:
            raise YouTubeAPIError("Entre na sua conta YouTube para curtir ou descurtir vídeos.", status=401, auth_error=True)
        ep = {"like": "like/like", "dislike": "like/dislike", "none": "like/removelike"}.get(action)
        if ep is None:
            raise YouTubeAPIError("Ação de avaliação inválida.")
        referer = f"{ORIGIN}/watch?v={video_id}"
        body: dict = {"target": {"videoId": video_id}}
        # o cliente web envia um `params` opaco por ação (obtido na página de assistir)
        try:
            nxt = self.innertube("next", {"videoId": video_id}, auth=True, referer=referer)
            ns = json.dumps(nxt, ensure_ascii=False)
            key = {"like": "likeParams", "dislike": "dislikeParams", "none": "removeLikeParams"}[action]
            m = re.search(r'"' + key + r'":\s*"([^"]+)"', ns)
            if m:
                body["params"] = m.group(1)
        except YouTubeAPIError:
            pass
        self.innertube(ep, body, auth=True, referer=referer)
        return True

    # -- contas Google ---------------------------------------------------------------------
    def account_menu(self, authuser: str | None = None, timeout=20, page_id: str | None = None) -> dict | None:
        data = self.innertube("account/account_menu", {}, auth=True, authuser=authuser, timeout=timeout, page_id=page_id)
        pop = None
        for a in (data.get("actions") or []):
            if isinstance(a, dict):
                mp = ((((a.get("openPopupAction") or {}).get("popup") or {}).get("multiPageMenuRenderer")) or {})
                if mp:
                    pop = mp
        hdr = (pop or {}).get("header") or {}
        act = hdr.get("activeAccountHeaderRenderer") or {}
        name = _text(act.get("accountName"))
        handle = _text(act.get("channelHandle"))
        photo = ((((act.get("accountPhoto") or {}).get("thumbnails")) or [{}])[0].get("url") or "")
        g = hdr.get("googleAccountHeaderRenderer") or {}
        email = _text(g.get("email"))
        gname = _text(g.get("name"))
        if not (name or handle or gname):
            return None
        return {"name": name or gname or handle, "email": email, "handle": handle, "avatar": str(photo or "")}

    def enumerate_accounts(self, cookies: dict, max_index: int = 10) -> list[dict]:
        """Lista as contas Google válidas no jar de cookies (X-Goog-AuthUser 0..N)."""
        saved = (self.cookies, self.authuser, self.page_id)
        self.set_auth(cookies, "0", "")
        out: list[dict] = []
        misses = 0
        try:
            if not self.logged_in:
                return []
            for idx in range(max_index):
                self.authuser = str(idx)
                info = None
                try:
                    info = self.account_menu(str(idx), timeout=(3.5, 4.5))
                except YouTubeAPIError as exc:
                    if exc.status is None:
                        # falha de rede/timeout: não insiste neste perfil (sessão provavelmente morta)
                        break
                    if exc.status in (400, 401, 403, 404) or exc.auth_error:
                        info = None
                    else:
                        raise
                if not info:
                    misses += 1
                    # índices inválidos seguidos encerram a varredura (perfis sem sessão válida custam
                    # no máximo 3 requisições; contas válidas normalmente são contíguas)
                    if (out and misses >= 2) or (not out and misses >= 3):
                        break
                    continue
                misses = 0
                out.append({"authuser": str(idx), **info})
        finally:
            self.cookies, self.authuser, self.page_id = saved
        return out

    @staticmethod
    def _identity_of_account_item(a: dict) -> tuple[str, str]:
        page = ""
        auth = ""
        tokens = ((((a.get("serviceEndpoint") or {}).get("selectActiveIdentityEndpoint")) or {}).get("supportedTokens")) or []
        for t in tokens:
            if not isinstance(t, dict):
                continue
            if isinstance(t.get("pageIdToken"), dict):
                page = str((t.get("pageIdToken") or {}).get("pageId") or "")
            su = str(((t.get("accountSigninToken") or {}).get("signinUrl")) or "")
            m = re.search(r"[?&]authuser=(\d+)", su)
            if m:
                auth = m.group(1)
        return auth, page

    @staticmethod
    def _channel_from_item(a: dict, authuser: str, default_name: str = "", email: str = "") -> dict:
        thumbs = (((a.get("accountPhoto") or {}).get("thumbnails")) or [])
        avatar = str(thumbs[-1].get("url") or "") if thumbs else ""
        name = _text(a.get("accountName")) or default_name
        handle = _text(a.get("channelHandle"))
        has_channel = a.get("hasChannel")
        if has_channel is None:
            has_channel = True
        return {
            "authuser": str(authuser), "page_id": "", "name": name, "handle": handle, "avatar": avatar,
            "has_channel": bool(has_channel), "email": email, "account_name": default_name,
            "byline": _text(a.get("accountByline")),
        }

    def list_channels(self, cookies: dict | None = None) -> list[dict]:
        """Lista TODOS os canais do YouTube de cada login Google do jar (canal pessoal + canais de marca).

        Usa `account/accounts_list` (normal e a variante "Mudar de canal", que devolve todos os
        canais de cada conta Google) e confirma cada canal em `account/account_menu` com
        (authuser, page_id). Retorna itens: authuser, page_id, name, handle, avatar, email, etc.

        Quando `cookies` é informado, trabalha num cliente temporário: não mexe na sessão ativa
        (importante porque o diálogo de login valida outros perfis em segundo plano).
        """
        if cookies is not None:
            tmp = YouTubeClient()
            tmp._boot = self._boot if self._boot is not None else self.boot()
            tmp.set_auth(cookies, "0", "")
            return tmp._list_channels_active()
        return self._list_channels_active()

    def _list_channels_active(self) -> list[dict]:
        if True:
            if not self.logged_in:
                return []
            found: dict[str, dict] = {}
            emails: set[str] = set()
            for n in range(0, 10):
                try:
                    d = self.innertube("account/accounts_list", {}, auth=True, authuser=str(n), page_id="", timeout=(4, 6))
                except YouTubeAPIError as exc:
                    if exc.status in (400, 401, 403, 404) or exc.auth_error or exc.status is None:
                        break
                    raise
                new_any = False
                for sec in _find_key(d, "accountSectionListRenderer"):
                    if not isinstance(sec, dict):
                        continue
                    hdr = ((sec.get("header") or {}).get("googleAccountHeaderRenderer") or {})
                    email = _text(hdr.get("email"))
                    acc_name = _text(hdr.get("name"))
                    repeat = bool(email and email in emails)
                    items = list(_find_key(sec, "accountItem")) + list(_find_key(sec, "accountItemRenderer"))
                    for a in items:
                        if not isinstance(a, dict):
                            continue
                        auth, page = self._identity_of_account_item(a)
                        if not auth:
                            auth = str(n)
                        if repeat:
                            continue
                        ch = self._channel_from_item(a, auth, acc_name, email)
                        ch["page_id"] = page
                        bucket = found.setdefault(str(n), {"name": acc_name, "email": email, "channels": {}})
                        if email:
                            bucket["email"] = email
                        if acc_name:
                            bucket["name"] = acc_name
                        if page not in bucket["channels"]:
                            bucket["channels"][page] = ch
                            new_any = True
                    if email:
                        emails.add(email)
                if not new_any:
                    break
            # variante "Mudar de canal": lista completa de canais por conta (inclui canais de marca)
            for auth in list(found.keys()):
                try:
                    body = {"requestType": "ACCOUNTS_LIST_REQUEST_TYPE_CHANNEL_SWITCHER",
                            "callCircumstance": "SWITCHING_USERS_FULL"}
                    d = self.innertube("account/accounts_list", body, auth=True, authuser=auth, page_id="", timeout=(4, 6))
                except YouTubeAPIError:
                    continue
                bucket = found[auth]
                for a in _find_key(d, "accountItemRenderer"):
                    if not isinstance(a, dict):
                        continue
                    _, page = self._identity_of_account_item(a)
                    if page in bucket["channels"]:
                        continue
                    ch = self._channel_from_item(a, auth, bucket["name"], bucket["email"])
                    ch["page_id"] = page
                    bucket["channels"][page] = ch
            # confirma cada canal escolhendo-o no account_menu (authuser + page_id)
            out: list[dict] = []
            for auth in sorted(found.keys(), key=lambda x: int(x) if x.isdigit() else 99):
                bucket = found[auth]
                for page, ch in bucket["channels"].items():
                    if not ch.get("has_channel"):
                        continue
                    try:
                        info = self.account_menu(auth, timeout=(4, 6), page_id=page)
                    except YouTubeAPIError:
                        info = None
                    if not info:
                        continue
                    ch = dict(ch)
                    ch["name"] = info.get("name") or ch.get("name") or ""
                    ch["handle"] = info.get("handle") or ch.get("handle") or ""
                    ch["avatar"] = info.get("avatar") or ch.get("avatar") or ""
                    ch["email"] = bucket.get("email") or ch.get("email") or ""
                    ch["account_name"] = bucket.get("name") or ch.get("account_name") or ""
                    ch["has_channel"] = True
                    out.append(ch)
            return out

    # -- envio no chat ao vivo ---------------------------------------------------------------
    @staticmethod
    def _live_message_params(video_id: str, channel_id: str) -> str:
        def varint(n: int) -> bytes:
            out = b""
            while True:
                b = n & 0x7F
                n >>= 7
                out += bytes([b | 0x80]) if n else bytes([b])
                if not n:
                    return out

        def field(num: int, data: bytes) -> bytes:
            return varint((num << 3) | 2) + varint(len(data)) + data

        def vfield(num: int, val: int) -> bytes:
            return varint((num << 3) | 0) + varint(val)

        ids = field(1, channel_id.encode("utf-8")) + field(2, video_id.encode("utf-8"))
        msg = field(1, field(5, ids)) + vfield(2, 1) + vfield(3, 4)
        inner = base64.b64encode(msg).decode("ascii")
        return base64.b64encode(urllib.parse.quote(inner, safe="").encode("ascii")).decode("ascii")

    @staticmethod
    def _live_chat_error_of(data: dict) -> str:
        """Mensagem de erro real do YouTube (se houver) numa resposta do chat."""
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            msg = str(err.get("message") or "")
            status = str(err.get("status") or "")
            return f"{msg} ({status})" if msg and status else (msg or status)
        return ""

    @classmethod
    def _live_chat_refusal(cls, data: dict) -> str:
        """Traduz uma recusa do ``send_message`` (sem levantar exceção em respostas válidas)."""
        if not isinstance(data, dict):
            return ""
        err = cls._live_chat_error_of(data)
        if err:
            low = err.lower()
            if "sign in" in low or "unauthenticated" in low or "401" in low:
                return "O YouTube não aceitou a mensagem: faça login novamente para enviar neste chat."
            if "rate" in low or "too many" in low or "429" in low:
                return "O YouTube limitou o envio agora. Aguarde alguns segundos e tente de novo."
            return f"O YouTube recusou a mensagem: {ellipsis(err, 140)}"
        motivo = data.get("errorMessage")            # recusa em HTTP 200, com o texto que o site mostra
        if motivo:
            texto = _text(_find_first(motivo, "errorText")).strip()
            return f"O YouTube não aceitou a mensagem: {ellipsis(texto, 200)}" if texto else "O YouTube não aceitou a mensagem."
        return ""

    @staticmethod
    def _live_chat_em_verificacao(data: dict) -> bool:
        """O YouTube quis conferir o envio. Não é recusa: a mensagem costuma aparecer logo depois."""
        obj = json.dumps(data, ensure_ascii=True)
        return "dimChatItemAction" in obj or "runAttestationCommand" in obj

    def send_live_chat_message(self, video_id: str, channel_id: str, text: str, client_message_id: str) -> dict:
        """Envia a mensagem ao chat ao vivo. Devolve ``{"refused": str, "message_id": str}``,
        com ``"verificando": True`` se só o aparecimento no chat confirma o envio.

        A validação usa os dicionários da resposta (nunca ``json.dumps``): textos com acento/emoji
        são escapados como ``\\u00e3`` no JSON e faziam a checagem antiga recusar envios válidos.
        """
        if not self.logged_in:
            raise YouTubeAPIError("Entre na sua conta YouTube para enviar mensagens no chat.", status=401, auth_error=True)
        body = {
            "richMessage": {"textSegments": [{"text": text}]},
            "clientMessageId": client_message_id,
            "params": self._live_message_params(video_id, channel_id or "UC0000000000000000000000"),
        }
        try:
            data = self.innertube("live_chat/send_message", body, auth=True, referer=f"{ORIGIN}/watch?v={video_id}",
                                  timeout=(5, 20))
        except YouTubeAPIError as exc:
            if exc.status == 401:
                # 401 no envio costuma ser restrição do chat (ex.: só inscritos) e não sessão
                # expirada: devolve recusa tratável em vez de derrubar o login da conta
                return {"refused": "O YouTube não aceitou a mensagem: verifique se você pode comentar nesta live (chat restrito a inscritos/membros) ou entre na conta novamente.",
                        "message_id": ""}
            raise
        refused = self._live_chat_refusal(data)
        if refused:
            return {"refused": refused, "message_id": ""}
        mid = ""
        for act in data.get("actions") or []:
            if not isinstance(act, dict):
                continue
            add = act.get("addChatItemAction")
            if isinstance(add, dict):
                item = add.get("item") or {}
                if isinstance(item, dict):
                    for key in ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer", "liveChatMembershipItemRenderer"):
                        r = item.get(key)
                        if isinstance(r, dict):
                            mid = str(r.get("id") or "")
                            break
                if mid:
                    break
        if self._live_chat_em_verificacao(data):
            return {"refused": "", "message_id": mid, "verificando": True}
        return {"refused": "", "message_id": mid}

    # -- enquetes do chat ao vivo -------------------------------------------------------------
    @staticmethod
    def _vote_params(poll_id: str, choice_index: int, *, channel_id: str = "", video_id: str = "",
                     token: str = "") -> str:
        """Protobuf ``LiveChatVoteParams`` em base64(urlencoded base64) — *fallback*.

        Estrutura observada no ``selectServiceEndpoint.sendLiveChatVoteEndpoint.params`` que o
        YouTube manda em cada opção (conta logada, 2026-12-21)::

            field 1: {field 5: {field 1: channel_id, field 2: video_id}}
            field 2: base64decode(liveChatPollId)      (bytes crus do id da enquete)
            field 4: {field 1: choice_index}           (índice 0 = mensagem vazia)
            field 5: {field 1: channel_id}
            field 6: 1    field 7: 4    field 8: 0
            field 9: token opaco da enquete (só vem do servidor)

        O voto real usa o ``params`` do servidor (``choice["vote_params"]``); este fallback só
        serve quando ele não está disponível — e pode ser recusado (HTTP 400) sem o campo 9.
        """
        def varint(n: int) -> bytes:
            out = b""
            while True:
                b = n & 0x7F
                n >>= 7
                out += bytes([b | 0x80]) if n else bytes([b])
                if not n:
                    return out

        def field_str(num: int, data: bytes) -> bytes:
            return varint((num << 3) | 2) + varint(len(data)) + data

        def field_var(num: int, val: int) -> bytes:
            return varint((num << 3) | 0) + varint(val)

        try:
            raw_poll = base64.b64decode((poll_id or "") + "=" * (-len(poll_id or "") % 4))
        except Exception:  # noqa: BLE001
            raw_poll = (poll_id or "").encode("utf-8")
        ids = field_str(1, (channel_id or "").encode("utf-8")) + field_str(2, (video_id or "").encode("utf-8"))
        idx = int(choice_index)
        choice_msg = field_var(1, idx) if idx else b""
        msg = (
            field_str(1, field_str(5, ids))
            + field_str(2, raw_poll)
            + field_str(4, choice_msg)
            + field_str(5, field_str(1, (channel_id or "").encode("utf-8")))
            + field_var(6, 1) + field_var(7, 4) + field_var(8, 0)
        )
        if token:
            msg += field_str(9, str(token).encode("utf-8"))
        b64 = base64.b64encode(msg).decode("ascii")
        return base64.b64encode(urllib.parse.quote(b64, safe="").encode("ascii")).decode("ascii")

    def send_live_chat_vote(self, poll_id: str, choice_index: int, params: str = "") -> dict:
        """Vota numa enquete do chat ao vivo (``live_chat/send_live_chat_vote``).

        ``params`` é o valor que veio em ``choice["vote_params"]`` (endpoint
        ``selectServiceEndpoint.sendLiveChatVoteEndpoint.params`` da enquete logada). Sem ele,
        tenta o fallback construído localmente. O estado real (voto marcado e percentuais) chega
        pelos polls seguintes do chat.
        """
        if not self.logged_in:
            raise YouTubeAPIError("Entre na sua conta YouTube para votar nas enquetes.", status=401, auth_error=True)
        if not poll_id:
            raise YouTubeAPIError("Enquete inválida (sem identificação).")
        param = str(params or "").strip() or self._vote_params(poll_id, choice_index)
        body = {"params": param}
        try:
            data = self.innertube("live_chat/send_live_chat_vote", body, auth=True, referer=ORIGIN + "/")
        except YouTubeAPIError as exc:
            if exc.status == 401:
                raise YouTubeAPIError("Entre na sua conta YouTube para votar nas enquetes.", status=401, auth_error=True) from exc
            if exc.status == 400:
                raise YouTubeAPIError(
                    "O YouTube recusou o voto: a enquete pode ter sido encerrada ou o voto não está mais disponível. Tente de novo.",
                    status=400,
                ) from exc
            raise
        err = self._live_chat_error_of(data)
        if err:
            low = err.lower()
            if "rate" in low or "too many" in low or "429" in low:
                raise YouTubeAPIError("O YouTube limitou os votos agora. Aguarde alguns segundos e tente de novo.", status=429)
            if "sign in" in low or "unauthenticated" in low or "401" in low:
                raise YouTubeAPIError("Entre na sua conta YouTube para votar nas enquetes.", status=401, auth_error=True)
            raise YouTubeAPIError(f"O YouTube recusou o voto: {ellipsis(err, 140)}")
        return data if isinstance(data, dict) else {}

    def poll_info(self, video_id: str, *, auth: bool | None = None) -> dict | None:
        """Enquete associada ao vídeo (painel "Enquetes" de ``/next``), se houver."""
        use_auth = self.logged_in if auth is None else bool(auth)
        data = self.innertube("next", {"videoId": video_id}, auth=use_auth,
                              referer=f"{ORIGIN}/watch?v={video_id}", closed_poll_ok=True)
        if not isinstance(data, dict) or data.get("_http_status"):
            return None
        found = None
        stack = [data]
        while stack and found is None:
            cur = stack.pop()
            if isinstance(cur, dict):
                pr = cur.get("pollRenderer")
                if isinstance(pr, dict) and isinstance(pr.get("choices"), list):
                    model = parse_poll_renderer(pr)
                    if model:
                        model["poll_type"] = model.get("poll_type") or POLL_TYPE_VIDEO
                        model["source"] = "video"
                        found = model
                        break
                for v in cur.values():
                    if isinstance(v, (dict, list)):
                        stack.append(v)
            elif isinstance(cur, list):
                for v in cur:
                    if isinstance(v, (dict, list)):
                        stack.append(v)
        return found


# ---------------------------------------------------------------------------
# yt-dlp: reprodução (qualidades, faixas de áudio, URLs)
# ---------------------------------------------------------------------------

def _write_netscape_cookies(cookies: dict) -> str:
    """Arquivo temporário de cookies (formato Netscape) para o yt-dlp em vídeos com restrição."""
    lines = ["# Netscape HTTP Cookie File"]
    for k, v in cookies.items():
        if not k or not v or k.startswith("__Host-"):
            continue
        # inclui __Secure-3PSID/__Secure-3PAPISID etc.: o yt-dlp precisa deles para
        # autenticar lives (sem eles o YouTube pede "confirme que você não é um robô").
        for dom in (".youtube.com", ".google.com"):
            lines.append(f"{dom}\tTRUE\t/\tTRUE\t0\t{k}\t{v}")
    fd, path = tempfile.mkstemp(prefix="liveview-ytcookies-", suffix=".txt")
    try:
        import os
        os.chmod(path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    except Exception:  # noqa: BLE001
        pass
    return path


def _fmt_duration_text(sec) -> str:
    try:
        total = int(float(sec or 0))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _quality_label(f: dict) -> str:
    note = str(f.get("format_note") or "").strip()
    if note and not note.lower().startswith(("default", "low", "medium", "high")):
        return note
    h = f.get("height") or 0
    fps = f.get("fps") or 0
    if h:
        return f"{int(h)}p{int(round(fps)) if fps and fps > 30 else ''}"
    return note or "auto"


def _display_lang(code: str, note: str, is_original: bool) -> str:
    name = ""
    first = (note or "").split(",")[0].strip()
    low = first.lower()
    if first and not low.startswith(("low", "medium", "high", "default")):
        name = (first.replace(" original (default)", "").replace(" original", "")
                .replace(" - dubbed", "").replace(" - original", "").replace(" dubbed", "").strip())
    if not name or len(name) > 28:
        name = LANG_NAMES.get(code, code.upper() if code and code != "und" else "Original")
    return f"{name} (original)" if is_original else name


def _live_dash_variants(formats: list[dict], above: int) -> list[dict]:
    """Qualidades de live acima do HLS (1440p/2160p): só existem com vídeo e áudio separados (ver `yt_live`)."""
    dash = [f for f in formats if f.get("protocol") == "https" and f.get("url")]
    audios = [f for f in dash if f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")]
    if not audios:
        return []
    audio = max(audios, key=lambda f: (f.get("language_preference") or -1, f.get("tbr") or 0))
    best: dict[str, dict] = {}
    for f in dash:
        h, fps = int(f.get("height") or 0), float(f.get("fps") or 0)
        if h <= above or f.get("vcodec") in (None, "none") or f.get("acodec") not in (None, "none"):
            continue
        hdr = " HDR" if str(f.get("dynamic_range") or "SDR") != "SDR" else ""
        label = f"{h}p{int(round(fps)) if fps > 30 else ''}{hdr}"
        if label not in best or (f.get("tbr") or 0) > (best[label]["raw"].get("tbr") or 0):
            best[label] = {"id": label, "label": label, "height": h, "fps": fps, "is_live": True,
                           "format_id": str(f.get("format_id") or ""), "raw": f, "live_audio": audio}
    return sorted(best.values(), key=lambda v: (v["height"], v["fps"], "HDR" not in v["label"]), reverse=True)


def _analyze_formats(info: dict) -> dict:
    """A partir de info do yt-dlp monta: variantes de qualidade e faixas de áudio."""
    formats = [f for f in (info.get("formats") or []) if isinstance(f, dict)]
    is_live = bool(info.get("is_live"))
    if not is_live:
        formats = [f for f in formats if "(incomplete)" not in str(f.get("format_note") or "")]
    variants: list[dict] = []
    audio_tracks: list[dict] = []
    if is_live:
        # lives: formatos HLS muxados (vídeo+áudio)
        muxed = [f for f in formats
                 if f.get("protocol", "").startswith("m3u8") and f.get("vcodec") not in (None, "none")
                 and f.get("acodec") not in (None, "none")]
        if not muxed:
            muxed = [f for f in formats if f.get("vcodec") not in (None, "none")]
        seen: set[str] = set()
        for f in sorted(muxed, key=lambda x: ((x.get("height") or 0), (x.get("fps") or 0), (x.get("tbr") or 0)), reverse=True):
            h = int(f.get("height") or 0)
            fps = float(f.get("fps") or 0)
            label = f"{h}p{int(round(fps)) if fps and fps > 30 else ''}" if h else _quality_label(f)
            if label in seen:
                continue
            seen.add(label)
            variants.append({"id": label, "label": label, "height": h, "fps": fps,
                             "format_id": str(f.get("format_id") or ""), "is_live": True, "raw": f})
        variants = _live_dash_variants(formats, max((v["height"] for v in variants), default=0)) + variants
        return {"is_live": True, "variants": variants, "audio_tracks": audio_tracks,
                "lang_order": [], "original_lang": "und"}

    # VOD: vídeo DASH (https, só vídeo) + progressivos muxados como fallback
    video_only = [f for f in formats
                  if f.get("protocol") == "https" and f.get("vcodec") not in (None, "none")
                  and f.get("acodec") in (None, "none")]
    muxed = [f for f in formats
             if f.get("vcodec") not in (None, "none") and f.get("acodec") not in (None, "none")
             and f.get("protocol") == "https"]
    pool = video_only if video_only else muxed
    groups: dict[str, dict] = {}
    for f in pool:
        label = _quality_label(f)
        h = int(f.get("height") or 0)
        fps = float(f.get("fps") or 0)
        cur = groups.get(label)
        # prefere o codec com maior bitrate médio (av01/vp9 costumam ter preferência no yt-dlp)
        score = (float(f.get("tbr") or 0), float(f.get("preference") or 0) or -float(f.get("source_preference") or 0) * 0)
        if cur is None or score > cur["score"]:
            groups[label] = {"label": label, "height": h, "fps": fps, "score": score,
                             "format_id": str(f.get("format_id") or ""), "muxed": f.get("acodec") not in (None, "none"),
                             "raw": f}
    items = sorted(groups.values(), key=lambda g: ((g["height"] or 0), g["fps"] or 0, g["score"][0]), reverse=True)
    for g in items:
        variants.append({"id": g["label"], "label": g["label"], "height": g["height"], "fps": g["fps"],
                         "format_id": g["format_id"], "is_live": False, "muxed": g["muxed"], "raw": g["raw"]})

    # áudios: formatos somente-áudio https (ignora DRC, HLS)
    aud_groups: dict[str, dict] = {}
    for f in formats:
        if f.get("protocol") != "https":
            continue
        if f.get("vcodec") not in (None, "none"):
            continue
        if f.get("acodec") in (None, "none"):
            continue
        note = str(f.get("format_note") or "")
        if "DRC" in note:
            continue
        lang = str(f.get("language") or "").strip() or "und"
        is_original = (f.get("language_preference") == 10) or ("original" in note.lower())
        g = aud_groups.setdefault(lang, {"lang": lang, "original": False, "formats": [], "note": note})
        g["original"] = g["original"] or is_original
        if is_original:
            g["note"] = note
        g["formats"].append(f)
    def _aud_score(f: dict) -> tuple:
        note = str(f.get("format_note") or "").lower()
        q = 3 if "medium" in note else (2 if "high" in note else (1 if "low" in note else 0))
        codec = 1 if (f.get("acodec") or "") == "opus" or f.get("ext") == "webm" else 0
        return (q, codec, float(f.get("abr") or f.get("tbr") or 0))
    for lang, g in aud_groups.items():
        best = max(g["formats"], key=_aud_score)
        audio_tracks.append({"lang": lang, "original": bool(g["original"]), "best": best,
                             "label": _display_lang(lang, g["note"], bool(g["original"])),
                             "height_rank": 0})
    audio_tracks.sort(key=lambda t: (0 if t["original"] else 1, t["label"].lower()))
    orig = next((t["lang"] for t in audio_tracks if t["original"]), audio_tracks[0]["lang"] if audio_tracks else "und")
    return {"is_live": False, "variants": variants, "audio_tracks": audio_tracks,
            "lang_order": [t["lang"] for t in audio_tracks], "original_lang": orig}


# ---------------------------------------------------------------------------
# Login (cookies do navegador + escolha de conta Google)
# ---------------------------------------------------------------------------

def _cookies_from_hits(hits: list) -> dict[str, str]:
    """Escolhe, por nome, a cópia mais recente do cookie entre os hosts do perfil.

    Cookies como ``__Secure-*PSIDTS`` e ``SIDCC`` rotacionam em ``.google.com`` e
    ``.youtube.com``; usar sempre o host do YouTube podia escolher uma cópia antiga.
    Em empate, prefere ``.youtube.com`` (é o host que o InnerTube recebe).
    """
    best: dict[str, tuple[tuple, object]] = {}
    for h in hits:
        if h.name not in COOKIE_NAMES:
            continue
        key = (
            int(getattr(h, "last_used", 0) or 0),
            1 if "youtube.com" in (getattr(h, "host", "") or "") else 0,
            len(getattr(h, "path", "") or ""),
        )
        cur = best.get(h.name)
        if cur is None or key >= cur[0]:
            best[h.name] = (key, h)
    return {name: h.value for name, (_key, h) in best.items()}


class YouTubeLoginSpec(LoginSpec):
    platform = "youtube"
    platform_name = "YouTube"
    login_url = "https://www.youtube.com/"
    site_label = "youtube.com"
    accent = ACCENT
    choice_title = "Escolha a conta e o canal do YouTube que deseja usar"
    choice_subtitle = (
        "O LiveView encontrou as contas Google logadas no navegador e todos os canais de cada uma — "
        "o canal pessoal e os canais de marca. Escolha qual canal usar: inscrições, curtidas e "
        "“Assistir mais tarde” serão os desse canal. Dá para trocar depois pelo avatar no topo da barra lateral."
    )
    intro = (
        "Entre na sua conta Google/YouTube pelo seu navegador de sempre (o Google bloqueia navegadores "
        "internos de apps). O LiveView lê os cookies de sessão do perfil do navegador, lista as contas "
        "Google logadas e os canais de cada uma — você escolhe qual canal usar."
    )
    steps_html = (
        "<div style='line-height:150%'>"
        "<b>Como entrar (leva menos de 1 minuto):</b><br>"
        "<b>1.</b> Clique em <b>Abrir youtube.com no navegador</b> — abre no seu navegador padrão.<br>"
        "<b>2.</b> Faça login na sua conta Google (ou adicione outras contas em “Trocar de conta → "
        "Adicionar conta”, se quiser escolher entre elas depois) e volte para <b>youtube.com</b>.<br>"
        "<b>3.</b> Volte para esta janela: o LiveView detecta as contas logadas e mostra a lista "
        "para você clicar na que quer usar."
        "</div>"
    )
    logged_out_hint = "Entre na sua conta YouTube para participar do chat."

    def __init__(self, client: YouTubeClient) -> None:
        self._client = client

    def candidates(self) -> list[LoginCandidate]:
        hits = browsers.find_cookie_hits(("youtube.com", "google.com"),
                                         set(COOKIE_NAMES) | {"LOGIN_INFO"})
        groups: dict[tuple[str, str], list] = {}
        for h in hits:
            groups.setdefault((h.browser, h.profile), []).append(h)
        out: list[LoginCandidate] = []
        for (browser, profile), group in groups.items():
            cookies = _cookies_from_hits(group)
            if not (cookies.get("LOGIN_INFO") and (cookies.get("SAPISID") or cookies.get("__Secure-3PAPISID") or cookies.get("__Secure-1PAPISID"))):
                continue
            last = max((h.last_used for h in group), default=0)
            sig = hashlib.sha256((cookies.get("SAPISID", "") + cookies.get("LOGIN_INFO", "")).encode()).hexdigest()[:10]
            out.append(LoginCandidate(
                key=f"profile:{browser}:{profile}:{sig}", label=browser,
                sublabel=f"perfil {profile}" if profile else "youtube.com",
                browser=browser, profile=profile, last_used=last,
                credentials={"cookies": cookies, "browser": browser, "profile": profile},
            ))
        out.sort(key=lambda c: c.last_used, reverse=True)
        return out

    def expand(self, credentials: dict) -> list[tuple[dict, dict]]:
        cookies = credentials.get("cookies") or {}
        channels = self._client.list_channels(cookies)
        out: list[tuple[dict, dict]] = []
        for ch in channels:
            auth = str(ch.get("authuser") or "0")
            page = str(ch.get("page_id") or "")
            creds = {
                "cookies": dict(cookies), "authuser": auth, "page_id": page,
                "browser": credentials.get("browser") or "", "profile": credentials.get("profile") or "",
            }
            handle = str(ch.get("handle") or "")
            name = str(ch.get("name") or handle or "Conta Google")
            email = str(ch.get("email") or "")
            byline = str(ch.get("byline") or "")
            unique = f"{(email or ch.get('account_name') or name).lower()}|{(handle or name).lower()}|{page or 'principal'}"
            sub_bits = [b for b in (handle, byline, email) if b]
            if page:
                sub_bits.append("canal de marca")
            account = {
                "username": handle or name, "name": name, "handle": handle,
                "avatar": ch.get("avatar") or "", "email": email,
                "authuser": auth, "page_id": page, "unique_key": unique,
                "account_label": name, "account_sublabel": " · ".join(sub_bits),
            }
            out.append((creds, account))
        return out

    def validate(self, credentials: dict) -> dict | None:
        pairs = self.expand(credentials)
        if not pairs:
            return None
        out = []
        for creds, acc in pairs:
            out.append((creds, acc))  # compat
        return out[0][1] if len(out) == 1 else {"__multi__": True}


# ---------------------------------------------------------------------------
# Chat ao vivo do YouTube (live_chat/get_live_chat)
# ---------------------------------------------------------------------------

def _yt_color_for(channel_id: str, seed: str) -> str:
    h = int(hashlib.md5((channel_id or seed or "x").encode()).hexdigest(), 16)
    return _AUTHOR_COLORS[h % len(_AUTHOR_COLORS)]


def _yt_badges_html(badges) -> str:
    chips: list[tuple[str, str]] = []
    seen: set[str] = set()
    for b in (badges or []):
        r = (b or {}).get("liveChatAuthorBadgeRenderer") if isinstance(b, dict) else None
        if not isinstance(r, dict):
            continue
        icon = str((((r.get("icon") or {}).get("iconType")) or ""))
        tip = str(r.get("tooltip") or "")
        custom = r.get("customThumbnail") if isinstance(r.get("customThumbnail"), dict) else None
        if icon == "OWNER":
            label = ("OWNER", "#eb0400")
        elif icon == "MODERATOR":
            label = ("MOD", "#3b82f6")
        elif icon == "VERIFIED":
            label = ("✓", "#8b5cf6")
        elif icon in ("MEMBERS", "SPONSOR") or custom:
            months = re.search(r"(\d+)", tip)
            label = ((f"MEMBRO {months.group(1)}" if months else "MEMBRO")[:12], "#22c55e")
        else:
            label = ((tip[:12].upper() or "BADGE"), "#4b5563")
        if label[0] in seen:
            continue
        seen.add(label[0])
        chips.append(label)
    return chips_html(chips)


def _yt_runs_parts(runs) -> list[tuple]:
    parts: list[tuple] = []
    for r in (runs or []):
        if not isinstance(r, dict):
            continue
        if isinstance(r.get("text"), str) and r.get("text"):
            parts.append(("text", r["text"]))
        elif isinstance(r.get("emoji"), dict):
            em = r["emoji"]
            thumbs = (((em.get("image") or {}).get("thumbnails")) or [])
            if thumbs:
                url = str(thumbs[-1].get("url") or "")
                alt = str((em.get("shortcuts") or [em.get("emojiId") or "emoji"])[0] if isinstance(em.get("shortcuts"), list) else em.get("emojiId") or "emoji")
                if url:
                    parts.append(("img", url, alt))
            elif isinstance(em.get("emojiId"), str):
                parts.append(("text", em["emojiId"]))
    return parts


def _yt_text_of_runs(runs) -> str:
    out = []
    for r in (runs or []):
        if isinstance(r, dict):
            if isinstance(r.get("text"), str):
                out.append(r["text"])
            elif isinstance(r.get("emoji"), dict):
                sc = r["emoji"].get("shortcuts") or []
                simbolo = str(r["emoji"].get("emojiId") or "")       # nos emojis do YouTube e do canal é só um código
                out.append(simbolo if simbolo and not simbolo.isascii() else str(sc[0]) if sc else "")
    return "".join(out)


def _so_o_texto(texto) -> str:
    """Tira o que o YouTube muda ao devolver a mensagem: espaços e o seletor invisível dos emojis."""
    return re.sub(r"[\s\u200b\ufe0e\ufe0f]+", "", unicodedata.normalize("NFC", str(texto or "")))


def _mesmo_texto(enviado: str, runs, texto: str) -> bool:
    """A mensagem do chat é a que foi enviada? 😂 volta como emoji com os atalhos ``:joy:``…,
    e ``<3`` ou ``:P`` digitados também voltam como emoji: vale qualquer uma das formas."""
    partes = []
    for r in runs or [{"text": texto}]:
        if not isinstance(r, dict):
            continue
        if isinstance(r.get("emoji"), dict):
            formas = {_so_o_texto(f) for f in [r["emoji"].get("emojiId"), *(r["emoji"].get("shortcuts") or [])]} - {""}
            partes.append("(?:" + "|".join(re.escape(f) for f in sorted(formas)) + ")")
        else:
            partes.append(re.escape(_so_o_texto(r.get("text"))))
    enviado, padrao = _so_o_texto(enviado), "".join(partes)
    return bool(enviado and padrao and re.fullmatch(padrao, enviado))


def _tipo_do_aviso(r: dict) -> str:
    """O ``id`` dos avisos do YouTube traz o tipo em base64, igual em todo idioma: "SUBSCRIBERS_ONLY_VEM2026/12/30…"."""
    ident = urllib.parse.unquote(str(r.get("id") or ""))
    try:
        achou = re.search(rb"([A-Z_]+)_VEM", base64.b64decode(ident + "=" * (-len(ident) % 4)))
    except ValueError:
        return ""
    return achou.group(1).decode("ascii") if achou else ""


def _e_restricao(r) -> bool:
    tipo = _tipo_do_aviso(r) if isinstance(r, dict) else ""
    return "_ONLY" in tipo


def regras_do_chat(lcc: dict, antes: tuple[str, str] = ("", "")) -> tuple[str, str]:
    """(quem pode escrever, modo lento) depois desta leitura do chat, no texto do próprio YouTube.

    A primeira leitura traz o ``actionPanel`` e as mudanças de modo ainda em vigor: vale por inteiro.
    As seguintes só trazem o que mudou, então partem de ``antes``.
    """
    painel = lcc.get("actionPanel")
    quem, lento = ("", "") if painel else antes
    for r in _itens_do_chat(lcc, "liveChatModeChangeMessageRenderer"):
        icone = str((r.get("icon") or {}).get("iconType") or "")
        titulo, regra = _text(r.get("text")).strip(), _text(r.get("subtext")).strip()
        if icone in ("TAB_SUBSCRIPTIONS", "MEMBERSHIPS"):
            quem = regra or titulo
        elif icone == "SLOW_MODE":
            lento = f"Modo lento: {regra[:1].lower()}{regra[1:]}" if regra else "Modo lento ativado"
        elif icone == "QUESTION_ANSWER":             # um modo foi desligado: o ícone é o mesmo para todos
            de_quem = re.search(r"inscrit|membro|subscri|member", titulo, re.I)
            quem, lento = ("", lento) if de_quem else (quem, "") if re.search(r"restri|lento|slow", titulo, re.I) else ("", "")
    if not quem:
        quem = next((_text(r.get("message")).strip() for r in _itens_do_chat(lcc, "liveChatViewerEngagementMessageRenderer") if _e_restricao(r)), "")
    if isinstance(painel, dict):                     # o que ele diz desta conta vale mais que a regra geral
        barrada = painel.get("liveChatRestrictedParticipationRenderer") or {}
        recado = ((painel.get("liveChatMessageInputRenderer") or {}).get("interactionMessage") or {}).get("messageRenderer") or {}
        quem = _text(barrada.get("message")).strip() or _text(recado.get("text")).strip() or quem
    return quem, lento


def _itens_do_chat(lcc: dict, tipo: str) -> list[dict]:
    itens = [((a.get("addChatItemAction") or {}).get("item") or {}).get(tipo) for a in lcc.get("actions") or [] if isinstance(a, dict)]
    return [r for r in itens if isinstance(r, dict)]


VERIFICACAO_MS = 45000        # espera pela mensagem que o YouTube resolveu conferir


class YouTubeChatAdapter(ChatAdapter):
    platform = "youtube"
    platform_name = "YouTube"
    supports_emotes = True
    supports_polls = True
    message_limits = (200, 800)
    logged_out_hint = "Entre na sua conta YouTube para participar do chat."
    _uiOps = Signal(object)

    def __init__(self, client: YouTubeClient, *, parent: QObject | None = None) -> None:
        super().__init__(parent=parent)
        self.client = client
        self._uiOps.connect(self._run_ui_op)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._gen = 0
        self._video_id = ""
        self._channel_id = ""
        self._authors: dict[str, str] = {}
        self._redirecionou: set[str] = set()     # cartões de raid já mostrados
        self._token = ""
        self._live_ended = False
        self._replay = False
        self._sem_chat = False                   # chat desativado pelo canal
        # mensagens à espera do eco: clientMessageId -> {"ref", "content", "at", "mid"}
        self._sent_pending: dict[str, dict] = {}
        self._echoed_refs: dict[str, bool] = {}               # refs já confirmados pelo eco
        # enquetes
        self._polls: dict[str, dict] = {}
        self._poll_vote_local: dict[str, int] = {}     # poll_id -> índice escolhido localmente
        self._poll_vote_pending: str = ""              # poll_id com voto em andamento
        self._poll_reload: threading.Event = threading.Event()
        self._wake: threading.Event = threading.Event()   # acorda o poll (ex.: após enviar)
        self._state_lock = threading.RLock()

    def start(self, channel: dict, account: dict | None) -> None:
        self.stop()
        self._gen += 1
        gen = self._gen
        self.channel = channel
        self.account = account
        self._video_id = str(channel.get("video_id") or channel.get("id") or "")
        self._channel_id = str(channel.get("channel_id") or "")
        self._authors = {}
        self._redirecionou = set()
        self._live_ended = False
        self._replay = False
        self.restricao, self._sem_chat = "", False
        self._polls = {}
        self._poll_vote_local = {}
        self._poll_vote_pending = ""
        self._poll_reload = threading.Event()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._state_lock = threading.RLock()
        self.statusChanged.emit("connecting", "")
        self._emit_unicode_emotes()
        self._load_video_poll(gen)
        stop = self._stop
        vid = self._video_id

        def work() -> None:
            try:
                self._poll_loop(gen, stop, vid)
            except Exception as exc:  # noqa: BLE001
                if not relatorio.e_da_rede(exc):
                    relatorio.registra("Chat do YouTube parou", exc, traceback.format_exc())

        self._thread = threading.Thread(target=work, name="liveview-yt-chat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._gen += 1
        self._stop.set()
        self._thread = None
        # quem chama stop() é o ChatPanel.close() (disparado antes de um start() novo). O envio em voo
        # pode terminar depois disso e ainda precisa de `_video_id`/`_channel_id` e dos registros de
        # eco — por isso eles não são limpos aqui.
        self.channel = None

    def _emit_unicode_emotes(self) -> None:
        from ..emotes import build_emote_sections

        self.emotesReady.emit(build_emote_sections([], [], include_unicode=True))

    # -- enquetes -----------------------------------------------------------------------
    def _load_video_poll(self, gen: int) -> None:
        """Busca a enquete do painel do vídeo ("Enquetes" em /next), quando houver."""
        if not self._video_id:
            return

        def work():
            if gen != self._gen:
                return None
            model = self.client.poll_info(self._video_id, auth=self.client.logged_in)
            if not isinstance(model, dict) or gen != self._gen:
                return None
            existing = self._polls.get(str(model.get("id") or ""))
            merged = merge_poll(existing, model) if existing else dict(model)
            pub = self._publish_poll(merged, open_event=True)
            return {"item": dict(pub, event="open")} if pub else None

        def done(res) -> None:
            # o estado já foi publicado na thread de trabalho; aqui só sinaliza para a UI
            if gen == self._gen and isinstance(res, dict) and isinstance(res.get("item"), dict):
                m = res["item"]
                self.pollUpdated.emit(m)

        run_async(work, on_done=done)

    def _publish_poll(self, model: dict, *, open_event: bool) -> dict:
        """Guarda o estado normalizado e devolve o modelo a emitir (mantendo a escolha otimista).

        A escolha do usuário (`selected`) só vem do servidor quando o YouTube confirma o voto e o
        poll seguinte a carrega; a escolha local (`_poll_vote_local`) existe apenas enquanto o
        voto está em andamento ou logo após ser aceito (ainda sem eco no poll).
        """
        pid = str(model.get("id") or "")
        if not pid:
            return dict(model or {})
        model = dict(model)
        for ch in model.get("choices") or []:
            if ch.get("selected"):
                self._poll_vote_local.setdefault(pid, int(ch.get("index") or 0))
        local = self._poll_vote_local.get(pid)
        pending = (pid == self._poll_vote_pending)
        if local is not None and pending:
            # enquanto o voto está sendo registrado, mantém a escolha otimista na tela
            for ch in model.get("choices") or []:
                ch["selected"] = int(ch.get("index") or 0) == local
        elif local is not None and not pending:
            # voto confirmado: o servidor manda no `selected`; se a atualização ainda não o trouxe,
            # a escolha confirmada continua marcada localmente
            if not any(bool(ch.get("selected")) for ch in model.get("choices") or []):
                for ch in model.get("choices") or []:
                    ch["selected"] = int(ch.get("index") or 0) == local
        model["vote_pending"] = pending
        model["logged_in"] = bool(self.client.logged_in and (self.account or {}).get("username"))
        self._polls[pid] = model
        return model

    def _emit_poll(self, model: dict, event: str) -> None:
        self.pollUpdated.emit(dict(model, event=event))

    def _handle_poll_action(self, act: dict, gen: int) -> bool:
        parsed = poll_from_action(act)
        if parsed is None:
            return False
        kind, model = parsed
        if gen != self._gen:
            return True
        pid = str(model.get("id") or "")
        current = self._polls.get(pid)
        merged = merge_poll(current, model) if (current and kind == "update") else model
        if kind == "update" and current:
            merged = merge_poll(current, model)
        self._emit_poll(self._publish_poll(merged, open_event=(kind == "open")), kind)
        return True

    def vote(self, poll_id: str, choice_index: int) -> None:
        """Voto otimista: a interface marca na hora; ``voteFinished`` confirma ou reverte."""
        poll_id = str(poll_id or "")
        poll = self._polls.get(poll_id)
        if not poll:
            self.voteFinished.emit(poll_id, int(choice_index), False, "Enquete não encontrada (ela pode ter terminado).")
            return
        if not (self.account and self.client.logged_in):
            self.voteFinished.emit(poll_id, int(choice_index), False, "Entre na sua conta YouTube para votar nas enquetes.")
            return
        if poll.get("closed"):
            self.voteFinished.emit(poll_id, int(choice_index), False, "Esta enquete já foi encerrada.")
            return
        if self._poll_vote_pending == poll_id:
            return
        choice_index = int(choice_index)
        if any(int(c.get("index") or 0) == choice_index and c.get("selected") for c in poll.get("choices") or []):
            return
        choice = next((c for c in (poll.get("choices") or []) if int(c.get("index") or 0) == choice_index), None)
        params = str((choice or {}).get("vote_params") or "")
        if not params:
            # enquete recebida antes do login (sem o endpoint de voto): recarrega para obter o
            # params do servidor e pede para tocar de novo — evita um voto que o YouTube recusaria
            self._poll_reload.set()
            self.voteFinished.emit(poll_id, choice_index, False,
                                   "A enquete foi atualizada — toque na opção novamente para votar.")
            return
        self._poll_vote_pending = poll_id
        self._poll_vote_local[poll_id] = choice_index
        self._emit_poll(self._publish_poll(poll, open_event=False), "update")
        gen = self._gen

        def work():
            return self.client.send_live_chat_vote(poll_id, choice_index, params)

        def done(_res) -> None:
            if gen != self._gen:
                return
            self._poll_vote_pending = ""
            if poll_id in self._polls:
                # escolha confirmada: passa a ser parte do estado da enquete
                for ch in self._polls[poll_id].get("choices") or []:
                    if int(ch.get("index") or 0) == choice_index:
                        ch["selected"] = True
                self.voteFinished.emit(poll_id, choice_index, True, "")
                self._emit_poll(self._publish_poll(self._polls[poll_id], open_event=False), "update")
            else:
                self.voteFinished.emit(poll_id, choice_index, True, "")
            self._poll_reload.set()

        def fail(message: str, _tb: str) -> None:
            if gen != self._gen:
                return
            self._poll_vote_pending = ""
            self._poll_vote_local.pop(poll_id, None)
            if poll_id in self._polls:
                for ch in self._polls[poll_id].get("choices") or []:
                    ch["selected"] = bool(ch.get("server_selected"))
                self._emit_poll(self._publish_poll(self._polls[poll_id], open_event=False), "update")
            # recarrega a enquete do servidor: atualiza percentuais e, se preciso, os params de voto
            self._poll_reload.set()
            self.voteFinished.emit(poll_id, choice_index, False, message or "Não foi possível registrar o voto.")

        run_async(work, on_done=done, on_error=fail)

    @staticmethod
    def _framework_poll_states(data: dict) -> list[dict]:
        """Lista as entidades ``liveChatPollStateEntity`` (em ordem) de ``frameworkUpdates``."""
        out: list[dict] = []
        stack = [data]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                pe = cur.get("liveChatPollStateEntity")
                if isinstance(pe, dict) and pe.get("pollChoiceStates"):
                    out.append(pe)
                stack.extend(v for v in cur.values() if isinstance(v, (dict, list)))
            elif isinstance(cur, list):
                stack.extend(v for v in cur if isinstance(v, (dict, list)))
        out.reverse()
        return out

    def apply_framework_poll_states(self, states: list[dict]) -> None:
        """Aplica (na thread da interface) as entidades de enquete recebidas em ``frameworkUpdates``."""
        if not states:
            return
        # a entidade não traz o id da enquete: o último lote pertence à enquete aberta/atual
        current_ids = list(self._polls.keys())[-1:]
        for ent in states[-1:]:
            for pid in current_ids:
                poll = self._polls.get(pid)
                if not poll:
                    continue
                changed = self._apply_poll_state(poll, ent)
                if changed:
                    self._emit_poll(self._publish_poll(poll, open_event=False), "update")

    def _apply_poll_state(self, poll: dict, ent: dict) -> bool:
        local = self._poll_vote_local.get(poll.get("id") or "")
        by_index = {int(s.get("key") or 0): (s.get("value") or {}) for s in (ent.get("pollChoiceStates") or []) if isinstance(s, dict)}
        changed = False
        for ch in poll.get("choices") or []:
            st = by_index.get(int(ch.get("index") or 0))
            if not isinstance(st, dict):
                continue
            if "voteRatio" in st:
                try:
                    ratio = max(0.0, min(1.0, float(st.get("voteRatio") or 0)))
                    raw = st.get("votePercentage")
                    txt = _text(raw).strip() if isinstance(raw, dict) else str(raw or "").strip()
                    m = re.search(r"(\d+(?:[.,]\d+)?)", txt)
                    if m:
                        pct = int(round(float(m.group(1).replace(",", "."))))
                    else:
                        pct = int(round(ratio * 100))
                    ch["ratio"] = ratio
                    ch["percent"] = max(0, min(100, pct))
                    changed = True
                except (TypeError, ValueError):
                    pass
        if ent.get("metadataText"):
            meta = _text(ent.get("metadataText")).strip()
            if meta:
                poll["meta_text"] = meta
                poll["votes_text"] = meta.split("•")[-1].strip()
                if re.search(r"\d.*vot", meta, re.IGNORECASE):
                    poll["total_votes"] = _count_votes(meta)
        if local is not None and str(poll.get("id") or "") not in self._poll_vote_pending:
            for ch in poll.get("choices") or []:
                ch["selected"] = int(ch.get("index") or 0) == local
        return changed

    def _poll_loop(self, gen: int, stop: threading.Event, video_id: str) -> None:
        backoff = 2.0
        # 1) pega a continuação do chat em `next` (precisa de Referer da página de watch)
        info: dict | None = None
        while not stop.is_set() and gen == self._gen:
            try:
                info = self.client.next_info(video_id, auth=False)
                break
            except YouTubeAPIError:
                self.statusChanged.emit("reconnecting", "tentando de novo…")
                stop.wait(min(backoff, 8.0))
                backoff = min(20.0, backoff * 1.5)
        if info is None or gen != self._gen or stop.is_set():
            return
        if not self._channel_id:
            self._channel_id = str(info.get("channel_id") or "")
        if isinstance(info.get("poll"), dict):
            try:
                self._publish_poll(info["poll"], open_event=True)
                self._on_thread(lambda m=dict(info["poll"], event="open"): self.pollUpdated.emit(m), gen)
            except Exception:  # noqa: BLE001
                pass
        if not info.get("chat_available") or not info.get("chat_continuation"):
            msg = info.get("chat_message") or "O chat não está disponível para esta transmissão (chat desativado)."
            self._sem_chat = True
            self._on_thread(lambda: self._muda_restricao(msg), gen)
            self.statusChanged.emit("offline", "chat indisponível")
            return
        token = str(info["chat_continuation"])
        replay = bool(info.get("chat_replay"))
        self._replay = replay
        endpoint = "live_chat/get_live_chat_replay" if replay else "live_chat/get_live_chat"
        referer = f"{ORIGIN}/watch?v={video_id}"
        connected_once = False
        empty_streak = 0
        backoff = 2.0
        need_reload = False
        regras = ("", "")
        while not stop.is_set() and gen == self._gen:
            self._wake.clear()
            if need_reload or self._poll_reload.is_set():
                # a continuação invalidou (ex.: `forceLiveChatContinuationCommand`, fim de enquete)
                # ou acabamos de votar: reabre o chat por `/next` para pegar o estado novo
                self._poll_reload.clear()
                need_reload = False
                try:
                    fresh = self.client.next_info(video_id, auth=self.client.logged_in)
                    new_token = str(fresh.get("chat_continuation") or "")
                    if new_token:
                        token = new_token
                        endpoint = "live_chat/get_live_chat_replay" if fresh.get("chat_replay") else "live_chat/get_live_chat"
                except YouTubeAPIError:
                    pass
            try:
                use_auth = self.client.logged_in
                data = self.client.innertube(endpoint, {"continuation": token}, auth=use_auth, referer=referer,
                                             timeout=(5, 20))
            except YouTubeAPIError as exc:
                if exc.status in (400, 404):
                    empty_streak += 1
                    if empty_streak >= 2:
                        state = self.client.stream_live_state(video_id)
                        if state is False:
                            self._finish_live(gen, "A live terminou.")
                            return
                        if state is True:
                            # o chat expirou/foi encerrado, mas a transmissão continua
                            self.statusChanged.emit("offline", "chat encerrado")
                            return
                        stop.wait(min(backoff, 8.0))
                        backoff = min(20.0, backoff * 1.5)
                        continue
                if gen == self._gen and not stop.is_set():
                    self.statusChanged.emit("reconnecting", f"reconectando em {int(backoff)}s…")
                stop.wait(backoff)
                backoff = min(20.0, backoff * 1.5)
                continue
            lcc = ((data.get("continuationContents") or {}).get("liveChatContinuation")) or {}
            actions = lcc.get("actions") or []
            next_token = ""
            timeout_ms = 8000
            conts = lcc.get("continuations") or []
            if conts and isinstance(conts[0], dict):
                c0 = conts[0]
                icd = c0.get("invalidationContinuationData") or c0.get("timedContinuationData") or c0.get("liveChatReplayContinuationData") or {}
                next_token = str(icd.get("continuation") or "")
                try:
                    timeout_ms = int(icd.get("timeoutMs") or (icd.get("timeUntilLastMessageMsec") or 8000))
                except (TypeError, ValueError):
                    timeout_ms = 8000
            if not actions and not next_token:
                empty_streak += 1
                if empty_streak >= 2:
                    state = self.client.stream_live_state(video_id)
                    if state is False:
                        self._finish_live(gen, "A live terminou.")
                        return
                    # incerto ou ainda ao vivo: não fecha a tela; tenta de novo mais tarde
                    self.statusChanged.emit("reconnecting", "reconectando…")
                    stop.wait(min(backoff, 8.0))
                    backoff = min(20.0, backoff * 1.5)
                    empty_streak = 0
                    continue
            else:
                empty_streak = 0
            if not connected_once:
                connected_once = True
                self.statusChanged.emit("connected", "")
            backoff = 2.0
            # parte "pura" (roda nesta thread): interpreta ações, casa o eco das mensagens enviadas
            # e coleta os dados das enquetes; os avisos para a interface vão por _on_thread (UI thread).
            ui_ops: list = []
            force_cont = self._process_actions(gen, actions, ui_ops)
            if not replay:
                regras = regras_do_chat(lcc, regras)
                aviso = " ".join(r if r.endswith((".", "!")) else r + "." for r in regras if r)
                self._on_thread(lambda t=aviso: self._muda_restricao(t), gen)
            poll_states = self._framework_poll_states(data)
            for fn in ui_ops:
                if getattr(fn, "_direct", False):
                    if gen == self._gen:
                        self._run_ui_op(fn)
                else:
                    self._on_thread(fn, gen)
            if poll_states:
                self._on_thread(lambda ps=poll_states: self._apply_framework_ui(ps), gen)
            if replay:
                stop.wait(min(2.0, max(0.0, timeout_ms / 1000.0)))
                token = next_token
                if not next_token:
                    stop.wait(1.0)
                continue
            if force_cont and next_token:
                # o chat pediu nova continuação: busca na hora (sem esperar o timeout)
                token = next_token
                continue
            if next_token:
                token = next_token
            if actions:
                # houve atividade: rebusca logo em seguida para o eco/novas mensagens chegarem sem
                # esperar o `timeoutMs` (10 s) — o eco da mensagem enviada normalmente vem no
                # primeiro poll depois de ela ser aceita.
                stop.wait(0.25)
                continue
            # resposta vazia: respeita o timeoutMs informado pelo YouTube, mas acorda cedo se
            # uma mensagem foi enviada (o eco precisa ser buscado logo, não depois dos 10 s)
            wait_s = max(1.5, min(15.0, timeout_ms / 1000.0))
            poll_wait = getattr(self, "poll_wait_s", None)
            if poll_wait is not None:
                wait_s = max(0.05, min(wait_s, float(poll_wait)))
            deadline = time.monotonic() + wait_s
            while not stop.is_set() and gen == self._gen and time.monotonic() < deadline:
                if self._wake.is_set() or self._poll_reload.is_set():
                    break
                stop.wait(min(0.1, max(0.0, deadline - time.monotonic())))
            if not next_token and not stop.is_set():
                state = self.client.stream_live_state(video_id)
                if state is False:
                    self._finish_live(gen, "A live terminou.")
                    return
        if gen == self._gen and not stop.is_set():
            self.statusChanged.emit("offline", "")

    def _muda_restricao(self, texto: str) -> None:
        if texto != self.restricao:
            self.restricao = texto
            self.streamEvent.emit("modes", [texto] if texto else [])

    def _run_ui_op(self, fn) -> None:
        try:
            fn()
        except RuntimeError:
            pass
        except Exception:  # noqa: BLE001
            pass

    def _on_thread(self, fn, gen: int) -> None:
        """Agenda ``fn`` na thread da interface (via sinal) se esta geração ainda estiver viva."""
        if gen == self._gen:
            self._uiOps.emit(fn)

    def _apply_ui_ops(self, ops: list, poll_states: list) -> None:
        """Aplica em lote (testes / chamadas manuais)."""
        for fn in ops:
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        self._apply_framework_ui(poll_states)

    def _apply_framework_ui(self, poll_states: list) -> None:
        try:
            self.apply_framework_poll_states(poll_states)
        except Exception:  # noqa: BLE001
            pass

    def _take_sent_by_echo(self, r: dict, text: str, client_id: str) -> str:
        """Casa o eco de uma mensagem enviada por nós: pelo ``clientId``, pelo id que veio na resposta
        do envio ou, em último caso, pelo texto (a mais antiga entre as recentes).

        Devolve o ``message_ref`` correspondente (ou "") se o eco não for de um envio nosso.
        """
        mid = str(r.get("id") or "")
        runs = (r.get("message") or {}).get("runs") if isinstance(r.get("message"), dict) else None
        with self._state_lock:
            espera = self._sent_pending
            chave = client_id if client_id in espera else next((k for k, v in espera.items() if mid and v.get("mid") == mid), "")
            if not chave:
                recentes = (k for k, v in espera.items() if time.time() - v["at"] <= 90.0)
                chave = next((k for k in recentes if _mesmo_texto(espera[k]["content"], runs, text)), "")
            if not chave:
                return ""
            ref = str(espera.pop(chave)["ref"])
            self._echoed_refs[ref] = True
            if len(self._echoed_refs) > 200:
                for old in list(self._echoed_refs.keys())[:100]:
                    self._echoed_refs.pop(old, None)
            return ref

    def _process_actions(self, gen: int, actions: list, ui_ops: list) -> bool:
        """Interpreta as ações do poll nesta thread e agenda os sinais na UI. Devolve ``force_cont``."""
        force_cont = False
        for act in actions:
            if gen != self._gen or self._stop.is_set():
                return force_cont
            if not isinstance(act, dict):
                continue
            try:
                inner = (act.get("replayChatItemAction") or {}).get("actions") if isinstance(act.get("replayChatItemAction"), dict) else None
                if isinstance(inner, list):
                    if self._process_actions(gen, inner, ui_ops):
                        force_cont = True
                    continue
                if "forceLiveChatContinuationCommand" in act:
                    force_cont = True
                    continue
                if "reloadLiveChatRendererAction" in act or "replaceLiveChatRendererAction" in act:
                    force_cont = True
                    continue
                # enquetes: o estado é publicado AQUI (thread do poll); o sinal vai direto daqui
                # (a linha de enquetes é o único consumidor desse estado, então não há corrida)
                parsed = poll_from_action(act)
                if parsed is not None:
                    kind, model = parsed
                    pid = str(model.get("id") or "")
                    current = self._polls.get(pid)
                    merged = merge_poll(current, model) if (current and kind == "update") else model
                    pub = self._publish_poll(merged, open_event=(kind == "open"))
                    op = lambda m=dict(pub), k=kind: self._emit_poll(m, k)
                    op._direct = True
                    ui_ops.append(op)
                    continue
                show = act.get("showLiveChatActionPanelAction")
                if isinstance(show, dict):
                    panel = ((show.get("panelToShow") or {}).get("liveChatActionPanelRenderer")) or {}
                    contents = panel.get("contents") if isinstance(panel, dict) else None
                    if isinstance(contents, dict) and "pollRenderer" not in contents:
                        # outro painel (sem enquete) ocupou o lugar do painel de enquete aberto
                        for pid, poll in list(self._polls.items()):
                            if not poll.get("closed") and str(poll.get("source") or "") == "live":
                                poll["closed"] = True
                                pub = self._publish_poll(poll, open_event=False)
                                ui_ops.append(lambda m=dict(pub): self._emit_poll(m, "close"))
                    continue
                close = act.get("closeLiveChatActionPanelAction")
                if isinstance(close, dict):
                    target = str(close.get("targetPanelId") or "")
                    for pid, poll in list(self._polls.items()):
                        if poll.get("closed") or str(poll.get("source") or "") != "live":
                            continue
                        if not target or target == str(poll.get("id") or "") or target == "live-chat-action-panel":
                            poll["closed"] = True
                            pub = self._publish_poll(poll, open_event=False)
                            ui_ops.append(lambda m=dict(pub): self._emit_poll(m, "close"))
                    continue
                if "addChatItemAction" in act:
                    add = act.get("addChatItemAction") or {}
                    item = add.get("item") or {}
                    if isinstance(item, dict):
                        self._msg_from_item(item, gen, ui_ops, str(add.get("clientId") or ""))
                    continue
                if "replaceChatItemAction" in act:
                    rep = act.get("replaceChatItemAction") or {}
                    if str(rep.get("targetItemId") or ""):
                        # edição: a mensagem antiga sai e a nova (mesmo id) entra no lugar
                        old_id = str(rep.get("targetItemId"))
                        ui_ops.append(lambda mid=old_id: self.messageDeleted.emit(mid))
                    ritem = rep.get("replacementItem")
                    if isinstance(ritem, dict):
                        self._msg_from_item(ritem, gen, ui_ops)
                    continue
                if "removeChatItemAction" in act:
                    tid = (act.get("removeChatItemAction") or {}).get("targetItemId")
                    if tid:
                        mid = str(tid)
                        self._authors.pop(mid, None)
                        ui_ops.append(lambda mid=mid: self.messageDeleted.emit(mid))
                    continue
                if "markChatItemAsDeletedAction" in act:
                    m = act.get("markChatItemAsDeletedAction") or {}
                    tid = m.get("targetItemId")
                    if tid:
                        mid = str(tid)
                        self._authors.pop(mid, None)
                        ui_ops.append(lambda mid=mid: self.messageDeleted.emit(mid))
                    continue
                if "markChatItemsByAuthorAsDeletedAction" in act:
                    m = act.get("markChatItemsByAuthorAsDeletedAction") or {}
                    ch = str(m.get("externalChannelId") or "")
                    gone = [mid for mid, author in list(self._authors.items()) if ch and author == ch]
                    for mid in gone:
                        self._authors.pop(mid, None)
                        ui_ops.append(lambda mid=mid: self.messageDeleted.emit(mid))
                    continue
                if "addBannerToLiveChatCommand" in act:
                    banner = (((act.get("addBannerToLiveChatCommand") or {}).get("bannerRenderer") or {}).get("liveChatBannerRenderer") or {})
                    contents = banner.get("contents") or {}
                    if isinstance(contents, dict) and "liveChatBannerRedirectRenderer" in contents:
                        self._redirecionamento(str(banner.get("actionId") or ""), contents["liveChatBannerRedirectRenderer"], ui_ops)
                        continue
                    header = banner.get("header") or {}
                    text = ""
                    for key in ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer"):
                        r = contents.get(key) if isinstance(contents, dict) else None
                        if isinstance(r, dict):
                            text = _yt_text_of_runs((r.get("message") or {}).get("runs"))
                            author = _text(r.get("authorName"))
                            if author and text:
                                text = f"{author}: {text}"
                            break
                    if not text and isinstance(header, dict):
                        text = _yt_text_of_runs(((header.get("liveChatBannerHeaderRenderer") or {}).get("text")) or {})
                    if text:
                        payload = {"platform": "youtube", "content": text,
                                   "body_html": body_from_parts([("text", text)], emote_height=24)}
                        ui_ops.append(lambda p=payload: self.pinnedChanged.emit(p))
                    continue
                if "removeBannerForLiveChatCommand" in act:
                    if str((act.get("removeBannerForLiveChatCommand") or {}).get("targetActionId") or "") in self._redirecionou:
                        continue                 # saiu o cartão da raid: a mensagem fixada continua
                    ui_ops.append(lambda: self.pinnedChanged.emit(None))
                    continue
                if "addLiveChatTickerItemAction" in act:
                    continue
                # demais ações (reações, etc.): ignora
            except Exception:  # noqa: BLE001
                pass
        return force_cont

    def _redirecionamento(self, ident: str, r, ui_ops: list) -> None:
        """Redirecionamento ao vivo, a raid do YouTube. O botão que leva a um vídeo só vem na que sai deste canal."""
        if not isinstance(r, dict) or (ident and ident in self._redirecionou):
            return
        runs = [x for x in ((r.get("bannerMessage") or {}).get("runs") or []) if isinstance(x, dict)]
        texto = _yt_text_of_runs(runs).strip()
        nome = next((str(x.get("text") or "").strip() for x in runs if x.get("bold")), "")
        if not nome:
            achou = re.search(r"@[^\s,!?]+", texto)
            nome = achou.group(0).rstrip(".") if achou else ""
        video = str((_find_first(r.get("inlineActionButton") or {}, "watchEndpoint") or {}).get("videoId") or "")
        if ident:
            self._redirecionou.add(ident)
        if video and not self._replay:
            ui_ops.append(lambda: self._raid_enviada(ident or video, nome if nome.startswith("@") else "", nome or "outra live", video=video))
        elif video or not nome:
            if texto:
                ui_ops.append(lambda: self.noticeReceived.emit(f"📺 {texto}", "accent"))
        else:
            ui_ops.append(lambda: self.noticeReceived.emit(texto_raid(nome), "accent"))

    def _finish_live(self, gen: int, reason: str) -> None:
        if gen != self._gen or self._live_ended:
            return
        self._live_ended = True
        if self._replay:
            # Fim do replay de uma transmissão já encerrada: o chat acaba, mas o vídeo
            # (VOD) que está no player não terminou e não pode ser fechado por isso.
            self.statusChanged.emit("offline", "fim do replay")
            self.noticeReceived.emit("Fim do replay do chat desta transmissão.", "muted")
            return
        self.statusChanged.emit("offline", "encerrado")
        self.chatEnded.emit(reason)

    def _process_renderer(self, gen: int, r: dict, ui_ops: list, client_id: str = "") -> None:
        """Converte um renderer de mensagem (texto/Super Chat) em modelo normalizado (nesta thread).

        Casa o eco de mensagens enviadas por nós aqui mesmo (``_sent_pending`` só
        é acessado pela thread do poll e pela UI nos eventos de envio), para que o ``send()``
        confirme na hora em que o eco chega, sem esperar o ``send_message`` inteiro.
        """
        if not isinstance(r, dict):
            return
        msg = self._msg_from_renderer(r)
        plain = str(msg.get("content") or "")
        mid = str(msg.get("id") or "")
        autor = str(r.get("authorExternalChannelId") or "")
        if mid and autor:
            self._authors[mid] = autor
            while len(self._authors) > 1000:
                self._authors.pop(next(iter(self._authors)))
        ref = self._take_sent_by_echo(r, plain, client_id)
        if ref:
            if gen == self._gen:
                # o eco da própria mensagem é a confirmação: confirma o pendente e entrega a
                # mensagem já marcada com o ref, para o painel trocar o placeholder "enviando…"
                # por ela sem duplicar. O eco é a 1ª confirmação e a resposta do `send_message`
                # pode chegar depois com outro id; por isso o painel só remove o placeholder
                # quando A MENSAGEM chega (não na confirmação isolada).
                msg["echo_ref"] = ref
                self.sendSucceeded.emit(ref, mid)
                self.messageReceived.emit(msg)
            # (o `_echoed_refs` garante que uma resposta atrasada do send_message não vire erro)
            return
        ui_ops.append(lambda msg=msg: self.messageReceived.emit(msg))

    def _msg_from_renderer(self, r: dict) -> dict:
        """Modelo normalizado de uma mensagem do chat (texto/Super Chat/eco da própria conta)."""
        message = r.get("message")
        runs = []
        plain = ""
        if isinstance(message, dict):
            runs = message.get("runs") or []
            if not runs and isinstance(message.get("content"), str):
                plain = message["content"]
        elif isinstance(message, str):
            plain = message
        if not runs and isinstance(r.get("runs"), list):
            runs = r.get("runs") or []
        if not runs and isinstance(r.get("message_runs"), list):
            runs = r.get("message_runs") or []
        if not plain and runs:
            plain = _yt_text_of_runs(runs)
        parts = _yt_runs_parts(runs) if runs else ([("text", plain)] if plain else [])
        name = _text(r.get("authorName")) or _text(r.get("authorNameText")) or "Alguém"
        ch_id = str(r.get("authorExternalChannelId") or "")
        body_html = body_from_parts(parts, emote_height=24)
        if r.get("isDeleted") or (r.get("deletedStateMessage") and not plain):
            body_html = '<span style="color:#9a9aa5; font-style:italic;">mensagem removida</span>'
        try:
            ts = self._yt_ts(r.get("timestampUsec") or 0)
        except Exception:  # noqa: BLE001
            ts = datetime.now(timezone.utc).isoformat()
        msg: dict = {
            "id": str(r.get("id") or f"yt-{uuid.uuid4().hex[:12]}"),
            "platform": "youtube", "content": plain, "body_html": body_html,
            "badges_html": _yt_badges_html(r.get("authorBadges")),
            "color": _yt_color_for(ch_id, name),
            "created_at": ts,
            "sender": {"username": name, "display_name": name},
            "type": "message",
            "meta": {"channel_id": ch_id, "client_message_id": str(r.get("clientMessageId") or "")},
        }
        amount = _text(r.get("purchaseAmountText")) or ""
        if amount and "purchaseAmountText" in r:
            msg["highlight"] = {"label": f"Super Chat {amount}", "color": "#f59e0b"}
        return msg

    def _msg_from_item(self, item: dict, gen: int, ui_ops: list, client_id: str = "") -> None:
        """Traduz um item do chat (texto/Super Chat/membros/avisos) agendando os sinais na UI."""
        if not isinstance(item, dict):
            return
        for key in ("liveChatTextMessageRenderer", "liveChatPaidMessageRenderer"):
            if key in item and isinstance(item[key], dict):
                self._process_renderer(gen, item[key], ui_ops, client_id)
                return
        if isinstance(item.get("liveChatMembershipItemRenderer"), dict):
            self._process_membership(gen, item["liveChatMembershipItemRenderer"], ui_ops)
            return
        if "liveChatSponsorshipsGiftPurchaseAnnouncementRenderer" in item:
            r = item["liveChatSponsorshipsGiftPurchaseAnnouncementRenderer"]
            text = "🎁 " + (self._gift_text(r) or "Alguém presenteou membros do canal!")
            ui_ops.append(lambda t=text: self.noticeReceived.emit(t, "accent"))
            return
        if "liveChatSponsorshipsGiftRedemptionAnnouncementRenderer" in item:
            r = item["liveChatSponsorshipsGiftRedemptionAnnouncementRenderer"]
            name = _text(r.get("authorName")) or "Alguém"
            text = f"🎁 {name} recebeu um presente de membro do canal!"
            ui_ops.append(lambda t=text: self.noticeReceived.emit(t, "accent"))
            return
        if "liveChatViewerEngagementMessageRenderer" in item:
            r = item["liveChatViewerEngagementMessageRenderer"]
            text = _yt_text_of_runs((r.get("message") or {}).get("runs"))
            if text and (self._replay or not _e_restricao(r)):      # a restrição fica fixa junto ao campo
                ui_ops.append(lambda t=text: self.noticeReceived.emit(t, "muted"))
            return
        if "giftMessageViewModel" in item:
            g = item["giftMessageViewModel"]
            author = str(g.get("authorName") or "")
            if isinstance(g.get("authorName"), dict):
                author = _text(g["authorName"])
            text = str(g.get("text") or "")
            if isinstance(g.get("text"), dict):
                text = _text(g["text"])
            if author or text:
                full = f"🎁 {author} {text}".strip()
                ui_ops.append(lambda t=full: self.noticeReceived.emit(t, "accent"))
            return
        if "liveChatPlaceholderItemRenderer" in item:
            return
        name = _text(item.get("authorName"))
        text = _yt_text_of_runs((item.get("message") or {}).get("runs")) if isinstance(item.get("message"), dict) else ""
        if name and text:
            msg = {
                "id": str(item.get("id") or f"yt-{uuid.uuid4().hex[:10]}"), "platform": "youtube",
                "content": text, "body_html": body_from_parts([("text", text)], emote_height=24),
                "color": _yt_color_for(str(item.get("authorExternalChannelId") or ""), name),
                "created_at": self._yt_ts(item.get("timestampUsec") or 0),
                "sender": {"username": name, "display_name": name}, "type": "message", "meta": {},
            }
            ui_ops.append(lambda m=msg: self.messageReceived.emit(m))

    def _process_membership(self, gen: int, r: dict, ui_ops: list) -> None:
        name = _text(r.get("authorName")) or "Alguém"
        sub = _yt_text_of_runs((r.get("headerSubtext") or {}).get("runs"))
        text = f"⭐ {name} — {sub or 'membro do canal'}"
        msg_text = _yt_text_of_runs((r.get("message") or {}).get("runs")) if isinstance(r.get("message"), dict) else ""
        parts = [("text", text)] + ([("text", " — " + msg_text)] if msg_text else [])
        msg = {
            "id": str(r.get("id") or f"ytm-{uuid.uuid4().hex[:10]}"), "platform": "youtube",
            "content": text, "body_html": body_from_parts(parts, emote_height=24),
            "color": "#86d86a", "created_at": self._yt_ts(r.get("timestampUsec") or 0),
            "sender": {"username": "youtube", "display_name": ""}, "type": "membership",
            "meta": {"channel_id": str(r.get("authorExternalChannelId") or "")},
        }
        ui_ops.append(lambda m=msg: self.messageReceived.emit(m))

    @staticmethod
    def _gift_text(r: dict) -> str:
        hdr = r.get("header") or {}
        for key in ("liveChatSponsorshipsHeaderRenderer",):
            h = hdr.get(key) if isinstance(hdr, dict) else None
            if isinstance(h, dict):
                name = _text(h.get("authorName"))
                primary = _yt_text_of_runs((h.get("primaryText") or {}).get("runs"))
                return " ".join(x for x in (name, primary) if x)
        return ""

    @staticmethod
    def _yt_ts(usec) -> str:
        try:
            return datetime.fromtimestamp(int(usec) / 1_000_000.0, tz=timezone.utc).isoformat()
        except Exception:  # noqa: BLE001
            return datetime.now(timezone.utc).isoformat()

    def send(self, content: str, message_ref: str) -> None:
        if not (self.account and self.client.logged_in):
            self.sendFailed.emit(message_ref, "Entre na sua conta YouTube para enviar mensagens.")
            return
        if not self._video_id:
            self.sendFailed.emit(message_ref, "O chat não está aberto.")
            return
        if self._sem_chat:
            self.sendFailed.emit(message_ref, self.restricao or "O chat desta live está desativado.")
            return
        vid, cid = self._video_id, self._channel_id
        client_id = str(uuid.uuid4())
        gen = self._gen
        # o eco desta mensagem confirma o envio (send_message pode ser lento: attestation/anti-bot);
        # o texto fica registrado para casar o eco caso o YouTube não replique o clientId
        panel_echoed = self._echoed_refs
        panel_echoed.pop(message_ref, None)
        with self._state_lock:
            self._sent_pending[client_id] = {"ref": message_ref, "content": content, "at": time.time()}
        # acorda o poll: o eco da mensagem chega no próximo get_live_chat (não esperar o timeoutMs)
        self._wake.set()

        def work():
            res = self.client.send_live_chat_message(vid, cid, content, client_id)
            if isinstance(res, dict) and res.get("refused"):
                return {"refused": str(res.get("refused")), "message_id": ""}
            return res if isinstance(res, dict) else {"refused": "", "message_id": ""}

        def forget() -> bool:
            """Remove os registros de eco desta mensagem; devolve True se o eco já chegou."""
            with self._state_lock:
                echoed = bool(panel_echoed.pop(message_ref, False))
                self._sent_pending.pop(client_id, None)
            return echoed

        def done(res) -> None:
            if gen != self._gen:
                return
            mid = str(res.get("message_id") or "") if isinstance(res, dict) else ""
            with self._state_lock:
                if mid and client_id in self._sent_pending:
                    self._sent_pending[client_id]["mid"] = mid
            # `_authors`: a mensagem com esse id já passou pelo chat antes de a resposta chegar
            if isinstance(res, dict) and res.get("verificando") and not self._echoed_refs.get(message_ref) and mid not in self._authors:
                # em silêncio, à espera da mensagem no chat; só avisa se ela não aparecer
                QTimer.singleShot(VERIFICACAO_MS, lambda: fail(
                    f"A mensagem não apareceu no chat. {self.restricao}" if self.restricao
                    else "A mensagem não apareceu no chat: o YouTube pode não ter aceitado o envio.", ""))
                return
            echo_done = forget()
            refused = str((res or {}).get("refused") or "") if isinstance(res, dict) else ""
            if refused:
                if echo_done:
                    return  # o eco já confirmou (ex.: recusa atrasada demais): não gera falso erro
                self.sendFailed.emit(message_ref, refused)
                return
            self.sendSucceeded.emit(message_ref, mid)

        def fail(message: str, _tb: str) -> None:
            if gen != self._gen:
                return
            if forget():
                return
            self.sendFailed.emit(message_ref, message or "Falha ao enviar a mensagem.")

        run_async(work, on_done=done, on_error=fail)

    def pending_message(self, content: str, account: dict | None) -> dict:
        acc = account or {}
        name = str(acc.get("name") or acc.get("username") or "você")
        return {
            "id": None, "content": content, "type": "message", "platform": "youtube",
            "color": "#ff8a80", "sender": {"username": name, "display_name": name},
        }




class YouTubeCommentsAdapter(ChatAdapter):
    """Comentários de um vídeo do YouTube exibidos no mesmo painel do chat das lives."""

    platform = "youtube"
    platform_name = "YouTube"
    supports_emotes = True
    message_limits = (10000, 40000)
    multilinha = True
    logged_out_hint = "Entre na sua conta YouTube para comentar."
    panel_title_prefix = "Comentários"
    composer_placeholder = "Escreva um comentário… (Enter envia · Shift+Enter quebra linha)"
    empty_history_text = "Nenhum comentário ainda neste vídeo."
    connected_status_text = "comentários"

    def __init__(self, client: YouTubeClient, *, parent: QObject | None = None) -> None:
        super().__init__(parent=parent)
        self.client = client
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._gen = 0
        self._video_id = ""
        self._create_params = ""
        self._total = ""
        self.empty_history_text = "Nenhum comentário ainda neste vídeo."

    # -- ciclo de vida ---------------------------------------------------------
    def start(self, channel: dict, account: dict | None) -> None:
        self.stop()
        self._gen += 1
        gen = self._gen
        self.channel = channel
        self.account = account
        self._video_id = str(channel.get("video_id") or channel.get("id") or "")
        self._create_params = ""
        self._total = ""
        self.empty_history_text = "Nenhum comentário ainda neste vídeo."
        self._stop = threading.Event()
        stop = self._stop
        self.statusChanged.emit("connecting", "carregando comentários…")
        self._emit_unicode_emotes()
        vid = self._video_id

        def work() -> None:
            try:
                self._load_comments(gen, stop, vid)
            except Exception as exc:  # noqa: BLE001
                if gen == self._gen and not stop.is_set():
                    self.statusChanged.emit("offline", "erro ao carregar")
                    self.noticeReceived.emit(f"Não foi possível carregar os comentários: {exc}", "error")

        self._thread = threading.Thread(target=work, name="liveview-yt-comments", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._gen += 1
        self._stop.set()
        self._thread = None
        self.channel = None

    def _emit_unicode_emotes(self) -> None:
        from ..emotes import build_emote_sections

        self.emotesReady.emit(build_emote_sections([], [], include_unicode=True))

    # -- leitura ---------------------------------------------------------------
    def _comment_to_msg(self, c: dict) -> dict:
        author = str(c.get("author") or "Anônimo")
        ch_id = str(c.get("channel_id") or "")
        badges: list[tuple[str, str]] = []
        if c.get("creator"):
            badges.append(("AUTOR DO VÍDEO", "#eb0400"))
        if c.get("mine"):
            badges.append(("VOCÊ", "#ff7a1a"))
        meta_bits: list[str] = []
        if c.get("likes"):
            meta_bits.append(f"👍 {c['likes']}")
        if c.get("replies"):
            meta_bits.append(f"💬 {c['replies']} resposta{'s' if str(c['replies']) != '1' else ''}")
        content = str(c.get("text") or "")
        if not content:
            return {}
        return {
            "id": str(c.get("id") or f"ytc-{uuid.uuid4().hex[:12]}"),
            "platform": "youtube",
            "content": content,
            "type": "message",
            "created_at": "",
            "time_text": str(c.get("time") or ""),
            "color": _yt_color_for(ch_id, author),
            "sender": {"username": author, "display_name": author, "channel_id": ch_id},
            "badges_html": chips_html(badges) if badges else "",
            "meta_html": html_mod.escape(" · ".join(meta_bits)) if meta_bits else "",
        }

    def _load_comments(self, gen: int, stop: threading.Event, video_id: str) -> None:
        if not video_id:
            self.statusChanged.emit("offline", "vídeo inválido")
            self.historyReady.emit([])
            return
        try:
            page = self.client.comments(video_id)
        except YouTubeAPIError as exc:
            if gen != self._gen or stop.is_set():
                return
            self.statusChanged.emit("offline", "erro ao carregar")
            self.empty_history_text = f"Não foi possível carregar os comentários: {ellipsis(str(exc), 160)}"
            self.historyReady.emit([])
            if exc.auth_error:
                self.authInvalid.emit(str(exc))
            return
        if gen != self._gen or stop.is_set():
            return
        if page.get("disabled"):
            self.empty_history_text = "Os comentários estão desativados neste vídeo."
            self.historyReady.emit([])
            self.statusChanged.emit("offline", "desativados")
            return
        self._create_params = str(page.get("create_params") or "")
        self._total = str(page.get("total") or "").strip()
        msgs = []
        for c in page.get("comments") or []:
            if not isinstance(c, dict):
                continue
            m = self._comment_to_msg(c)
            if m:
                msgs.append(m)
        if gen != self._gen or stop.is_set():
            return
        self.historyReady.emit(msgs)
        if self._total:
            self.noticeReceived.emit(f"{self._total} · ordenados por Principais", "muted")
        self.statusChanged.emit("connected", "comentários")

    # -- envio ----------------------------------------------------------------
    def send(self, content: str, message_ref: str) -> None:
        if not (self.account and self.client.logged_in):
            self.sendFailed.emit(message_ref, "Entre na sua conta YouTube para comentar.")
            return
        if not self._video_id:
            self.sendFailed.emit(message_ref, "O vídeo não está aberto.")
            return
        text = (content or "").strip()
        if not text:
            self.sendFailed.emit(message_ref, "Escreva um comentário antes de enviar.")
            return
        vid, params = self._video_id, self._create_params
        gen = self._gen

        def work():
            res = self.client.post_comment(vid, text, params)
            return res if isinstance(res, dict) else {}

        def done(res) -> None:
            if gen != self._gen:
                return
            cid = str((res or {}).get("id") or "")
            if not cid:
                cid = "posted-" + uuid.uuid4().hex[:11]
            self.sendSucceeded.emit(message_ref, cid)
            acc = self.account or {}
            name = str(acc.get("name") or acc.get("username") or "você")
            if name and not name.startswith("@"):
                handle = str(acc.get("handle") or acc.get("username") or "")
                if handle.startswith("@"):
                    name = handle
            msg = {
                "id": cid, "platform": "youtube", "content": text, "type": "message",
                "created_at": "", "time_text": "agora", "color": "#ff9a3c",
                "sender": {"username": name, "display_name": name, "channel_id": str(acc.get("channel_id") or acc.get("id") or "")},
                "badges_html": chips_html([("VOCÊ", "#ff7a1a")]),
                "meta_html": "",
            }
            self.messageReceived.emit(msg)

        def fail(message: str, _tb: str) -> None:
            if gen != self._gen:
                return
            low = (message or "").lower()
            if any(k in low for k in ("sessão expirou", "autenticad", "entre na sua conta", "unauth")):
                self.authInvalid.emit(message)
            self.sendFailed.emit(message_ref, message or "Falha ao enviar o comentário.")

        run_async(work, on_done=done, on_error=fail)

    def pending_message(self, content: str, account: dict | None) -> dict:
        acc = account or {}
        name = str(acc.get("name") or acc.get("username") or "você")
        if name and not name.startswith("@"):
            handle = str(acc.get("handle") or acc.get("username") or "")
            if handle.startswith("@"):
                name = handle
        return {
            "id": None, "content": content, "type": "message", "platform": "youtube",
            "color": "#ff9a3c", "sender": {"username": name, "display_name": name},
            "badges_html": chips_html([("VOCÊ", "#ff7a1a")]),
        }


# ---------------------------------------------------------------------------
# Adaptador da plataforma
# ---------------------------------------------------------------------------

class YouTubeAdapter(PlatformAdapter):
    id = "youtube"
    name = "YouTube"
    color = ACCENT
    home_label = "Início"
    supports_multiview = True

    PLAY_CACHE_TTL_S = 300.0
    PLAY_CACHE_MAX = 6

    def __init__(self) -> None:
        super().__init__()
        self.client = YouTubeClient()
        self.account = None
        self._later_ids: set[str] = set()
        self._subscribed_cache: dict[str, bool] = {}
        self._play_cache: "OrderedDict[tuple[str, str], dict]" = OrderedDict()
        self._play_cache_lock = threading.RLock()
        self._persist_lock = self._sessao_trava
        self._sessao = 0                       # muda a cada entrada ou saída de conta
        self._refresh_lock = threading.RLock()
        self.client.on_cookies_changed = self._on_client_cookies_changed
        self.client.on_auth_refresh = self._refresh_after_auth_error
        self.load_saved_account()

    # ---- login / conta ----------------------------------------------------
    def login_spec(self) -> LoginSpec:
        return YouTubeLoginSpec(self.client)

    def load_saved_account(self) -> dict | None:
        data = config.load_auth("youtube")
        cookies = data.get("cookies") if isinstance(data.get("cookies"), dict) else {}
        if not cookies or not data.get("authuser"):
            self.account = None
            return None
        self.client.set_auth(cookies, str(data.get("authuser") or "0"), str(data.get("page_id") or ""))
        name = str(data.get("name") or data.get("username") or "")
        self.account = {
            "id": str(data.get("channel_id") or ""), "username": str(data.get("username") or name or "Conta"),
            "name": name or str(data.get("username") or "Conta"), "handle": str(data.get("handle") or ""),
            "slug": str(data.get("handle") or ""), "avatar": str(data.get("avatar") or ""),
            "email": str(data.get("email") or ""), "authuser": str(data.get("authuser") or "0"),
            "page_id": str(data.get("page_id") or ""), "channel_id": str(data.get("channel_id") or ""),
            "browser": str(data.get("browser") or ""), "profile": str(data.get("profile") or ""),
        }
        return self.account

    def _persist(self, creds: dict | None = None) -> None:
        with self._persist_lock:
            if not self.account:
                return
            cookies = (creds or {}).get("cookies") if isinstance(creds, dict) else None
            if not cookies:
                cookies = self.client.cookies
            try:
                with self.client._auth_lock:
                    cookies = dict(cookies)
                    authuser = self.client.authuser
                    page_id = self.client.page_id
                config.save_auth("youtube", {
                    "cookies": cookies, "authuser": authuser, "page_id": page_id,
                    "username": self.account.get("username") or "", "name": self.account.get("name") or "",
                    "handle": self.account.get("handle") or "", "avatar": self.account.get("avatar") or "",
                    "email": self.account.get("email") or "", "channel_id": self.account.get("channel_id") or "",
                    "page_id": page_id or self.account.get("page_id") or "",
                    "browser": (creds or {}).get("browser") or self.account.get("browser") or "",
                    "profile": (creds or {}).get("profile") or self.account.get("profile") or "",
                })
            except OSError:
                pass

    def _on_client_cookies_changed(self, _cookies: dict) -> None:
        if not self.account:
            return
        self._persist()

    def _confirma(self, sessao: int, info: dict) -> bool:
        """Grava o que a conferência trouxe, se a pessoa não saiu nem trocou de conta no meio."""
        with self._sessao_trava:
            if sessao != self._sessao or not self.account:
                return False
            self._apply_account_info(info)
            self._persist()
            return True

    def _apply_account_info(self, info: dict) -> None:
        acc = dict(self.account or {})
        acc.update({"name": info.get("name") or acc.get("name"), "avatar": info.get("avatar") or acc.get("avatar"),
                    "handle": info.get("handle") or acc.get("handle") or ""})
        if info.get("handle"):
            acc["username"] = info["handle"]
            acc["slug"] = info["handle"]
        if info.get("email"):
            acc["email"] = info["email"]
        self.account = acc

    @staticmethod
    def _same_account(account: dict, info: dict) -> bool:
        if not isinstance(info, dict) or not info:
            return False
        def norm(v) -> str:
            return str(v or "").strip().lstrip("@").lower()
        saved = {norm(account.get("handle")), norm(account.get("username")), norm(account.get("name"))}
        saved.discard("")
        got = {norm(info.get("handle")), norm(info.get("name"))}
        got.discard("")
        if not saved or not got or saved.isdisjoint(got):
            return False
        se = norm(account.get("email"))
        ge = norm(info.get("email"))
        return not (se and ge and se != ge)

    def _probe_account(self, cookies: dict, authuser: str, page_id: str) -> dict | None:
        """Valida um jar de cookies sem mexer na sessão ativa (cliente temporário)."""
        if not (cookies.get("LOGIN_INFO") and (cookies.get("SAPISID") or cookies.get("__Secure-3PAPISID") or cookies.get("__Secure-1PAPISID"))):
            return None
        tmp = YouTubeClient()
        try:
            tmp._boot = self.client._boot if self.client._boot is not None else self.client.boot()
        except Exception:  # noqa: BLE001
            tmp._boot = None
        tmp.set_auth(cookies, authuser, page_id)
        try:
            return tmp.account_menu(authuser, timeout=(5, 8), page_id=page_id)
        except YouTubeAPIError as exc:
            if exc.status is None:
                raise
            return None

    @staticmethod
    def _browser_cookie_groups() -> list[tuple[tuple[str, str], list]]:
        try:
            hits = browsers.find_cookie_hits(("youtube.com", "google.com"), set(COOKIE_NAMES) | {"LOGIN_INFO"})
        except Exception:  # noqa: BLE001
            hits = []
        groups: dict[tuple[str, str], list] = {}
        for h in hits:
            groups.setdefault((h.browser, h.profile), []).append(h)
        return sorted(groups.items(), key=lambda kv: -max((x.last_used for x in kv[1]), default=0))

    def _refresh_from_browser(self, *, probe_current: bool = True,
                              include_all_profiles: bool = True) -> bool:
        """Relê cookies do navegador, valida a mesma conta e atualiza cliente + auth.json."""
        if not self.account:
            return False
        with self._refresh_lock:
            sessao, acc = self._sessao, dict(self.account or {})
            authuser = str(acc.get("authuser") or self.client.authuser or "0")
            page_id = str(acc.get("page_id") or self.client.page_id or "")
            browser_name = str(acc.get("browser") or "")
            profile = str(acc.get("profile") or "")
            if probe_current:
                info = self._probe_account(dict(self.client.cookies), authuser, page_id)
                if info and self._same_account(acc, info):
                    return self._confirma(sessao, info)
            groups = self._browser_cookie_groups()
            if not include_all_profiles:
                if browser_name:
                    groups = [kv for kv in groups if kv[0] == (browser_name, profile)]
                else:
                    groups = groups[:1]
            else:
                groups = sorted(
                    groups,
                    key=lambda kv: (0 if kv[0] == (browser_name, profile) else 1,
                                    -max((x.last_used for x in kv[1]), default=0)),
                )
            for (b, p), group in groups[:6]:
                fresh = _cookies_from_hits(group)
                if not fresh.get("LOGIN_INFO"):
                    continue
                with self.client._auth_lock:
                    merged = dict(self.client.cookies)
                merged.update(fresh)
                with self.client._auth_lock:
                    same = merged == self.client.cookies
                if same:
                    continue
                info = self._probe_account(merged, authuser, page_id)
                if not info or not self._same_account(acc, info):
                    continue
                with self._sessao_trava:
                    if sessao != self._sessao:
                        return False
                    self.client.set_auth(merged, authuser, page_id)
                    self._clear_play_cache()
                    next_acc = dict(acc)
                    next_acc.update({"authuser": authuser, "page_id": page_id, "browser": b, "profile": p})
                    self.account = next_acc
                    self._apply_account_info(info)
                    self._persist({"cookies": merged, "browser": b, "profile": p})
                return True
            return False

    def _refresh_after_auth_error(self) -> bool:
        """Callback usado pelo cliente ao receber 401/403/logged_in=0."""
        try:
            return self._refresh_from_browser(probe_current=True, include_all_profiles=True)
        except Exception:  # noqa: BLE001
            return False

    def recover_session(self) -> bool:
        """Tenta renovar a sessão atual pelo navegador sem deslogar em erro de rede."""
        try:
            return self._refresh_from_browser(probe_current=True, include_all_profiles=True)
        except YouTubeAPIError as exc:
            if exc.status is None:
                raise
            return False

    def validate_session(self) -> dict | None:
        """Valida a sessão salva; tenta primeiro os cookies frescos do navegador."""
        if not self.client.logged_in:
            return None
        sessao, acc = self._sessao, dict(self.account or {})
        authuser = str(acc.get("authuser") or self.client.authuser or "0")
        page_id = str(acc.get("page_id") or self.client.page_id or "")
        # 1) cookies frescos do mesmo perfil do navegador (podem ter rotacionado desde o último uso)
        if self._refresh_from_browser(probe_current=False, include_all_profiles=False):
            return self.account
        # 2) snapshot salvo ainda válido (ex.: app rotacionou cookies e o navegador não foi usado)
        info = self._probe_account(dict(self.client.cookies), authuser, page_id)
        if info and self._same_account(acc, info):
            self._confirma(sessao, info)
            return self.account
        # 3) mesma conta em outro perfil do navegador
        if self._refresh_from_browser(probe_current=False, include_all_profiles=True):
            return self.account
        return None

    def apply_login(self, credentials: dict, account: dict) -> None:
        cookies = credentials.get("cookies") if isinstance(credentials.get("cookies"), dict) else {}
        page = str(credentials.get("page_id") or account.get("page_id") or "")
        self._sessao += 1
        self.client.set_auth(cookies, str(credentials.get("authuser") or account.get("authuser") or "0"), page)
        self._clear_play_cache()
        acc = dict(account or {})
        acc["authuser"] = self.client.authuser
        acc["page_id"] = page
        acc["channel_id"] = str(acc.get("channel_id") or acc.get("id") or "")
        acc.setdefault("id", acc["channel_id"])
        acc["browser"] = str(credentials.get("browser") or "")
        acc["profile"] = str(credentials.get("profile") or "")
        self.account = acc
        self._later_ids.clear()
        self._subscribed_cache.clear()
        self._persist({"cookies": cookies, "browser": acc["browser"], "profile": acc["profile"]})
        # descobre o channelId da conta (para "Início"/canal) em segundo plano? feito sob demanda

    def logout(self) -> None:
        with self._sessao_trava:
            self._sessao += 1
            self.client.clear_auth()
            self.account = None
            config.clear_auth("youtube")
        self._later_ids.clear()
        self._subscribed_cache.clear()
        self._clear_play_cache()

    def esquece_links(self) -> None:
        self._clear_play_cache()

    def display_name(self) -> str:
        acc = self.account or {}
        return str(acc.get("name") or acc.get("username") or "Conta")

    def account_subtitle(self) -> str:
        acc = self.account or {}
        bits = [b for b in (acc.get("handle") or "", acc.get("email") or "") if b]
        if acc.get("page_id"):
            bits.append("canal de marca")
        if acc.get("authuser") is not None and self.client.logged_in:
            bits.append(f"conta {int(str(acc.get('authuser') or '0')) + 1}")
        return "YouTube · " + " · ".join(bits) if bits else "YouTube conectado"

    def list_channels(self) -> list[dict]:
        """Todos os canais de todas as contas Google logadas no navegador."""
        try:
            hits = browsers.find_cookie_hits(("youtube.com", "google.com"), set(COOKIE_NAMES) | {"LOGIN_INFO"})
        except Exception:  # noqa: BLE001
            hits = []
        groups: dict[tuple[str, str], list] = {}
        for h in hits:
            groups.setdefault((h.browser, h.profile), []).append(h)
        best = sorted(groups.items(), key=lambda kv: -max((x.last_used for x in kv[1]), default=0))
        for _key, group in best[:2]:
            cookies = _cookies_from_hits(group)
            if cookies.get("LOGIN_INFO"):
                chans = self.client.list_channels(cookies)
                if chans:
                    return chans
        return []

    # ---- itens -> StreamRequest ---------------------------------------------------
    @staticmethod
    def _channel_ref_of(yt_item: dict) -> str:
        return str(yt_item.get("channel_ref") or yt_item.get("channel_id") or "")

    def request_from_item(self, item: dict) -> StreamRequest:
        kind = str(item.get("kind") or "video")
        vid = str(item.get("id") or item.get("video_id") or "")
        chan_ref = str(item.get("channel_ref") or item.get("channel_slug") or "")
        is_live = kind == "live" or bool(item.get("live"))
        return StreamRequest(
            platform="youtube", kind=("live" if is_live else "video"), id=vid,
            url=f"{ORIGIN}/watch?v={vid}", title=str(item.get("title") or ""),
            channel=str(item.get("channel") or ""), channel_slug=chan_ref,
            channel_id=str(item.get("channel_id") or ""), channel_url=f"{ORIGIN}/{chan_ref}" if chan_ref else "",
            thumbnail=str(item.get("thumbnail") or ""), avatar=str(item.get("avatar") or ""),
            live=is_live,
            chat={"video_id": vid, "channel_id": str(item.get("channel_id") or ""),
                  "title": str(item.get("title") or ""), "username": str(item.get("channel") or ""),
                  "channel_ref": chan_ref},
            extra={"duration_text": item.get("duration_text") or "", "channel_ref": chan_ref},
        )

    # ---- feeds / ações autenticadas -----------------------------------------------
    def home_feed(self) -> list[dict]:
        return self.client.home()

    def home_bundle(self) -> dict:
        return self.client.home_bundle()

    def home_chip(self, token: str) -> list[dict]:
        return self.client.home_chip(token)

    def home_more(self, token: str) -> dict:
        return self.client.home_more(token)

    def subscriptions_feed(self) -> list[dict]:
        return self.client.subscriptions()

    def subscribed_channels(self) -> list[dict]:
        return self.client.subscribed_channels()

    def history_feed(self) -> list[dict]:
        return self.client.history()

    def watch_later(self) -> list[dict]:
        items = self.client.watch_later()
        self._later_ids = {str(i.get("video_id") or "") for i in items}
        return items

    def set_watch_later(self, video_id: str, add: bool) -> bool:
        ok = self.client.edit_watch_later(video_id, add)
        if add:
            self._later_ids.add(video_id)
        else:
            self._later_ids.discard(video_id)
        return ok

    def is_in_watch_later(self, video_id: str) -> bool:
        return video_id in self._later_ids

    def search(self, query: str) -> dict:
        return self.client.search(query)

    def search_live(self, query: str) -> dict:
        return self.client.search(query, live_only=True)

    def search_more(self, token: str) -> dict:
        return self.client.search_more(token)

    def video_details(self, video_id: str) -> dict:
        info = self.client.next_info(video_id, auth=self.client.logged_in)
        if isinstance(info, dict):
            cid = str(info.get("channel_id") or "")
            if cid:
                self._subscribed_cache[cid] = bool(info.get("subscribed"))
        return info

    def set_rating(self, video_id: str, action: str) -> bool:
        return self.client.set_rating(video_id, action)

    def cached_subscribed(self, channel_id: str) -> bool | None:
        return self._subscribed_cache.get(str(channel_id or ""))

    def set_subscription(self, channel_id: str, subscribe: bool) -> bool:
        result = self.client.set_subscription(channel_id, subscribe)
        self._subscribed_cache[str(channel_id or "")] = bool(result)
        return result

    def resolve_channel(self, ref: str) -> str:
        return self.client.resolve_channel_ref(ref)

    def get_channel(self, channel_id: str, tab: str = "videos") -> dict:
        return self.client.get_channel(channel_id, tab)

    # ---- reprodução (yt-dlp) --------------------------------------------------------
    def _clear_play_cache(self) -> None:
        with self._play_cache_lock:
            self._play_cache.clear()

    def _play_cache_key(self, video_id: str) -> tuple[str, str]:
        if self.client.logged_in:
            ident = f"{self.client.authuser}:{self.client.page_id}"
        else:
            ident = "anon"
        return video_id, ident

    @staticmethod
    def _info_expiry(info: dict) -> float:
        """Menor `expire` das URLs da extração (epoch), ou infinito se não informado."""
        expiry = float("inf")
        fmts = list(info.get("formats") or []) + list(info.get("requested_formats") or []) + [info]
        for f in fmts:
            if not isinstance(f, dict):
                continue
            url = str(f.get("url") or "")
            if not url:
                continue
            try:
                qs = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                for key in ("expire", "expires"):
                    for raw in qs.get(key, []):
                        expiry = min(expiry, float(raw))
            except (TypeError, ValueError):
                continue
        return expiry

    def _get_cached_playback(self, video_id: str) -> dict | None:
        key = self._play_cache_key(video_id)
        with self._play_cache_lock:
            entry = self._play_cache.get(key)
            if entry is None:
                return None
            age = time.monotonic() - float(entry.get("ts") or 0.0)
            expiry = float(entry.get("expires_at") or float("inf"))
            if age > self.PLAY_CACHE_TTL_S or time.time() >= expiry - 30.0:
                self._play_cache.pop(key, None)
                return None
            self._play_cache.move_to_end(key)
            return entry.get("info")

    def _store_playback(self, video_id: str, info: dict) -> None:
        key = self._play_cache_key(video_id)
        with self._play_cache_lock:
            self._play_cache[key] = {
                "info": info, "ts": time.monotonic(), "expires_at": self._info_expiry(info),
            }
            self._play_cache.move_to_end(key)
            while len(self._play_cache) > self.PLAY_CACHE_MAX:
                self._play_cache.popitem(last=False)

    @staticmethod
    def _agendada(opts: dict, video_id: str, msg: str) -> AindaNaoComecou:
        """Lê o horário marcado desta live ou estreia: o yt-dlp só o entrega sem exigir os formatos."""
        import yt_dlp

        info: dict = {}
        try:
            with yt_dlp.YoutubeDL({**opts, "ignore_no_formats_error": True}) as ydl:
                info = ydl.extract_info(f"{ORIGIN}/watch?v={video_id}", download=False) or {}
        except Exception:  # noqa: BLE001 - fica o tempo que está na própria mensagem
            pass
        return AindaNaoComecou(
            float(info.get("release_timestamp") or 0) or _inicio_do_texto(msg), estreia="premiere" in msg.lower(),
            titulo=str(info.get("title") or ""), canal=str(info.get("channel") or info.get("uploader") or ""))

    @staticmethod
    def _fmt(selector: str, video_id: str, cookies: dict | None) -> dict:
        import yt_dlp

        base: dict = {
            "quiet": True, "no_warnings": True, "skip_download": True, "format": selector,
            "socket_timeout": 25, "noplaylist": True, "extractor_retries": 1, "retries": 2,
        }
        # "incomplete": inclui o DASH das lives, onde ficam 1440p e 2160p (o HLS para em 1080p)
        live_dash = {"formats": ["incomplete"]}
        cpath = ""
        if cookies:
            try:
                cpath = _write_netscape_cookies(cookies)
            except Exception:  # noqa: BLE001
                cpath = ""
        # Tenta primeiro com cookies e o client padrão (mais formatos/idiomas). Se o YouTube
        # exigir verificação ("Sign in to confirm you're not a bot") ou o client padrão falhar,
        # tenta clients alternativos do yt-dlp (tv, web_safari, mweb) e por fim sem cookies.
        attempts: list[dict] = []
        cookie_variants = ([{"cookiefile": cpath}] if cpath else []) + [{}]
        for ck in cookie_variants:
            attempts.append({**base, **ck, "extractor_args": {"youtube": live_dash}})
            for client in ("tv", "web_safari", "mweb"):
                attempts.append({**base, **ck, "extractor_args": {"youtube": {**live_dash, "player_client": [client]}}})
        # remove tentativas duplicadas (quando não há cookies)
        seen_attempts: set[str] = set()
        unique_attempts: list[dict] = []
        for opts in attempts:
            key = repr(sorted(opts.items()))
            if key not in seen_attempts:
                seen_attempts.add(key)
                unique_attempts.append(opts)

        permanent = (
            "video unavailable", "private video", "video has been removed", "this video is not available",
            "members-only", "members only", "age-restricted", "confirm your age", "not made this video available",
            "this live event has ended", "video is not available",
        )
        last_exc: Exception | None = None
        info: dict | None = None
        try:
            for opts in unique_attempts:
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        got = ydl.extract_info(f"{ORIGIN}/watch?v={video_id}", download=False)
                    if isinstance(got, dict):
                        info = got
                        break
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    if AGENDADO.search(str(exc)):
                        raise YouTubeAdapter._agendada(opts, video_id, str(exc)) from exc
                    low = str(exc).lower()
                    if any(tok in low for tok in permanent):
                        break
            if info is None:
                exc = last_exc or RuntimeError("falha ao extrair o vídeo")
                msg = str(exc)
                msg = re.sub(r"^ERROR:\s*", "", msg)
                msg = re.sub(r"\[youtube\]\s*[A-Za-z0-9_-]{11}:\s*", "", msg)
                raise YouTubeAPIError(f"Não foi possível carregar o vídeo no YouTube: {ellipsis(msg, 220)}") from exc
        finally:
            if cpath:
                try:
                    Path(cpath).unlink(missing_ok=True)
                except OSError:
                    pass
        return info

    def _refresh_playback_cookies(self) -> bool:
        """Renova os cookies pelo navegador quando o yt-dlp reclama de login/bot."""
        try:
            ok = self._refresh_from_browser(probe_current=False, include_all_profiles=True)
        except Exception:  # noqa: BLE001
            return False
        if ok:
            self._clear_play_cache()
        return ok

    def resolve(self, request: StreamRequest, *, variant_id: str | None = None,
                audio_id: str | None = None) -> PlaybackPlan:
        video_id = request.id
        if not video_id:
            raise YouTubeAPIError("Vídeo do YouTube sem identificação.")
        cookies = dict(self.client.cookies) if self.client.logged_in else None
        refreshed = False

        def extract(selector: str) -> dict:
            nonlocal cookies, refreshed
            try:
                return self._fmt(selector, video_id, cookies)
            except YouTubeAPIError:
                if cookies and not refreshed:
                    refreshed = True
                    if self._refresh_playback_cookies():
                        cookies = dict(self.client.cookies)
                        return self._fmt(selector, video_id, cookies)
                raise

        # A extração inicial já traz TODOS os formatos com URL (qualidades e idiomas).
        # Ela é reaproveitada para montar o plano; só há nova extração se o usuário
        # trocar qualidade/áudio depois que o cache curto expirar (ou se faltar URL).
        # Abertura inicial e recarga não leem o cache: sempre geram URLs novas.
        info = self._get_cached_playback(video_id) if (variant_id or audio_id) else None
        if info is None:
            info = extract("bestvideo+bestaudio/best")

        analysis = _analyze_formats(info)
        is_live = bool(info.get("is_live"))
        title = str(info.get("title") or request.title or "Vídeo")
        ch_name = str(info.get("channel") or info.get("uploader") or request.channel or "")
        ch_id = str(info.get("channel_id") or request.channel_id or "")
        duration = float(info.get("duration") or 0.0) if not is_live else 0.0

        variants: list[Variant] = []
        raw_variants = analysis["variants"]
        for idx, v in enumerate(raw_variants):
            variants.append(Variant(id=v["id"], label=v["label"], height=int(v.get("height") or 0),
                                    fps=float(v.get("fps") or 0), extra={"format_id": v["format_id"], "raw": v.get("raw")}))
        chosen_variant = None
        if variant_id:
            for v in raw_variants:
                if v["id"] == variant_id:
                    chosen_variant = v
                    break
        audio_tracks: list[AudioTrack] = []
        raw_audios = analysis["audio_tracks"]
        if not is_live:
            for a in raw_audios:
                audio_tracks.append(AudioTrack(id=a["lang"], label=a["label"], language=a["lang"], is_original=a["original"]))
        chosen_lang = "und"
        audio_chosen = None
        if raw_audios:
            chosen_lang = str(audio_id or analysis.get("original_lang") or raw_audios[0]["lang"])
            if not any(a["lang"] == chosen_lang for a in raw_audios):
                chosen_lang = analysis.get("original_lang") or raw_audios[0]["lang"]
            audio_chosen = next((a for a in raw_audios if a["lang"] == chosen_lang), None) or next(
                (a for a in raw_audios if a["lang"] == analysis.get("original_lang")), raw_audios[0])
        selected_audio = chosen_lang if (raw_audios and len(raw_audios) > 1) else (chosen_lang if raw_audios else "")

        # Formatos escolhidos dentro da própria extração (sem chamar o yt-dlp de novo).
        vf: dict | None = None
        af: dict | None = None
        # Automática em live fica no HLS (adapta e pesa menos); 1440p/2160p só quando escolhidas.
        picked = chosen_variant or next((v for v in raw_variants if not v.get("live_audio")), None)
        if picked is not None:
            vf = picked.get("raw")
        if vf is None:
            req = info.get("requested_formats") or []
            vf = req[0] if req else info
        if not is_live:
            muxed = bool(vf.get("vcodec") not in (None, "none") and vf.get("acodec") not in (None, "none"))
            if not muxed:
                af = audio_chosen.get("best") if audio_chosen else None
        video_url = str((vf or {}).get("url") or "")
        audio_url = str((af or {}).get("url") or "") if af is not None else ""
        if picked is not None and picked.get("live_audio"):
            video_url, audio_url = yt_live.open_live(picked["raw"], picked["live_audio"])

        # Fallback raro: algum formato escolhido veio sem URL (client/extractor diferente).
        # Aí sim repete a extração com o seletor exato, como o código antigo fazia.
        if not video_url or (not is_live and af is not None and not audio_url):
            if is_live:
                selector = str(chosen_variant.get("format_id")) if chosen_variant and chosen_variant.get("format_id") else "best"
            else:
                audio_expr = f"bestaudio[language={chosen_lang}]" if chosen_lang and chosen_lang != "und" else "bestaudio"
                if chosen_variant is not None and not chosen_variant.get("muxed"):
                    selector = f"{chosen_variant['format_id']}+{audio_expr}/bestvideo+bestaudio/best"
                elif chosen_variant is not None and chosen_variant.get("muxed"):
                    selector = f"{chosen_variant['format_id']}/bestvideo+bestaudio/best"
                else:
                    selector = f"bestvideo+{audio_expr}/bestvideo+bestaudio/best"
            fb = None
            try:
                fb = extract(selector)
            except YouTubeAPIError:
                if not video_url:
                    raise
            if fb is not None:
                info = fb
                req = fb.get("requested_formats") or []
                if req:
                    vf = req[0]
                    af = req[1] if len(req) > 1 else None
                else:
                    vf, af = fb, None
                video_url = str(vf.get("url") or "")
                audio_url = str(af.get("url") or "") if af is not None else ""
        if not video_url:
            raise YouTubeAPIError("O YouTube não retornou um link de reprodução para este vídeo.")

        ua = str((((vf or {}).get("http_headers") or {}).get("User-Agent")) or UA)
        # URLs recém-geradas retornam 403 até available_at. Espera só pelos formatos escolhidos.
        waits = [float(x.get("available_at") or 0) for x in (vf, af) if isinstance(x, dict) and x.get("available_at")]
        if waits:
            wait = max(waits) - time.time()
            if wait > 0:
                time.sleep(min(wait + 0.6, 12.0))

        self._store_playback(video_id, info)

        dur_text = _fmt_duration_text(duration)
        if variant_id and not chosen_variant:
            variant_id = None
        return PlaybackPlan(
            url=video_url, audio_url=audio_url, is_live=is_live, title=title, variants=variants,
            selected_variant=(chosen_variant["id"] if chosen_variant else ""),
            audio_tracks=audio_tracks, selected_audio=selected_audio if audio_tracks else "",
            speed_supported=True, user_agent=ua, referrer="https://www.youtube.com/", duration=duration,
            extra={"channel": ch_name, "channel_id": ch_id, "duration_text": dur_text,
                   "language": chosen_lang, "format_id": str((vf or {}).get("format_id") or info.get("format_id") or "")},
        )

    def resolve_audio(self, video_id: str, qualidade: str = "alta") -> PlaybackPlan:
        """Só o som de um vídeo ou música (aba YouTube Music). ``qualidade``: "alta" ou "baixa" (gasta menos dados)."""
        plano = self.resolve(StreamRequest(platform="youtube", kind="video", id=video_id))
        if plano.is_live or not plano.audio_url:
            return plano                            # live ou formato único: o mpv ignora a imagem
        url = plano.audio_url
        if qualidade == "baixa":
            iguais = [f for f in ((self._get_cached_playback(video_id) or {}).get("formats") or [])
                      if f.get("protocol") == "https" and f.get("vcodec") in (None, "none") and f.get("acodec") not in (None, "none")
                      and f.get("url") and "DRC" not in str(f.get("format_note") or "")
                      and (str(f.get("language") or "").strip() or "und") == plano.selected_audio]
            if iguais:
                # opus antes do m4a de 48 kbps: esse vem de outro cliente do YouTube e às vezes responde 403
                url = min(iguais, key=lambda f: (f.get("acodec") != "opus", float(f.get("abr") or 999)))["url"]
        return PlaybackPlan(url=url, is_live=False, title=plano.title, user_agent=plano.user_agent, referrer=plano.referrer,
                            duration=plano.duration, extra=plano.extra)

    # ---- chat / estado --------------------------------------------------------------
    def create_chat(self, request: StreamRequest) -> ChatAdapter | None:
        if not request.id:
            return None
        if request.kind == "live":
            return YouTubeChatAdapter(self.client)
        if request.kind == "video":
            return YouTubeCommentsAdapter(self.client)
        return None

    def chat_label(self, request: StreamRequest) -> str:
        if request.kind == "video":
            name = request.channel or request.title or request.id
            return f"YOUTUBE · Comentários · {ellipsis(str(name), 26)}"
        return f"YOUTUBE · {request.channel or request.title or request.id}"

    def is_live(self, request: StreamRequest) -> bool | None:
        if request.kind != "live" or not request.id:
            return None
        return self.client.stream_live_state(request.id)

    def live_stats(self, request: StreamRequest) -> dict:
        extra = request.extra if isinstance(request.extra, dict) else {}
        out = {
            "platform": "youtube", "platform_label": "YouTube", "channel": request.channel,
            "channel_slug": request.channel_slug, "channel_id": request.channel_id,
            "video_id": request.id, "title": request.title, "category": extra.get("category") or "",
            "viewers": None, "started_at": "", "followers": None, "subscribers_text": "",
            "views_text": "", "like_count": "", "tags": [], "language": "",
            "verified": False, "hls_manifest": False,
            "protocol": "HLS" if request.kind == "live" else "DASH/HTTPS",
            "api": "YouTube InnerTube · player + next + yt-dlp",
        }
        if not request.id:
            return out
        info: dict = {}
        try:
            info = self.client.player_info(request.id, auth=self.client.logged_in)
        except Exception:  # noqa: BLE001
            info = {}
        out.update({
            "title": info.get("title") or out["title"],
            "channel": info.get("author") or out["channel"],
            "channel_id": info.get("channel_id") or out["channel_id"],
            "category": info.get("category") or out["category"],
            "started_at": info.get("start_timestamp") or "",
            "end_timestamp": info.get("end_timestamp") or "",
            "views_text": str(info.get("view_count") or ""),
            "hls_manifest": bool(info.get("hls_manifest_url")),
            "protocol": ("HLS" if (info.get("is_live") or request.kind == "live") else "DASH/HTTPS"),
        })
        try:
            nxt = self.client.next_info(request.id, auth=self.client.logged_in)
        except Exception:  # noqa: BLE001
            nxt = {}
        if isinstance(nxt, dict):
            out.update({
                "title": nxt.get("title") or out["title"],
                "channel": nxt.get("channel") or out["channel"],
                "channel_id": nxt.get("channel_id") or out["channel_id"],
                "subscribers_text": nxt.get("subscriber_text") or "",
                "views_text": nxt.get("views_text") or out["views_text"],
                "like_count": nxt.get("like_count") or "",
                "description": nxt.get("description") or "",
            })
        return out
