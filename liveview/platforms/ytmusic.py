"""YouTube Music: o mesmo protocolo e a mesma conta do YouTube, com o cliente `WEB_REMIX`.

O formato das respostas foi conferido no site em 31/12/2026 (ver docs/research/youtube-music.md). Tudo aqui devolve
dicionários simples, prontos para a página: nenhum texto vem com HTML.
"""

from __future__ import annotations

import re

import requests

from .youtube import UA, YouTubeAPIError, YouTubeClient, _find_first, _find_key, _text

ORIGEM = "https://music.youtube.com"
MIX = "wAEB"                            # `params` dos rádios
ALEATORIO = "wAEB8gECGAE%3D"            # `params` que pede a lista já embaralhada pelo servidor
TEMPO = re.compile(r"(?:\d+:)?\d{1,2}:\d{2}")
_TIPOS = {
    "ARTIST": "artista", "LIBRARY_ARTIST": "artista", "USER_CHANNEL": "perfil", "ALBUM": "album", "AUDIOBOOK": "album",
    "PLAYLIST": "playlist", "PODCAST_SHOW_DETAIL_PAGE": "podcast", "NON_MUSIC_AUDIO_TRACK_PAGE": "episodio",
}
# o servidor também escreve o tipo do item na legenda; isso não é nome de artista
_ROTULOS = {"música", "vídeo", "episódio", "song", "video", "episode", "álbum", "single", "ep", "playlist", "podcast", "artista", "perfil"}
BIBLIOTECA = {
    "playlists": "FEmusic_liked_playlists", "musicas": "FEmusic_liked_videos", "albuns": "FEmusic_liked_albums",
    "artistas": "FEmusic_library_corpus_track_artists", "inscricoes": "FEmusic_library_corpus_artists",
    "podcasts": "FEmusic_library_non_music_audio_list",
}
FILTROS = (("musicas", "Músicas", "EgWKAQIIAWoSEAUQCRADEAoQBBAQEBUQDhAR"), ("videos", "Vídeos", "EgWKAQIQAWoSEAUQCRADEAoQBBAQEBUQDhAR"),
           ("albuns", "Álbuns", "EgWKAQIYAWoSEAUQCRADEAoQBBAQEBUQDhAR"), ("artistas", "Artistas", "EgWKAQIgAWoSEAUQCRADEAoQBBAQEBUQDhAR"),
           ("destaque", "Playlists em destaque", "EgeKAQQoADgBahIQBRAJEAMQChAEEBAQFRAOEBE%3D"),
           ("comunidade", "Playlists da comunidade", "EgeKAQQoAEABahIQBRAJEAMQChAEEBAQFRAOEBE%3D"),
           ("podcasts", "Podcasts", "EgWKAQJQAWoSEAUQCRADEAoQBBAQEBUQDhAR"), ("episodios", "Episódios", "EgWKAQJIAWoSEAUQCRADEAoQBBAQEBUQDhAR"),
           ("perfis", "Perfis", "EgWKAQJYAWoSEAUQCRADEAoQBBAQEBUQDhAR"))
MIX_SEM_PAGINA = re.compile(r"VLRD(EM|AM)")          # rádios salvos na biblioteca: o endereço deles responde vazio
PRIVACIDADES = ("PRIVATE", "UNLISTED", "PUBLIC")


# ---------------------------------------------------------------------------
# Leitura das respostas
# ---------------------------------------------------------------------------

def _d(obj, *chaves) -> dict:
    """Desce pelos dicionários; o que faltar vira {}."""
    for c in chaves:
        obj = obj.get(c) if isinstance(obj, dict) else None
    return obj if isinstance(obj, dict) else {}


def _runs(no) -> list[dict]:
    return [r for r in (no or {}).get("runs") or [] if isinstance(r, dict)] if isinstance(no, dict) else []


def _limpo(texto: str) -> str:
    return re.sub(r"\s+", " ", texto.replace("\xa0", " ")).strip()


def capa(no, tamanho: int = 544) -> str:
    """A maior miniatura; as do Google aceitam pedir o tamanho no próprio endereço."""
    listas = [t for t in _find_key(no, "thumbnails") if isinstance(t, list) and t]
    if not listas:
        return ""
    melhor = max((t for t in listas[0] if isinstance(t, dict)), key=lambda t: int(t.get("width") or 0), default={})
    url = str(melhor.get("url") or "")
    if url.startswith("//"):
        url = "https:" + url
    m = re.search(r"=w(\d+)-h(\d+)", url)
    if m and m.group(1) == m.group(2):
        url = url[:m.start()] + f"=w{tamanho}-h{tamanho}" + url[m.end():]
    return url if url.startswith("https://") else ""


def _destino(ponto) -> dict:
    """Para onde um clique leva: {"tipo", "ref", "params"} de uma página, ou {"tipo", "id", "lista"} de algo que toca."""
    if not isinstance(ponto, dict):
        return {}
    pag = _d(ponto, "browseEndpoint")
    if pag.get("browseId"):
        tipo = str(_find_first(pag, "pageType") or "").replace("MUSIC_PAGE_TYPE_", "")
        return {"tipo": _TIPOS.get(tipo, "pagina"), "ref": str(pag["browseId"]), "params": str(pag.get("params") or "")}
    ver = _d(ponto, "watchEndpoint")
    if ver.get("videoId"):
        kind = str(_find_first(ver, "musicVideoType") or "").replace("MUSIC_VIDEO_TYPE_", "")
        return {"tipo": "episodio" if kind == "PODCAST_EPISODE" else "faixa", "id": str(ver["videoId"]),
                "lista": str(ver.get("playlistId") or ""), "params": str(ver.get("params") or ""), "video": kind not in ("ATV", "PODCAST_EPISODE", "")}
    lista = _d(ponto, "watchPlaylistEndpoint") or ver
    if lista.get("playlistId"):
        return {"tipo": "mix", "lista": str(lista["playlistId"]), "params": str(lista.get("params") or "")}
    return {}


def _creditos(runs: list[dict]) -> tuple[list[dict], dict | None]:
    """Artistas e álbum citados numa legenda (os que têm página)."""
    artistas, album = [], None
    for r in runs:
        d = _destino(r.get("navigationEndpoint"))
        if d.get("tipo") in ("artista", "perfil", "podcast"):
            artistas.append({"nome": str(r.get("text") or ""), "ref": d["ref"]})
        elif d.get("tipo") == "album":
            album = {"nome": str(r.get("text") or ""), "ref": d["ref"]}
    return artistas, album


def _nome_do_artista(artistas: list[dict], legenda: str) -> str:
    if artistas:
        return ", ".join(a["nome"] for a in artistas)
    pedacos = [p.strip() for p in legenda.split("•")]
    return next((p for p in pedacos if p and p.lower() not in _ROTULOS and not TEMPO.fullmatch(p)), "")


def _avaliacao(no) -> dict:
    """A avaliação e em qual vídeo ela vale: música e clipe são vídeos diferentes, e o Gostei pode estar no outro."""
    botao = _d(_find_first(no, "likeButtonRenderer") or {})
    return {"gostei": str(botao.get("likeStatus") or _find_first(no, "likeStatus") or ""), "curte": str(_d(botao, "target").get("videoId") or "")}


def _menu(menu) -> dict:
    """O que o menu do item diz sobre a conta: avaliação, se está na biblioteca e as fichas de ação."""
    saida: dict = {}
    menu = _d(menu, "menuRenderer")
    saida.update({k: v for k, v in _avaliacao(menu.get("topLevelButtons") or []).items() if v})
    for i in menu.get("items") or []:
        alterna, simples = _d(i, "toggleMenuServiceItemRenderer"), _d(i, "menuServiceItemRenderer")
        if alterna:
            icone = str(_d(alterna, "defaultIcon").get("iconType") or "")
            ficha = _d(alterna, "defaultServiceEndpoint", "feedbackEndpoint").get("feedbackToken")
            volta = _d(alterna, "toggledServiceEndpoint", "feedbackEndpoint").get("feedbackToken")
            alvo = _d(alterna, "defaultServiceEndpoint", "likeEndpoint", "target").get("playlistId")
            guardado = icone in ("BOOKMARK", "LIBRARY_SAVED", "LIBRARY_REMOVE")
            if (ficha or alvo) and ("BOOKMARK" in icone or "LIBRARY" in icone):
                saida["salvo"] = guardado
                if ficha:
                    saida["fichas"] = {"salvar": str((volta if guardado else ficha) or ""), "tirar": str((ficha if guardado else volta) or "")}
        elif simples and _d(simples, "icon").get("iconType") == "REMOVE_FROM_PLAYLIST":
            ponto = _d(simples, "serviceEndpoint")
            edita = _d(ponto, "playlistEditEndpoint")
            acao = next((a for a in edita.get("actions") or [] if isinstance(a, dict) and a.get("action") == "ACTION_REMOVE_VIDEO"), None)
            if _d(ponto, "likeEndpoint", "target").get("videoId"):       # em "Músicas que gostei", sair da lista é perder o Gostei
                saida["tirar"] = {"curte": str(ponto["likeEndpoint"]["target"]["videoId"])}
            elif acao and edita.get("playlistId"):
                saida["tirar"] = {"lista": str(edita["playlistId"]), "video": str(acao.get("removedVideoId") or ""), "svid": str(acao.get("setVideoId") or "")}
        elif simples and "HISTORY" in str(_d(simples, "icon").get("iconType") or ""):
            ficha = _d(simples, "serviceEndpoint", "feedbackEndpoint").get("feedbackToken")
            if ficha:
                saida["ficha_historico"] = str(ficha)
    return saida


def _base(titulo: str, legenda: str, no: dict) -> dict:
    return {"titulo": _limpo(titulo), "sub": _limpo(legenda), "capa": capa(no.get("thumbnail") or no.get("thumbnailRenderer")),
            "explicito": any("EXPLICIT" in str(b.get("iconType") or "") for b in _find_key(no.get("badges") or no.get("subtitleBadges") or [], "icon") if isinstance(b, dict)),
            **_menu(no.get("menu"))}


def item_de_linha(r: dict) -> dict | None:
    """musicResponsiveListItemRenderer: música, vídeo ou uma linha da busca."""
    colunas = [_d(c, "musicResponsiveListItemFlexColumnRenderer", "text") for c in r.get("flexColumns") or []]
    if not colunas:
        return None
    titulo = _text(colunas[0])
    pontos = [_destino(r.get("navigationEndpoint"))] + [_destino(x.get("navigationEndpoint")) for x in _runs(colunas[0])]
    toca = _destino(_find_first(r.get("overlay") or {}, "playNavigationEndpoint"))
    destino = next((p for p in pontos if p), {}) or toca
    vid = str(_d(r, "playlistItemData").get("videoId") or "") or destino.get("id") or (toca.get("id") if destino.get("tipo") in (None, "episodio") else "")
    legenda = [x for c in colunas[1:] for x in _runs(c)]
    artistas, album = _creditos(legenda)
    textos = [_limpo(_text(c)) for c in colunas[1:]]
    item = {**_base(titulo, textos[0] if textos else "", r), "tipo": destino.get("tipo") or ("faixa" if vid else "")}
    if not titulo or not (vid or destino):
        return None
    if vid:
        mestre = toca if toca.get("id") else destino
        episodio = "episodio" in (destino.get("tipo"), toca.get("tipo"))
        fixas = [_limpo(_text(_d(c, "musicResponsiveListItemFixedColumnRenderer", "text"))) for c in r.get("fixedColumns") or []]
        tempos = [t for t in fixas + [_limpo(x.get("text") or "") for x in legenda] if TEMPO.fullmatch(t)]
        item.update(tipo="episodio" if episodio else "faixa", id=vid, artistas=artistas, album=album, artista=_nome_do_artista(artistas, item["sub"]),
                    dur=tempos[0] if tempos else "", lista=mestre.get("lista") or "", params=mestre.get("params") or "", video=bool(mestre.get("video")),
                    svid=str(_d(r, "playlistItemData").get("playlistSetVideoId") or ""),
                    fora="GREY_OUT" in str(r.get("musicItemRendererDisplayPolicy") or ""))
        if episodio and destino.get("ref"):
            item["ref"] = destino["ref"]
        # na página do álbum e nas paradas a última coluna é a contagem; o álbum já tem o próprio link
        extra = [t for c, t in zip(colunas[2:], textos[1:]) if t and not _creditos(_runs(c))[1]]
        item["extra"] = extra[0] if extra else ""
    else:
        item.update({k: v for k, v in destino.items() if k != "tipo"})
        item["toca"] = toca.get("lista") or ""
    ordem = _d(r, "customIndexColumn", "musicCustomIndexColumnRenderer")
    n = _limpo(_text(r.get("index")) or _text(ordem.get("text")))
    if n:
        item["n"] = n
    if ordem:
        item["tendencia"] = {"ARROW_DROP_UP": "sobe", "ARROW_DROP_DOWN": "desce"}.get(str(_d(ordem, "icon").get("iconType")), "")
    return item


def item_de_cartao(r: dict) -> dict | None:
    """musicTwoRowItemRenderer: álbum, playlist, artista, clipe…"""
    destino = _destino(r.get("navigationEndpoint"))
    titulo, legenda = _text(r.get("title")), _text(r.get("subtitle"))
    if not titulo or not destino:
        return None                                       # "Nova playlist" e afins
    toca = _destino(_find_first(r.get("thumbnailOverlay") or {}, "playNavigationEndpoint"))
    item = {**_base(titulo, legenda, r), **destino, "larga": "RECTANGLE_16_9" in str(r.get("aspectRatio") or "")}
    artistas, album = _creditos(_runs(r.get("subtitle")))
    if destino.get("id"):
        item.update(artistas=artistas, album=album, artista=_nome_do_artista(artistas, item["sub"]), dur="", svid="", fora=False, extra="")
    else:
        item["toca"] = toca.get("lista") or destino.get("lista") or ""
    return item


def item_de_episodio(r: dict) -> dict | None:
    """musicMultiRowListItemRenderer: episódio de podcast."""
    toca = _destino(r.get("onTap")) if _destino(r.get("onTap")).get("id") else _destino(_find_first(r.get("overlay") or {}, "playNavigationEndpoint"))
    titulo = _text(r.get("title"))
    if not titulo or not toca.get("id"):
        return None
    progresso = _d(r, "playbackProgress", "musicPlaybackProgressRenderer")
    return {**_base(titulo, _text(r.get("subtitle")), r), "tipo": "episodio", "id": toca["id"], "lista": toca.get("lista") or "", "params": "",
            "video": False, "artistas": [], "album": None, "artista": "", "svid": "", "fora": False, "extra": _limpo(_text(r.get("description")))[:300],
            "ref": _destino(_find_first(_runs(r.get("title")), "navigationEndpoint")).get("ref", ""),
            "dur": _limpo(_text(progresso.get("durationText")) or _text(progresso.get("playbackProgressText"))).strip("• "),
            "visto": int(progresso.get("playbackProgressPercentage") or 0)}


_LEITORES = {"musicResponsiveListItemRenderer": item_de_linha, "musicTwoRowItemRenderer": item_de_cartao,
             "musicMultiRowListItemRenderer": item_de_episodio}


def _botao(r: dict) -> dict | None:
    d = _destino(r.get("clickCommand"))
    if not d.get("ref"):
        return None
    cor = int(_d(r, "solid").get("leftStripeColor") or 0)
    return {"tipo": "botao", "titulo": _limpo(_text(r.get("buttonText"))), "ref": d["ref"], "params": d["params"], "cor": f"#{cor & 0xFFFFFF:06x}" if cor else ""}


def itens_de(conteudo) -> list[dict]:
    saida = []
    for c in conteudo or []:
        if not isinstance(c, dict):
            continue
        for chave, le in _LEITORES.items():
            if isinstance(c.get(chave), dict):
                item = le(c[chave])
                if item and not item.get("id") and MIX_SEM_PAGINA.match(str(item.get("ref") or "")):
                    item.update(tipo="mix", toca=item.get("toca") or item["ref"][2:], ref="", params="")      # clicar toca
                if item:
                    saida.append(item)
        if isinstance(c.get("musicNavigationButtonRenderer"), dict):
            b = _botao(c["musicNavigationButtonRenderer"])
            if b:
                saida.append(b)
    return saida


def _continua(no: dict, conteudo=None) -> str:
    """Ficha da próxima página; o site usa dois formatos."""
    for c in no.get("continuations") or []:
        for k, v in c.items():
            if k != "reloadContinuationData" and isinstance(v, dict) and v.get("continuation"):      # essa recarrega a mesma lista
                return str(v["continuation"])
    for c in reversed(conteudo if conteudo is not None else no.get("contents") or no.get("items") or []):
        if isinstance(c, dict) and "continuationItemRenderer" in c:
            return str(_find_first(c, "token") or "")
    return ""


def _forma(itens: list[dict]) -> str:
    if itens and all(i["tipo"] == "botao" for i in itens):
        return "botoes"
    return "cartoes"


def secao(chave: str, r: dict) -> dict | None:
    """Uma seção da página: {"titulo", "acima", "forma", "itens", "mais", "tudo", "continua"}."""
    s = {"titulo": "", "acima": "", "forma": "faixas", "itens": [], "mais": None, "tudo": None, "continua": ""}
    if chave == "musicCarouselShelfRenderer":
        cab = _d(r, "header", "musicCarouselShelfBasicHeaderRenderer")
        s["itens"] = itens_de(r.get("contents"))
        linhas = any(k in c for c in r.get("contents") or [] for k in ("musicResponsiveListItemRenderer", "musicMultiRowListItemRenderer"))
        s.update(titulo=_text(cab.get("title")), acima=_text(cab.get("strapline")), forma="colunas" if linhas else "botoes" if _forma(s["itens"]) == "botoes" else "fila")
        ponto = _find_first(cab.get("moreContentButton") or {}, "navigationEndpoint") or next((x["navigationEndpoint"] for x in _runs(cab.get("title")) if x.get("navigationEndpoint")), None)
        alvo = _destino(ponto)
        s["mais" if alvo.get("ref") else "tudo"] = alvo or None
        if alvo.get("ref"):
            s["tudo"] = None
    elif chave in ("musicShelfRenderer", "musicPlaylistShelfRenderer"):
        s["itens"] = itens_de(r.get("contents"))
        s.update(titulo=_text(r.get("title")), continua=_continua(r))
        alvo = _destino(r.get("bottomEndpoint")) or _destino(next((x.get("navigationEndpoint") for x in _runs(r.get("title"))), None))
        s["mais"] = alvo if alvo.get("ref") else None
        s["ordens"] = [{"nome": _limpo(str(o.get("title") or "")), "on": bool(o.get("selected")), **_ordem(o)} for o in (_find_first(r.get("header") or {}, "subMenuItems") or []) if _ordem(o)]
    elif chave == "gridRenderer":
        s["itens"] = itens_de(r.get("items"))
        s.update(titulo=_text(_d(r, "header", "gridHeaderRenderer").get("title")), forma=_forma(s["itens"]), continua=_continua(r))
    elif chave == "musicDescriptionShelfRenderer":
        texto = _text(r.get("description"))
        return {**s, "titulo": _text(r.get("header")), "acima": _text(r.get("subheader")), "forma": "texto", "texto": texto} if texto else None
    elif chave == "musicCardShelfRenderer":
        s.update(titulo=_text(_d(r, "header", "musicCardShelfHeaderBasicRenderer").get("title")) or "Melhor resultado", forma="destaque")
        principal = item_de_cartao({**r, "navigationEndpoint": r.get("onTap") or next((x.get("navigationEndpoint") for x in _runs(r.get("title"))), None)})
        if principal and principal.get("id"):
            tempo = [t.strip() for t in principal["sub"].split("•") if TEMPO.fullmatch(t.strip())]
            principal["dur"] = tempo[0] if tempo else ""
        s["itens"] = ([principal] if principal else []) + itens_de(r.get("contents"))
        if not principal:
            s["forma"] = "faixas"
    else:
        return None
    s["titulo"], s["acima"] = _limpo(s["titulo"]), _limpo(s["acima"])
    return s if s["itens"] else None


def _ordem(o: dict) -> dict:
    pag = _d(o, "navigationEndpoint", "browseEndpoint")
    if pag.get("browseId"):
        return {"ref": str(pag["browseId"]), "params": str(pag.get("params") or "")}
    ficha = _find_first(o, "reloadContinuationData")
    return {"continua": str(ficha["continuation"])} if isinstance(ficha, dict) and ficha.get("continuation") else {}


def secoes(conteudo) -> list[dict]:
    saida, soltos = [], []

    def fecha() -> None:
        if soltos:
            saida.append({"titulo": "", "acima": "", "forma": "faixas", "itens": list(soltos), "mais": None, "tudo": None, "continua": ""})
            soltos.clear()

    for bloco in conteudo or []:
        for chave, r in bloco.items() if isinstance(bloco, dict) else ():
            if not isinstance(r, dict):
                continue
            if chave == "itemSectionRenderer":
                dentro = r.get("contents") or []
                soltos.extend(itens_de(dentro))
                outras = secoes([c for c in dentro if isinstance(c, dict) and not set(c) & set(_LEITORES)])
                if outras:
                    fecha()
                    saida.extend(outras)
                continue
            s = secao(chave, r)
            if s:
                fecha()
                saida.append(s)
    fecha()
    return saida


def cabecalho(data: dict) -> dict:
    """Título, capa e ações de artista, álbum, playlist, podcast ou de uma página comum."""
    topo = data.get("header") or {}
    dono = _find_first(data, "musicEditablePlaylistDetailHeaderRenderer")
    responsivo = _find_first(data, "musicResponsiveHeaderRenderer") or _find_first(topo, "musicDetailHeaderRenderer")
    if isinstance(responsivo, dict):
        r = responsivo
        linha = _runs(r.get("straplineTextOne")) or _runs(r.get("subtitle"))
        artistas, _ = _creditos(linha)
        toca = _destino(_find_first(r.get("buttons") or r.get("menu") or {}, "playNavigationEndpoint"))
        guarda = next((b for b in _find_key(r.get("buttons") or [], "toggleButtonRenderer")
                       if isinstance(b, dict) and "BOOKMARK" in str(_d(b, "defaultIcon").get("iconType") or "") + str(_d(b, "toggledIcon").get("iconType") or "")), None)
        cab = {"tipo": "lista", "titulo": _text(r.get("title")), "sub": _limpo(_text(r.get("subtitle"))), "sub2": _limpo(_text(r.get("secondSubtitle"))),
               "artistas": artistas, "artista": _limpo(_text(r.get("straplineTextOne"))), "capa": capa(r.get("thumbnail")),
               "sobre": _text(_find_first(r.get("description") or {}, "description") or r.get("description")),
               "lista": toca.get("lista") or "", "salvo": bool(guarda and guarda.get("isToggled")), "salvavel": guarda is not None, "minha": False}
        if isinstance(dono, dict):
            edita = _d(dono, "editHeader", "musicPlaylistEditHeaderRenderer")
            cab.update(minha=True, salvavel=False, privacidade=str(edita.get("privacy") or edita.get("playlistPrivacy") or "PRIVATE"),
                       descricao=_text(edita.get("description")) or cab["sobre"])
        return cab
    artista = _find_first(topo, "musicImmersiveHeaderRenderer") or _find_first(topo, "musicVisualHeaderRenderer")
    if isinstance(artista, dict):
        s = _find_first(artista.get("subscriptionButton") or {}, "subscribeButtonRenderer") or {}
        return {"tipo": "artista", "titulo": _text(artista.get("title")), "capa": capa(artista.get("thumbnail"), 1200) or capa(artista.get("foregroundThumbnail")),
                "sobre": _text(artista.get("description")), "sub": _limpo(_text(artista.get("monthlyListenerCount"))),
                "inscritos": _limpo(_text(s.get("longSubscriberCountText")) or _text(s.get("subscriberCountText"))),
                "canal": str(s.get("channelId") or ""), "inscrito": bool(s.get("subscribed")),
                "aleatorio": _destino(_find_first(artista.get("playButton") or {}, "navigationEndpoint")) or None,
                "radio": _destino(_find_first(artista.get("startRadioButton") or {}, "navigationEndpoint")) or None}
    simples = _find_first(topo, "musicHeaderRenderer")
    return {"tipo": "", "titulo": _limpo(_text(_d(simples or {}).get("title")))}


def _paises(data: dict) -> dict | None:
    """O seletor de país das paradas: os códigos vêm fora do menu, em `frameworkUpdates`."""
    menu = _find_first(data.get("contents") or {}, "musicSortFilterButtonRenderer")
    if not isinstance(menu, dict):
        return None
    codigos = {str(f.get("id")): str(f.get("opaqueToken") or "") for f in _find_key(data.get("frameworkUpdates") or {}, "musicFormBooleanChoice") if isinstance(f, dict)}
    atual, vistos = _limpo(_text(menu.get("title"))), {}
    for o in _d(menu, "menu", "musicMultiSelectMenuRenderer").get("options") or []:
        o = _d(o, "musicMultiSelectMenuItemRenderer")
        nome, codigo = _limpo(_text(o.get("title"))), codigos.get(str(o.get("formItemEntityKey") or ""), "")
        if nome and codigo:
            vistos.setdefault(codigo, nome)
    return {"atual": next((c for c, n in vistos.items() if n == atual), ""), "opcoes": [[c, n] for c, n in vistos.items()]} if vistos else None


def pagina(data: dict) -> dict:
    """Qualquer página do Music: cabeçalho, assuntos, seções e a ficha para continuar."""
    contents = _d(data, "contents")
    duas = _d(contents, "twoColumnBrowseResultsRenderer")
    if duas:
        lista = _d(duas, "secondaryContents", "sectionListRenderer")
    else:
        # com conta, a Biblioteca traz duas abas ("Biblioteca" e "Envios"): só a escolhida tem conteúdo
        abas = [_d(a, "tabRenderer") for v in contents.values() if isinstance(v, dict) for a in v.get("tabs") or []]
        aba = next((a for a in abas if a.get("selected")), abas[0] if abas else {})
        lista = _d(aba, "content", "sectionListRenderer") or _d(contents, "sectionListRenderer")
    blocos = lista.get("contents") or []
    pag = {"cab": cabecalho(data), "secoes": secoes(blocos), "mais": _continua(lista, blocos), "assuntos": [], "paises": _paises(data), "aviso": ""}
    nuvem = _find_first(lista.get("header") or {}, "chipCloudRenderer")
    for c in _d(nuvem or {}).get("chips") or []:
        c = _d(c, "chipCloudChipRenderer")
        d = _destino(c.get("navigationEndpoint"))
        if d.get("ref") and _text(c.get("text")):
            pag["assuntos"].append({"nome": _text(c.get("text")), "ref": d["ref"], "params": d["params"], "on": bool(c.get("isSelected"))})
    if not pag["secoes"]:
        aviso = _find_first(blocos, "messageRenderer")
        pag["aviso"] = _limpo(" ".join(t for t in (_text(_d(aviso or {}).get("text")), _text(_find_first(aviso or {}, "messageSubtextRenderer") and _find_first(aviso, "messageSubtextRenderer").get("text"))) if t))
    return pag


def continuacao(data: dict) -> dict:
    """Próxima página: mais seções (início, busca) ou mais itens de uma lista."""
    for no in _d(data, "continuationContents").values():
        if isinstance(no, dict):
            conteudo = no.get("contents") or no.get("items") or []
            soltos = itens_de(conteudo)
            return {"secoes": [] if soltos else secoes(conteudo), "itens": soltos, "mais": _continua(no, conteudo)}
    for acao in _find_key(data.get("onResponseReceivedActions") or [], "appendContinuationItemsAction"):
        conteudo = acao.get("continuationItems") or []
        soltos = itens_de(conteudo)
        return {"secoes": [] if soltos else secoes(conteudo), "itens": soltos, "mais": _continua({}, conteudo)}
    return {"secoes": [], "itens": [], "mais": ""}


def _da_fila(r: dict) -> dict | None:
    vid = str(r.get("videoId") or "")
    if not vid or r.get("unplayableText"):
        return None
    artistas, album = _creditos(_runs(r.get("longBylineText")))
    destino = _destino(r.get("navigationEndpoint"))
    legenda = _limpo(_text(r.get("longBylineText")) or _text(r.get("shortBylineText")))
    return {**_base(_text(r.get("title")), legenda, r), "tipo": "episodio" if destino.get("tipo") == "episodio" else "faixa", "id": vid, "artistas": artistas,
            "album": album, "artista": _nome_do_artista(artistas, legenda), "dur": _limpo(_text(r.get("lengthText"))),
            "video": bool(destino.get("video")), "svid": "", "fora": False, "extra": ""}


def fila(data: dict) -> dict:
    """Resposta do `next`: as faixas, a tocando, como continuar e as abas Letra e Relacionados."""
    painel = _d(data, "continuationContents", "playlistPanelContinuation") or _find_first(data, "playlistPanelRenderer") or {}
    faixas, atual, radio = [], 0, None
    for c in painel.get("contents") or []:
        r = _d(c, "playlistPanelVideoRenderer") or _d(c, "playlistPanelVideoWrapperRenderer", "primaryRenderer", "playlistPanelVideoRenderer")
        if r:
            f = _da_fila(r)
            if f:
                par = _find_first(_d(c, "playlistPanelVideoWrapperRenderer").get("counterpart") or [], "playlistPanelVideoRenderer")
                if isinstance(par, dict) and par.get("videoId"):
                    f["par"] = str(par["videoId"])              # o clipe da música, ou a música do clipe
                if r.get("selected"):
                    atual = len(faixas)
                faixas.append(f)
        elif "automixPreviewVideoRenderer" in c:
            d = _destino(_find_first(c, "navigationEndpoint"))
            radio = {"lista": d["lista"], "params": d["params"]} if d.get("lista") else None
    abas = {}
    for aba in _find_key(data.get("contents") or {}, "tabRenderer"):
        ref = str(_d(aba, "endpoint", "browseEndpoint").get("browseId") or "") if isinstance(aba, dict) and not aba.get("unselectable") else ""
        if ref.startswith("MPLY"):
            abas["letra"] = ref
        elif ref.startswith("MPTR"):
            abas["relacionados"] = ref
    return {"faixas": faixas, "atual": atual, "lista": str(painel.get("playlistId") or ""), "mais": _continua(painel, []), "radio": radio, "abas": abas,
            **_avaliacao(data.get("playerOverlays") or {})}


def letra_com_tempo(data: dict) -> dict | None:
    modelo = _find_first(data, "timedLyricsModel")
    linhas = []
    dados = _d(modelo or {}, "lyricsData")
    for l in dados.get("timedLyricsData") or []:
        faixa = _d(l, "cueRange")
        try:
            linhas.append([int(faixa["startTimeMilliseconds"]) / 1000, int(faixa["endTimeMilliseconds"]) / 1000, str(l.get("lyricLine") or "")])
        except (KeyError, TypeError, ValueError):
            continue
    return {"linhas": linhas, "texto": "", "fonte": str(dados.get("sourceMessage") or "")} if linhas else None


def letra_simples(data: dict) -> dict | None:
    r = _find_first(data, "musicDescriptionShelfRenderer")
    texto = _text(_d(r or {}).get("description")).replace("\r", "")
    return {"linhas": [], "texto": texto, "fonte": _text(_d(r).get("footer"))} if texto else None


def sugestoes(data: dict) -> dict:
    termos = []
    for chave in ("searchSuggestionRenderer", "historySuggestionRenderer"):
        for r in _find_key(data.get("contents") or [], chave):
            t = _limpo(_text(r.get("suggestion")))
            if t and t not in termos:
                termos.append(t)
    blocos = [c for s in _find_key(data.get("contents") or [], "searchSuggestionsSectionRenderer") for c in s.get("contents") or []]
    return {"termos": termos[::-1][:7], "itens": itens_de(blocos)[:4]}


LINK = re.compile(r"^(?:https?://)?music\.youtube\.com/(.*)$", re.I)


def ler_link(texto: str) -> dict | None:
    """Link do YouTube Music -> {"tipo": "faixa", "id", "lista"} ou {"tipo": "pagina", "ref"}."""
    m = LINK.match(texto.strip())
    if not m:
        return None
    caminho = m.group(1)
    video, lista = re.search(r"[?&]v=([\w-]{11})(?![\w-])", caminho), re.search(r"[?&]list=([\w-]+)", caminho)
    if caminho.lower().startswith("watch") and (video or lista):
        return {"tipo": "faixa", "id": video.group(1) if video else "", "lista": lista.group(1) if lista else ""}
    if caminho.lower().startswith("playlist") and lista:
        return {"tipo": "pagina", "ref": "VL" + lista.group(1)}
    m = re.match(r"(?:channel|browse|podcast)/([\w-]+)", caminho, re.I)
    if m:
        ref = m.group(1)
        return {"tipo": "pagina", "ref": "MPSP" + ref if caminho.lower().startswith("podcast") and not ref.startswith("MPSP") else ref}
    return None


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------

def _da_conta(nome: str) -> property:
    def le(self):
        return getattr(self._yt, nome)

    def grava(self, valor) -> None:
        setattr(self._yt, nome, valor)

    return property(le, grava)


class MusicClient(YouTubeClient):
    """Usa os cookies vivos do cliente do YouTube: entrar, sair e renovar a sessão valem para os dois na hora."""

    ORIGEM = ORIGEM
    CLIENTE, CLIENTE_ID = "WEB_REMIX", "67"
    CV_RESERVA = "1.20261213.16.00"
    ARQUIVO_BOOT = "youtube_music_boot.json"

    cookies = _da_conta("cookies")
    authuser = _da_conta("authuser")
    page_id = _da_conta("page_id")
    on_cookies_changed = _da_conta("on_cookies_changed")
    on_auth_refresh = _da_conta("on_auth_refresh")
    _auth_lock = _da_conta("_auth_lock")

    def __init__(self, yt: YouTubeClient) -> None:
        # sem super().__init__(): ele apagaria a conta que os dois dividem
        self._yt = yt
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
        self._boot = None

    def _pede(self, ponto: str, corpo: dict, *, exige: bool = False) -> dict:
        if exige and not self.logged_in:
            raise YouTubeAPIError("Entre na sua conta do YouTube para fazer isso.", status=401, auth_error=True)
        logado = self.logged_in
        data = self.innertube(ponto, corpo, auth=logado)
        if logado:
            self._assert_logged_in(data)
        return data

    # -- leitura -------------------------------------------------------------------
    def navega(self, ref: str, params: str = "") -> dict:
        pag = pagina(self._pede("browse", {"browseId": ref, **({"params": params} if params else {})}))
        if pag["cab"].get("tipo") == "lista" and not pag["cab"]["lista"]:      # nas playlists da própria conta, o botão de tocar vem sem ela
            pag["cab"]["lista"] = ref[4:] if ref.startswith("MPSP") else ref[2:] if ref.startswith("VL") else ""
        return pag

    def paradas(self, pais: str = "") -> dict:
        return pagina(self._pede("browse", {"browseId": "FEmusic_charts", **({"formData": {"selectedValues": [pais]}} if pais else {})}))

    def continua(self, ficha: str, busca: bool = False) -> dict:
        return continuacao(self._pede("search" if busca else "browse", {"continuation": ficha}))

    def biblioteca(self, aba: str) -> dict:
        if aba not in BIBLIOTECA:
            raise ValueError(f"aba desconhecida: {aba}")
        return pagina(self._pede("browse", {"browseId": BIBLIOTECA[aba]}, exige=True))

    def ouvidas(self) -> dict:
        return pagina(self._pede("browse", {"browseId": "FEmusic_history"}, exige=True))

    def busca(self, termo: str, filtro: str = "") -> dict:
        params = next((p for k, _n, p in FILTROS if k == filtro), "")
        return pagina(self._pede("search", {"query": termo, **({"params": params} if params else {})}))

    def sugere(self, texto: str) -> dict:
        return sugestoes(self._pede("music/get_search_suggestions", {"input": texto}))

    def fila(self, video: str = "", lista: str = "", params: str = "", ficha: str = "") -> dict:
        corpo = {"enablePersistentPlaylistPanel": True, "isAudioOnly": True, "tunerSettingValue": "AUTOMIX_SETTING_NORMAL"}
        corpo.update({k: v for k, v in {"videoId": video, "playlistId": lista, "params": params, "continuation": ficha}.items() if v})
        return fila(self._pede("next", corpo))

    def letra(self, ref: str) -> dict | None:
        """Com o tempo de cada linha quando existe: só o cliente do Android recebe assim, e não precisa de conta."""
        try:
            r = self.session.post(f"{ORIGEM}/youtubei/v1/browse?prettyPrint=false", timeout=20, json={
                "context": {"client": {"clientName": "ANDROID_MUSIC", "clientVersion": "8.10.52", "hl": "pt", "gl": "BR"}}, "browseId": ref})
            achada = letra_com_tempo(r.json()) if r.status_code == 200 else None
        except (requests.RequestException, ValueError):
            achada = None
        return achada or letra_simples(self._pede("browse", {"browseId": ref}))

    # -- conta ---------------------------------------------------------------------
    @staticmethod
    def _aceito(data: dict, erro: str) -> dict:
        if "FAILED" in str(data.get("status") or ""):
            raise YouTubeAPIError(erro)
        return data

    def avalia(self, acao: str, *, video: str = "", lista: str = "") -> None:
        """Gostei/não gostei de uma música, ou salvar álbum e playlist na biblioteca ("like" numa lista)."""
        ponto = {"like": "like/like", "dislike": "like/dislike", "none": "like/removelike"}[acao]
        self._pede(ponto, {"target": {"videoId": video} if video else {"playlistId": lista.removeprefix("VL")}}, exige=True)

    def ficha(self, ficha: str) -> None:
        """Ações que o servidor entrega prontas no menu do item: biblioteca e histórico."""
        data = self._pede("feedback", {"feedbackTokens": [ficha]}, exige=True)
        if any(r.get("isProcessed") is False for r in data.get("feedbackResponses") or [] if isinstance(r, dict)):
            raise YouTubeAPIError("O YouTube Music não aceitou a mudança.")

    def inscreve(self, canal: str, sim: bool) -> bool:
        self._pede("subscription/subscribe" if sim else "subscription/unsubscribe", {"channelIds": [canal]}, exige=True)
        return sim

    def cria_playlist(self, nome: str, descricao: str = "", privacidade: str = "PRIVATE", videos: list[str] | None = None) -> str:
        nome = _limpo(nome)
        if not nome:
            raise ValueError("Dê um nome para a playlist.")
        if privacidade not in PRIVACIDADES:
            raise ValueError("Privacidade desconhecida.")
        data = self._pede("playlist/create", {"title": nome[:150], "description": descricao, "privacyStatus": privacidade,
                                              **({"videoIds": videos} if videos else {})}, exige=True)
        ident = str(data.get("playlistId") or "")
        if not ident:
            raise YouTubeAPIError("O YouTube Music não criou a playlist.")
        return ident

    def apaga_playlist(self, lista: str) -> None:
        self._aceito(self._pede("playlist/delete", {"playlistId": lista.removeprefix("VL")}, exige=True), "O YouTube Music não apagou a playlist.")

    def _edita(self, lista: str, acoes: list[dict]) -> dict:
        data = self._pede("browse/edit_playlist", {"playlistId": lista.removeprefix("VL"), "actions": acoes}, exige=True)
        return self._aceito(data, "O YouTube Music não permitiu mudar esta playlist.")

    def edita_playlist(self, lista: str, nome: str, descricao: str, privacidade: str) -> None:
        nome = _limpo(nome)
        if not nome:
            raise ValueError("Dê um nome para a playlist.")
        if privacidade not in PRIVACIDADES:
            raise ValueError("Privacidade desconhecida.")
        self._edita(lista, [{"action": "ACTION_SET_PLAYLIST_NAME", "playlistName": nome[:150]},
                            {"action": "ACTION_SET_PLAYLIST_DESCRIPTION", "playlistDescription": descricao},
                            {"action": "ACTION_SET_PLAYLIST_PRIVACY", "playlistPrivacy": privacidade}])

    def adiciona(self, lista: str, video: str = "", outra: str = "") -> None:
        """Põe uma música, ou um álbum ou playlist inteiros, no fim da playlist."""
        acao = {"action": "ACTION_ADD_VIDEO", "addedVideoId": video, "dedupeOption": "DEDUPE_OPTION_SKIP"} if video else \
            {"action": "ACTION_ADD_PLAYLIST", "addedFullListId": outra.removeprefix("VL")}
        self._edita(lista, [acao])

    def tira(self, lista: str, video: str, svid: str) -> None:
        self._edita(lista, [{"action": "ACTION_REMOVE_VIDEO", "removedVideoId": video, "setVideoId": svid}])

    def move(self, lista: str, svid: str, antes_de: str) -> None:
        acao = {"action": "ACTION_MOVE_VIDEO_BEFORE", "setVideoId": svid}
        self._edita(lista, [{**acao, "movedSetVideoIdSuccessor": antes_de} if antes_de else acao])

    def minhas_playlists(self, video: str = "") -> list[dict]:
        """As playlists em que dá para adicionar: a lista do próprio site, ou a da biblioteca se ela não vier."""
        try:
            data = self._pede("playlist/get_add_to_playlist", {"videoIds": [video]} if video else {}, exige=True)
            achadas = [{"lista": str(o["playlistId"]), "nome": _limpo(_text(o.get("title"))), "sub": _limpo(_text(o.get("shortBylineText"))),
                        "tem": str(o.get("containsSelectedVideos") or "") == "ALL"}
                       for o in _find_key(data, "playlistAddToOptionRenderer") if isinstance(o, dict) and o.get("playlistId")]
            if achadas:
                return achadas[::-1]
        except YouTubeAPIError as exc:
            if exc.auth_error:
                raise
        itens = [i for s in self.biblioteca("playlists")["secoes"] for i in s["itens"]]
        return [{"lista": i["ref"].removeprefix("VL"), "nome": i["titulo"], "sub": i["sub"], "tem": False}
                for i in itens if str(i.get("ref") or "").startswith("VLPL")]
