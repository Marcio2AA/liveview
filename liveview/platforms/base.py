"""Modelos e interfaces comuns às plataformas (Kick, Twitch, YouTube)."""

from __future__ import annotations

import threading
from collections import OrderedDict
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal


# ---------------------------------------------------------------------------
# Pedido de reprodução e plano devolvido pela plataforma
# ---------------------------------------------------------------------------

@dataclass
class StreamRequest:
    """Referência a algo que pode ser reproduzido e/ou ter chat."""

    platform: str                    # "kick" | "twitch" | "youtube"
    kind: str                        # "live" | "vod" | "video"
    id: str = ""                     # id do vídeo/VOD ("" quando é live sem id de vídeo)
    url: str = ""                    # URL canônica (página) do conteúdo
    title: str = ""
    channel: str = ""                # nome de exibição do canal
    channel_slug: str = ""           # slug / login / handle
    channel_id: str = ""
    channel_url: str = ""
    thumbnail: str = ""
    avatar: str = ""
    live: bool = False
    chat: dict = field(default_factory=dict)   # dados da plataforma para abrir o chat
    extra: dict = field(default_factory=dict)

    def key(self) -> str:
        return f"{self.platform}:{self.kind}:{self.id or self.channel_slug}"

    def share_url(self) -> str:
        """URL pública (página) do vídeo/live para copiar e compartilhar."""
        if self.url and self.url.startswith("http"):
            return self.url
        slug = self.channel_slug or ""
        if self.platform == "kick":
            if self.kind in ("vod", "video") and self.id and slug:
                return f"https://kick.com/{slug}?video={self.id}"
            if slug:
                return f"https://kick.com/{slug}"
        elif self.platform == "twitch":
            if self.kind in ("vod", "video") and self.id:
                return f"https://www.twitch.tv/videos/{self.id}"
            if slug:
                return f"https://www.twitch.tv/{slug}"
        elif self.platform == "youtube" and self.id:
            return f"https://www.youtube.com/watch?v={self.id}"
        return self.channel_url or ""

    def copy(self) -> "StreamRequest":
        return StreamRequest(
            platform=self.platform, kind=self.kind, id=self.id, url=self.url, title=self.title,
            channel=self.channel, channel_slug=self.channel_slug, channel_id=self.channel_id,
            channel_url=self.channel_url, thumbnail=self.thumbnail, avatar=self.avatar, live=self.live,
            chat=dict(self.chat), extra=dict(self.extra),
        )


@dataclass
class Variant:
    """Uma qualidade selecionável."""

    id: str
    label: str
    height: int = 0
    fps: float = 0.0
    bandwidth: int = 0
    extra: dict = field(default_factory=dict)


@dataclass
class AudioTrack:
    """Uma faixa de áudio selecionável (ex.: original + dublagens do YouTube)."""

    id: str
    label: str
    language: str = ""
    is_original: bool = False
    extra: dict = field(default_factory=dict)


@dataclass
class PlaybackPlan:
    """Resultado de `adapter.resolve(...)`: o que o mpv deve carregar e o que a UI oferece."""

    url: str
    audio_url: str = ""
    is_live: bool = True
    title: str = ""
    variants: list[Variant] = field(default_factory=list)
    selected_variant: str = ""
    audio_tracks: list[AudioTrack] = field(default_factory=list)
    selected_audio: str = ""
    speed_supported: bool = True
    user_agent: str = "Mozilla/5.0"
    referrer: str = ""
    headers: dict = field(default_factory=dict)
    duration: float = 0.0
    extra: dict = field(default_factory=dict)
    cleanup: list = field(default_factory=list)   # callbacks chamados ao fechar/substituir a tela


class AindaNaoComecou(Exception):
    """Live ou estreia agendada: não é falha, a tela espera pelo horário dela."""

    def __init__(self, inicio: float | None = None, *, estreia: bool = False, titulo: str = "", canal: str = "") -> None:
        super().__init__(f"Esta {'estreia' if estreia else 'live'} ainda não começou.")
        self.inicio = inicio              # epoch do horário marcado; None = o site não informou
        self.estreia = estreia
        self.titulo = titulo
        self.canal = canal


# ---------------------------------------------------------------------------
# Login (captura no navegador do sistema + validação)
# ---------------------------------------------------------------------------

@dataclass
class LoginCandidate:
    """Um login encontrado no navegador (ou uma conta, no caso do YouTube)."""

    key: str                                   # identidade para deduplicar
    label: str                                 # nome principal (conta ou navegador/perfil)
    sublabel: str = ""                         # detalhe (e-mail, canal, perfil)
    browser: str = ""
    profile: str = ""
    last_used: int = 0
    credentials: dict = field(default_factory=dict)
    avatar: str = ""                           # URL opcional de avatar (contas YouTube)


class LoginSpec:
    """Como o LiveView faz login em uma plataforma.

    O diálogo genérico (`auth.py`) monitora `candidates()` periodicamente,
    valida cada candidato novo com `validate(credentials)` (em thread de fundo) e
    lista as contas válidas; só entra quando o usuário clica em uma delas.
    """

    platform: str = ""
    platform_name: str = ""
    login_url: str = ""
    intro: str = ""
    steps_html: str = ""          # instruções específicas (opcional)
    accent: str = "#ff7a1a"
    choice_title: str = "Escolha a conta que deseja usar"
    choice_subtitle: str = ""
    logged_out_hint: str = ""
    site_label: str = ""          # nome exibido do site (padrão: login_url)

    def candidates(self) -> list[LoginCandidate]:  # pragma: no cover - implementado por plataforma
        raise NotImplementedError

    def validate(self, credentials: dict) -> dict | None:  # pragma: no cover
        raise NotImplementedError

    def expand(self, credentials: dict) -> list[tuple[dict, dict]]:
        """Valida `credentials` e devolve uma lista de pares (credentials_da_conta, account).

        Para a maioria das plataformas há no máximo uma conta por candidato; o
        YouTube sobrescreve para enumerar várias contas Google do mesmo perfil do
        navegador (cada uma com seu próprio `authuser`)."""
        account = self.validate(credentials)
        return [(credentials, account)] if isinstance(account, dict) and account else []

    def extras(self) -> dict:
        """Dados extras para a UI do diálogo (ex.: lista de dicas/observações)."""
        return {}


# ---------------------------------------------------------------------------
# Chat: contrato genérico usado pelo ChatPanel
# ---------------------------------------------------------------------------

def texto_raid(nome: str, espectadores=None) -> str:
    """Aviso de raid recebida, igual nas três plataformas."""
    try:
        n = int(espectadores or 0)
    except (TypeError, ValueError):
        n = 0
    com = "" if n < 1 else " com 1 espectador" if n == 1 else f" com {n} espectadores"
    return f"📺 {nome or 'Alguém'} trouxe uma raid{com}!"


class ChatAdapter(QObject):
    """Adaptador de chat de uma plataforma (uma instância por live/canal).

    O adaptador traduz tudo para mensagens normalizadas e emite os sinais abaixo;
    o `ChatPanel` cuida só da interface (histórico, scroll, compositor, envio em
    partes, reconciliação e emotes).
    """

    historyReady = Signal(list)          # mensagens normalizadas (mais antigas primeiro)
    messageReceived = Signal(dict)       # nova mensagem normalizada
    messageDeleted = Signal(str)         # id da mensagem removida
    chatCleared = Signal()
    pinnedChanged = Signal(object)       # mensagem fixada normalizada (ou None)
    noticeReceived = Signal(str, str)    # texto, tom ("muted"|"warn"|"accent"|"error")
    statusChanged = Signal(str, str)     # chave ("connected"|"connecting"|"reconnecting"|"offline"), detalhe
    reconnected = Signal()               # reconectou: recarregar histórico para preencher lacunas
    raidSent = Signal(dict)              # o canal mandou uma raid: id, destino, nome, texto, video, cancelada
    streamEvent = Signal(str, object)    # "live" | "offline" (eventos da plataforma)
    emotesReady = Signal(list)           # seções para o EmotesPanel (formato de emotes.py)
    sendSucceeded = Signal(str, str)     # message_ref, id do servidor ("" se não houver)
    sendFailed = Signal(str, str)        # message_ref, mensagem de erro
    chatEnded = Signal(str)              # motivo (ex.: "A live terminou")
    authInvalid = Signal(str)            # sessão inválida/expirada
    pollUpdated = Signal(dict)           # enquete criada/atualizada (modelo de liveview.polls + "event")
    voteFinished = Signal(str, int, bool, str)  # poll_id, índice, ok, erro

    platform = ""
    platform_name = ""
    supports_emotes = False
    supports_polls = False
    message_limits = (500, 2048)         # (máx. grafemas, máx. bytes UTF-8) por mensagem
    logged_out_hint = "Entre na sua conta para participar do chat."
    restricao = ""                       # quem pode escrever neste chat, no texto da plataforma ("" = todos)

    def __init__(self, *, auth: dict | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.auth = dict(auth or {})
        self.channel: dict | None = None
        self.account: dict | None = None
        self._de_quem: OrderedDict[str, str] = OrderedDict()     # mensagem -> autor

    def _anota_autor(self, mid, autor) -> None:
        if mid and autor:
            self._de_quem[str(mid)] = str(autor)
            while len(self._de_quem) > 1000:
                self._de_quem.popitem(last=False)

    def _apaga_do_autor(self, autor) -> None:
        """Banido ou silenciado: as mensagens da pessoa somem, como no site."""
        if not autor:
            return
        for mid in [m for m, a in self._de_quem.items() if a == str(autor)]:
            self._de_quem.pop(mid, None)
            self.messageDeleted.emit(mid)

    def _raid_enviada(self, rid: str, destino: str, nome: str, *, video: str = "", fase: str = "foi") -> None:
        """``fase``: "vai" (contagem no site), "foi" ou "cancelada". O mesmo ``rid`` substitui o aviso anterior."""
        nome = nome or destino
        if not (destino or video) or not nome:
            return
        texto = {"vai": f"📺 O canal vai fazer uma raid para {nome}.",
                 "cancelada": f"A raid para {nome} foi cancelada."}.get(fase, f"📺 O canal fez uma raid para {nome}.")
        self.raidSent.emit({"id": str(rid), "destino": destino, "nome": nome, "video": video,
                            "texto": texto, "cancelada": fase == "cancelada"})

    # ciclo de vida ---------------------------------------------------------
    def start(self, channel: dict, account: dict | None) -> None:  # pragma: no cover
        raise NotImplementedError

    def stop(self) -> None:  # pragma: no cover
        raise NotImplementedError

    def set_account(self, account: dict | None) -> None:
        self.account = account

    def send(self, content: str, message_ref: str) -> None:  # pragma: no cover
        raise NotImplementedError

    def vote(self, poll_id: str, choice_index: int) -> None:
        """Registra um voto em enquete (opcional; só plataformas com ``supports_polls``)."""
        self.voteFinished.emit(str(poll_id or ""), int(choice_index), False,
                               "Enquetes não são suportadas nesta plataforma.")

    def pending_message(self, content: str, account: dict | None) -> dict:
        """Mensagem otimista (ainda sem eco do servidor) para exibir no painel."""
        acc = account or {}
        msg = {
            "id": None,
            "content": content,
            "type": "message",
            "platform": self.platform,
            "sender": {
                "id": acc.get("id") or 0,
                "username": acc.get("username") or "você",
                "color": "#ff9a3c",
            },
        }
        return msg


# ---------------------------------------------------------------------------
# Adaptador de plataforma
# ---------------------------------------------------------------------------

class PlatformAdapter:
    """Interface de uma plataforma. Cada workspace tem a sua instância."""

    id: str = ""
    name: str = ""
    color: str = "#9146ff"          # cor de destaque da plataforma na UI
    home_label: str = "Explorar"
    supports_multiview: bool = True

    def __init__(self) -> None:
        self.account: dict | None = None
        # trocar de conta (interface) e conferir a sessão (segundo plano) nunca se misturam
        self._sessao_trava = threading.RLock()

    # ---- login / conta ----------------------------------------------------
    def login_spec(self) -> LoginSpec:  # pragma: no cover
        raise NotImplementedError

    def load_saved_account(self) -> dict | None:  # pragma: no cover
        raise NotImplementedError

    def apply_login(self, credentials: dict, account: dict) -> None:  # pragma: no cover
        raise NotImplementedError

    def logout(self) -> None:  # pragma: no cover
        raise NotImplementedError

    def validate_session(self) -> dict | None:
        """Valida a sessão salva (bloqueante). Retorna a conta ou None se expirou."""
        return self.account

    def recover_session(self) -> bool:
        """Tenta renovar a sessão salva sem deslogar o usuário. Retorna True se recuperou."""
        return False

    def esquece_links(self) -> None:
        """Recarregar pede um link novo: o guardado pode ser justamente o que falhou."""

    def display_name(self) -> str:
        acc = self.account or {}
        return str(acc.get("username") or acc.get("channel") or acc.get("slug") or "Conta")

    def account_subtitle(self) -> str:
        """Linha secundária exibida na caixa de conta da barra lateral."""
        return "Conta conectada"

    # ---- reprodução --------------------------------------------------------
    def request_from_item(self, item: dict) -> StreamRequest:  # pragma: no cover
        """Converte um item de cartão/linha (cards.py) em StreamRequest."""
        raise NotImplementedError

    def resolve(self, request: StreamRequest, *, variant_id: str | None = None,
                audio_id: str | None = None) -> PlaybackPlan:  # pragma: no cover
        """Resolve o que tocar (bloqueante; roda em thread de fundo)."""
        raise NotImplementedError

    # ---- chat ----------------------------------------------------------------
    def create_chat(self, request: StreamRequest) -> ChatAdapter | None:  # pragma: no cover
        """Cria um adaptador de chat (já configurado com o login atual) para a live."""
        raise NotImplementedError

    def chat_label(self, request: StreamRequest) -> str:
        """Rótulo curto da aba de chat (ex.: “TWITCH · canal”)."""
        return f"{self.name.upper()} · {request.channel or request.channel_slug}"

    # ---- estado ao vivo (opcional) -----------------------------------------
    def is_live(self, request: StreamRequest) -> bool | None:
        """True/False se a plataforma informa; None se não há como verificar."""
        return None

    def live_stats(self, request: StreamRequest) -> dict:
        """Metadados “nerds” da transmissão (espectadores, início, categoria, idioma…).

        Cada plataforma sobrescreve com os campos que a sua API oferece; roda em thread de fundo.
        """
        extra = request.extra if isinstance(request.extra, dict) else {}
        return {
            "platform": request.platform,
            "channel": request.channel or request.channel_slug,
            "title": request.title,
            "category": extra.get("category") or "",
            "viewers": extra.get("viewers"),
            "started_at": "",
            "api": "",
            "protocol": "",
        }
