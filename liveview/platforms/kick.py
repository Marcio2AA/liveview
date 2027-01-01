"""Plataforma Kick: API REST, reprodução HLS, chat via Centrifugo e login por cookie do navegador."""

from __future__ import annotations

import time
from datetime import datetime, timezone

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
from .. import browsers, config
from ..api import KickAPI, KickAPIError
from ..chat_utils import plain_content
from ..emote_providers import load_external_emotes
from ..emotes import external_sections, normalize_emote_sections
from ..realtime import ChatRealtime
from ..util import ellipsis
from ..workers import run_async

ACCENT = "#53fc18"
KICK_COLORS = ["#53fc18", "#00e701", "#ff8080", "#ff9a1f", "#6cb6ff", "#c792ea", "#ffd166", "#7bd88f"]
RAID_REPETIDA_S = 60.0    # a mesma raid chega em mais de um evento
_PLAY_CACHE_TTL = 240.0  # s (URLs assinadas do HLS)


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

class KickLoginSpec(LoginSpec):
    platform = "kick"
    platform_name = "Kick"
    login_url = "https://kick.com/login"
    accent = ACCENT
    intro = (
        "Entre na sua conta Kick pelo seu navegador de sempre (Firefox, Zen, Chrome, Brave…). "
        "O LiveView lê o cookie de sessão do Kick direto do perfil do navegador e mostra a "
        "conta para você escolher — sem usar navegador embutido (que a Kick bloqueia com “muitas tentativas”)."
    )
    logged_out_hint = "Entre na sua conta Kick para participar do chat."

    def __init__(self, api: KickAPI) -> None:
        self._api = api

    def candidates(self) -> list[LoginCandidate]:
        out: list[LoginCandidate] = []
        for c in browsers.find_kick_sessions():
            out.append(LoginCandidate(
                key=c.token,
                label=c.browser,
                sublabel=f"perfil {c.profile}" if c.profile else "sessão do kick.com",
                browser=c.browser,
                profile=c.profile,
                last_used=c.last_used,
                credentials={"session_token": c.token, "xsrf_token": c.xsrf},
            ))
        return out

    def validate(self, credentials: dict) -> dict | None:
        token = str(credentials.get("session_token") or "")
        xsrf = str(credentials.get("xsrf_token") or "") or None
        if not token:
            return None
        return self._api.get_me(token=token, xsrf=xsrf)


# ---------------------------------------------------------------------------
# Chat (Centrifugo + histórico + envio)
# ---------------------------------------------------------------------------

def _remetente(m: dict) -> dict:
    return m["sender"] if isinstance(m.get("sender"), dict) else {}


class KickChatAdapter(ChatAdapter):
    platform = "kick"
    platform_name = "Kick"
    supports_emotes = True
    message_limits = (500, 2048)
    logged_out_hint = "Entre na sua conta Kick para participar do chat."

    def __init__(self, api: KickAPI, *, parent: QObject | None = None) -> None:
        super().__init__(parent=parent)
        self.api = api
        self._rt: ChatRealtime | None = None
        self._rt_connected_once = False
        self._gen = 0
        self._raids: dict[str, float] = {}        # quem já teve a raid anunciada -> quando
        self._history_loaded = False
        self._channel: dict | None = None
        self._native_sections: list[dict] = []
        self._external_items: list = []

    # -- ciclo de vida -------------------------------------------------------
    def start(self, channel: dict, account: dict | None) -> None:
        self.stop()
        self._gen += 1
        gen = self._gen
        self.channel = channel
        self._channel = channel
        self.account = account
        self._rt_connected_once = False
        self._history_loaded = False
        slug = str(channel.get("slug") or "")
        chatroom_id = int(channel.get("chatroom_id") or 0)
        channel_id = int(channel.get("id") or 0)

        # emotes (nativos do Kick + externos 7TV/BTTV/FFZ)
        self._native_sections = []
        self._external_items = []
        if slug:
            run_async(
                lambda: self.api.get_emotes(slug),
                on_done=lambda raw, g=gen: self._on_emotes(raw, g),
                on_error=lambda _m, _tb, g=gen: self._on_emotes(None, g),
            )
        else:
            self._emit_emotes_sections()
        ext_id = str(channel.get("user_id") or channel.get("id") or "")
        if ext_id:
            run_async(
                lambda: load_external_emotes("kick", channel_id=ext_id),
                on_done=lambda items, g=gen: self._on_external_emotes(items, g),
                on_error=lambda _m, _tb, g=gen: self._on_external_emotes([], g),
            )

        # histórico
        if channel_id:
            self._load_history(channel_id, gen, initial=True)

        # tempo real
        if chatroom_id:
            rt = ChatRealtime(chatroom_id, channel_id or None, self)
            rt.publication.connect(self._on_publication)
            rt.status.connect(self._on_rt_status)
            rt.disconnected.connect(self._on_rt_disconnected)
            rt.connected.connect(self._on_rt_connected)
            self._rt = rt
            rt.start()
        else:
            self.statusChanged.emit("offline", "")

    def stop(self) -> None:
        self._gen += 1
        rt = self._rt
        self._rt = None
        if rt is not None:
            for sig in (rt.publication, rt.status, rt.disconnected, rt.connected):
                try:
                    sig.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            try:
                rt.stop()
            except Exception:  # noqa: BLE001
                pass
            try:
                rt.deleteLater()
            except Exception:  # noqa: BLE001
                pass
        self._channel = None
        self.channel = None

    # -- emotes / histórico ----------------------------------------------------
    def _on_emotes(self, raw, gen: int) -> None:
        if gen != self._gen:
            return
        sections: list[dict] = []
        if raw is not None:
            try:
                sections = normalize_emote_sections(raw)
            except Exception:  # noqa: BLE001
                sections = []
        self._native_sections = sections
        self._emit_emotes_sections()

    def _on_external_emotes(self, items, gen: int) -> None:
        if gen != self._gen:
            return
        self._external_items = list(items or [])
        self._emit_emotes_sections()

    def _emit_emotes_sections(self) -> None:
        sections = list(self._native_sections) + external_sections(self._external_items)
        self.emotesReady.emit(sections)

    def _load_history(self, channel_id: int, gen: int, *, initial: bool) -> None:
        run_async(
            lambda: self.api.get_chat_history(channel_id),
            on_done=lambda res, g=gen, init=initial: self._on_history(res, g, initial=init),
            on_error=lambda _m, _tb, g=gen, init=initial: self._on_history_error(g, initial=init),
        )

    def _on_history(self, res: dict, gen: int, *, initial: bool) -> None:
        if gen != self._gen or self._channel is None:
            return
        messages = res.get("messages") if isinstance(res, dict) else None
        if isinstance(messages, list):
            chrono = [m for m in reversed(messages) if isinstance(m, dict)]  # API: mais novo primeiro
            for m in chrono:
                m["platform"] = "kick"
                self._anota_autor(m.get("id"), _remetente(m).get("id"))
            self.historyReady.emit(chrono)
            if initial and not messages:
                pass
        pinned = res.get("pinned") if isinstance(res, dict) else None
        if initial:
            self.pinnedChanged.emit(self._pinned_message(pinned))
        self._history_loaded = True

    @staticmethod
    def _pinned_message(pinned) -> dict | None:
        """A Kick embrulha a mensagem fixada em ``message``, no histórico e em tempo real."""
        if not isinstance(pinned, dict) or not pinned:
            return None
        msg = pinned.get("message") if isinstance(pinned.get("message"), dict) else pinned
        if msg:
            msg.setdefault("platform", "kick")
        return msg or None

    def _on_history_error(self, gen: int, *, initial: bool) -> None:
        if gen != self._gen:
            return
        if initial:
            self.noticeReceived.emit(
                "Não foi possível carregar o histórico do chat. As novas mensagens aparecerão em tempo real.",
                "warn",
            )

    # -- status / reconexão ------------------------------------------------------
    def _on_rt_status(self, status: str) -> None:
        if status == "connected":
            self.statusChanged.emit("connected", "")
        elif status == "connecting":
            self.statusChanged.emit("connecting", "")
        elif status.startswith("reconnecting:"):
            try:
                secs = int(status.split(":", 1)[1])
            except ValueError:
                secs = 0
            self.statusChanged.emit("reconnecting", f"reconectando em {secs}s…" if secs else "reconectando…")
        else:
            self.statusChanged.emit("offline", "")

    def _on_rt_connected(self) -> None:
        self.statusChanged.emit("connected", "")
        if self._rt_connected_once and self._channel:
            cid = int(self._channel.get("id") or 0)
            if cid:
                self._load_history(cid, self._gen, initial=False)
        self._rt_connected_once = True

    def _on_rt_disconnected(self, _reason: str) -> None:
        if self._rt is None:
            self.statusChanged.emit("offline", "")

    # -- eventos em tempo real -----------------------------------------------------
    def _on_publication(self, _feed: str, event: str, payload) -> None:
        if not self._channel:
            return
        if not isinstance(payload, dict):
            payload = {}
        try:
            if event == "ChatMessageEvent":
                payload["platform"] = "kick"
                self._anota_autor(payload.get("id"), _remetente(payload).get("id"))
                self.messageReceived.emit(payload)
            elif event == "MessageDeletedEvent":
                message = payload.get("message") if isinstance(payload.get("message"), dict) else {}
                mid = message.get("id") if message else (payload.get("message_id") or payload.get("id"))
                if mid is not None:
                    self.messageDeleted.emit(str(mid))
            elif event == "ChatroomClearEvent":
                self.chatCleared.emit()
            elif event == "PinnedMessageCreatedEvent":
                msg = self._pinned_message(payload)
                if msg:
                    self.pinnedChanged.emit(msg)
            elif event == "PinnedMessageDeletedEvent":
                self.pinnedChanged.emit(None)
            elif event in ("UserBannedEvent", "UserUnbannedEvent"):
                self._notice_ban(payload, banned=(event == "UserBannedEvent"))
            elif event in ("SubscriptionEvent", "GiftedSubscriptionsEvent", "KicksGifted", "KicksGiftedEvent",
                           "RewardRedeemedEvent"):
                self._notice_fun(event, payload)
            elif event in ("StreamHostEvent", "StreamHostedEvent"):
                self._raid_recebida(payload)
            elif event == "ChatMoveToSupportedChannelEvent":
                self._raid_de_saida(payload)
            elif event == "StreamerIsLive":
                self.streamEvent.emit("live", payload)
            elif event == "StopStreamBroadcast":
                self.streamEvent.emit("offline", payload)
        except Exception:  # noqa: BLE001 - payload inesperado nunca derruba o chat
            pass

    def _notice_ban(self, payload: dict, *, banned: bool) -> None:
        user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
        username = user.get("username") or payload.get("username") or "Um usuário"
        if banned:
            self.noticeReceived.emit(f"{username} foi banido do chat.", "warn")
            self._apaga_do_autor(user.get("id") or payload.get("user_id"))
        else:
            self.noticeReceived.emit(f"{username} foi desbanido.", "muted")

    def _notice_fun(self, event: str, payload: dict) -> None:
        user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
        sender = payload.get("sender") if isinstance(payload.get("sender"), dict) else {}
        username = (user.get("username") or sender.get("username")
                    or payload.get("username") or payload.get("gifter_username") or "Alguém")
        if event == "SubscriptionEvent":
            months = payload.get("duration") or payload.get("months") or 1
            if isinstance(months, (int, float)):
                months_txt = f"{int(months)} meses" if months != 1 else "1 mês"
            else:
                months_txt = str(months)
            self.noticeReceived.emit(f"⭐ {username} se inscreveu no canal ({months_txt})!", "accent")
        elif event == "GiftedSubscriptionsEvent":
            gifted = payload.get("gifted_usernames") or []
            count = len(gifted) if isinstance(gifted, list) and gifted else (payload.get("quantity") or len(gifted) or 1)
            gifter = payload.get("gifter_username") or username
            names = ""
            if isinstance(gifted, list) and gifted:
                shown = ", ".join(str(x) for x in gifted[:5])
                names = f": {shown}" + ("…" if len(gifted) > 5 else "")
            self.noticeReceived.emit(f"🎁 {gifter} presenteou {count} inscrição(ões){names}", "accent")
        elif event in ("KicksGifted", "KicksGiftedEvent"):
            gift = payload.get("gift") if isinstance(payload.get("gift"), dict) else {}
            gift_name = gift.get("name") or payload.get("gift_name") or "um presente"
            count = payload.get("quantity") or 1
            text = payload.get("message") or ""
            extra = f" — {ellipsis(str(text), 80)}" if text else ""
            suffix = f" x{count}" if count and count != 1 else ""
            self.noticeReceived.emit(f"🎁 {username} enviou {gift_name}{suffix}{extra}", "accent")
        elif event == "RewardRedeemedEvent":
            reward = payload.get("reward") if isinstance(payload.get("reward"), dict) else {}
            title = reward.get("title") or payload.get("reward_title") or "uma recompensa"
            self.noticeReceived.emit(f"🏆 {username} resgatou a recompensa: {title}", "accent")

    def _raid_recebida(self, payload: dict) -> None:
        """A Kick chama raid de "host" e pode anunciar a mesma em dois eventos, com campos diferentes."""
        user = payload.get("user") if isinstance(payload.get("user"), dict) else {}
        msg = payload.get("message") if isinstance(payload.get("message"), dict) else {}
        nome = str(payload.get("host_username") or user.get("username") or payload.get("username") or "")
        agora = time.monotonic()
        self._raids = {k: t for k, t in self._raids.items() if agora - t < RAID_REPETIDA_S}
        if nome.lower() in self._raids:
            return
        self._raids[nome.lower()] = agora
        self.noticeReceived.emit(texto_raid(nome, payload.get("number_viewers") or msg.get("numberOfViewers")), "accent")
        recado = payload.get("optional_message") or msg.get("optionalMessage")
        if recado:
            self.noticeReceived.emit(f"{nome or 'Raid'}: {ellipsis(str(recado), 200)}", "accent")

    def _raid_de_saida(self, payload: dict) -> None:
        alvo = payload.get("hosted") if isinstance(payload.get("hosted"), dict) else {}
        slug = str(alvo.get("slug") or payload.get("slug") or "")
        self._raid_enviada(f"kick:{slug}", slug, str(alvo.get("username") or slug))

    # -- envio ---------------------------------------------------------------------
    def send(self, content: str, message_ref: str) -> None:
        if not self.api.token:
            self.sendFailed.emit(message_ref, "Entre na sua conta Kick para enviar mensagens.")
            return
        if self._channel is None:
            self.sendFailed.emit(message_ref, "O chat não está aberto.")
            return
        chatroom_id = int(self._channel.get("chatroom_id") or 0)
        channel_id = int(self._channel.get("id") or 0)
        gen = self._gen

        def work():
            return self.api.send_chat_message(content, chatroom_id, channel_id, message_ref)

        def done(resp) -> None:
            if gen != self._gen:
                return
            server_id = ""
            if isinstance(resp, dict):
                sid = resp.get("id")
                if sid is None and isinstance(resp.get("data"), dict):
                    sid = resp["data"].get("id")
                if sid is None and isinstance(resp.get("message"), dict):
                    sid = resp["message"].get("id")
                if sid is not None:
                    server_id = str(sid)
            self.sendSucceeded.emit(message_ref, server_id)

        def fail(message: str, _tb: str) -> None:
            if gen != self._gen:
                return
            self.sendFailed.emit(message_ref, message or "Falha ao enviar a mensagem.")

        run_async(work, on_done=done, on_error=fail)

    def pending_message(self, content: str, account: dict | None) -> dict:
        acc = account or {}
        return {
            "id": None,
            "content": content,
            "type": "message",
            "platform": "kick",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "sender": {
                "id": acc.get("id") or 0,
                "username": acc.get("username") or "você",
                "slug": acc.get("slug") or "",
                "identity": {"color": ACCENT, "badges": [], "badges_v2": []},
            },
        }


# ---------------------------------------------------------------------------
# Adaptador da plataforma
# ---------------------------------------------------------------------------

class KickAdapter(PlatformAdapter):
    id = "kick"
    name = "Kick"
    color = ACCENT
    home_label = "Explorar"
    supports_multiview = True

    def __init__(self) -> None:
        super().__init__()
        self.api = KickAPI()
        self._play_cache: dict[str, dict] = {}
        self.account = None
        self.load_saved_account()

    # ---- login / conta ----------------------------------------------------
    def login_spec(self) -> LoginSpec:
        return KickLoginSpec(self.api)

    def load_saved_account(self) -> dict | None:
        data = config.load_auth("kick")
        token = str(data.get("session_token") or "")
        if not token:
            self.account = None
            return None
        self.api.set_auth(token, str(data.get("xsrf_token") or "") or None)
        username = data.get("username") or ""
        if username:
            self.account = {
                "id": data.get("id") or 0,
                "username": username,
                "slug": username.lower(),
                "avatar": data.get("avatar") or "",
            }
        else:
            self.account = None
        return self.account

    def validate_session(self) -> dict | None:
        """Valida o token salvo (bloqueante). Retorna a conta ou None se expirou."""
        token = self.api.token
        if not token:
            return None
        user = self.api.get_me(token=token, xsrf=self.api.xsrf)
        with self._sessao_trava:
            if self.api.token != token:
                return self.account              # saiu ou trocou de conta enquanto conferia
            if not user:
                return None
            self.account = user
            self._persist()
        return user

    def recover_session(self) -> bool:
        """Um pedido recusado não prova que a sessão acabou: só a consulta da conta diz isso."""
        return self.validate_session() is not None

    def esquece_links(self) -> None:
        self._play_cache.clear()

    def _persist(self) -> None:
        if not self.account or not self.api.token:
            return
        try:
            config.save_auth("kick", {
                "session_token": self.api.token,
                "xsrf_token": self.api.xsrf or "",
                "username": self.account.get("username") or "",
                "id": self.account.get("id") or 0,
                "avatar": self.account.get("avatar") or "",
            })
        except OSError:
            pass

    def apply_login(self, credentials: dict, account: dict) -> None:
        token = str(credentials.get("session_token") or "")
        xsrf = str(credentials.get("xsrf_token") or "") or None
        with self._sessao_trava:
            self.api.set_auth(token, xsrf)
            self.account = account
            self._persist()

    def logout(self) -> None:
        with self._sessao_trava:
            self.api.set_auth(None)
            self.account = None
            config.clear_auth("kick")
        self._play_cache.clear()

    def display_name(self) -> str:
        acc = self.account or {}
        return str(acc.get("username") or acc.get("slug") or "Conta")

    # ---- descoberta / canais (para as páginas) --------------------------------
    def get_featured(self, language: str = "pt") -> list[dict]:
        return self.api.get_featured(language)

    def get_top_streams(self, language: str = "pt", cursor: str = "") -> dict:
        return self.api.get_top_streams(language, cursor=cursor)

    def get_categories(self, cursor: str = "") -> dict:
        return self.api.get_categories(cursor)

    def search_categories(self, query: str) -> list[dict]:
        return self.api.search_categories(query)

    def get_category_streams(self, category_id: int, **options) -> dict:
        return self.api.get_category_streams(category_id, **options)

    def search(self, query: str) -> list[dict]:
        return self.api.search_channels(query)

    def get_channel(self, slug: str) -> dict:
        return self.api.get_channel(slug)

    def get_channel_videos(self, slug: str, channel_id: int | None = None) -> list[dict]:
        return self.api.get_channel_videos(slug, channel_id)

    def get_followed(self) -> list[dict]:
        return self.api.get_followed()

    def is_following(self, slug: str) -> bool | None:
        return self.api.is_following(slug)

    def follow(self, slug: str) -> None:
        self.api.follow(slug)

    def unfollow(self, slug: str) -> None:
        self.api.unfollow(slug)

    # ---- pedidos de stream -------------------------------------------------------
    def request_from_item(self, item: dict) -> StreamRequest:
        kind = str(item.get("kind") or "live")
        slug = str(item.get("channel_slug") or "")
        if kind == "live":
            return StreamRequest(
                platform="kick", kind="live", id="", url=f"https://kick.com/{slug}",
                title=str(item.get("title") or ""), channel=str(item.get("channel") or slug),
                channel_slug=slug, channel_id=str(item.get("channel_id") or ""),
                channel_url=f"https://kick.com/{slug}", thumbnail=str(item.get("thumbnail") or ""),
                avatar=str(item.get("avatar") or ""), live=True,
                chat=dict(item.get("chat") or {}),
                extra={**dict(item.get("extra") or {}), "viewers": item.get("viewers"),
                       "category": str(item.get("category") or "")},
            )
        if kind == "vod":
            return StreamRequest(
                platform="kick", kind="vod", id=str(item.get("id") or ""),
                url=f"https://kick.com/{slug}?video={item.get('id') or ''}",
                title=str(item.get("title") or "VOD"), channel=str(item.get("channel") or slug),
                channel_slug=slug, channel_id=str(item.get("channel_id") or ""),
                channel_url=f"https://kick.com/{slug}", thumbnail=str(item.get("thumbnail") or ""),
                avatar=str(item.get("avatar") or ""), live=False,
                extra={"duration_ms": item.get("duration_ms") or 0, "viewers": item.get("viewers"),
                       "category": str(item.get("category") or "")},
            )
        raise KickAPIError("Tipo de item não suportado no Kick.")

    @staticmethod
    def live_request_from_card(item: dict) -> StreamRequest:
        slug = str(item.get("slug") or "")
        return StreamRequest(
            platform="kick", kind="live", id="", url=f"https://kick.com/{slug}",
            title=str(item.get("title") or item.get("session_title") or item.get("category") or ""),
            channel=str(item.get("username") or slug), channel_slug=slug,
            channel_id=str(item.get("channel_id") or ""), channel_url=f"https://kick.com/{slug}",
            thumbnail=str(item.get("thumbnail") or ""), avatar=str(item.get("avatar") or ""),
            live=True, chat={},
        )

    @staticmethod
    def live_request_from_channel(channel: dict) -> StreamRequest:
        slug = str(channel.get("slug") or "")
        live = channel.get("live") or {}
        return StreamRequest(
            platform="kick", kind="live", id="", url=f"https://kick.com/{slug}",
            title=str(live.get("title") or ""), channel=str(channel.get("username") or slug),
            channel_slug=slug, channel_id=str(channel.get("id") or ""),
            channel_url=f"https://kick.com/{slug}", thumbnail=str(channel.get("banner") or ""),
            avatar=str(channel.get("avatar") or ""), live=True,
            chat={"channel": channel},
            extra={"playback_url": channel.get("playback_url") or ""},
        )

    @staticmethod
    def vod_request_from_vod(channel: dict, vod: dict) -> StreamRequest:
        slug = str(channel.get("slug") or "")
        return StreamRequest(
            platform="kick", kind="vod", id=str(vod.get("uuid") or ""),
            url=f"https://kick.com/{slug}?video={vod.get('uuid')}",
            title=str(vod.get("title") or "VOD"), channel=str(channel.get("username") or slug),
            channel_slug=slug, channel_id=str(channel.get("id") or ""),
            channel_url=f"https://kick.com/{slug}", thumbnail=str(vod.get("thumbnail") or ""),
            avatar=str(channel.get("avatar") or ""), live=False,
            extra={"duration_ms": vod.get("duration_ms") or 0},
        )

    # ---- resolução de reprodução ---------------------------------------------------
    def _cached_playlist(self, key: str, fetch_master) -> tuple[str, list[dict]]:
        now = time.monotonic()
        cache = self._play_cache.get(key)
        if cache and now - cache["ts"] < _PLAY_CACHE_TTL and cache.get("master"):
            return cache["master"], cache["variants"]
        if cache and now - cache["ts"] < _PLAY_CACHE_TTL:
            # master ainda válido, variantes já lidas
            return cache["master"], cache["variants"]
        master = fetch_master()
        variants = self.api.get_variants(master)
        self._play_cache[key] = {"master": master, "variants": variants, "ts": now}
        return master, variants

    def _plan_from_master(self, *, master: str, raw_variants: list[dict], variant_id: str | None,
                          is_live: bool, title: str, duration: float = 0.0) -> PlaybackPlan:
        variants: list[Variant] = []
        chosen_url = master
        selected = ""
        for idx, v in enumerate(raw_variants or []):
            vid = f"q{idx}"
            label = str(v.get("label") or (f"{v.get('height')}p" if v.get("height") else "auto"))
            # desempata rótulos repetidos (ex.: mesma resolução com bitrates diferentes)
            if any(x.label == label for x in variants):
                label = f"{label} ({round((v.get('bandwidth') or 0) / 1_000_000, 1)} Mbps)"
            variants.append(Variant(
                id=vid, label=label, height=int(v.get("height") or 0), fps=float(v.get("fps") or 0.0),
                bandwidth=int(v.get("bandwidth") or 0), extra={"url": v.get("url") or ""},
            ))
            if variant_id and vid == variant_id and v.get("url"):
                chosen_url = str(v["url"])
                selected = vid
        if variant_id and not selected:
            # qualidade pedida não existe mais (master renovado): cai para Auto
            chosen_url = master
        return PlaybackPlan(
            url=chosen_url, is_live=is_live, title=title, variants=variants,
            selected_variant=selected, audio_tracks=[], selected_audio="",
            speed_supported=True, user_agent="Mozilla/5.0", referrer="https://kick.com/",
            duration=duration,
        )

    def resolve(self, request: StreamRequest, *, variant_id: str | None = None,
                audio_id: str | None = None) -> PlaybackPlan:
        slug = request.channel_slug or ""
        if request.kind == "live":
            channel = request.chat.get("channel") if isinstance(request.chat, dict) else None
            if not isinstance(channel, dict):
                # completo: pega dados do canal (chat + título + confirmação de que está ao vivo)
                channel = self.api.get_channel(slug)
                if not channel.get("is_live"):
                    raise KickAPIError(f"{channel.get('username') or slug} está offline no momento.")
                request.chat["channel"] = channel
                if not request.title:
                    request.title = str((channel.get("live") or {}).get("title") or "")
                if not request.channel:
                    request.channel = str(channel.get("username") or slug)
                if channel.get("playback_url"):
                    request.extra["playback_url"] = channel.get("playback_url") or ""
            fallback = str(request.extra.get("playback_url") or channel.get("playback_url") or "")

            def fetch_master() -> str:
                return self.api.get_live_playback(slug, fallback)

            master, raw_variants = self._cached_playlist(f"live:{slug}", fetch_master)
            title = request.title or str((channel.get("live") or {}).get("title") or f"Live de {request.channel or slug}")
            return self._plan_from_master(
                master=master, raw_variants=raw_variants, variant_id=variant_id,
                is_live=True, title=title,
            )

        if request.kind == "vod":
            uuid = request.id
            if not uuid:
                raise KickAPIError("VOD sem identificação.")

            def fetch_master() -> str:
                return self.api.get_vod_playback(uuid)

            master, raw_variants = self._cached_playlist(f"vod:{uuid}", fetch_master)
            duration = 0.0
            try:
                duration = float(request.extra.get("duration_ms") or 0) / 1000.0
            except (TypeError, ValueError):
                duration = 0.0
            return self._plan_from_master(
                master=master, raw_variants=raw_variants, variant_id=variant_id,
                is_live=False, title=request.title or "VOD", duration=duration,
            )

        raise KickAPIError("Tipo de conteúdo não suportado no Kick.")

    # ---- chat / estado ------------------------------------------------------------
    def create_chat(self, request: StreamRequest) -> ChatAdapter | None:
        if request.kind != "live":
            return None
        channel = request.chat.get("channel") if isinstance(request.chat, dict) else None
        if not isinstance(channel, dict) or not (channel.get("chatroom_id") or channel.get("id")):
            return None
        return KickChatAdapter(self.api)

    def chat_label(self, request: StreamRequest) -> str:
        return f"KICK · {request.channel or request.channel_slug}"

    def is_live(self, request: StreamRequest) -> bool | None:
        if request.kind != "live" or not request.channel_slug:
            return None
        try:
            ch = self.api.get_channel(request.channel_slug)
        except Exception:  # noqa: BLE001
            return None
        if ch.get("is_live") and isinstance(request.chat, dict):
            request.chat["channel"] = ch
        return bool(ch.get("is_live"))

    def live_stats(self, request: StreamRequest) -> dict:
        extra = request.extra if isinstance(request.extra, dict) else {}
        out = {
            "platform": "kick", "platform_label": "Kick", "channel": request.channel,
            "channel_slug": request.channel_slug, "channel_id": request.channel_id,
            "title": request.title, "category": extra.get("category") or "",
            "viewers": extra.get("viewers"), "started_at": "", "language": "", "tags": [],
            "followers": None, "is_mature": False, "verified": False,
            "protocol": "HLS", "api": "Kick API v2 · /api/v2/channels/{slug}",
        }
        if not request.channel_slug:
            return out
        try:
            ch = self.api.get_channel(request.channel_slug)
        except Exception:  # noqa: BLE001
            return out
        live = ch.get("live") if isinstance(ch.get("live"), dict) else {}
        out.update({
            "channel": ch.get("username") or out["channel"],
            "channel_id": ch.get("id") or out["channel_id"],
            "followers": ch.get("followers"),
            "verified": bool(ch.get("verified")),
            "title": live.get("title") or out["title"],
            "category": live.get("category") or out["category"],
            "viewers": live.get("viewers") if live.get("viewers") is not None else out["viewers"],
            "started_at": live.get("start_time") or "",
            "language": live.get("language") or "",
            "tags": list(live.get("tags") or []),
            "is_mature": bool(live.get("is_mature")),
        })
        return out
