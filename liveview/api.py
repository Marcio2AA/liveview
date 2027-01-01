"""Cliente da API do Kick (website). Baseado em endpoints verificados ao vivo em 20/12/2026.

Resumo dos hosts:
- https://kick.com/api/v2/...            (canais, VODs, mensagens, seguir, enviar chat)
- https://web.kick.com/api/v1/...        (VOD playback, vídeos, realtime, fallback de envio)
- https://search.kick.com/api/v1/...     (busca de canais)
- https://kick.com/emotes/{slug}         (emotes do canal + Globais + Emojis)

Autenticação do site: cookie `session_token` enviado como `Authorization: Bearer <token>`
(é o mesmo esquema usado pelo site e pelo yt-dlp).
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urljoin, urlparse

import requests

from .util import parse_datetime

UA = "Mozilla/5.0"
KICK_BASE = "https://kick.com"
WEB_BASE = "https://web.kick.com"
SEARCH_BASE = "https://search.kick.com"
EMOTE_CDN = "https://files.kick.com/emotes/{id}/fullsize"


def emote_url(emote_id) -> str:
    return EMOTE_CDN.format(id=emote_id)


class KickAPIError(Exception):
    def __init__(self, message: str, status: int | None = None, auth_error: bool = False, raw: str = "",
                 blocked: bool = False):
        super().__init__(message)
        self.message = message
        self.status = status
        self.auth_error = auth_error
        self.raw = raw or message
        self.blocked = blocked  # barrado pela proteção antirrobô: só o navegador consegue


# ---------------------------------------------------------------------------
# Parsing de erros
# ---------------------------------------------------------------------------

_ERROR_HINTS = {
    "RATE_LIMIT_ERROR": "Você está enviando mensagens rápido demais. Aguarde um pouco.",
    "SLOW_MODE_ERROR": "O chat está em modo lento. Aguarde o intervalo configurado pelo canal.",
    "MESSAGE_CONTENT_LENGTH_ERROR": "Mensagem muito longa para o Kick.",
    "MAX_SPECIAL_CHARS_ERROR": "A mensagem tem caracteres especiais demais para o Kick.",
    "SUBSCRIBERS_ONLY_ERROR": "Apenas inscritos do canal podem enviar mensagens.",
    "SUBSCRIBERS_ONLY_EMOTE_ERROR": "Este emote é exclusivo para inscritos do canal.",
    "EMOTES_ONLY_ERROR": "O chat está em modo somente emotes.",
    "FOLLOWERS_ONLY_ERROR": "Apenas seguidores do canal podem enviar mensagens.",
    "FOLLOWERS_MODE_ERROR": "Apenas seguidores do canal podem enviar mensagens.",
    "NO_LINKS_ERROR": "O canal não permite links no chat.",
    "USER_BANNED_ERROR": "Você está banido deste chat.",
    "BANNED_ERROR": "Você está banido deste chat.",
    "CHAT_LOCKED_ERROR": "O chat está bloqueado no momento.",
    "CHATROOM_LOCKED_ERROR": "O chat está bloqueado no momento.",
    "ORIGINAL_MESSAGE_NOT_FOUND_ERROR": "A mensagem original não foi encontrada.",
    "EMAIL_NOT_VERIFIED_ERROR": "Verifique seu e-mail na Kick para poder enviar mensagens.",
}


def _extract_error_text(data: Any, status: int) -> str:
    parts: list[str] = []

    def add(v: Any):
        if isinstance(v, str):
            v = v.strip()
            if v and v not in parts:
                parts.append(v)

    if isinstance(data, dict):
        for key in ("message", "error", "detail", "reason"):
            v = data.get(key)
            if isinstance(v, str):
                add(v)
            elif isinstance(v, dict):
                add(v.get("message") or v.get("type") or v.get("key"))
        st = data.get("status")
        if isinstance(st, dict):
            err = st.get("error")
            if isinstance(err, str):
                add(err)
            elif isinstance(err, dict):
                add(err.get("message") or err.get("type") or err.get("key"))
            add(st.get("message"))
        d = data.get("data")
        if isinstance(d, dict):
            for key in ("message", "error", "type", "detail"):
                v = d.get(key)
                if isinstance(v, str):
                    add(v)
                elif isinstance(v, dict):
                    add(v.get("message") or v.get("type"))
    elif isinstance(data, str):
        add(data[:300])
    if not parts:
        parts.append(f"Erro HTTP {status}")
    return " · ".join(parts)


def _friendly_error(raw: str, status: int | None) -> str:
    upper = raw.upper()
    hints = []
    for code, hint in _ERROR_HINTS.items():
        if code in upper and hint not in hints:
            hints.append(hint)
    if hints:
        return " ".join(hints)
    return raw


def _is_auth_error(status: int | None, raw: str, com_conta: bool = True) -> bool:
    if not com_conta:
        return False                  # página pública recusada não diz nada sobre a conta
    if status == 401:
        return True
    low = (raw or "").lower()
    if status == 403 and any(k in low for k in ("not authenticated", "unauthenticated", "unauthorized", "forbidden")):
        # 403 "Forbidden" genérico do web.kick.com costuma ser token inválido
        return True
    return any(k in low for k in ("unauthenticated", "not authenticated", "unauthorized", "token expired", "invalid token"))


def _safe_json(resp: requests.Response) -> Any:
    try:
        return resp.json()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Normalização de dados
# ---------------------------------------------------------------------------

def _as_int(value, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _social_url(key: str, value: Any) -> str:
    if not isinstance(value, str):
        return ""
    v = value.strip()
    if not v:
        return ""
    if v.startswith("http://") or v.startswith("https://"):
        return v
    handle = v.lstrip("@")
    if key == "twitter":
        return f"https://twitter.com/{handle}"
    if key == "instagram":
        return f"https://instagram.com/{handle}"
    if key == "tiktok":
        return f"https://www.tiktok.com/@{handle}"
    if key == "facebook":
        return f"https://facebook.com/{handle}"
    if key == "youtube":
        if v.startswith("@"):
            return f"https://www.youtube.com/{v}"
        if handle.startswith("UC") and len(handle) > 16:
            return f"https://www.youtube.com/channel/{handle}"
        return f"https://www.youtube.com/@{handle}"
    if key == "discord":
        return f"https://discord.gg/{handle}"
    if key == "club":
        return f"https://kick.com/{handle}"
    return v


_SOCIAL_LABELS = [
    ("twitter", "Twitter / X"),
    ("instagram", "Instagram"),
    ("youtube", "YouTube"),
    ("tiktok", "TikTok"),
    ("discord", "Discord"),
    ("facebook", "Facebook"),
    ("club", "Clube"),
]


def normalize_channel(data: dict) -> dict:
    """Normaliza GET /api/v2/channels/{slug}."""
    if not isinstance(data, dict):
        raise KickAPIError("Resposta inesperada ao carregar o canal.")
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    slug = data.get("slug") or user.get("slug") or ""
    username = user.get("username") or slug
    live_raw = data.get("livestream")
    live = None
    if isinstance(live_raw, dict) and live_raw:
        cats = live_raw.get("categories") or data.get("recent_categories") or []
        cat_name = cat_slug = ""
        if isinstance(cats, list) and cats and isinstance(cats[0], dict):
            cat_name = cats[0].get("name") or ""
            cat_slug = cats[0].get("slug") or ""
        live = {
            "title": live_raw.get("session_title") or "",
            "viewers": _as_int(live_raw.get("viewer_count")),
            "start_time": live_raw.get("start_time") or live_raw.get("created_at") or "",
            "language": live_raw.get("language") or live_raw.get("lang_iso") or "",
            "category": cat_name,
            "category_slug": cat_slug,
            "tags": [str(t) for t in (live_raw.get("tags") or []) if t],
            "is_mature": bool(live_raw.get("is_mature")),
        }
    chatroom_raw = data.get("chatroom") if isinstance(data.get("chatroom"), dict) else {}
    banner_raw = data.get("banner_image")
    if isinstance(banner_raw, dict):
        banner_url = banner_raw.get("url") or ""
    elif isinstance(banner_raw, str):
        banner_url = banner_raw
    else:
        banner_url = ""
    socials: list[tuple[str, str]] = []
    for key, label in _SOCIAL_LABELS:
        url = _social_url(key, user.get(key))
        if url:
            socials.append((label, url))
    raw_socials = user.get("socials")
    if isinstance(raw_socials, list):
        for item in raw_socials:
            if not isinstance(item, dict):
                continue
            url = item.get("url") or item.get("link") or ""
            if not url:
                platform = str(item.get("platform") or item.get("type") or "").lower()
                val = item.get("username") or item.get("handle") or ""
                if platform and val:
                    url = _social_url(platform, str(val))
            label = item.get("platform") or item.get("type") or "Link"
            if isinstance(url, str) and url.startswith("http") and all(u != url for _, u in socials):
                socials.append((str(label).capitalize(), url))

    channel_id = _as_int(data.get("id"))
    chatroom_id = _as_int(chatroom_raw.get("id") or data.get("chatroom_id") or channel_id)
    return {
        "slug": slug,
        "username": username,
        "id": channel_id,
        "user_id": _as_int(data.get("user_id") or user.get("id")),
        "chatroom_id": chatroom_id,
        "verified": bool(data.get("verified")),
        "followers": _as_int(data.get("followers_count")),
        "avatar": user.get("profile_pic") or "",
        "banner": banner_url,
        "bio": (user.get("bio") or "").strip(),
        "socials": socials,
        "live": live,
        "is_live": live is not None,
        "playback_url": data.get("playback_url") or "",
        "chatroom": {
            "slow_mode": bool(chatroom_raw.get("slow_mode")),
            "message_interval": _as_int(chatroom_raw.get("message_interval"), 5),
            "followers_mode": bool(chatroom_raw.get("followers_mode")),
            "subscribers_mode": bool(chatroom_raw.get("subscribers_mode")),
            "emotes_mode": bool(chatroom_raw.get("emotes_mode")),
            "chat_mode": chatroom_raw.get("chat_mode") or "",
        },
        "raw": data,
    }


def normalize_vod(item: dict) -> dict | None:
    """Normaliza itens de /api/v2/channels/{slug}/videos e /api/v1/channels/{id}/videos."""
    if not isinstance(item, dict):
        return None
    video = item.get("video") if isinstance(item.get("video"), dict) else {}
    uuid = video.get("uuid") or item.get("uuid")
    if not uuid:
        top_id = item.get("id")
        if isinstance(top_id, str) and re.match(r"^[0-9a-f]{8}-[0-9a-f]{4}-", top_id.lower()):
            uuid = top_id
    if not uuid:
        return None
    duration = item.get("duration")
    if video:
        # API v2: duração em milissegundos
        duration_ms = _as_int(duration)
    else:
        # API v1: duração em segundos
        try:
            duration_ms = int(float(duration) * 1000) if duration is not None else 0
        except (TypeError, ValueError):
            duration_ms = 0
    thumb = item.get("thumbnail")
    if isinstance(thumb, dict):
        thumb_url = thumb.get("src") or ""
    elif isinstance(thumb, str):
        thumb_url = thumb
    else:
        thumb_url = video.get("thumb") or ""
    title = item.get("session_title") or item.get("title") or video.get("title") or "Sem título"
    return {
        "uuid": str(uuid),
        "id": item.get("id"),
        "title": str(title).strip(),
        "created_at": item.get("created_at") or item.get("start_time") or item.get("published_at") or "",
        "duration_ms": duration_ms,
        "views": _as_int(item.get("views") if item.get("views") is not None else item.get("view_count")),
        "viewer_count": _as_int(item.get("viewer_count")),
        "thumbnail": thumb_url,
        "category": ((item.get("category") or {}).get("name") if isinstance(item.get("category"), dict) else "") or "",
        "is_live": bool(item.get("is_live")),
    }


def normalize_livestream(ls: dict) -> dict | None:
    if not isinstance(ls, dict):
        return None
    ch = ls.get("channel") if isinstance(ls.get("channel"), dict) else {}
    slug = ch.get("slug") or ls.get("slug") or ""
    if not slug:
        return None
    cat = ls.get("category") if isinstance(ls.get("category"), dict) else {}
    thumb = ls.get("thumbnail") if isinstance(ls.get("thumbnail"), dict) else {}
    thumb_url = thumb.get("src") or ""
    if not thumb_url and ch.get("id"):
        thumb_url = f"{WEB_BASE}/api/v1/channels/{ch.get('id')}/thumbnail.jpeg?height=720"
    start = ls.get("start_time") or ""
    # start_time do endpoint featured vem em ISO UTC; o v2 de canal vem sem timezone (UTC)
    return {
        "slug": slug,
        "username": ch.get("username") or slug,
        "verified": bool(ch.get("verified")),
        "avatar": ch.get("profile_pic") or ch.get("profile_picture") or "",
        "title": ls.get("title") or ls.get("session_title") or "",
        "category": cat.get("name") or "",
        "category_slug": cat.get("slug") or "",
        "viewers": _as_int(ls.get("viewer_count")),
        "thumbnail": thumb_url,
        "language": ls.get("language") or "",
        "tags": [str(t) for t in ls.get("tags") or [] if isinstance(t, str)],
        "is_live": True,
        "start_time": start,
        "channel_id": _as_int(ch.get("id")),
    }


def normalize_subcategory(c: dict) -> dict | None:
    """Subcategoria (jogo/assunto) de /api/v1/subcategories ou da busca de categorias."""
    if not isinstance(c, dict):
        return None
    slug = str(c.get("slug") or "")
    if not slug:
        return None
    banner = c.get("banner") if isinstance(c.get("banner"), dict) else {}
    thumb = c.get("thumbnail") if isinstance(c.get("thumbnail"), dict) else {}
    parent = c.get("category") if isinstance(c.get("category"), dict) else {}
    return {
        "id": _as_int(c.get("id")),
        "name": str(c.get("name") or slug),
        "slug": slug,
        "viewers": _as_int(c.get("viewers") if c.get("viewers") is not None else c.get("viewer_count")),
        "box_art": str(banner.get("url") or thumb.get("src") or ""),
        "icon": str(c.get("icon") or parent.get("icon") or ""),
    }


def normalize_followed_item(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    channel = item.get("channel") if isinstance(item.get("channel"), dict) else {}
    slug = item.get("channel_slug") or item.get("slug") or channel.get("slug") or ""
    if not slug:
        return None
    live_obj = item.get("livestream") if isinstance(item.get("livestream"), dict) else {}
    is_live = bool(item.get("is_live") or live_obj.get("is_live") or live_obj.get("session_title"))
    viewers = item.get("viewer_count")
    if viewers is None:
        viewers = live_obj.get("viewer_count", 0)
    return {
        "slug": slug,
        "username": item.get("user_username") or item.get("username") or channel.get("username") or slug,
        "avatar": item.get("profile_picture") or item.get("profile_pic") or channel.get("profile_pic") or "",
        "is_live": is_live,
        "viewers": _as_int(viewers),
        "show_view_count": bool(item.get("show_view_count", True)),
        "title": item.get("session_title") or item.get("title") or live_obj.get("session_title") or "",
        "category": item.get("category_name") or "",
        "channel_id": _as_int(item.get("channel_id") or item.get("id") or channel.get("id")),
    }


def normalize_followed_response(data: Any) -> tuple[list[dict], Any]:
    """Retorna (itens normalizados, nextCursor). Aceita {channels:[...], nextCursor} ou lista."""
    next_cursor = None
    if isinstance(data, dict):
        next_cursor = data.get("nextCursor") or data.get("next_cursor")
        if next_cursor is None and isinstance(data.get("meta"), dict):
            next_cursor = data["meta"].get("next_cursor") or data["meta"].get("nextCursor")
        raw_items = data.get("channels")
        if raw_items is None:
            raw_items = data.get("data")
        if isinstance(raw_items, dict):
            next_cursor = raw_items.get("nextCursor") or next_cursor
            raw_items = raw_items.get("channels") or raw_items.get("data") or []
    elif isinstance(data, list):
        raw_items = data
    else:
        raw_items = []
    if not isinstance(raw_items, list):
        raw_items = []
    items = [x for x in (normalize_followed_item(it) for it in raw_items) if x]
    return items, next_cursor


def normalize_user(data: Any) -> dict | None:
    if isinstance(data, dict) and isinstance(data.get("data"), dict) and "username" not in data and "slug" not in data:
        data = data["data"]
    if not isinstance(data, dict) or not data:
        return None
    username = data.get("username") or data.get("name") or data.get("slug")
    if not username:
        return None
    return {
        "id": _as_int(data.get("id")),
        "username": str(username),
        "slug": data.get("slug") or str(username).lower(),
        "avatar": data.get("profile_pic") or data.get("profile_picture") or data.get("avatar") or "",
        "email": data.get("email") or "",
    }


def normalize_search_channel(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    slug = item.get("slug") or item.get("channel_slug") or ""
    if not slug:
        return None
    return {
        "slug": slug,
        "username": item.get("username") or item.get("user_username") or slug,
        "verified": bool(item.get("is_verified") or item.get("verified")),
        "avatar": item.get("profile_picture") or item.get("profile_pic") or "",
        "followers": _as_int(item.get("follower_count") or item.get("followers_count")),
        "is_live": bool(item.get("is_live")),
        "category": item.get("category_name") or item.get("category") or "",
    }


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------

class KickAPI:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA})
        self.token: str | None = None
        self.xsrf: str | None = None

    # -- autenticação ------------------------------------------------------
    def set_auth(self, token: str | None, xsrf: str | None = None) -> None:
        self.token = (token or "").strip() or None
        self.xsrf = (xsrf or "").strip() or None

    # -- infraestrutura HTTP ----------------------------------------------
    def _headers(self, *, auth: bool, token: str | None, xsrf: str | None,
                 json_body: Any, extra: dict | None, accept: str = "application/json") -> dict:
        tok = token if token is not None else (self.token if auth else None)
        x = xsrf if xsrf is not None else (self.xsrf if auth else None)
        if auth and not tok:
            raise KickAPIError("Entre na sua conta Kick para continuar.", status=401, auth_error=True)
        headers = {
            "User-Agent": UA,
            "Accept": accept,
            "Referer": "https://kick.com/",
            "Origin": "https://kick.com",
            "x-app-platform": "web",
        }
        if tok:
            headers["Authorization"] = f"Bearer {tok}"
        if x and auth:
            headers["X-XSRF-TOKEN"] = x
        if json_body is not None:
            headers["Content-Type"] = "application/json"
        if extra:
            headers.update(extra)
        return headers

    def _http(self, method: str, url: str, *, auth: bool = False, token: str | None = None,
              xsrf: str | None = None, params: dict | None = None, json_body: Any = None,
              headers: dict | None = None, timeout: float = 20.0, accept: str = "application/json",
              send_json: bool = True) -> requests.Response:
        hdrs = self._headers(auth=auth, token=token, xsrf=xsrf, json_body=json_body, extra=headers, accept=accept)
        try:
            return self.session.request(
                method, url, headers=hdrs, params=params,
                json=json_body if (send_json and json_body is not None) else None,
                timeout=timeout,
            )
        except requests.RequestException as exc:
            raise KickAPIError(f"Falha de conexão com o Kick: {exc}", status=None) from exc

    def _error_from_response(self, resp: requests.Response, data: Any, *, com_conta: bool = True) -> KickAPIError:
        raw = _extract_error_text(data, resp.status_code)
        auth_error = _is_auth_error(resp.status_code, raw, com_conta) if resp.status_code in (401, 403) else False
        if auth_error:
            msg = "Sua sessão expirou ou não está autenticada. Entre na sua conta Kick novamente."
        else:
            msg = _friendly_error(raw, resp.status_code)
        return KickAPIError(msg, status=resp.status_code, auth_error=auth_error, raw=raw)

    def _call(self, method: str, url: str, *, allow_empty: bool = False, **kwargs) -> Any:
        resp = self._http(method, url, **kwargs)
        data = _safe_json(resp)
        if resp.status_code >= 400:
            raise self._error_from_response(resp, data, com_conta=bool(kwargs.get("auth")))
        if data is None:
            if allow_empty:
                return None
            raise KickAPIError("O Kick retornou uma resposta inesperada. Tente novamente.", status=resp.status_code)
        return data

    # -- canais / lives ----------------------------------------------------
    def get_channel(self, slug: str) -> dict:
        slug = (slug or "").strip().lower()
        if not slug:
            raise KickAPIError("Canal inválido.")
        data = self._call("GET", f"{KICK_BASE}/api/v2/channels/{slug}")
        channel = normalize_channel(data)
        if not channel["slug"]:
            raise KickAPIError("Canal não encontrado.")
        return channel

    def get_live_playback(self, slug: str, fallback: str = "") -> str:
        slug = (slug or "").strip().lower()
        try:
            data = self._call("GET", f"{KICK_BASE}/api/v2/channels/{slug}/playback-url")
            url = data.get("data") if isinstance(data, dict) else None
            if isinstance(url, str) and url.startswith("http"):
                return url
        except KickAPIError:
            pass
        if fallback and isinstance(fallback, str) and fallback.startswith("http"):
            return fallback
        raise KickAPIError("Não foi possível obter a transmissão ao vivo deste canal.")

    def get_channel_videos(self, slug: str, channel_id: int | None = None) -> list[dict]:
        """Lista VODs. Tenta a API v2 (kick.com) e depois a v1 (web.kick.com)."""
        slug = (slug or "").strip().lower()
        vods: list[dict] = []
        try:
            data = self._call("GET", f"{KICK_BASE}/api/v2/channels/{slug}/videos")
            raw_items = data if isinstance(data, list) else (data.get("data") if isinstance(data, dict) else [])
            if isinstance(raw_items, dict):
                raw_items = raw_items.get("data") or raw_items.get("videos") or []
            if isinstance(raw_items, list):
                vods = [v for v in (normalize_vod(it) for it in raw_items) if v]
        except KickAPIError as exc:
            if exc.status in (401, 403):
                raise
            vods = []
        if not vods and channel_id:
            data = self._call("GET", f"{WEB_BASE}/api/v1/channels/{channel_id}/videos")
            raw_items = data.get("data") if isinstance(data, dict) else data
            if isinstance(raw_items, dict):
                raw_items = raw_items.get("data") or raw_items.get("videos") or []
            if isinstance(raw_items, list):
                vods = [v for v in (normalize_vod(it) for it in raw_items) if v]
        # remove duplicados por uuid, mantendo a ordem (mais recentes primeiro)
        seen: set[str] = set()
        unique: list[dict] = []
        for v in vods:
            if v["uuid"] in seen:
                continue
            seen.add(v["uuid"])
            unique.append(v)
        return unique

    def get_vod_playback(self, video_uuid: str) -> str:
        url = f"{WEB_BASE}/api/v1/stream/{video_uuid}/playback"
        body = {
            "video_player": {"player": {}},
            "video_session": {},
            "user_session": {"non_personalised_ads": True},
        }
        try:
            data = self._call("POST", url, json_body=body)
        except KickAPIError as exc:
            if exc.status == 404 or "NOT_FOUND" in str(exc):
                raise KickAPIError("Este vídeo não está mais disponível na Kick.", status=404) from exc
            raise
        pb = data.get("playback_url") if isinstance(data, dict) else None
        if not isinstance(pb, dict):
            raise KickAPIError("O Kick não retornou os dados de reprodução do VOD.")
        vod = pb.get("vod") or pb.get("live") or ""
        if not isinstance(vod, str) or not vod.startswith("http"):
            raise KickAPIError("O Kick não retornou a URL de reprodução do VOD.")
        return vod

    def get_variants(self, master_url: str) -> list[dict]:
        """Lê o playlist master HLS e devolve as qualidades disponíveis."""
        try:
            resp = self.session.get(
                master_url,
                headers={"User-Agent": UA, "Accept": "*/*", "Referer": "https://kick.com/"},
                timeout=15,
            )
        except requests.RequestException:
            return []
        if resp.status_code != 200:
            return []
        lines = [ln.strip() for ln in resp.text.splitlines()]
        variants: list[dict] = []
        seen_urls: set[str] = set()
        for idx, line in enumerate(lines):
            if not line.startswith("#EXT-X-STREAM-INF:"):
                continue
            attrs = _parse_attrs(line.split(":", 1)[1])
            j = idx + 1
            while j < len(lines) and (not lines[j] or lines[j].startswith("#")):
                j += 1
            if j >= len(lines):
                continue
            uri = urljoin(master_url, lines[j])
            if uri in seen_urls:
                continue
            seen_urls.add(uri)
            bw = _as_int(attrs.get("BANDWIDTH") or attrs.get("AVERAGE-BANDWIDTH"))
            m = re.match(r"^(\d+)x(\d+)$", attrs.get("RESOLUTION") or "")
            width = int(m.group(1)) if m else 0
            height = int(m.group(2)) if m else 0
            try:
                fps = float(attrs.get("FRAME-RATE") or 0)
            except ValueError:
                fps = 0.0
            label = f"{height}p" if height else (attrs.get("VIDEO") or attrs.get("NAME") or "auto")
            if fps:
                label += f"{int(round(fps))}"
            variants.append({
                "label": label, "bandwidth": bw, "url": uri,
                "width": width, "height": height, "fps": fps,
            })
        variants.sort(key=lambda v: (v["bandwidth"], v["height"]), reverse=True)
        return variants

    # -- chat --------------------------------------------------------------
    def get_chat_history(self, channel_id: int, cursor: Any = None) -> dict:
        """GET /api/v2/channels/{channel_id}/messages (usa o ID do canal, não do chatroom)."""
        params = {"cursor": cursor} if cursor not in (None, "") else None
        data = self._call("GET", f"{KICK_BASE}/api/v2/channels/{channel_id}/messages", params=params)
        body = data.get("data", data) if isinstance(data, dict) else {}
        if not isinstance(body, dict):
            body = {}
        messages = body.get("messages") or []
        return {
            "messages": messages if isinstance(messages, list) else [],
            "cursor": body.get("cursor"),
            "pinned": body.get("pinned_message"),
        }

    def send_chat_message(self, content: str, chatroom_id: int, channel_id: int, message_ref: str) -> dict:
        """Envia uma mensagem. Usa a rota v2 e, se ela não existir (404/405), a rota v1 nova."""
        if not self.token:
            raise KickAPIError("Entre na sua conta Kick para enviar mensagens.", status=401, auth_error=True)
        body = {"content": content, "type": "message", "message_ref": message_ref}
        resp = self._http("POST", f"{KICK_BASE}/api/v2/messages/send/{chatroom_id}", auth=True, json_body=body)
        if resp.status_code in (404, 405, 501) and channel_id:
            body_v1 = {"client_ref": message_ref, "content": content}
            resp = self._http("POST", f"{WEB_BASE}/api/v1/channels/{channel_id}/chat/messages", auth=True, json_body=body_v1)
        data = _safe_json(resp)
        if resp.status_code >= 400:
            raise self._error_from_response(resp, data)
        # Alguns endpoints respondem 200 com {status: {error: ...}}
        logical = _extract_logical_error(data)
        if logical:
            msg = _friendly_error(logical, resp.status_code)
            raise KickAPIError(msg, status=resp.status_code, raw=logical)
        return data if isinstance(data, dict) else {}

    # -- emotes ------------------------------------------------------------
    def get_emotes(self, slug: str) -> Any:
        slug = (slug or "").strip().lower() or "1"
        return self._call("GET", f"{KICK_BASE}/emotes/{slug}")

    # -- descoberta / busca ------------------------------------------------
    def get_featured(self, language: str = "pt") -> list[dict]:
        errors: list[KickAPIError] = []
        any_success = False
        langs: list[str] = []
        for lang in (language, "en", "pt"):
            if lang and lang not in langs:
                langs.append(lang)
        for lang in langs:
            try:
                data = self._call("GET", f"{WEB_BASE}/api/v1/livestreams/featured", params={"language": lang})
            except KickAPIError as exc:
                errors.append(exc)
                continue
            any_success = True
            body = data.get("data", data) if isinstance(data, dict) else {}
            raw_items = body.get("livestreams") if isinstance(body, dict) else None
            if isinstance(raw_items, list) and raw_items:
                result = [x for x in (normalize_livestream(it) for it in raw_items) if x]
                if result:
                    return result
        if not any_success and errors:
            raise errors[-1]
        return []

    def get_categories(self, cursor: str = "") -> dict:
        """Uma página das categorias mais vistas: {"items", "cursor"} (cursor vazio = acabou)."""
        page = max(1, _as_int(cursor) or 1)
        data = self._call("GET", f"{KICK_BASE}/api/v1/subcategories",
                          params={"page": page, "limit": 32})
        rows = data.get("data") if isinstance(data, dict) else data
        items = [x for x in (normalize_subcategory(c) for c in rows) if x] if isinstance(rows, list) else []
        # além da página 20 a Kick repete a 20ª: `current_page` deixa de acompanhar o pedido
        current = _as_int(data.get("current_page")) if isinstance(data, dict) else 0
        if current and current != page:
            return {"items": [], "cursor": ""}
        more = bool(items) and isinstance(data, dict) and bool(data.get("next_page_url"))
        return {"items": items, "cursor": str(page + 1) if more else ""}

    def search_categories(self, query: str) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        headers = {"Referer": "https://kick.com/", "Accept": "application/json", "x-app-platform": "web"}
        data = self._call("GET", f"{SEARCH_BASE}/api/v1/categories/search", params={"query": query}, headers=headers)
        rows = data.get("data") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            return []
        return [x for x in (normalize_subcategory(c) for c in rows) if x]

    def get_category_streams(self, category_id: int, *, cursor: str = "", limit: int = 50,
                             language: str = "", sort: str = "") -> dict:
        """Uma página das lives de uma categoria: {"items", "cursor"} (cursor vazio = acabou)."""
        if not category_id:
            raise KickAPIError("Categoria inválida.")
        return self._livestreams({"category_id": int(category_id), "sort": sort or "viewer_count_desc"},
                                 cursor, limit, language)

    def get_top_streams(self, language: str = "pt", *, cursor: str = "", limit: int = 50) -> dict:
        """Uma página das lives em destaque: começa igual a `get_featured`, que só traz as primeiras, e continua."""
        return self._livestreams({"sort": "featured"}, cursor, limit, language)

    def _livestreams(self, params: dict[str, Any], cursor: str, limit: int, language: str) -> dict:
        params["limit"] = int(limit)
        if language:
            params["language"] = language
        if cursor:
            params["after"] = cursor
        data = self._call("GET", f"{WEB_BASE}/api/v1/livestreams", params=params)
        body = data.get("data") if isinstance(data, dict) else None
        body = body if isinstance(body, dict) else {}
        rows = body.get("livestreams") if isinstance(body.get("livestreams"), list) else []
        pagination = body.get("pagination") if isinstance(body.get("pagination"), dict) else {}
        next_cursor = str(pagination.get("next_cursor") or "")
        return {
            "items": [x for x in (normalize_livestream(it) for it in rows) if x],
            "cursor": next_cursor if rows and next_cursor != cursor else "",
        }

    def search_channels(self, query: str) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        headers = {"Referer": "https://kick.com/", "Accept": "application/json", "x-app-platform": "web"}
        items: list[dict] = []
        try:
            data = self._call("GET", f"{SEARCH_BASE}/api/v1/channels/search", params={"query": query}, headers=headers)
            raw = data.get("data") if isinstance(data, dict) else data
            if isinstance(raw, dict):
                raw = raw.get("channels") or raw.get("data") or []
            if isinstance(raw, list):
                items = [x for x in (normalize_search_channel(it) for it in raw) if x]
        except KickAPIError:
            items = []
        if not items:
            # fallback: busca unificada
            data = self._call("GET", f"{SEARCH_BASE}/api/v1/search", params={"query": query}, headers=headers)
            raw = data.get("data") if isinstance(data, dict) else data
            if isinstance(raw, dict):
                raw = raw.get("channels") or []
            if isinstance(raw, list):
                items = [x for x in (normalize_search_channel(it) for it in raw) if x]
        return items

    # -- conta (requer session_token) --------------------------------------
    def get_me(self, token: str | None = None, xsrf: str | None = None) -> dict | None:
        """Retorna o usuário autenticado ou None se o token não for válido."""
        try:
            resp = self._http("GET", f"{KICK_BASE}/api/v1/user", auth=True, token=token, xsrf=xsrf)
        except KickAPIError:
            raise
        data = _safe_json(resp)
        if resp.status_code >= 400:
            erro = self._error_from_response(resp, data)
            if erro.auth_error:
                return None
            raise erro
        return normalize_user(data)

    def get_followed(self, limit: int = 100, max_pages: int = 10) -> list[dict]:
        """Lista todos os canais seguidos (paginado por cursor)."""
        if not self.token:
            raise KickAPIError("Entre na sua conta Kick para ver os canais seguidos.", status=401, auth_error=True)
        result: list[dict] = []
        seen: set[str] = set()
        cursor = None
        endpoint = f"{KICK_BASE}/api/v2/channels/followed"
        for page in range(max_pages):
            params: dict[str, Any] = {"limit": limit}
            if cursor not in (None, ""):
                params["cursor"] = cursor
            try:
                data = self._call("GET", endpoint, auth=True, params=params)
            except KickAPIError as exc:
                if page == 0 and exc.status == 404:
                    endpoint = f"{KICK_BASE}/api/v2/channels/followed-page"
                    data = self._call("GET", endpoint, auth=True, params={"cursor": cursor} if cursor else None)
                else:
                    raise
            items, next_cursor = normalize_followed_response(data)
            new_count = 0
            for it in items:
                if it["slug"] in seen:
                    continue
                seen.add(it["slug"])
                result.append(it)
                new_count += 1
            if not next_cursor or next_cursor == cursor or new_count == 0:
                break
            cursor = next_cursor
        # ao vivo primeiro (mais espectadores), depois offline em ordem alfabética
        result.sort(key=lambda c: (0 if c["is_live"] else 1, -c["viewers"] if c["is_live"] else 0, c["username"].lower()))
        return result

    def is_following(self, slug: str) -> bool | None:
        """Consulta direta de um canal (None se a resposta não disser)."""
        data = self._call("GET", f"{KICK_BASE}/api/v2/channels/{slug}/me", auth=True)
        if not isinstance(data, dict):
            return None
        if isinstance(data.get("data"), dict):
            data = data["data"]
        value = data.get("is_following")
        return bool(value) if value is not None else None

    def follow(self, slug: str) -> None:
        self._follow_request("POST", slug)

    def unfollow(self, slug: str) -> None:
        self._follow_request("DELETE", slug)

    def _follow_request(self, method: str, slug: str) -> None:
        # O corpo da resposta pode vir vazio; por isso tratamos o status manualmente.
        resp = self._http(method, f"{KICK_BASE}/api/v2/channels/{slug}/follow", auth=True)
        if resp.status_code in (403, 429) and any(h.lower().startswith("x-kpsdk") for h in resp.headers):
            raise KickAPIError("O Kick só aceita esta ação pelo navegador.", status=resp.status_code, blocked=True)
        data = _safe_json(resp)
        if resp.status_code >= 400:
            raise self._error_from_response(resp, data)
        logical = _extract_logical_error(data)
        if logical:
            raise KickAPIError(_friendly_error(logical, resp.status_code), status=resp.status_code, raw=logical)


def _parse_attrs(text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in re.finditer(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', text):
        attrs[m.group(1)] = m.group(2).strip().strip('"')
    return attrs


def _extract_logical_error(data: Any) -> str | None:
    """Detecta erros retornados com HTTP 200, ex.: {"status": {"error": ...}}."""
    if not isinstance(data, dict):
        return None
    st = data.get("status")
    if isinstance(st, dict):
        err = st.get("error")
        if isinstance(err, str) and err.strip():
            return err.strip()
        if isinstance(err, dict):
            return str(err.get("type") or err.get("message") or err.get("key") or "Erro").strip()
        if st.get("type") in ("error", "fail") or st.get("success") is False:
            return str(st.get("message") or st.get("type") or "Erro").strip()
    err = data.get("error")
    if isinstance(err, str) and err.strip():
        return err.strip()
    if isinstance(err, dict):
        return str(err.get("type") or err.get("message") or "Erro").strip()
    d = data.get("data")
    if isinstance(d, dict):
        derr = d.get("error")
        if isinstance(derr, str) and derr.strip():
            return derr.strip()
        if isinstance(derr, dict):
            return str(derr.get("type") or derr.get("message") or "Erro").strip()
        if d.get("type") in ("error", "fail"):
            return str(d.get("message") or d.get("type")).strip()
    return None
