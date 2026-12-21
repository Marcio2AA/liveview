"""Emotes externos (7TV, BetterTTV e FrankerFaceZ) usados nos chats da Twitch e da Kick.

As APIs são públicas, sem autenticação, e verificadas ao vivo:

- 7TV global: ``GET https://7tv.io/v3/emote-sets/global``
- 7TV canal:  ``GET https://7tv.io/v3/users/{twitch|kick}/{id}``
  (na Twitch o id é o id numérico do usuário; na Kick é o ``user_id`` do canal)
- BetterTTV global: ``GET https://api.betterttv.net/3/cached/emotes/global``
- BetterTTV canal:  ``GET https://api.betterttv.net/3/cached/users/twitch/{id}``
- FrankerFaceZ global: ``GET https://api.frankerfacez.com/v1/set/global``
- FrankerFaceZ canal:  ``GET https://api.frankerfacez.com/v1/room/{login}``

As URLs devolvidas apontam para o arquivo original (GIF/WebP animado ou
PNG/WebP estático); o ``ImageLoader`` decodifica os quadros e o chat os anima.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass

import requests

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36",
    "Accept": "application/json",
}
_TIMEOUT = 10
_TTL = 6 * 3600
_MAX_EMOTES = 4000

_PROVIDER_ORDER = ("7tv", "bttv", "ffz")
_PROVIDER_TITLES = {"7tv": "7TV", "bttv": "BTTV", "ffz": "FFZ"}

_CACHE: dict[tuple, tuple[float, list["ExternalEmote"]]] = {}
_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True)
class ExternalEmote:
    code: str
    url: str
    animated: bool = False
    provider: str = ""


class ExternalEmoteSet:
    """Conjunto de emotes externos indexado por código, com regex para casar no texto.

    O casamento respeita limites de palavra (``\\w``): ``Kappa`` não casa dentro de
    ``Kappa123`` nem de ``xKappa``; códigos com pontuação (``:tf:``, ``:)``) funcionam
    normalmente porque o limite é verificado antes/depois do código inteiro.
    """

    def __init__(self, emotes=()) -> None:
        self._by_code: dict[str, ExternalEmote] = {}
        for e in emotes or ():
            code = str(getattr(e, "code", "") or "")
            url = str(getattr(e, "url", "") or "")
            if not code or not url:
                continue
            if code not in self._by_code:
                self._by_code[code] = e if isinstance(e, ExternalEmote) else ExternalEmote(
                    code=code, url=url, animated=bool(getattr(e, "animated", False)),
                    provider=str(getattr(e, "provider", "") or getattr(e, "section", "") or ""),
                )
        self._re: re.Pattern | None = None
        if self._by_code:
            parts = sorted((re.escape(c) for c in self._by_code), key=len, reverse=True)
            self._re = re.compile(r"(?<!\w)(?:" + "|".join(parts) + r")(?!\w)")

    def __bool__(self) -> bool:
        return bool(self._by_code)

    def __len__(self) -> int:
        return len(self._by_code)

    def __iter__(self):
        return iter(self._by_code.values())

    def __contains__(self, code: str) -> bool:
        return code in self._by_code

    def get(self, code: str) -> ExternalEmote | None:
        return self._by_code.get(code)

    def codes(self) -> list[str]:
        return list(self._by_code)

    def split_text(self, text: str) -> list[tuple[str, object]]:
        """Divide ``text`` em ``("text", str)`` e ``("emote", ExternalEmote)``."""
        if not text:
            return []
        if self._re is None:
            return [("text", text)]
        out: list[tuple[str, object]] = []
        pos = 0
        for m in self._re.finditer(text):
            start, end = m.span()
            if start > pos:
                out.append(("text", text[pos:start]))
            emote = self._by_code.get(m.group(0))
            if emote is not None:
                out.append(("emote", emote))
            else:
                out.append(("text", m.group(0)))
            pos = end
        if pos < len(text):
            out.append(("text", text[pos:]))
        return out or [("text", text)]


# ---------------------------------------------------------------------------
# HTTP + cache
# ---------------------------------------------------------------------------

def _get_json(url: str):
    resp = requests.get(url, headers=_HEADERS, timeout=_TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")
    return resp.json()


def _cached(key: tuple, fn) -> list[ExternalEmote]:
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit is not None and now - hit[0] < _TTL:
            return hit[1]
    try:
        items = fn()
    except Exception:  # noqa: BLE001 - provedor fora do ar não derruba o chat
        with _CACHE_LOCK:
            old = _CACHE.get(key)
        return old[1] if old is not None else []
    with _CACHE_LOCK:
        _CACHE[key] = (now, items)
    return items


def clear_cache() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


# ---------------------------------------------------------------------------
# 7TV
# ---------------------------------------------------------------------------

def _7tv_url(data: dict) -> str:
    host = data.get("host") if isinstance(data.get("host"), dict) else {}
    base = str(host.get("url") or "")
    if base.startswith("//"):
        base = "https:" + base
    base = base.rstrip("/")
    files = host.get("files") if isinstance(host.get("files"), list) else []
    names = {str(f.get("name") or ""): f for f in files if isinstance(f, dict)}
    for preferred in ("2x.webp", "2x.gif", "2x.png", "2x.avif", "1x.webp", "1x.png", "1x.avif"):
        if preferred in names and base:
            return f"{base}/{preferred}"
    if base and names:
        first = next(iter(names))
        return f"{base}/{first}"
    eid = str(data.get("id") or "")
    return f"https://cdn.7tv.app/emote/{eid}/2x.webp" if eid else ""


def _7tv_items(raw) -> list[ExternalEmote]:
    out: list[ExternalEmote] = []
    emotes = raw.get("emotes") if isinstance(raw, dict) else raw
    if isinstance(raw, dict) and emotes is None:
        eset = raw.get("emote_set") if isinstance(raw.get("emote_set"), dict) else {}
        emotes = eset.get("emotes")
    if not isinstance(emotes, list):
        return out
    for item in emotes:
        if not isinstance(item, dict):
            continue
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        name = str(item.get("name") or data.get("name") or "").strip()
        if not name:
            continue
        url = _7tv_url(data or item)
        if not url:
            continue
        out.append(ExternalEmote(code=name, url=url, animated=bool(data.get("animated")), provider="7tv"))
    return out


def _7tv_global() -> list[ExternalEmote]:
    return _7tv_items(_get_json("https://7tv.io/v3/emote-sets/global"))


def _7tv_user(platform: str, user_id: str) -> list[ExternalEmote]:
    if not user_id:
        return []
    raw = _get_json(f"https://7tv.io/v3/users/{platform}/{user_id}")
    return _7tv_items(raw)


# ---------------------------------------------------------------------------
# BetterTTV
# ---------------------------------------------------------------------------

def _bttv_item(e: dict) -> ExternalEmote | None:
    if not isinstance(e, dict):
        return None
    code = str(e.get("code") or "").strip()
    eid = str(e.get("id") or "").strip()
    if not code or not eid:
        return None
    image_type = str(e.get("imageType") or "png").lower()
    if image_type not in ("png", "gif", "webp", "jpeg", "jpg"):
        image_type = "png"
    animated = bool(e.get("animated")) or image_type in ("gif", "webp")
    return ExternalEmote(
        code=code,
        url=f"https://cdn.betterttv.net/emote/{eid}/2x.{image_type}",
        animated=animated,
        provider="bttv",
    )


def _bttv_global() -> list[ExternalEmote]:
    raw = _get_json("https://api.betterttv.net/3/cached/emotes/global")
    out: list[ExternalEmote] = []
    if isinstance(raw, list):
        for e in raw:
            item = _bttv_item(e)
            if item is not None:
                out.append(item)
    return out


def _bttv_channel(twitch_id: str) -> list[ExternalEmote]:
    if not twitch_id:
        return []
    raw = _get_json(f"https://api.betterttv.net/3/cached/users/twitch/{twitch_id}")
    out: list[ExternalEmote] = []
    if isinstance(raw, dict):
        for key in ("channelEmotes", "sharedEmotes"):
            for e in raw.get(key) or []:
                item = _bttv_item(e)
                if item is not None:
                    out.append(item)
    return out


# ---------------------------------------------------------------------------
# FrankerFaceZ
# ---------------------------------------------------------------------------

def _ffz_item(e: dict) -> ExternalEmote | None:
    if not isinstance(e, dict):
        return None
    if e.get("hidden") or e.get("modifier"):
        return None
    code = str(e.get("name") or "").strip()
    if not code:
        return None
    urls = e.get("urls") if isinstance(e.get("urls"), dict) else {}
    anim = e.get("animated")
    url = ""
    animated = False
    if isinstance(anim, dict) and anim:
        url = str(anim.get("2") or anim.get("1") or anim.get("4") or "")
        animated = bool(url)
    if not url:
        url = str(urls.get("2") or urls.get("1") or urls.get("4") or "")
    if not url:
        return None
    return ExternalEmote(code=code, url=url, animated=animated, provider="ffz")


def _ffz_sets(raw: dict, *, default_only: bool) -> list[ExternalEmote]:
    out: list[ExternalEmote] = []
    if not isinstance(raw, dict):
        return out
    sets = raw.get("sets") if isinstance(raw.get("sets"), dict) else {}
    keys = list(sets.keys())
    if default_only and isinstance(raw.get("default_sets"), list):
        wanted = [str(k) for k in raw["default_sets"]]
        keys = [k for k in wanted if k in sets] or keys
    for key in keys:
        sec = sets.get(key) if isinstance(sets.get(key), dict) else {}
        for e in sec.get("emoticons") or []:
            item = _ffz_item(e)
            if item is not None:
                out.append(item)
    return out


def _ffz_global() -> list[ExternalEmote]:
    return _ffz_sets(_get_json("https://api.frankerfacez.com/v1/set/global"), default_only=True)


def _ffz_room(login: str) -> list[ExternalEmote]:
    if not login:
        return []
    return _ffz_sets(_get_json(f"https://api.frankerfacez.com/v1/room/{login}"), default_only=False)


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------

def load_external_emotes(platform: str, *, channel_id: str = "", channel_login: str = "") -> list[ExternalEmote]:
    """Carrega os emotes externos globais + do canal (bloqueante; use em thread).

    - Twitch: 7TV + BTTV + FFZ globais e do canal (``channel_id`` numérico + login).
    - Kick: 7TV global e do canal (``channel_id`` = ``user_id`` da Kick).
    - Outras: somente os globais (7TV/BTTV/FFZ).
    """
    platform = (platform or "").lower()
    cid = str(channel_id or "").strip()
    login = str(channel_login or "").strip().lower()

    merged: dict[str, ExternalEmote] = {}

    def add(items: list[ExternalEmote]) -> None:
        for e in items:
            if e.code and e.url and e.code not in merged:
                merged[e.code] = e

    # globais (7TV tem prioridade em códigos repetidos)
    add(_cached(("7tv", "global"), _7tv_global))
    add(_cached(("bttv", "global"), _bttv_global))
    add(_cached(("ffz", "global"), _ffz_global))

    # do canal: sobrescrevem os globais com o mesmo código
    channel_items: list[ExternalEmote] = []
    if platform == "twitch":
        if cid:
            channel_items += _cached(("7tv", "twitch", cid), lambda: _7tv_user("twitch", cid))
            channel_items += _cached(("bttv", "twitch", cid), lambda: _bttv_channel(cid))
        if login:
            channel_items += _cached(("ffz", "room", login), lambda: _ffz_room(login))
    elif platform == "kick":
        if cid:
            channel_items += _cached(("7tv", "kick", cid), lambda: _7tv_user("kick", cid))
    for e in channel_items:
        if e.code and e.url:
            merged[e.code] = e

    result = list(merged.values())
    if len(result) > _MAX_EMOTES:
        # mantém os do canal primeiro e completa com os globais
        channel_codes = {e.code for e in channel_items}
        prioritized = [e for e in result if e.code in channel_codes]
        rest = [e for e in result if e.code not in channel_codes]
        result = (prioritized + rest)[:_MAX_EMOTES]
    return result


def provider_title(provider: str) -> str:
    return _PROVIDER_TITLES.get(provider, (provider or "Externos").upper())


def provider_order(provider: str) -> int:
    try:
        return _PROVIDER_ORDER.index(provider)
    except ValueError:
        return len(_PROVIDER_ORDER)
