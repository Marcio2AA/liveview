"""Páginas do YouTube na interface nova: Início com assuntos, listas da conta e detalhes do vídeo."""

from __future__ import annotations

import time

from ..workspace_youtube import _yt_item


def itens_de(brutos) -> list[dict]:
    # a busca e os feeds trazem alguns anúncios sem título nem canal: não há o que mostrar
    return [_yt_item(v) for v in brutos or [] if v.get("video_id") and (v.get("channel") or v.get("title") != "Sem título")]


def _separa(itens: list[dict], reg) -> dict:
    return {"itens": [reg.cartao(i) for i in itens if not i.get("short")], "shorts": [reg.cartao(i) for i in itens if i.get("short")]}


def inicio(ad, reg) -> dict:
    pacote = ad.home_bundle()
    assuntos = [{"nome": str(c["title"]), "token": str(c.get("token") or "")} for c in pacote.get("chips") or [] if c.get("title")]
    return {"titulo": "Recomendados para você", "assuntos": assuntos, "cursor": str(pacote.get("cursor") or ""), **_separa(itens_de(pacote.get("items")), reg)}


def assunto(ad, reg, token: str) -> dict:
    """Um assunto do Início ou a página seguinte da lista aberta."""
    pagina = ad.home_more(token)
    return {"cursor": pagina["cursor"], **_separa(itens_de(pagina["items"]), reg)}


def lista(ad, reg, tipo: str, historico) -> dict:
    if tipo == "inscricoes":
        itens = itens_de(ad.subscriptions_feed())
    elif tipo == "historico":
        itens = historico.junta(itens_de(ad.history_feed()))
    elif tipo == "depois":
        return {"itens": [reg.cartao(_yt_item(v, kind="video")) for v in ad.watch_later() if v.get("video_id")], "shorts": []}
    else:
        raise ValueError(f"lista desconhecida: {tipo}")
    return _separa(itens, reg)


def detalhes(ad, reg, vid: str) -> dict:
    d = ad.video_details(vid)
    publico = [str(d.get("views_text") or ""), str(d.get("published") or "")]
    return {
        "id": vid, "titulo": str(d.get("title") or "Sem título"), "dados": " · ".join(p for p in publico if p), "aovivo": bool(d.get("is_live")),
        "canal": str(d.get("channel") or ""), "ref": str(d.get("channel_id") or d.get("channel_ref") or ""), "avatar": str(d.get("avatar") or ""),
        "inscritos": str(d.get("subscriber_text") or ""), "inscrito": bool(d.get("subscribed")), "sobre": str(d.get("description") or "").strip(),
        "gostei": str(d.get("like_status") or "INDIFFERENT"), "curtidas": str(d.get("like_count") or "").strip(),
        "proximos": [reg.cartao(i) for i in itens_de(d.get("related"))[:25]],
    }


def avalia(ad, vid: str, acao: str, espera: float = 0.6) -> dict:
    """Envia Gostei/Não gostei e espera o YouTube mostrar a contagem nova (leva alguns instantes)."""
    certo = {"like": "LIKE", "dislike": "DISLIKE", "none": "INDIFFERENT"}[acao]
    ad.set_rating(vid, acao)
    curtidas = None
    for tentativa in range(4):
        if tentativa:
            time.sleep(espera)
        try:
            d = ad.video_details(vid)
        except Exception:  # noqa: BLE001 - a avaliação já foi aceita; só a contagem não veio
            continue
        curtidas = str(d.get("like_count") or "").strip()
        if d.get("like_status") == certo:
            break
    return {"gostei": certo, "curtidas": curtidas}
