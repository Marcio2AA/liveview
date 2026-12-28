"""Plataforma Twitch: GQL (streams, busca, canais, VODs, seguindo, seguir), reprodução HLS
(tokens + usher + variantes), chat via IRC WebSocket (leitura anônima e envio autenticado)
e login pelo cookie `auth-token` do navegador do usuário.

Pesquisa ao vivo e detalhes das consultas: docs/research/twitch.md.
"""

from __future__ import annotations

import asyncio
import json
import queue
import random
import re
import threading
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from urllib.parse import urljoin

import requests

from PySide6.QtCore import QObject

from .base import (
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
from .. import browsers, config, relatorio
from ..chat_utils import body_from_parts, chips_html, image_res_url
from ..emote_providers import load_external_emotes
from ..util import ellipsis, format_clock, tls_context
from ..workers import run_async

ACCENT = "#9146ff"
GQL_URL = "https://gql.twitch.tv/gql"
# Client-ID do web client moderno (yt-dlp 2026): também passa em searchFor e followUser.
CLIENT_ID = "ue6666qo983tsx6so1t0vnawi233wa"
CLIENT_ID_FALLBACK = "kimne78kx3ncx6brgo4mv6wki5h1ko"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
IRC_URL = "wss://irc-ws.chat.twitch.tv:443"
HERMES_URL = "wss://hermes.twitch.tv/v1?clientId=" + CLIENT_ID_FALLBACK      # avisos do site; o IRC não conta para onde foi a raid
IRC_SILENCIO_S = 60.0         # sem nada do servidor por este tempo, pergunta se ele ainda está lá
IRC_RESPOSTA_S = 15.0
EMOTE_CDN = "https://static-cdn.jtvnw.net/emoticons/v2/{id}/default/dark/2.0"
_PLAY_CACHE_TTL = 200.0
ADBLOCK_PAT_HASH = "ed230aa1e33e07eebb8928504583da78a5173989fadfb1ac94be06a04f3cdbe9"
_ADBLOCK_DEVICE_ID = ""


def _adblock_device_id() -> str:
    global _ADBLOCK_DEVICE_ID
    if _ADBLOCK_DEVICE_ID:
        return _ADBLOCK_DEVICE_ID
    try:
        settings = config.load_settings()
        did = str(settings.get("twitch_device_id") or "").strip()
        if not did:
            did = uuid.uuid4().hex
            settings["twitch_device_id"] = did
            config.save_settings(settings)
        _ADBLOCK_DEVICE_ID = did
    except Exception:  # noqa: BLE001
        _ADBLOCK_DEVICE_ID = uuid.uuid4().hex
    return _ADBLOCK_DEVICE_ID


def _adblock_enabled() -> bool:
    import os
    return os.environ.get("LIVEVIEW_TWITCH_ADBLOCK", "1").strip().lower() not in ("0", "false", "no", "off")

# ---------------------------------------------------------------------------
# Consultas GQL (verificadas ao vivo — ver docs/research/twitch.md)
# ---------------------------------------------------------------------------

Q_TOP_STREAMS = """
query TopStreams($first: Int) {
  streams(first: $first) {
    edges {
      node {
        id
        title
        viewersCount
        previewImageURL(width: 640, height: 360)
        createdAt
        broadcaster { id login displayName profileImageURL(width: 300) }
        game { id name displayName slug }
      }
    }
  }
}
"""

Q_USER = """
query UserByLogin($login: String!) {
  user(login: $login) {
    id login displayName description createdAt
    profileImageURL(width: 300) bannerImageURL offlineImageURL
    followers { totalCount }
    roles { isPartner isStaff }
    stream {
      id title viewersCount createdAt type
      game { id name displayName slug }
    }
  }
}
"""

Q_VIDEOS = """
query ChannelVideos($login: String!, $first: Int) {
  user(login: $login) {
    id
    videos(first: $first, sort: TIME) {
      edges {
        node {
          id title lengthSeconds viewCount publishedAt
          previewThumbnailURL broadcastType
          game { id name }
          owner { login displayName }
        }
      }
    }
  }
}
"""

Q_SEARCH = """
query Search($q: String!) {
  searchFor(userQuery: $q, platform: "web") {
    channels {
      edges {
        item {
          __typename
          ... on User {
            id login displayName description profileImageURL(width: 300)
            followers { totalCount }
            stream { id viewersCount game { name displayName } }
          }
        }
      }
    }
  }
}
"""

Q_TOP_CATEGORIES = """
query TopCategories($first: Int, $after: Cursor) {
  games(first: $first, after: $after, options: {sort: VIEWER_COUNT}) {
    pageInfo { hasNextPage }
    edges {
      cursor
      node { id name displayName slug viewersCount boxArtURL(width: 285, height: 380) }
    }
  }
}
"""

Q_SEARCH_CATEGORIES = """
query SearchCategories($q: String!, $first: Int) {
  searchCategories(query: $q, first: $first) {
    edges {
      node { id name displayName slug viewersCount boxArtURL(width: 285, height: 380) }
    }
  }
}
"""

Q_CATEGORY_STREAMS = """
query CategoryStreams($slug: String, $first: Int, $after: Cursor, $options: GameStreamOptions) {
  game(slug: $slug) {
    id displayName
    streams(first: $first, after: $after, options: $options) {
      pageInfo { hasNextPage }
      edges {
        cursor
        node {
          id title viewersCount previewImageURL(width: 640, height: 360) createdAt
          freeformTags { name }
          broadcaster { id login displayName profileImageURL(width: 300) }
          game { id name displayName slug }
        }
      }
    }
  }
}
"""

Q_CURRENT_USER = """
query CoreAuthCurrentUser {
  currentUser {
    createdAt displayName id login
    profileImageURL(width: 300)
    roles { isStaff isPartner }
    settings { preferredLanguageTag }
  }
}
"""

Q_STREAM_TOKEN = """
query StreamToken($login: String!) {
  streamPlaybackAccessToken(
    channelName: $login,
    params: {platform: "web", playerBackend: "mediaplayer", playerType: "site"}
  ) { value signature authorization { isForbidden forbiddenReasonCode } }
}
"""

Q_VOD_TOKEN = """
query VodToken($vodID: ID!) {
  videoPlaybackAccessToken(
    id: $vodID,
    params: {platform: "web", playerBackend: "mediaplayer", playerType: "site"}
  ) { value signature authorization { isForbidden forbiddenReasonCode } }
}
"""

Q_FOLLOWED_CHANNELS = """
query FollowedChannels($first: Int, $after: Cursor) {
  currentUser {
    id login displayName
    follows(first: $first, after: $after, order: DESC) {
      edges {
        cursor
        node {
          id login displayName profileImageURL(width: 300)
          stream {
            id title viewersCount createdAt type
            game { id name displayName slug }
          }
        }
      }
      pageInfo { hasNextPage }
    }
  }
}
"""

Q_FOLLOWED_LIVE = """
query FollowedLive($first: Int) {
  currentUser {
    id login
    followedLiveUsers(first: $first) {
      edges {
        node {
          id login displayName profileImageURL(width: 300)
          stream {
            id title viewersCount createdAt type
            game { id name displayName slug }
          }
        }
      }
    }
  }
}
"""

Q_IS_FOLLOWING = """
query IsFollowing($login: String!) {
  user(login: $login) { id self { follower { followedAt } } }
}
"""

Q_FOLLOW = """
mutation FollowUser($input: FollowUserInput!) {
  followUser(input: $input) {
    follow { user { id login displayName } }
    error { code }
  }
}
"""

Q_UNFOLLOW = """
mutation UnfollowUser($input: UnfollowUserInput!) {
  unfollowUser(input: $input) {
    follow { user { id login displayName } }
  }
}
"""


class TwitchAPIError(Exception):
    def __init__(self, message: str, status: int | None = None, auth_error: bool = False,
                 blocked: bool = False) -> None:
        super().__init__(message)
        self.status = status
        self.auth_error = auth_error
        self.blocked = blocked  # barrado pela verificação de integridade: só o navegador consegue


# ---------------------------------------------------------------------------
# Cliente GQL
# ---------------------------------------------------------------------------

class TwitchClient:
    def __init__(self) -> None:
        self.auth_token = ""
        self.session = requests.Session()

    def set_auth(self, token: str | None) -> None:
        self.auth_token = (token or "").strip()

    def gql(self, query: str, variables: dict | None = None, *, auth: bool = False,
            client_id: str = CLIENT_ID, _retry: bool = False, token: str | None = None,
            parcial: bool = False) -> dict:
        """`token` usa outra sessão só neste pedido; `parcial` aceita a conta que veio junto de um erro."""
        token = self.auth_token if token is None else token
        headers = {
            "Client-ID": client_id, "Content-Type": "application/json", "User-Agent": UA,
            "Origin": "https://www.twitch.tv", "Referer": "https://www.twitch.tv/",
        }
        if auth and token:
            headers["Authorization"] = f"OAuth {token}"
        try:
            r = self.session.post(GQL_URL, headers=headers, json={"query": query, "variables": variables or {}}, timeout=20)
        except requests.RequestException as exc:
            raise TwitchAPIError(f"Falha de rede ao falar com a Twitch: {exc}") from exc
        try:
            data = r.json()
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        if r.status_code == 401:
            raise TwitchAPIError("Sessão da Twitch expirada ou inválida. Entre na sua conta novamente.", status=401, auth_error=True)
        if r.status_code >= 400:
            message = (data.get("message") if isinstance(data, dict) else "") or f"HTTP {r.status_code}"
            raise TwitchAPIError(f"Twitch recusou a requisição: {message}", status=r.status_code)
        if isinstance(data, dict) and data.get("errors"):
            first = data["errors"][0] if isinstance(data["errors"][0], dict) else {}
            code = ((first.get("extensions") or {}).get("code") or "")
            msg = first.get("message") or "erro GraphQL"
            if code == "Unauthenticated":
                raise TwitchAPIError("Entre na sua conta Twitch para continuar.", status=401, auth_error=True)
            conta = (data.get("data") or {}).get("currentUser") if parcial else None
            if isinstance(conta, dict) and any(isinstance(v, dict) for v in conta.values()):
                return data
            # desafio de integridade é intermitente: tenta uma vez com o outro Client-ID
            if code == "IntegrityCheckFailed" and not _retry:
                other = CLIENT_ID_FALLBACK if client_id != CLIENT_ID_FALLBACK else CLIENT_ID
                return self.gql(query, variables, auth=auth, client_id=other, _retry=True, token=token, parcial=parcial)
            raise TwitchAPIError(f"Twitch retornou um erro ({msg}).", status=200,
                                 blocked=code == "IntegrityCheckFailed")
        return data

    # -- leituras públicas -----------------------------------------------------
    def top_streams(self, first: int = 24) -> list[dict]:
        data = self.gql(Q_TOP_STREAMS, {"first": int(first)})
        edges = (((data.get("data") or {}).get("streams") or {}).get("edges") or [])
        out: list[dict] = []
        for e in edges:
            node = e.get("node") if isinstance(e, dict) else None
            if not isinstance(node, dict):
                continue
            bc = node.get("broadcaster") if isinstance(node.get("broadcaster"), dict) else {}
            login = bc.get("login") or ""
            if not login:
                continue
            game = node.get("game") if isinstance(node.get("game"), dict) else {}
            out.append({
                "id": str(node.get("id") or ""),
                "login": login,
                "display_name": bc.get("displayName") or login,
                "channel_id": str(bc.get("id") or ""),
                "title": str(node.get("title") or ""),
                "viewers": node.get("viewersCount") or 0,
                "thumbnail": str(node.get("previewImageURL") or "").replace("{width}", "640").replace("{height}", "360"),
                "avatar": str(bc.get("profileImageURL") or ""),
                "category": str(game.get("displayName") or game.get("name") or ""),
                "created_at": node.get("createdAt") or "",
            })
        return out

    @staticmethod
    def _next_cursor(connection: dict, previous: str) -> str:
        """Cursor da próxima página de uma conexão GraphQL (vazio = acabou)."""
        edges = connection.get("edges") or []
        if not edges or not (connection.get("pageInfo") or {}).get("hasNextPage"):
            return ""
        cursor = next((str(e["cursor"]) for e in reversed(edges)
                       if isinstance(e, dict) and e.get("cursor")), "")
        return cursor if cursor != previous else ""

    @staticmethod
    def _categories_from_edges(edges: list) -> list[dict]:
        out: list[dict] = []
        for e in edges:
            node = e.get("node") if isinstance(e, dict) else None
            if not isinstance(node, dict):
                continue
            slug = str(node.get("slug") or "")
            if not slug:
                continue
            out.append({
                "id": str(node.get("id") or ""),
                "name": str(node.get("displayName") or node.get("name") or slug),
                "slug": slug,
                "viewers": node.get("viewersCount") or 0,
                "box_art": str(node.get("boxArtURL") or "").replace("{width}", "285").replace("{height}", "380"),
            })
        return out

    def top_categories(self, *, cursor: str = "", first: int = 48) -> dict:
        """Uma página das categorias mais vistas: {"items", "cursor"} (cursor vazio = acabou)."""
        data = self.gql(Q_TOP_CATEGORIES, {"first": int(first), "after": cursor or None})
        games = (data.get("data") or {}).get("games") or {}
        return {"items": self._categories_from_edges(games.get("edges") or []),
                "cursor": self._next_cursor(games, cursor)}

    def search_categories(self, query: str, first: int = 40) -> list[dict]:
        query = (query or "").strip()
        if not query:
            return []
        data = self.gql(Q_SEARCH_CATEGORIES, {"q": query, "first": int(first)})
        found = (data.get("data") or {}).get("searchCategories") or {}
        return self._categories_from_edges(found.get("edges") or [])

    def category_streams(self, slug: str, *, cursor: str = "", limit: int = 50,
                         language: str = "", sort: str = "") -> dict:
        """Uma página das lives de uma categoria: {"items", "cursor"} (cursor vazio = acabou)."""
        slug = (slug or "").strip()
        if not slug:
            return {"items": [], "cursor": ""}
        options: dict = {"sort": sort or "VIEWER_COUNT"}
        if language:
            options["broadcasterLanguages"] = [language.upper()]
        data = self.gql(Q_CATEGORY_STREAMS, {
            "slug": slug, "first": int(limit), "after": cursor or None, "options": options})
        game = (data.get("data") or {}).get("game") or {}
        streams = game.get("streams") or {}
        edges = streams.get("edges") or []
        out: list[dict] = []
        for e in edges:
            node = e.get("node") if isinstance(e, dict) else None
            if not isinstance(node, dict):
                continue
            bc = node.get("broadcaster") if isinstance(node.get("broadcaster"), dict) else {}
            login = bc.get("login") or ""
            if not login:
                continue
            g = node.get("game") if isinstance(node.get("game"), dict) else {}
            out.append({
                "id": str(node.get("id") or ""),
                "login": login,
                "display_name": bc.get("displayName") or login,
                "channel_id": str(bc.get("id") or ""),
                "title": str(node.get("title") or ""),
                "viewers": node.get("viewersCount") or 0,
                "thumbnail": str(node.get("previewImageURL") or "").replace("{width}", "640").replace("{height}", "360"),
                "avatar": str(bc.get("profileImageURL") or ""),
                "category": str(g.get("displayName") or g.get("name") or game.get("displayName") or ""),
                "tags": [str(t["name"]) for t in node.get("freeformTags") or []
                         if isinstance(t, dict) and t.get("name")],
                "created_at": node.get("createdAt") or "",
            })
        return {"items": out, "cursor": self._next_cursor(streams, cursor)}

    def search_channels(self, query: str) -> list[dict]:
        data = self.gql(Q_SEARCH, {"q": query})
        search = (data.get("data") or {}).get("searchFor") or {}
        edges = ((search.get("channels") or {}).get("edges") or [])
        out: list[dict] = []
        for e in edges:
            item = e.get("item") if isinstance(e, dict) else None
            if not isinstance(item, dict) or item.get("__typename") != "User":
                continue
            login = str(item.get("login") or "")
            if not login:
                continue
            stream = item.get("stream") if isinstance(item.get("stream"), dict) else None
            game = (stream.get("game") if isinstance(stream, dict) and isinstance(stream.get("game"), dict) else {})
            out.append({
                "channel_id": str(item.get("id") or ""),
                "login": login,
                "display_name": str(item.get("displayName") or login),
                "avatar": str(item.get("profileImageURL") or ""),
                "followers": (item.get("followers") or {}).get("totalCount") or 0,
                "is_live": stream is not None,
                "viewers": (stream or {}).get("viewersCount") if stream else None,
                "category": str(game.get("displayName") or game.get("name") or ""),
            })
        return out

    def get_channel(self, login: str) -> dict:
        data = self.gql(Q_USER, {"login": login})
        user = (data.get("data") or {}).get("user")
        if not isinstance(user, dict):
            raise TwitchAPIError(f"Canal “{login}” não encontrado na Twitch.")
        stream = user.get("stream") if isinstance(user.get("stream"), dict) else None
        game = (stream.get("game") if stream and isinstance(stream.get("game"), dict) else {})
        live = None
        if stream:
            live = {
                "title": str(stream.get("title") or ""),
                "viewers": stream.get("viewersCount") or 0,
                "start_time": stream.get("createdAt") or "",
                "category": str(game.get("displayName") or game.get("name") or ""),
                "game_slug": str(game.get("slug") or ""),
            }
        roles = user.get("roles") if isinstance(user.get("roles"), dict) else {}
        return {
            "login": str(user.get("login") or login),
            "username": str(user.get("displayName") or user.get("login") or login),
            "id": str(user.get("id") or ""),
            "bio": str(user.get("description") or "").strip(),
            "avatar": str(user.get("profileImageURL") or ""),
            "banner": str(user.get("bannerImageURL") or ""),
            "followers": (user.get("followers") or {}).get("totalCount") or 0,
            "created_at": user.get("createdAt") or "",
            "is_partner": bool(roles.get("isPartner")),
            "is_staff": bool(roles.get("isStaff")),
            "verified": bool(roles.get("isPartner")),
            "live": live,
            "is_live": live is not None,
            "playback_url": "",
            "channel_id": str(user.get("id") or ""),
        }

    def get_channel_videos(self, login: str, first: int = 20) -> list[dict]:
        data = self.gql(Q_VIDEOS, {"login": login, "first": int(first)})
        edges = ((((data.get("data") or {}).get("user") or {}).get("videos") or {}).get("edges") or [])
        out: list[dict] = []
        for e in edges:
            node = e.get("node") if isinstance(e, dict) else None
            if not isinstance(node, dict) or not node.get("id"):
                continue
            thumb = str(node.get("previewThumbnailURL") or "")
            if "{width}" in thumb:
                thumb = thumb.replace("{width}", "320").replace("{height}", "180")
            if "/_404/" in thumb:
                thumb = ""
            game = node.get("game") if isinstance(node.get("game"), dict) else {}
            out.append({
                "id": str(node.get("id")),
                "title": str(node.get("title") or "Sem título"),
                "length_seconds": int(node.get("lengthSeconds") or 0),
                "views": int(node.get("viewCount") or 0),
                "published_at": node.get("publishedAt") or "",
                "thumbnail": thumb,
                "broadcast_type": str(node.get("broadcastType") or ""),
                "category": str(game.get("displayName") or game.get("name") or ""),
            })
        return out

    def current_user(self, token: str | None = None) -> dict | None:
        tok = (token if token is not None else self.auth_token) or ""
        if not tok:
            return None
        try:
            data = self.gql(Q_CURRENT_USER, {}, auth=True, token=tok)
        except TwitchAPIError as exc:
            if exc.status == 401:
                return None
            raise
        user = (data.get("data") or {}).get("currentUser")
        if not isinstance(user, dict) or not user.get("login"):
            return None
        return {
            "id": str(user.get("id") or ""),
            "username": str(user.get("login") or ""),
            "slug": str(user.get("login") or ""),
            "display_name": str(user.get("displayName") or user.get("login") or ""),
            "avatar": str(user.get("profileImageURL") or ""),
        }

    def get_followed(self) -> list[dict]:
        """Canais seguidos, com todos os que estão ao vivo.

        A lista `follows` só entrega 100 canais por consulta e a Twitch aplica verificação de
        integridade (Kasada) nas páginas seguintes (cursor `after`). Por isso os que estão ao vivo
        vêm de `followedLiveUsers`, a lista do menu lateral do site, e quem segue mais de 100
        recebe também os 100 mais antigos. `followed_truncated` avisa a UI quando ainda há mais.
        """
        self.followed_truncated = False
        if not self.auth_token:
            raise TwitchAPIError("Entre na sua conta Twitch para ver os canais seguidos.", status=401, auth_error=True)
        try:
            data = self.gql(Q_FOLLOWED_CHANNELS, {"first": 100}, auth=True, parcial=True)
        except TwitchAPIError as exc:
            if exc.auth_error:
                raise
            # se a Twitch recusar a ordenação, vale mais a lista na ordem padrão do que nenhuma
            data = self.gql(Q_FOLLOWED_CHANNELS.replace(", order: DESC", ""), {"first": 100}, auth=True)
        cur = (data.get("data") or {}).get("currentUser")
        if not isinstance(cur, dict):
            raise TwitchAPIError("Sessão da Twitch expirada. Entre na sua conta novamente.", status=401, auth_error=True)
        follows = cur.get("follows") or {}
        canais = self._followed_nodes(follows)
        if (follows.get("pageInfo") or {}).get("hasNextPage"):
            antigos = self._followed_extra(Q_FOLLOWED_CHANNELS.replace("order: DESC", "order: ASC"), "follows")
            # as duas pontas se encontram: não sobrou canal no meio
            self.followed_truncated = not (antigos.keys() & canais.keys())
            canais = {**antigos, **canais}
        canais.update(self._followed_extra(Q_FOLLOWED_LIVE, "followedLiveUsers"))
        return sorted(canais.values(), key=lambda c: (0 if c["is_live"] else 1, -(c.get("viewers") or 0)))

    def _followed_extra(self, query: str, campo: str) -> dict[str, dict]:
        """Consulta que completa a lista; se a Twitch recusar, a lista principal continua valendo."""
        for tentativa in (1, 2):
            try:
                data = self.gql(query, {"first": 100}, auth=True, parcial=True)
                break
            except TwitchAPIError as exc:
                if exc.auth_error:
                    raise
                if tentativa == 2 or exc.blocked:
                    return {}
        cur = (data.get("data") or {}).get("currentUser") or {}
        return self._followed_nodes(cur.get(campo) or {})

    @staticmethod
    def _followed_nodes(conexao: dict) -> dict[str, dict]:
        out: dict[str, dict] = {}
        for e in conexao.get("edges") or []:
            node = e.get("node") if isinstance(e, dict) else None
            if not isinstance(node, dict) or not node.get("login"):
                continue
            stream = node.get("stream") if isinstance(node.get("stream"), dict) else None
            game = (stream.get("game") if stream and isinstance(stream.get("game"), dict) else {})
            out[str(node["login"])] = {
                "id": str(node.get("id") or ""),
                "login": str(node["login"]),
                "display_name": str(node.get("displayName") or node["login"]),
                "avatar": str(node.get("profileImageURL") or ""),
                "is_live": stream is not None,
                "viewers": (stream or {}).get("viewersCount") if stream else None,
                "title": str((stream or {}).get("title") or ""),
                "category": str(game.get("displayName") or game.get("name") or ""),
            }
        return out

    def is_following(self, login: str) -> bool | None:
        """Consulta direta de um canal (None se a resposta não disser)."""
        data = self.gql(Q_IS_FOLLOWING, {"login": login}, auth=True)
        user = (data.get("data") or {}).get("user")
        me = user.get("self") if isinstance(user, dict) else None
        return bool(me.get("follower")) if isinstance(me, dict) else None

    def follow(self, target_id: str) -> None:
        if not self.auth_token:
            raise TwitchAPIError("Entre na sua conta Twitch para seguir canais.", status=401, auth_error=True)
        data = self.gql(Q_FOLLOW, {"input": {"targetID": str(target_id), "disableNotifications": False}}, auth=True)
        payload = (data.get("data") or {}).get("followUser") or {}
        err = payload.get("error") if isinstance(payload, dict) else None
        if err:
            code = (err or {}).get("code") or ""
            raise TwitchAPIError(f"A Twitch não permitiu seguir este canal ({code or 'erro'}).")

    def unfollow(self, target_id: str) -> None:
        if not self.auth_token:
            raise TwitchAPIError("Entre na sua conta Twitch para deixar de seguir canais.", status=401, auth_error=True)
        self.gql(Q_UNFOLLOW, {"input": {"targetID": str(target_id)}}, auth=True)

    # -- reprodução ------------------------------------------------------------
    @staticmethod
    def _usher_url(kind: str, target: str, token: dict) -> str:
        params = {
            "allow_source": "true", "allow_audio_only": "true", "allow_spectre": "true",
            "p": str(random.randint(1_000_000, 9_999_999)),
            "platform": "web", "player": "twitchweb",
            "supported_codecs": "av1,h265,h264", "playlist_include_framerate": "true",
            "sig": token.get("signature") or "", "token": token.get("value") or "",
        }
        path = f"api/channel/hls/{target}.m3u8" if kind == "live" else f"vod/{target}.m3u8"
        return "https://usher.ttvnw.net/" + path + "?" + urllib.parse.urlencode(params)

    def _playback_token(self, kind: str, target: str) -> dict:
        if kind == "live":
            data = self.gql(Q_STREAM_TOKEN, {"login": target})
            tok = (data.get("data") or {}).get("streamPlaybackAccessToken")
        else:
            data = self.gql(Q_VOD_TOKEN, {"vodID": str(target)})
            tok = (data.get("data") or {}).get("videoPlaybackAccessToken")
        if not isinstance(tok, dict) or not tok.get("value"):
            raise TwitchAPIError("Não foi possível obter o token de reprodução da Twitch.")
        authz = tok.get("authorization") if isinstance(tok.get("authorization"), dict) else {}
        if authz.get("isForbidden"):
            reason = str(authz.get("forbiddenReasonCode") or "").lower()
            if "sub" in reason or "entitlement" in reason:
                raise TwitchAPIError("Este conteúdo é restrito a inscritos/turbinados e sua conta não tem acesso.")
            raise TwitchAPIError("A Twitch bloqueou a reprodução deste conteúdo (região ou restrição).")
        return tok

    def playback_master(self, kind: str, target: str) -> tuple[str, list[dict]]:
        """Obtém a URL master do HLS e suas variantes (bloqueante)."""
        token = self._playback_token(kind, target)
        master = self._usher_url(kind, target, token)
        headers = {"User-Agent": UA, "Accept": "*/*", "Origin": "https://www.twitch.tv", "Referer": "https://www.twitch.tv/"}
        try:
            resp = self.session.get(master, headers=headers, timeout=20)
        except requests.RequestException as exc:
            raise TwitchAPIError(f"Falha de rede ao carregar o HLS da Twitch: {exc}") from exc
        if resp.status_code == 403:
            raise TwitchAPIError("A Twitch recusou a reprodução (conteúdo restrito ou token expirado).")
        if resp.status_code != 200 or "#EXTM3U" not in resp.text:
            raise TwitchAPIError("A Twitch não retornou uma playlist válida para esta transmissão.")
        variants = parse_master_playlist(resp.text, master)
        return master, variants

    def playback_master_pt(self, login: str, player_type: str = "popout") -> tuple[str, list[dict]]:
        """Master HLS para um `playerType` específico (usado pelo proxy anti-anúncio).

        Segue a mesma consulta persistida do TwitchAdSolutions/vaft: PlaybackAccessToken com
        playerType popout/embed/autoplay + usher com parâmetros de player web.
        """
        platform = "android" if player_type == "autoplay" else "web"
        body = {
            "operationName": "PlaybackAccessToken",
            "variables": {
                "isLive": True, "login": login, "isVod": False, "vodID": "",
                "playerType": player_type, "platform": platform,
            },
            "extensions": {"persistedQuery": {"version": 1, "sha256Hash": ADBLOCK_PAT_HASH}},
        }
        headers = {
            "Client-ID": CLIENT_ID_FALLBACK, "Content-Type": "application/json", "User-Agent": UA,
            "X-Device-Id": _adblock_device_id(),
            "Origin": "https://www.twitch.tv", "Referer": "https://www.twitch.tv/",
        }
        use_auth = bool(self.auth_token)
        if use_auth:
            headers["Authorization"] = f"OAuth {self.auth_token}"
        try:
            r = self.session.post(GQL_URL, headers=headers, json=body, timeout=(4, 12))
            if r.status_code == 401 and use_auth:
                headers.pop("Authorization", None)
                r = self.session.post(GQL_URL, headers=headers, json=body, timeout=(4, 12))
        except requests.RequestException as exc:
            raise TwitchAPIError(f"Falha de rede ao falar com a Twitch: {exc}") from exc
        if r.status_code >= 400:
            raise TwitchAPIError(f"A Twitch recusou o token de reprodução ({r.status_code}).", status=r.status_code)
        try:
            data = r.json()
        except ValueError as exc:
            raise TwitchAPIError("Resposta inválida da Twitch.") from exc
        tok = ((data.get("data") or {}).get("streamPlaybackAccessToken")) if isinstance(data, dict) else None
        if not isinstance(tok, dict) or not tok.get("value"):
            raise TwitchAPIError("Não foi possível obter o token de reprodução da Twitch.")
        authz = tok.get("authorization") if isinstance(tok.get("authorization"), dict) else {}
        if authz.get("isForbidden"):
            raise TwitchAPIError("A Twitch bloqueou a reprodução deste conteúdo.")
        params = {
            "allow_source": "true", "allow_audio_only": "true", "fast_bread": "true",
            "playlist_include_framerate": "true", "player_backend": "mediaplayer",
            "supported_codecs": "h264", "cdm": "wv",
            "p": str(random.randint(0, 9_999_999)), "player_version": "1.38.0",
            "sig": tok.get("signature") or "", "token": tok.get("value") or "",
        }
        master = f"https://usher.ttvnw.net/api/channel/hls/{login.lower()}.m3u8?{urllib.parse.urlencode(params)}"
        hdrs = {"User-Agent": UA, "Accept": "*/*", "Origin": "https://www.twitch.tv", "Referer": "https://www.twitch.tv/"}
        try:
            resp = self.session.get(master, headers=hdrs, timeout=(4, 15))
        except requests.RequestException as exc:
            raise TwitchAPIError(f"Falha de rede ao carregar o HLS da Twitch: {exc}") from exc
        if resp.status_code == 403:
            raise TwitchAPIError("A Twitch recusou a reprodução (conteúdo restrito ou token expirado).")
        if resp.status_code != 200 or "#EXTM3U" not in resp.text:
            raise TwitchAPIError("A Twitch não retornou uma playlist válida para esta transmissão.")
        return master, parse_master_playlist(resp.text, master)

    def stream_live_status(self, login: str) -> bool | None:
        try:
            data = self.gql("query($login: String!) { user(login: $login) { stream { id } } }", {"login": login})
        except TwitchAPIError:
            return None
        user = (data.get("data") or {}).get("user")
        if not isinstance(user, dict):
            return None
        return bool(user.get("stream"))


def parse_master_playlist(text: str, master_url: str) -> list[dict]:
    """Interpreta o master HLS da Twitch (EXT-X-MEDIA + EXT-X-STREAM-INF) em variantes ordenadas."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    media_names: dict[str, str] = {}
    variants: list[dict] = []
    seen: set[str] = set()
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-MEDIA:"):
            attrs = _attrs(line.split(":", 1)[1])
            if (attrs.get("TYPE") or "").upper() == "VIDEO":
                gid = attrs.get("GROUP-ID") or ""
                name = attrs.get("NAME") or ""
                if gid and name:
                    media_names[gid] = name
            continue
        if not line.startswith("#EXT-X-STREAM-INF:"):
            continue
        attrs = _attrs(line.split(":", 1)[1])
        j = i + 1
        while j < len(lines) and lines[j].startswith("#"):
            j += 1
        if j >= len(lines):
            continue
        uri = urljoin(master_url, lines[j])
        if uri in seen:
            continue
        seen.add(uri)
        bw = int(attrs.get("BANDWIDTH") or 0)
        res = attrs.get("RESOLUTION") or ""
        m = re.match(r"^(\d+)x(\d+)$", res)
        width = int(m.group(1)) if m else 0
        height = int(m.group(2)) if m else 0
        try:
            fps = float(attrs.get("FRAME-RATE") or 0)
        except ValueError:
            fps = 0.0
        group = attrs.get("VIDEO") or ""
        name = media_names.get(group) or ""
        if not name:
            if height:
                name = f"{height}p{int(round(fps)) if fps else ''}"
            else:
                name = "audio_only" if group.lower().startswith("audio") or bw < 250_000 else "auto"
                if group.lower().startswith("audio"):
                    height = 0
        label = name.replace(" (source)", " (fonte)")
        if "audio" in name.lower() and height == 0:
            label = "Somente áudio"
        variants.append({
            "label": label, "name": name, "url": uri, "bandwidth": bw,
            "width": width, "height": height, "fps": fps, "group": group, "resolution": res,
            "audio_only": height == 0 and "audio" in group.lower(),
        })
    # remove duplicatas de rótulo
    out: list[dict] = []
    used: set[str] = set()
    variants.sort(key=lambda v: (v["height"], v["bandwidth"]), reverse=True)
    for v in variants:
        label = v["label"]
        if label in used:
            label = f"{label} ({round(v['bandwidth'] / 1_000_000, 1)} Mbps)"
        used.add(label)
        v = dict(v)
        v["label"] = label
        out.append(v)
    return out


def _attrs(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in re.finditer(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)', text):
        key = m.group(1)
        val = m.group(2).strip()
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            val = val[1:-1]
        out[key] = val
    return out


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

class TwitchLoginSpec(LoginSpec):
    platform = "twitch"
    platform_name = "Twitch"
    login_url = "https://www.twitch.tv/login"
    site_label = "twitch.tv"
    accent = ACCENT
    intro = (
        "Entre na sua conta Twitch pelo seu navegador de sempre. O LiveView lê o cookie de sessão "
        "`auth-token` direto do perfil do navegador, valida com a Twitch e mostra a conta para você "
        "escolher — sem navegador embutido."
    )
    logged_out_hint = "Entre na sua conta Twitch para participar do chat."

    def __init__(self, client: TwitchClient) -> None:
        self._client = client

    def candidates(self) -> list[LoginCandidate]:
        out: list[LoginCandidate] = []
        for h in browsers.find_cookie_hits(("twitch.tv",), {"auth-token"}):
            token = (h.value or "").strip()
            if len(token) < 8:
                continue
            out.append(LoginCandidate(
                key=token, label=h.browser, sublabel=f"perfil {h.profile}" if h.profile else "twitch.tv",
                browser=h.browser, profile=h.profile, last_used=h.last_used,
                credentials={"auth_token": token},
            ))
        return out

    def validate(self, credentials: dict) -> dict | None:
        token = str(credentials.get("auth_token") or "").strip()
        if not token:
            return None
        return self._client.current_user(token=token)


# ---------------------------------------------------------------------------
# Chat Twitch (IRC WebSocket)
# ---------------------------------------------------------------------------

_IRC_BADGE_CHIPS = {
    "broadcaster": ("LIVE", "#eb0400"),
    "moderator": ("MOD", "#3b82f6"),
    "vip": ("VIP", "#e11d48"),
    "staff": ("STAFF", "#0ea5e9"),
    "admin": ("ADMIN", "#0ea5e9"),
    "global_mod": ("GMOD", "#0ea5e9"),
    "partner": ("✓", "#22c55e"),
    "premium": ("PRIME", "#8b5cf6"),
    "turbo": ("TURBO", "#8b5cf6"),
    "bits": ("BITS", "#f59e0b"),
    "bits-leader": ("BITS", "#f59e0b"),
    "founder": ("★", "#f59e0b"),
    "artist-badge": ("ART", "#ec4899"),
}


def _irc_unescape(value: str) -> str:
    if not value:
        return ""
    trocas = {"s": " ", ":": ";", "r": "\r", "n": "\n"}
    return re.sub(r"\\(.?)", lambda m: trocas.get(m.group(1), m.group(1)), value, flags=re.S)


def parse_irc_line(line: str) -> dict | None:
    """Interpreta uma linha IRC do Twitch: tags, prefixo, comando, params e trailing."""
    line = (line or "").rstrip("\r\n")
    if not line:
        return None
    tags: dict[str, str] = {}
    if line.startswith("@"):
        tag_part, _, line = line[1:].partition(" ")
        for item in tag_part.split(";"):
            if "=" in item:
                k, v = item.split("=", 1)
                tags[k] = _irc_unescape(v)
            elif item:
                tags[item] = ""
    prefix = ""
    if line.startswith(":"):
        prefix, _, line = line[1:].partition(" ")
    trailing = ""
    if " :" in line:
        head, _, trailing = line.partition(" :")
    else:
        head = line
    parts = head.split()
    if not parts:
        return None
    command = parts[0].upper()
    params = parts[1:]
    nick = prefix.split("!", 1)[0] if prefix else ""
    return {"tags": tags, "prefix": prefix, "nick": nick, "command": command, "params": params, "trailing": trailing}


def _emote_parts(text: str, emotes_tag: str, *, height: int = 28) -> list[tuple]:
    """Monta partes (text/img) substituindo os emotes nativos do Twitch (tag `emotes`)."""
    if not text:
        return []
    ranges: list[tuple[int, int, str]] = []
    for group in (emotes_tag or "").split("/"):
        if ":" not in group:
            continue
        emote_id, _, spans = group.partition(":")
        for span in spans.split(","):
            if "-" not in span:
                continue
            a, _, b = span.partition("-")
            try:
                start, end = int(a), int(b)
            except ValueError:
                continue
            if 0 <= start <= end < len(text):
                ranges.append((start, end, emote_id))
    ranges.sort(key=lambda r: r[0])
    parts: list[tuple] = []
    pos = 0
    for start, end, emote_id in ranges:
        if start < pos:
            continue
        if start > pos:
            parts.append(("text", text[pos:start]))
        name = text[start:end + 1]
        parts.append(("img", EMOTE_CDN.format(id=emote_id), name))
        pos = end + 1
    if pos < len(text):
        parts.append(("text", text[pos:]))
    return parts or [("text", text)]


def _twitch_badges_html(tags: dict) -> str:
    raw = tags.get("badges") or ""
    chips: list[tuple[str, str]] = []
    seen: set[str] = set()
    for item in raw.split(","):
        if "/" not in item:
            continue
        name, _, version = item.partition("/")
        if name in seen:
            continue
        seen.add(name)
        if name == "subscriber":
            label = f"SUB {version}" if version and version != "1" else "SUB"
            chips.append((label[:12], "#f59e0b"))
        elif name == "predictions" or name == "clips":
            continue
        elif name in _IRC_BADGE_CHIPS:
            chips.append(_IRC_BADGE_CHIPS[name])
        else:
            chips.append((name[:10].capitalize(), "#4b5563"))
    return chips_html(chips)


def _twitch_message_from_line(parsed: dict, channel_login: str) -> dict | None:
    tags = parsed["tags"]
    cmd = parsed["command"]
    text = parsed.get("trailing") or ""
    if text.startswith("\x01ACTION ") and text.endswith("\x01"):
        text = text[len("\x01ACTION "):-1]
        action = True
    else:
        action = False
    parts = _emote_parts(text, tags.get("emotes") or "")
    if action:
        parts = [("text", "✦ ")] + parts
    body_html = body_from_parts(parts, emote_height=28)
    sender_login = parsed.get("nick") or ""
    display_name = tags.get("display-name") or sender_login
    color = tags.get("color") or ""
    msg: dict = {
        "id": tags.get("id") or f"tw-{uuid.uuid4().hex[:12]}",
        "platform": "twitch",
        "content": text,
        "body_html": body_html,
        "body_parts": parts,
        "badges_html": _twitch_badges_html(tags),
        "color": color if re.match(r"^#[0-9a-fA-F]{6}$", color) else "#dcdce0",
        "created_at": _tw_ts(tags.get("tmi-sent-ts")),
        "type": "message",
        "sender": {"username": sender_login, "display_name": display_name},
        "meta": {"login": sender_login, "user_id": tags.get("user-id") or ""},
    }
    reply_user = tags.get("reply-parent-display-name")
    if reply_user:
        msg["type"] = "reply"
        msg["reply"] = {"username": reply_user, "text": tags.get("reply-parent-msg-body") or ""}
    bits = tags.get("bits")
    if bits:
        try:
            msg["highlight"] = {"label": f"{int(bits)} bits", "color": "#f59e0b"}
        except ValueError:
            pass
    if tags.get("first-msg") == "1" and "highlight" not in msg:
        msg["highlight"] = {"label": "1ª mensagem", "color": "#0ea5e9"}
    return msg


def _tw_ts(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=timezone.utc).isoformat()
    except Exception:  # noqa: BLE001
        return datetime.now(timezone.utc).isoformat()


class TwitchChatAdapter(ChatAdapter):
    platform = "twitch"
    platform_name = "Twitch"
    supports_emotes = True
    message_limits = (500, 2048)
    logged_out_hint = "Entre na sua conta Twitch para participar do chat."

    def __init__(self, client: TwitchClient, *, parent: QObject | None = None) -> None:
        super().__init__(parent=parent)
        self.client = client
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop_event: threading.Event | None = None
        self._ws = None
        self._send_q: asyncio.Queue | None = None
        self._channel_login = ""
        self._own_login = ""
        self._authed = False
        self._gen = 0
        self._sent: list[tuple[str, str]] = []   # (conteúdo enviado, ref) aguardando eco
        self._joined = False
        self._room_tags: dict = {}
        self._external_items: list = []
        self._ouve_raids = False
        self._raids: dict[str, tuple] = {}       # raid -> última fase e destino mostrados

    # -- ciclo de vida ---------------------------------------------------------
    def start(self, channel: dict, account: dict | None) -> None:
        self.stop()
        self._gen += 1
        gen = self._gen
        self.channel = channel
        self._room_tags = {}
        self.account = account
        self._channel_login = str(channel.get("slug") or channel.get("login") or "").lower()
        acc = account or {}
        token = self.client.auth_token if account else ""
        self._own_login = str(acc.get("username") or "").lower() if account else ""
        self._authed = bool(token and self._own_login)
        self._sent = []
        self._joined = False
        self._external_items = []
        self.statusChanged.emit("connecting", "")
        self._emit_emotes_sections()
        cid = str(channel.get("id") or channel.get("channel_id") or "")
        login = self._channel_login
        if cid or login:
            run_async(
                lambda: load_external_emotes("twitch", channel_id=cid, channel_login=login),
                on_done=lambda items, g=gen: self._on_external_emotes(items, g),
                on_error=lambda _m, _tb, g=gen: None,
            )

        stop_event = threading.Event()
        self._stop_event = stop_event

        def work() -> None:
            try:
                asyncio.run(self._chat_e_raids(gen, stop_event, token if self._authed else "", self._own_login, cid, login))
            except Exception:  # noqa: BLE001
                pass

        self._thread = threading.Thread(target=work, name="liveview-twitch-chat", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._gen += 1
        ev = self._stop_event
        self._stop_event = None
        if ev is not None:
            ev.set()
        loop = self._loop
        ws = self._ws
        if loop is not None and ws is not None:
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), loop)
            except Exception:  # noqa: BLE001
                pass
        self._thread = None
        self._loop = None
        self._ws = None
        self._authed = False
        self.channel = None

    def set_account(self, account: dict | None) -> None:
        super().set_account(account)
        self._authed = bool(account and self.client.auth_token and self._own_login)

    # -- emotes ------------------------------------------------------------------
    def _on_external_emotes(self, items, gen: int) -> None:
        if gen != self._gen:
            return
        self._external_items = list(items or [])
        self._emit_emotes_sections()

    def _emit_emotes_sections(self) -> None:
        # Emojis Unicode + emotes nativos do Twitch são renderizados por imagem na mensagem;
        # o seletor oferece os Unicode e os emotes externos (7TV/BTTV/FFZ) globais e do canal.
        from ..emotes import build_emote_sections, external_extras

        sections = build_emote_sections(
            [], [], include_unicode=True, extras=external_extras(self._external_items),
        )
        self.emotesReady.emit(sections)

    # -- raid enviada ------------------------------------------------------------
    async def _chat_e_raids(self, gen: int, stop_event: threading.Event, token: str, own_login: str,
                            cid: str, login: str) -> None:
        raids = asyncio.create_task(self._loop_raids(gen, stop_event, cid, login))
        try:
            await self._run(gen, stop_event, token, own_login)
        finally:
            raids.cancel()
            await asyncio.gather(raids, return_exceptions=True)

    async def _loop_raids(self, gen: int, stop_event: threading.Event, cid: str, login: str) -> None:
        """Escuta, sem conta, para onde o canal manda a raid. Se falhar, o chat segue normal."""
        import websockets

        espera = 5.0
        while not stop_event.is_set() and gen == self._gen:
            try:
                if not cid:
                    cid = str((await asyncio.to_thread(self.client.get_channel, login) or {}).get("id") or "")
                    if not cid:
                        return
                async with websockets.connect(HERMES_URL, ssl=tls_context(), origin="https://www.twitch.tv",
                                              close_timeout=2, max_size=2 ** 20) as ws:
                    await ws.send(json.dumps({
                        "type": "subscribe", "id": uuid.uuid4().hex[:21],
                        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                        "subscribe": {"id": uuid.uuid4().hex[:21], "type": "pubsub", "pubsub": {"topic": f"raid.{cid}"}}}))
                    while not stop_event.is_set() and gen == self._gen:
                        # o servidor manda "keepalive" a cada poucos segundos: silêncio longo é conexão morta
                        d = json.loads(await asyncio.wait_for(ws.recv(), timeout=IRC_SILENCIO_S))
                        tipo = d.get("type")
                        if tipo == "subscribeResponse":
                            if (d.get("subscribeResponse") or {}).get("result") != "ok":
                                return
                            self._ouve_raids, espera = True, 5.0
                        elif tipo == "reconnect":
                            break
                        elif tipo == "notification":
                            self._aviso_do_site(d, gen)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - sem este aviso o chat continua inteiro
                pass
            finally:
                if gen == self._gen:
                    self._ouve_raids = False
            await asyncio.sleep(espera)
            espera = min(300.0, espera * 2)

    def _aviso_do_site(self, d: dict, gen: int) -> None:
        try:
            dado = json.loads((d.get("notification") or {}).get("pubsub") or "{}")
        except (TypeError, ValueError):
            return
        raid = dado.get("raid") if isinstance(dado, dict) else None
        fase = {"raid_update_v2": "vai", "raid_go_v2": "foi", "raid_cancel_v2": "cancelada"}.get(
            dado.get("type") if isinstance(dado, dict) else "")
        if not isinstance(raid, dict) or not fase or gen != self._gen:
            return
        rid, destino = str(raid.get("id") or ""), str(raid.get("target_login") or "").lower()
        if self._raids.get(rid) == (fase, destino):      # durante a contagem o site repete o aviso a cada segundo
            return
        self._raids[rid] = (fase, destino)
        self._raid_enviada(rid, destino, str(raid.get("target_display_name") or destino), fase=fase)

    # -- loop IRC -------------------------------------------------------------------
    async def _run(self, gen: int, stop_event: threading.Event, token: str, own_login: str) -> None:
        import websockets

        self._loop = asyncio.get_running_loop()
        self._send_q = asyncio.Queue()
        backoff = 2.0
        first = True
        falhas = 0
        while not stop_event.is_set() and gen == self._gen:
            ws = None
            try:
                ws = await websockets.connect(IRC_URL, ssl=tls_context(), ping_interval=None, close_timeout=2, max_size=2 ** 20)
                self._ws = ws
                await ws.send("CAP REQ :twitch.tv/tags twitch.tv/commands twitch.tv/membership")
                if token:
                    await ws.send(f"PASS oauth:{token}")
                    await ws.send(f"NICK {own_login}")
                else:
                    await ws.send(f"NICK justinfan{random.randint(10000, 99999)}")
                await ws.send(f"JOIN #{self._channel_login}")
                writer = asyncio.create_task(self._writer_loop(ws, gen, token))
                self.statusChanged.emit("connected", "")
                if not first:
                    self.reconnected.emit()
                first = False
                falhas = 0
                backoff = 2.0
                ouviu, perguntou = time.monotonic(), False
                try:
                    while not stop_event.is_set() and gen == self._gen:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                        except asyncio.TimeoutError:
                            # depois de suspender o computador ou trocar de rede, a conexão morre sem avisar
                            calado = time.monotonic() - ouviu
                            if calado > IRC_SILENCIO_S + IRC_RESPOSTA_S:
                                raise ConnectionError("a conexão do chat parou de responder")
                            if calado > IRC_SILENCIO_S and not perguntou:
                                perguntou = True
                                await ws.send("PING :liveview")
                            continue
                        ouviu, perguntou = time.monotonic(), False
                        if isinstance(raw, bytes):
                            raw = raw.decode("utf-8", "replace")
                        for line in str(raw).split("\r\n"):
                            await self._handle_line(ws, line, gen, token)
                finally:
                    writer.cancel()
                    try:
                        await writer
                    except (asyncio.CancelledError, Exception):  # noqa: BLE001
                        pass
            except asyncio.CancelledError:
                break
            except Exception as exc:  # noqa: BLE001
                falhas += 1
                relatorio.registra_conexao("Chat da Twitch não conecta", exc, falhas)
            finally:
                self._ws = None
                if ws is not None:
                    try:
                        await ws.close()
                    except Exception:  # noqa: BLE001
                        pass
            if stop_event.is_set() or gen != self._gen:
                break
            self.statusChanged.emit("reconnecting", f"reconectando em {int(backoff)}s…")
            try:
                await asyncio.sleep(backoff)
            except asyncio.CancelledError:
                break
            backoff = min(20.0, backoff * 1.6)

    async def _writer_loop(self, ws, gen: int, token: str) -> None:
        """Envia PRIVMSGs autenticados respeitando ~1,6 s entre mensagens."""
        q = self._send_q
        if q is None:
            return
        while gen == self._gen:
            content, ref = await q.get()
            try:
                if self._authed and self._channel_login:
                    await ws.send(f"PRIVMSG #{self._channel_login} :{content}")
                    self._sent.append((content, ref))
                    if len(self._sent) > 50:
                        self._sent = self._sent[-50:]
                    self.sendSucceeded.emit(ref, "")
                else:
                    self.sendFailed.emit(ref, "Entre na sua conta Twitch para enviar mensagens.")
            except Exception as exc:  # noqa: BLE001
                self.sendFailed.emit(ref, f"Falha ao enviar para a Twitch: {exc}")
            await asyncio.sleep(1.6)

    async def _handle_line(self, ws, line: str, gen: int, token: str) -> None:
        parsed = parse_irc_line(line)
        if not parsed:
            return
        cmd = parsed["command"]
        tags = parsed["tags"]
        if cmd == "PING":
            try:
                await ws.send("PONG :tmi.twitch.tv")
            except Exception:  # noqa: BLE001
                pass
            return
        if cmd == "RECONNECT":
            try:
                await ws.close()
            except Exception:  # noqa: BLE001
                pass
            return
        if cmd == "PRIVMSG":
            if gen != self._gen:
                return
            msg = _twitch_message_from_line(parsed, self._channel_login)
            if msg is None:
                return
            # reconcilia mensagens próprias (eco) com o envio otimista
            if self._authed and self._own_login and (parsed.get("nick") or "").lower() == self._own_login:
                for i, (content, ref) in enumerate(self._sent):
                    if content == msg.get("content"):
                        self._sent.pop(i)
                        msg["ref"] = ref
                        break
            self._anota_autor(msg["id"], tags.get("user-id"))
            self.messageReceived.emit(msg)
            return
        if cmd == "USERNOTICE":
            if gen != self._gen:
                return
            msg_id = tags.get("msg-id") or ""
            sys_msg = (tags.get("system-msg") or "").strip()
            text = sys_msg
            if msg_id == "raid":
                text = texto_raid(tags.get("msg-param-displayName") or tags.get("display-name")
                                  or tags.get("msg-param-login") or tags.get("login") or "",
                                  tags.get("msg-param-viewerCount"))
            elif msg_id == "unraid":
                if self._ouve_raids:              # o aviso com o nome do destino já conta que foi cancelada
                    return
                text = "A raid foi cancelada."
            if not text:
                user = tags.get("display-name") or tags.get("login") or "Alguém"
                if msg_id in ("sub", "resub"):
                    text = f"⭐ {user} se inscreveu no canal!"
                elif msg_id in ("subgift", "submysterygift"):
                    text = f"🎁 {user} presenteou inscrições no canal!"
                elif msg_id == "announcement":
                    text = (parsed.get("trailing") or "").strip()
                elif msg_id == "bits":
                    text = f"💎 {user} enviou bits!"
                else:
                    text = f"✨ {user}: {msg_id}"
            tone = "accent"
            self.noticeReceived.emit(f"⭐ {text}" if not text.startswith(("⭐", "🎁", "📺", "✨", "💎")) and msg_id in ("sub", "resub") else text, tone)
            escrito = (parsed.get("trailing") or "").strip()
            if escrito and escrito != text:           # o que a pessoa escreveu junto da reinscrição
                msg = _twitch_message_from_line({**parsed, "nick": tags.get("login") or ""}, self._channel_login)
                if msg is not None:
                    self._anota_autor(msg["id"], tags.get("user-id"))
                    self.messageReceived.emit(msg)
            return
        if cmd == "CLEARCHAT":
            if gen != self._gen:
                return
            target = (parsed.get("trailing") or "").strip()
            if target:
                dur = tags.get("ban-duration")
                if dur:
                    try:
                        self.noticeReceived.emit(f"🔨 {target} levou timeout de {int(dur)}s.", "warn")
                    except ValueError:
                        self.noticeReceived.emit(f"🔨 {target} levou timeout.", "warn")
                else:
                    self.noticeReceived.emit(f"🔨 {target} foi banido do chat.", "warn")
                self._apaga_do_autor(tags.get("target-user-id"))
            else:
                self.chatCleared.emit()
            return
        if cmd == "CLEARMSG":
            if gen != self._gen:
                return
            target = tags.get("target-msg-id")
            if target:
                self.messageDeleted.emit(str(target))
            return
        if cmd == "NOTICE":
            text = (parsed.get("trailing") or "").strip()
            low = text.lower()
            if "login authentication failed" in low:
                self._authed = False
                self.noticeReceived.emit(
                    "A Twitch recusou a autenticação do chat (o token pode não ter permissão de chat). "
                    "Você continua vendo o chat, mas não poderá enviar mensagens.",
                    "error",
                )
                return
            if text and gen == self._gen:
                tone = "warn" if ("rate" in low or "slow" in low or "limit" in low or "banned" in low) else "muted"
                self.noticeReceived.emit(f"Twitch: {text}", tone)
            return
        if cmd == "ROOMSTATE":
            self._room_tags.update(tags)        # depois da entrada, a Twitch só manda a regra que mudou
            tags = self._room_tags
            modes: list[str] = []
            if tags.get("emote-only") == "1":
                modes.append("só emotes")
            if tags.get("subs-only") == "1":
                modes.append("só inscritos")
            fo = tags.get("followers-only")
            if fo is not None:
                try:
                    mins = int(fo)
                    if mins >= 0:
                        modes.append(f"só seguidores há {mins} min" if mins else "só seguidores")
                except ValueError:
                    pass
            if tags.get("slow") and tags.get("slow") != "0":
                modes.append(f"modo lento {tags.get('slow')}s")
            if self.channel is not None:
                self.channel["chat_modes"] = modes
                self._joined = True
                self.streamEvent.emit("modes", modes)
            return

    # -- envio ----------------------------------------------------------------------
    def send(self, content: str, message_ref: str) -> None:
        if not (self.account and self.client.auth_token):
            self.sendFailed.emit(message_ref, "Entre na sua conta Twitch para enviar mensagens.")
            return
        if not self._authed:
            self.sendFailed.emit(message_ref, "O chat autenticado ainda não está conectado. Aguarde alguns segundos e tente novamente.")
            return
        loop = self._loop
        q = self._send_q
        if loop is None or q is None or self._ws is None:
            self.sendFailed.emit(message_ref, "O chat da Twitch está desconectado.")
            return
        try:
            asyncio.run_coroutine_threadsafe(q.put((content, message_ref)), loop)
        except Exception as exc:  # noqa: BLE001
            self.sendFailed.emit(message_ref, f"Falha ao enfileirar a mensagem: {exc}")

    def pending_message(self, content: str, account: dict | None) -> dict:
        acc = account or {}
        name = str(acc.get("display_name") or acc.get("username") or "você")
        return {
            "id": None, "content": content, "type": "message", "platform": "twitch",
            "color": "#b794ff", "sender": {"username": acc.get("username") or "você", "display_name": name},
        }


# ---------------------------------------------------------------------------
# Adaptador da plataforma
# ---------------------------------------------------------------------------

class TwitchAdapter(PlatformAdapter):
    id = "twitch"
    name = "Twitch"
    color = ACCENT
    home_label = "Explorar"
    supports_multiview = True

    def __init__(self) -> None:
        super().__init__()
        self.client = TwitchClient()
        self._play_cache: dict[str, dict] = {}
        self.account = None
        self.load_saved_account()

    # ---- login / conta ----------------------------------------------------
    def login_spec(self) -> LoginSpec:
        return TwitchLoginSpec(self.client)

    def load_saved_account(self) -> dict | None:
        data = config.load_auth("twitch")
        token = str(data.get("auth_token") or "")
        if not token:
            self.account = None
            return None
        self.client.set_auth(token)
        login_name = data.get("username") or ""
        if login_name:
            self.account = {
                "id": str(data.get("id") or ""), "username": login_name, "slug": login_name,
                "display_name": data.get("display_name") or login_name, "avatar": data.get("avatar") or "",
            }
        else:
            self.account = None
        return self.account

    def validate_session(self) -> dict | None:
        token = self.client.auth_token
        if not token:
            return None
        user = self.client.current_user(token)
        with self._sessao_trava:
            if self.client.auth_token != token:
                return self.account              # saiu ou trocou de conta enquanto conferia
            if not user:
                return None
            self.account = user
            self._persist()
        return user

    def recover_session(self) -> bool:
        """Um pedido recusado não prova que a sessão acabou: só a própria Twitch diz isso."""
        return self.validate_session() is not None

    def esquece_links(self) -> None:
        self._play_cache.clear()

    def _persist(self) -> None:
        if not self.account or not self.client.auth_token:
            return
        try:
            config.save_auth("twitch", {
                "auth_token": self.client.auth_token, "username": self.account.get("username") or "",
                "display_name": self.account.get("display_name") or "", "id": self.account.get("id") or "",
                "avatar": self.account.get("avatar") or "",
            })
        except OSError:
            pass

    def apply_login(self, credentials: dict, account: dict) -> None:
        token = str(credentials.get("auth_token") or "").strip()
        with self._sessao_trava:
            self.client.set_auth(token)
            self.account = account
            self._persist()

    def logout(self) -> None:
        with self._sessao_trava:
            self.client.set_auth("")
            self.account = None
            config.clear_auth("twitch")
        self._play_cache.clear()

    def display_name(self) -> str:
        acc = self.account or {}
        return str(acc.get("display_name") or acc.get("username") or "Conta")

    def account_subtitle(self) -> str:
        acc = self.account or {}
        login_name = str(acc.get("username") or "")
        return f"Twitch · @{login_name}" if login_name else "Twitch conectado"

    # ---- descoberta / canais ------------------------------------------------
    def top_streams(self) -> list[dict]:
        return self.client.top_streams(24)

    def top_categories(self, cursor: str = "") -> dict:
        return self.client.top_categories(cursor=cursor)

    def search_categories(self, query: str) -> list[dict]:
        return self.client.search_categories(query)

    def category_streams(self, slug: str, **options) -> dict:
        return self.client.category_streams(slug, **options)

    def search(self, query: str) -> list[dict]:
        return self.client.search_channels(query)

    def get_channel(self, login: str) -> dict:
        return self.client.get_channel(login)

    def get_channel_videos(self, login: str) -> list[dict]:
        return self.client.get_channel_videos(login)

    def get_followed(self) -> list[dict]:
        return self.client.get_followed()

    def is_following(self, login: str) -> bool | None:
        return self.client.is_following(login)

    def follow(self, target_id: str) -> None:
        self.client.follow(target_id)

    def unfollow(self, target_id: str) -> None:
        self.client.unfollow(target_id)

    # ---- itens -> StreamRequest --------------------------------------------------
    def request_from_item(self, item: dict) -> StreamRequest:
        kind = str(item.get("kind") or "live")
        login_name = str(item.get("channel_slug") or item.get("login") or "")
        if kind == "live":
            chat = dict(item.get("chat") or {})
            if not chat.get("channel"):
                chat = {"channel": {
                    "slug": login_name, "login": login_name, "username": str(item.get("channel") or login_name),
                    "id": str(item.get("channel_id") or ""), "title": str(item.get("title") or ""),
                    "chat_modes": item.get("chat_modes") or [],
                }}
            return StreamRequest(
                platform="twitch", kind="live", id="", url=f"https://www.twitch.tv/{login_name}",
                title=str(item.get("title") or ""), channel=str(item.get("channel") or login_name),
                channel_slug=login_name, channel_id=str(item.get("channel_id") or ""),
                channel_url=f"https://www.twitch.tv/{login_name}", thumbnail=str(item.get("thumbnail") or ""),
                avatar=str(item.get("avatar") or ""), live=True, chat=chat,
                extra={**dict(item.get("extra") or {}), "viewers": item.get("viewers"),
                       "category": str(item.get("category") or "")},
            )
        if kind == "vod":
            return StreamRequest(
                platform="twitch", kind="vod", id=str(item.get("id") or ""),
                url=f"https://www.twitch.tv/videos/{item.get('id') or ''}",
                title=str(item.get("title") or "VOD"), channel=str(item.get("channel") or login_name),
                channel_slug=login_name, channel_id=str(item.get("channel_id") or ""),
                channel_url=f"https://www.twitch.tv/{login_name}", thumbnail=str(item.get("thumbnail") or ""),
                avatar=str(item.get("avatar") or ""), live=False,
                extra={"duration": item.get("duration") or item.get("length_seconds") or 0,
                       "viewers": item.get("viewers"), "category": str(item.get("category") or "")},
            )
        raise TwitchAPIError("Tipo de item não suportado na Twitch.")

    # ---- reprodução ----------------------------------------------------------------
    def _resolve_live_adblock(self, request: StreamRequest, login_name: str,
                              variant_id: str | None) -> PlaybackPlan | None:
        """Toca a live da Twitch pelo proxy local que remove anúncios (fallback: None → direto)."""
        try:
            from ..adblock import FIRST_SEGMENT_WAIT, get_proxy
            _, raw_variants = self.client.playback_master_pt(login_name, "popout")
            if not raw_variants:
                return None
            variants: list[Variant] = []
            chosen_idx = 0
            chosen_vid = ""
            for idx, v in enumerate(raw_variants):
                vid = f"q{idx}"
                variants.append(Variant(
                    id=vid, label=str(v.get("label") or "auto"), height=int(v.get("height") or 0),
                    fps=float(v.get("fps") or 0.0), bandwidth=int(v.get("bandwidth") or 0),
                    extra={"url": v.get("url") or "", "group": v.get("group") or "",
                           "resolution": v.get("resolution") or "", "audio_only": bool(v.get("audio_only"))},
                ))
                if variant_id and vid == variant_id:
                    chosen_idx = idx
                    chosen_vid = vid
            want = raw_variants[chosen_idx]
            if not want.get("url"):
                return None
            proxy = get_proxy()
            fetch_master = lambda login, ptype: self.client.playback_master_pt(login, ptype)[1]
            try:
                proxy_url, sess = proxy.open(login_name, want, fetch_master)
            except Exception:  # noqa: BLE001
                return None
            if not sess.wait_ready_for(min(FIRST_SEGMENT_WAIT, 25.0)):
                proxy.close(proxy_url)
                return None
            cleaned = lambda p=proxy, u=proxy_url: p.close(u)  # noqa: E731
            return PlaybackPlan(
                url=proxy_url, is_live=True,
                title=request.title or f"Live de {login_name}",
                variants=variants, selected_variant=chosen_vid, audio_tracks=[], selected_audio="",
                speed_supported=True, user_agent=UA, referrer="https://www.twitch.tv/", duration=0.0,
                extra={"adblock": True, "variant_url": str(want.get("url") or ""),
                       "adblock_session": sess},
                cleanup=[cleaned],
            )
        except Exception:  # noqa: BLE001
            return None

    def resolve(self, request: StreamRequest, *, variant_id: str | None = None,
                audio_id: str | None = None) -> PlaybackPlan:
        login_name = request.channel_slug
        is_live = request.kind == "live"
        if is_live and login_name and _adblock_enabled():
            plan = self._resolve_live_adblock(request, login_name, variant_id)
            if plan is not None:
                return plan
        cache_key = f"live:{login_name}" if is_live else f"vod:{request.id}"
        now = time.monotonic()
        cache = self._play_cache.get(cache_key)
        if cache is None or now - cache["ts"] > _PLAY_CACHE_TTL:
            if is_live:
                master, raw_variants = self.client.playback_master("live", login_name)
                if not raw_variants:
                    raise TwitchAPIError("Nenhuma qualidade disponível para esta live.")
            else:
                if not request.id:
                    raise TwitchAPIError("VOD sem identificação.")
                master, raw_variants = self.client.playback_master("vod", str(request.id))
                if not raw_variants:
                    raise TwitchAPIError("Nenhuma qualidade disponível para este VOD.")
            cache = {"master": master, "variants": raw_variants, "ts": now}
            self._play_cache[cache_key] = cache
        raw_variants = cache["variants"]
        master = cache["master"]
        variants: list[Variant] = []
        chosen_url = master
        selected = ""
        for idx, v in enumerate(raw_variants):
            vid = f"q{idx}"
            variants.append(Variant(
                id=vid, label=str(v.get("label") or "auto"), height=int(v.get("height") or 0),
                fps=float(v.get("fps") or 0.0), bandwidth=int(v.get("bandwidth") or 0),
                extra={"url": v.get("url") or "", "audio_only": bool(v.get("audio_only"))},
            ))
            if variant_id and vid == variant_id and v.get("url"):
                chosen_url = str(v["url"])
                selected = vid
        if variant_id and not selected:
            chosen_url = master
        duration = 0.0
        try:
            duration = float(request.extra.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0.0
        return PlaybackPlan(
            url=chosen_url, is_live=is_live, title=request.title or (f"Live de {login_name}" if is_live else "VOD"),
            variants=variants, selected_variant=selected, audio_tracks=[], selected_audio="",
            speed_supported=True, user_agent=UA, referrer="https://www.twitch.tv/", duration=duration,
        )

    # ---- chat / estado --------------------------------------------------------------
    def create_chat(self, request: StreamRequest) -> ChatAdapter | None:
        if request.kind != "live":
            return None
        if not request.channel_slug:
            return None
        return TwitchChatAdapter(self.client)

    def chat_label(self, request: StreamRequest) -> str:
        return f"TWITCH · {request.channel or request.channel_slug}"

    def is_live(self, request: StreamRequest) -> bool | None:
        if request.kind != "live" or not request.channel_slug:
            return None
        return self.client.stream_live_status(request.channel_slug)

    def live_stats(self, request: StreamRequest) -> dict:
        extra = request.extra if isinstance(request.extra, dict) else {}
        out = {
            "platform": "twitch", "platform_label": "Twitch", "channel": request.channel,
            "channel_slug": request.channel_slug, "channel_id": request.channel_id,
            "title": request.title, "category": extra.get("category") or "",
            "viewers": extra.get("viewers"), "started_at": "", "followers": None,
            "verified": False, "channel_created_at": "", "tags": [], "language": "",
            "protocol": "HLS (usher" + (" + proxy local sem anúncio" if _adblock_enabled() else "") + ")",
            "api": "Twitch GQL · PlaybackAccessToken (persisted query) + usher",
        }
        if not request.channel_slug:
            return out
        try:
            ch = self.client.get_channel(request.channel_slug)
        except Exception:  # noqa: BLE001
            return out
        live = ch.get("live") if isinstance(ch.get("live"), dict) else {}
        out.update({
            "channel": ch.get("username") or out["channel"],
            "channel_id": ch.get("channel_id") or ch.get("id") or out["channel_id"],
            "followers": ch.get("followers"),
            "verified": bool(ch.get("verified")),
            "channel_created_at": ch.get("created_at") or "",
            "title": live.get("title") or out["title"],
            "category": live.get("category") or out["category"],
            "viewers": live.get("viewers") if live.get("viewers") is not None else out["viewers"],
            "started_at": live.get("start_time") or "",
            "tags": list(live.get("tags") or []),
        })
        return out
