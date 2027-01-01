"""Converte os dados das plataformas nos cartões que a página desenha."""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .. import workspace_kick as wk
from .. import workspace_twitch as wt
from ..category_page import fold_text
from ..util import format_clock, format_count, format_datetime_pt, format_duration
from ..workspace_youtube import _yt_item
from ..platforms.ytmusic import ler_link as link_do_music
from . import youtube as yt
from .seguir import segue

YT_LINK = re.compile(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:\S*&)?v=|shorts/|live/|embed/|v/))([A-Za-z0-9_-]{11})(?![A-Za-z0-9_-])")
YT_CANAL = re.compile(r"youtube\.com/(?:channel/(UC[\w-]{22})|(@[^/?#\s]+|(?:c|user)/[^/?#\s]+))", re.I)
TWITCH_VIDEO = re.compile(r"twitch\.tv/(?:videos|\w+/v(?:ideo)?)/(\d+)", re.I)
KICK_VIDEO = re.compile(r"kick\.com/([\w-]+)(?:/videos/|/?\?(?:\S*&)?video=)([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", re.I)
CANAL_LINK = re.compile(r"(?<![\w.-])(?:https?://)?(?:www\.|m\.)?(kick\.com|twitch\.tv)/([A-Za-z0-9_-]+)", re.I)
ID_VIDEO = re.compile(r"[A-Za-z0-9_-]{11}")
RESERVADOS = {"videos", "video", "directory", "browse", "categories", "search", "following", "category"}


class Registro:
    """Guarda o item completo aqui; a interface só recebe a chave e o que ela desenha."""

    LIMITE = 4000

    def __init__(self) -> None:
        self._itens: dict[str, dict] = {}
        self._trava = threading.Lock()

    def pega(self, chave: str) -> dict | None:
        return self._itens.get(str(chave))

    def cartao(self, item: dict) -> dict:
        plat, tipo = item["platform"], item.get("kind") or "live"
        ref = str(item.get("channel_slug") or item.get("channel_id") or "")
        ident = str(item.get("id") or "")
        chave = f"{plat}:{tipo}:{ident or ref}"
        with self._trava:
            self._itens.pop(chave, None)
            self._itens[chave] = item
            while len(self._itens) > self.LIMITE:
                self._itens.pop(next(iter(self._itens)))
        vivo = bool(item.get("live"))
        n = item.get("viewers")
        if plat == "youtube":
            publico = str(item.get("category") or "")
        elif n:
            publico = f"{format_count(n)} {'assistindo' if vivo else 'visualizações'}"
        else:
            publico = ""
        dur = str(item.get("duration_text") or "")
        if not dur and item.get("duration"):
            dur = format_duration(item["duration"])
        mini = str(item.get("thumbnail") or "")
        if plat == "twitch" and vivo and mini:
            # a capa da Twitch tem endereço fixo: muda a cada 5 min para não ficar velha no cache
            mini += ("&" if "?" in mini else "?") + f"t={int(time.time() // 300)}"
        return {
            "chave": chave, "id": ident if plat == "youtube" else "", "plataforma": plat, "tipo": tipo, "aovivo": vivo,
            "titulo": str(item.get("title") or ""), "canal": str(item.get("channel") or ref), "ref": ref,
            "avatar": str(item.get("avatar") or ""), "miniatura": mini,
            "publico": publico, "numero": format_count(n) if n else "",
            "categoria": "" if plat == "youtube" else str(item.get("category") or ""),
            "duracao": dur, "publicado": str(item.get("published") or ""),
            "tocavel": vivo or bool(ident), "verificado": bool(item.get("verified")),
        }


# (valor da API, rótulo); as mesmas ordens da interface atual
ORDENS = {
    "kick": (("viewer_count_desc", "Mais espectadores"), ("featured", "Recomendadas")),
    "twitch": (("VIEWER_COUNT", "Mais espectadores"), ("VIEWER_COUNT_ASC", "Menos espectadores"), ("RECENT", "Mais recentes")),
}


def categorias(ad, cursor: str = "", termo: str = "") -> dict:
    if termo:
        pagina = {"items": ad.search_categories(termo), "cursor": ""}
    else:
        pagina = ad.get_categories(cursor) if ad.id == "kick" else ad.top_categories(cursor=cursor)
    return {"cursor": pagina["cursor"], "itens": [
        {"chave": str(c["slug"]), "id": c.get("id") or 0, "slug": str(c["slug"]), "nome": str(c.get("name") or c["slug"]),
         "capa": str(c.get("box_art") or ""),
         "publico": f"{format_count(c['viewers'])} assistindo" if c.get("viewers") else ""}
        for c in pagina["items"] if c.get("slug")]}


def lives_da_categoria(ad, reg: Registro, cat: dict, cursor: str, limite: int, idioma: str, ordem: str) -> dict:
    opcoes = {"cursor": cursor, "limit": limite, "language": idioma, "sort": ordem}
    if ad.id == "kick":
        pagina, conv = ad.get_category_streams(cat.get("id") or 0, **opcoes), wk.live_item_from_featured
    else:
        pagina, conv = ad.category_streams(str(cat.get("slug") or ""), **opcoes), wt.live_item_from_stream
    saida = []
    for item in map(conv, pagina["items"]):
        if not item["channel_slug"]:
            continue
        # a página procura neste texto, sem acentos e em minúsculas: canal, título e tags
        texto = " ".join([item["channel"], item["channel_slug"], item["title"], *map(str, item.get("tags") or [])])
        saida.append({**reg.cartao(item), "texto": fold_text(texto)})
    return {"itens": saida, "cursor": pagina["cursor"]}


def vitrine(ad, reg: Registro, idioma: str = "pt", cursor: str = "") -> dict:
    """Uma página do Em alta ou do Início (`cursor` vazio = a primeira)."""
    if ad.id == "kick":
        pagina = ad.get_top_streams(idioma, cursor)
        if not pagina["items"] and not cursor:
            pagina = {"items": ad.get_featured(idioma), "cursor": ""}        # sem lives no idioma, traz as de outro
        itens = [wk.live_item_from_featured(i) for i in pagina["items"] if i.get("slug")]
        return {"titulo": "Ao vivo na Kick", "itens": [reg.cartao(i) for i in itens], "cursor": pagina["cursor"]}
    if ad.id == "twitch":
        pagina = ad.top_streams(cursor)
        return {"titulo": "Ao vivo na Twitch", "itens": [reg.cartao(wt.live_item_from_stream(i)) for i in pagina["items"]],
                "cursor": pagina["cursor"]}
    if ad.account:
        return yt.assunto(ad, reg, cursor) if cursor else yt.inicio(ad, reg)
    pagina = ad.search_more(cursor) if cursor else ad.search_live("ao vivo")
    return {"titulo": "Ao vivo no YouTube", "itens": [reg.cartao(i) for i in yt.itens_de(pagina.get("videos"))],
            "cursor": str(pagina.get("cursor") or ""), "aviso": "Entre na sua conta do YouTube para ver as suas recomendações."}


def buscar(ad, reg: Registro, termo: str, so_vivo: bool = False) -> dict:
    if ad.id == "youtube":
        res = (ad.search_live if so_vivo else ad.search)(termo) or {}
        canais = [{"plataforma": "youtube", "ref": str(c.get("channel_id") or ""), "canal": str(c.get("title") or ""),
                   "avatar": str(c.get("avatar") or ""), "aovivo": False, "chave": "",
                   "detalhe": " · ".join(str(x) for x in (c.get("subscriber_text"), c.get("video_count_text")) if x)}
                  for c in (res.get("channels") or [])[:6] if c.get("channel_id")]
        return {"canais": canais, "itens": [reg.cartao(i) for i in yt.itens_de(res.get("videos"))[:40]]}
    canais = []
    for c in ad.search(termo)[:60]:
        ref = str(c.get("slug") or c.get("login") or "")
        if not ref:
            continue
        item = {"kind": "live", "platform": ad.id, "id": "", "title": "", "channel": str(c.get("username") or c.get("display_name") or ref),
                "channel_slug": ref, "channel_id": c.get("channel_id") or "", "avatar": str(c.get("avatar") or ""),
                "live": bool(c.get("is_live")), "viewers": c.get("viewers"), "category": str(c.get("category") or "")}
        cartao = reg.cartao(item)
        cartao["detalhe"] = f"{format_count(c.get('followers'))} seguidores"
        canais.append(cartao)
    alvo = termo.strip().lower()             # o canal com o nome exato vem primeiro, mesmo offline
    canais.sort(key=lambda c: (alvo not in (c["ref"].lower(), c["canal"].lower()), not c["aovivo"]))
    return {"canais": canais, "itens": []}


def canal(ad, reg: Registro, ref: str) -> dict:
    if ad.id == "youtube":
        cid = ref if ref.startswith("UC") else ad.resolve_channel(ref)
        with ThreadPoolExecutor(1) as outra:
            ao_vivo = outra.submit(lambda: _tenta(lambda: ad.get_channel(cid, "live").get("items")) or [])
            ch = ad.get_channel(cid)
        nome = str(ch.get("title") or ch.get("name") or ch.get("channel") or "")
        avatar = str(ch.get("avatar") or "")
        itens = []
        vistos = set()
        for v in [*(i for i in ao_vivo.result() if i.get("live")), *(ch.get("items") or [])]:
            if v.get("video_id") in vistos:
                continue
            vistos.add(v.get("video_id"))
            v = dict(v)
            v["channel"] = v.get("channel") or nome
            v["channel_id"] = v.get("channel_id") or cid
            v["avatar"] = v.get("avatar") or avatar
            itens.append(v)
        lista = yt.itens_de(itens)
        nome = nome or (lista[0]["channel"] if lista else ref)
        vivos = [i for i in lista if i["live"]]
        if ad.account and lista and ad.cached_subscribed(cid) is None:
            _tenta(lambda: ad.video_details((vivos or lista)[0]["id"]))     # a inscrição vem nos detalhes de um vídeo
        arroba, inscritos = str(ch.get("handle") or ""), str(ch.get("subscriber_text") or "")
        linhas = [f"ID do canal: {cid}", f"Link: https://www.youtube.com/{arroba}" if arroba else "", f"Inscritos: {inscritos}" if inscritos else ""]
        da_aba = [{**i, "channel": i.get("channel") or nome, "channel_id": i.get("channel_id") or cid, "avatar": i.get("avatar") or avatar}
                  for i in ao_vivo.result()]
        return {"plataforma": "youtube", "ref": cid, "nome": nome, "avatar": avatar,
                "capa": str(ch.get("banner") or ""), "sobre": str(ch.get("description") or ""),
                "linhas": [t for t in linhas if t], "redes": [], "vivos": [reg.cartao(i) for i in yt.itens_de(da_aba)[:30]],
                "detalhe": " · ".join(t for t in (arroba, inscritos) if t), "seguindo": ad.cached_subscribed(cid) if ad.account else None,
                "aovivo": reg.cartao(vivos[0]) if vivos else None,
                "itens": [reg.cartao(i) for i in lista if not i["live"]][:40]}
    ch = ad.get_channel(ref)
    modulo = wk if ad.id == "kick" else wt
    if ad.id == "kick":
        brutos = _tenta(lambda: ad.get_channel_videos(ref, ch.get("id")), None)
        videos = [wk.vod_item(ch, v) for v in brutos or []]
    else:
        brutos = _tenta(lambda: ad.get_channel_videos(ref), None)
        videos = [wt.vod_item_tw(ch, v) for v in brutos or []]
    vivo = reg.cartao(modulo.live_item_from_channel(ch)) if ch.get("is_live") else None
    if vivo and ad.id == "twitch":
        vivo["miniatura"] = (f"https://static-cdn.jtvnw.net/previews-ttv/live_user_{ref.lower()}-640x360.jpg"
                             f"?t={int(time.time() // 300)}")
    seguindo = None
    if ad.account:
        seguindo = _tenta(lambda: segue(ad, ref), None)
    return {"plataforma": ad.id, "ref": ref, "nome": str(ch.get("username") or ref), "avatar": str(ch.get("avatar") or ""),
            "capa": str(ch.get("banner") or ""), "sobre": str(ch.get("bio") or ""),
            "detalhe": f"{format_count(ch.get('followers'))} seguidores" + ("" if vivo else " · offline agora"), "seguindo": seguindo,
            "aovivo": vivo, "itens": [reg.cartao(i) for i in videos if i["id"]], "falhou": brutos is None,
            **_sobre(ad.id, ch, ref)}


def _sobre(plataforma: str, ch: dict, ref: str) -> dict:
    """Selo, detalhes da live e a aba Sobre."""
    live = ch.get("live") or {}
    inicio = format_clock(live.get("start_time")) if plataforma == "kick" else format_datetime_pt(live.get("start_time") or "", "%H:%M")
    detalhes = [f"iniciada às {inicio}" if inicio else "", str(live.get("language") or "").upper(),
                ("Tags: " + ", ".join(map(str, live["tags"]))) if live.get("tags") else ""]
    linhas = [f"Seguidores: {format_count(ch.get('followers'))}"]
    if plataforma == "kick":
        linhas.append(f"ID do canal: {ch.get('id')}")
        sala, regras = ch.get("chatroom") or {}, []
        if sala.get("emotes_mode"):
            regras.append("somente emotes")
        if sala.get("subscribers_mode"):
            regras.append("somente inscritos")
        elif sala.get("followers_mode"):
            minimo = sala.get("following_min_duration")
            regras.append("somente seguidores" + (f" há {minimo} min" if minimo else ""))
        if sala.get("slow_mode"):
            regras.append(f"modo lento ({sala.get('message_interval') or 5}s)")
        if regras:
            linhas.append("Regras do chat: " + ", ".join(regras))
    else:
        if ch.get("created_at"):
            linhas.append(f"Criado em: {format_datetime_pt(ch['created_at'], '%d/%m/%Y')}")
        if ch.get("is_partner"):
            linhas.append("Parceiro da Twitch")
    linhas.append(f"kick.com/{ref}" if plataforma == "kick" else f"twitch.tv/{ref}")
    return {"verificado": bool(ch.get("verified")), "live": " · ".join(d for d in detalhes if d) if ch.get("is_live") else "",
            "linhas": linhas, "redes": [{"nome": str(n), "url": str(u)} for n, u in ch.get("socials") or [] if u]}


def _tenta(fn, padrao=()):
    try:
        return fn()
    except Exception:  # noqa: BLE001 - parte opcional da página
        return padrao


_LIVES_YT_S = 55.0             # a página se renova a cada 60 s
_lives_yt: dict[str, tuple[float, dict | None]] = {}      # canal -> (quando, live achada na página dele)


def esquece_lives() -> None:
    """Uma live terminou ou não abriu: a guardada pode ser a antiga."""
    _lives_yt.clear()


def _live_do_canal(ad, cid: str) -> dict | None:
    """O vídeo da live de um canal que o menu lateral diz estar ao vivo."""
    guardada = _lives_yt.get(cid)
    if guardada and time.monotonic() - guardada[0] < _LIVES_YT_S:
        return guardada[1]
    achada = next((v for v in _tenta(lambda: ad.get_channel(cid, "live")["items"]) if v.get("live") and v.get("video_id")), None)
    _lives_yt[cid] = (time.monotonic(), achada)
    return achada


def _junta_inscricoes(ad, por_canal: dict[str, dict]) -> None:
    """Completa os canais do feed com o menu lateral do YouTube, que tem todos os inscritos."""
    canais = [c for c in _tenta(lambda: list(ad.subscribed_channels())) if c.get("channel_id")]
    chaves = {c["channel_id"]: next((k for k, i in por_canal.items() if k in (c["channel_id"], c["channel_ref"])
                                     or i["channel_id"] == c["channel_id"]), c["channel_id"]) for c in canais}
    faltam = [c["channel_id"] for c in canais if c["live"] and not (por_canal.get(chaves[c["channel_id"]]) or {}).get("live")]
    achadas: dict[str, dict | None] = {}
    if faltam:
        with ThreadPoolExecutor(4) as grupo:
            achadas = dict(zip(faltam, grupo.map(lambda cid: _live_do_canal(ad, cid), faltam)))
    for c in canais:
        cid, k = c["channel_id"], chaves[c["channel_id"]]
        if cid in achadas or k not in por_canal:
            video = achadas.get(cid) or {}
            por_canal[k] = _yt_item({**video, **c, "avatar": c["avatar"] or video.get("avatar")})


def seguidos(ad, reg: Registro) -> list[dict]:
    if not ad.account:
        return []
    if ad.id == "youtube":
        por_canal: dict[str, dict] = {}
        for i in yt.itens_de(ad.subscriptions_feed()):
            k = i["channel_id"] or i["channel_slug"]                      # os Shorts vêm sem o canal
            if k and (k not in por_canal or (i["live"] and not por_canal[k]["live"])):
                por_canal[k] = i
        _junta_inscricoes(ad, por_canal)
        itens = sorted(por_canal.values(), key=lambda i: (not i["live"], i["channel"].lower()))
        saida = []
        for i in itens:
            c = reg.cartao(i)
            c["tocavel"] = i["live"] and bool(i["id"])      # sem o vídeo, o clique abre o canal
            saida.append(c)
        return saida
    conv = wk.live_item_from_followed if ad.id == "kick" else wt.live_item_from_followed
    itens = [conv(i) for i in ad.get_followed()]
    itens.sort(key=lambda i: (not i["live"], -(i["viewers"] or 0), i["channel"].lower()))
    cartoes = [reg.cartao(i) for i in itens if i["channel_slug"]]
    if cartoes and ad.id == "twitch" and getattr(ad.client, "followed_truncated", False) is True:
        cartoes[0]["incompleta"] = True           # a página avisa que a Twitch não entregou todos
    return cartoes


def video_do_link(ad, reg: Registro, vid: str) -> dict:
    if ad.id == "twitch":
        return reg.cartao({"platform": "twitch", "kind": "vod", "id": vid, "title": "Vídeo da Twitch", "channel": "Twitch"})
    if ad.id == "kick":
        slug, _, uuid = vid.partition("?video=")
        ch = _tenta(lambda: ad.get_channel(slug), {}) or {}
        v = next((v for v in _tenta(lambda: ad.get_channel_videos(slug, ch.get("id")), []) or [] if v["uuid"] == uuid), None)
        return reg.cartao(wk.vod_item(ch, v) if ch and v else
                          {"platform": "kick", "kind": "vod", "id": uuid, "title": "Vídeo da Kick", "channel": slug, "channel_slug": slug})
    info = _tenta(lambda: ad.video_details(vid), {}) or {}
    return reg.cartao({**_yt_item({**info, "video_id": vid, "live": bool(info.get("is_live"))}), "id": vid})


def ler_abertura(valor: str) -> tuple[str, str, str] | None:
    """Canal/vídeo da linha de comando -> ("video"|"canal"|"busca", plataforma, alvo)."""
    valor = (valor or "").strip().lstrip("@/")
    if not valor:
        return None
    if link_do_music(valor):
        return "busca", "music", valor
    plataforma, _, resto = valor.partition(":")
    plataforma = plataforma.lower()
    if plataforma in ("kick", "twitch", "youtube") and _:
        alvo = resto.strip().strip("/")
    else:
        link = ler_link(valor)
        if link:
            return link
        plataforma, alvo = ("youtube", valor) if "youtube.com" in valor.lower() or (ID_VIDEO.fullmatch(valor) and re.search("[A-Z]", valor)) else ("kick", valor)
    if not alvo:
        return None
    link = ler_link(alvo)
    if link:
        return link
    if "://" in alvo and "youtube.com" not in alvo.lower():
        return None                          # link de outro site
    if plataforma != "youtube":
        return "canal", plataforma, alvo.lower() if plataforma == "twitch" else alvo
    if ID_VIDEO.fullmatch(alvo):
        return "video", "youtube", alvo
    if "@" in alvo or "/channel/" in alvo or re.fullmatch(r"UC[\w-]{22}", alvo):
        return "canal", "youtube", alvo
    return "busca", "youtube", alvo


def ler_link(texto: str) -> tuple[str, str, str] | None:
    """URL colada na busca -> ("video"|"canal", plataforma, alvo)."""
    texto = texto.strip()
    m = YT_LINK.search(texto)
    if m:
        return "video", "youtube", m.group(1)
    m = YT_CANAL.search(texto)
    if m:
        return "canal", "youtube", m.group(1) or m.group(2)
    m = TWITCH_VIDEO.search(texto)
    if m:
        return "video", "twitch", m.group(1)
    m = KICK_VIDEO.search(texto)
    if m:
        return "video", "kick", f"{m.group(1).lower()}?video={m.group(2).lower()}"
    m = CANAL_LINK.search(texto)
    if m and m.group(2).lower() not in RESERVADOS:
        return "canal", "kick" if "kick" in m.group(1).lower() else "twitch", m.group(2).lower()
    return None
