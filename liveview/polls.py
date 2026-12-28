"""Enquetes do chat ao vivo do YouTube (dados + parsing do InnerTube).

O YouTube entrega as enquetes pelo chat ao vivo em três formatos:

- ``showLiveChatActionPanelAction.panelToShow.liveChatActionPanelRenderer.contents.pollRenderer``
  (enquete aberta: pergunta, opções, votos, a própria escolha marcada com ``selected``);
- ``updateLiveChatPollAction.pollToUpdate.pollRenderer`` (atualização periódica de votos/percentuais);
- ``pollRenderer`` dentro de ``/next`` (enquete no vídeo/página de assistir).

Os dados são normalizados num ``dict`` simples (``model``) serializável em JSON, que trafega
pelos sinais do ``ChatAdapter`` até o ``PollCard`` do ``ChatPanel``.
"""

from __future__ import annotations

import html
import re

from .chat_utils import body_from_parts
from .util import ellipsis

POLL_TYPE_CREATOR = "LIVE_CHAT_POLL_TYPE_CREATOR"
POLL_TYPE_VIDEO = "POLL_TYPE_VIDEO"

# Espécies do chat que podem carregar uma enquete
POLL_ACTION_KEYS = ("showLiveChatActionPanelAction", "updateLiveChatPollAction", "liveChatPollAction")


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
            out = []
            for r in node["runs"]:
                if not isinstance(r, dict):
                    continue
                if isinstance(r.get("text"), str):
                    out.append(r["text"])
                elif isinstance(r.get("emoji"), dict):
                    em = r["emoji"]
                    # no chat ao vivo o emoji traz o símbolo em `shortcuts[0]` (ex.: "🔴");
                    # o `emojiId` é um código ("1f534"). Sem shortcut, usa o emojiId se já for texto.
                    sc = [x for x in (em.get("shortcuts") or []) if isinstance(x, str) and x]
                    if sc and not sc[0].startswith(":"):
                        out.append(sc[0])
                    else:
                        eid = str(em.get("emojiId") or "")
                        if eid and not eid.startswith(":"):
                            out.append(eid)
            return "".join(out)
    return ""


def _runs(runs) -> list[tuple]:
    """Converte runs do YouTube em partes para ``chat_utils.body_from_parts`` (texto + emoji/imagem)."""
    out: list[tuple] = []
    for r in runs or []:
        if not isinstance(r, dict):
            continue
        if isinstance(r.get("text"), str) and r.get("text"):
            out.append(("text", r["text"]))
        elif isinstance(r.get("emoji"), dict):
            em = r["emoji"]
            thumbs = (((em.get("image") or {}).get("thumbnails")) or [])
            url = str(thumbs[-1].get("url") or "") if thumbs else ""
            sc = [x for x in (em.get("shortcuts") or []) if isinstance(x, str) and x]
            # no chat ao vivo o `image` do emoji é {"thumbnails":[...]} direto (o emojiId é código);
            # em formatos antigos vinha um objeto com thumbnails vazias (só o shortcut "🔴").
            alt = str(sc[0] if sc else em.get("emojiId") or "emoji")
            if url:
                out.append(("img", url, alt))
            elif sc and not sc[0].startswith(":"):
                out.append(("text", sc[0]))
            else:
                eid = str(em.get("emojiId") or "")
                if eid and not eid.startswith(":"):
                    out.append(("text", eid))
    return out


def _text_html(node) -> str:
    """HTML seguro (com escapes) de um nó de texto/runs do YouTube."""
    if isinstance(node, dict) and isinstance(node.get("runs"), list):
        body = body_from_parts(_runs(node["runs"]), emote_height=18)
        if body:
            return body
    txt = _text(node)
    return html.escape(txt) if txt else ""


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _count_votes(text: str) -> int:
    m = re.search(r"(\d[\d.,]*)\s*(mil|mi|k|m|b)?\s*(?:de\s+)?vot(?:os?|es?)\b", text or "", re.IGNORECASE)
    if not m:
        return 0
    try:
        escala = {"mil": 1e3, "k": 1e3, "mi": 1e6, "m": 1e6, "b": 1e9}.get((m.group(2) or "").lower())
        if escala:                         # abreviado: "1,2 mil votos"
            return round(float(m.group(1).rstrip(".,").replace(",", ".")) * escala)
        return int(re.sub(r"[^\d]", "", m.group(1)) or 0)
    except ValueError:
        return 0


def _vote_endpoint_params(endpoint) -> str:
    """Extrai o ``params`` do comando de voto de um ``select/deselectServiceEndpoint``.

    Com a conta logada, cada opção da enquete traz::

        "selectServiceEndpoint": {
            "commandMetadata": {"webCommandMetadata": {"sendPost": true, "apiUrl": ".../send_live_chat_vote"}},
            "sendLiveChatVoteEndpoint": {"params": "<params gerado pelo YouTube>"}
        }

    Esse ``params`` carrega um token opaco da enquete (campo 9 do protobuf) que não aparece em
    nenhum outro lugar da resposta: é o único formato aceito por ``live_chat/send_live_chat_vote``
    (um params montado localmente é recusado com HTTP 400).
    """
    if not isinstance(endpoint, dict):
        return ""
    for key, val in endpoint.items():
        if isinstance(val, dict) and "voteendpoint" in str(key).lower():
            p = val.get("params")
            if isinstance(p, str) and p:
                return p
    p = endpoint.get("params")
    return p if isinstance(p, str) and p.strip() else ""


def _percent_text(choice: dict) -> str:
    vp = choice.get("votePercentage")
    if isinstance(vp, dict):
        txt = _text(vp).strip()
        if txt:
            return txt
    if isinstance(vp, str):
        return vp.strip()
    return ""


def parse_poll_renderer(renderer: dict, *, now: str = "") -> dict | None:
    """Traduz um ``pollRenderer`` (chat ou página de vídeo) para o modelo normalizado."""
    if not isinstance(renderer, dict):
        return None
    header = renderer.get("header") or {}
    hdr = header.get("pollHeaderRenderer") if isinstance(header, dict) else None
    if not isinstance(hdr, dict) and isinstance(renderer.get("header"), dict):
        # pollHeaderRenderer pode estar na raiz de renderer["header"] (formato anterior)
        cand = renderer["header"].get("pollHeaderRenderer")
        hdr = cand if isinstance(cand, dict) else hdr
    if not isinstance(hdr, dict):
        hdr = {}
    # o `pollQuestion` pode ser {"runs":[...]} ou {"simpleText": "..."} direto
    question_node = hdr.get("pollQuestion")
    if not question_node and isinstance(renderer.get("question"), dict):
        question_node = renderer["question"]
    if not question_node and isinstance(hdr.get("answers"), list) and hdr["answers"]:
        # formato alternativo do YouTube.js: header.answers[0] = pergunta
        question_node = hdr["answers"][0]
    question = _text(question_node).strip()
    question_html = _text_html(question_node) if (isinstance(question_node, dict) and question_node.get("runs")) else html.escape(question)
    meta_text = _text(hdr.get("metadataText")).strip()
    author = meta_text.split("•")[0].strip() if meta_text else ""
    closed = bool(hdr.get("isPollClosed") or renderer.get("isPollClosed"))
    poll_type = str(hdr.get("liveChatPollType") or renderer.get("liveChatPollType") or "")
    is_creator = poll_type == POLL_TYPE_CREATOR
    has_question = bool(question) or (isinstance(renderer.get("choices"), list) and bool(renderer.get("choices")))
    if not has_question:
        return None
    raw_choices = renderer.get("choices")
    if not isinstance(raw_choices, list):
        # formato alternativo do YouTube.js: listas paralelas `options` + `choices`
        opts = renderer.get("options") if isinstance(renderer.get("options"), list) else []
        extra = renderer.get("choices") if isinstance(renderer.get("choices"), list) else []
        raw_choices = []
        for o in opts:
            o = dict(o) if isinstance(o, dict) else {}
            for ex in extra:
                if isinstance(ex, dict) and ex.get("text") is not None:
                    o.setdefault("text", ex.get("text"))
                    if "voteRatio" in ex:
                        o.setdefault("voteRatio", ex.get("voteRatio"))
                    if ex.get("votePercentage") is not None:
                        o.setdefault("votePercentage", ex.get("votePercentage"))
                    if "selected" in ex:
                        o.setdefault("selected", ex.get("selected"))
            raw_choices.append(o)
    choices: list[dict] = []
    for idx, ch in enumerate(raw_choices or []):
        if not isinstance(ch, dict):
            continue
        cruns = ((ch.get("text") or {}).get("runs")) or []
        label = _text(ch.get("text")).strip()
        if not label and not cruns:
            continue
        ratio = ch.get("voteRatio")
        try:
            ratio_f = float(ratio) if ratio is not None else 0.0
        except (TypeError, ValueError):
            ratio_f = 0.0
        # o YouTube usa 0..1; alguns formatos antigos usam 0..100
        if ratio_f > 1.0:
            ratio_f = ratio_f / 100.0
        ratio_f = max(0.0, min(1.0, ratio_f))
        pct_txt = _percent_text(ch)
        m = re.search(r"(\d+(?:[.,]\d+)?)", pct_txt)
        pct = _int(round(float(m.group(1).replace(",", ".")))) if m else _int(round(ratio_f * 100))
        pct = max(0, min(100, pct))
        choices.append({
            "index": idx,
            "text": label,
            "html": _text_html(ch.get("text")) or html.escape(label),
            "selected": bool(ch.get("selected")),
            "has_vote_data": bool(pct_txt or ratio is not None),
            "ratio": ratio_f,
            "percent": pct,
            # params prontos para votar (só vêm com a conta logada; ver _vote_endpoint_params)
            "vote_params": _vote_endpoint_params(ch.get("selectServiceEndpoint")),
            "deselect_params": _vote_endpoint_params(ch.get("deselectServiceEndpoint")),
        })
    if len(choices) < 2:
        return None
    if not is_creator and not choices[0]["has_vote_data"]:
        # enquete da própria página do vídeo (não vem do chat): ainda não há resultado a mostrar
        pass
    total = _count_votes(meta_text)
    if not total:
        total = sum(1 for c in choices if c["selected"])  # sem contagem: mantém coerente
    votes_text = meta_text.split("•")[-1].strip() if meta_text else ""
    return {
        "id": str(renderer.get("liveChatPollId") or renderer.get("pollId") or renderer.get("id") or ""),
        "question": question,
        "question_html": question_html,
        "author": author,
        "meta_text": meta_text,
        "poll_type": poll_type,
        "source": "live" if (is_creator or not poll_type) else "video",
        "closed": closed,
        "choices": choices,
        "total_votes": total,
        "votes_text": votes_text,
        "thumbnail": _thumb_url(hdr),
        "updated_at": now,
    }


def _thumb_url(hdr: dict) -> str:
    th = (((hdr.get("thumbnail") or {}).get("thumbnails")) or []) if isinstance(hdr, dict) else []
    if th and isinstance(th[-1], dict):
        return str(th[-1].get("url") or "")
    return ""


def poll_from_action(act: dict, *, now: str = "") -> tuple[str, dict] | None:
    """Extrai ``(tipo_evento, modelo)`` de uma ação do chat; ``tipo_evento`` é ``"open"`` ou ``"update"``."""
    if not isinstance(act, dict):
        return None
    show = act.get("showLiveChatActionPanelAction")
    if isinstance(show, dict):
        panel = ((show.get("panelToShow") or {}).get("liveChatActionPanelRenderer")) or {}
        contents = panel.get("contents") if isinstance(panel, dict) else None
        if isinstance(contents, dict) and isinstance(contents.get("pollRenderer"), dict):
            model = parse_poll_renderer(contents["pollRenderer"], now=now)
            if model:
                return "open", model
        return None
    upd = act.get("updateLiveChatPollAction")
    if isinstance(upd, dict):
        pr = ((upd.get("pollToUpdate") or {}).get("pollRenderer")) or {}
        model = parse_poll_renderer(pr, now=now) if isinstance(pr, dict) else None
        if model:
            return "update", model
    return None


def is_poll_action(act: dict) -> bool:
    return poll_from_action(act) is not None


def merge_poll(current: dict | None, incoming: dict) -> dict:
    """Combina uma atualização parcial (sem pergunta/cabeçalho) com o estado atual da enquete."""
    if not incoming:
        return dict(current or {})
    if not current or str(current.get("id") or "") != str(incoming.get("id") or ""):
        merged = dict(incoming)
    else:
        merged = dict(current)
        # escolhas: atualiza percentuais/selected mantendo texto original quando a atualização vier sem
        old_choices = {c.get("index"): c for c in (current.get("choices") or [])}
        new_choices = []
        for ch in incoming.get("choices") or []:
            base = dict(old_choices.get(ch.get("index"), {}))
            if not ch.get("text") and base.get("text"):
                ch = dict(ch, text=base.get("text"), html=base.get("html"))
            # atualizações de votos não repetem o endpoint de voto: preserva o params original
            for key in ("vote_params", "deselect_params"):
                if not ch.get(key) and base.get(key):
                    ch = dict(ch)
                    ch[key] = base[key]
            base.update(ch)
            new_choices.append(base)
        if new_choices:
            merged["choices"] = new_choices
        for key in ("question", "question_html", "author", "meta_text", "poll_type", "source", "thumbnail"):
            if incoming.get(key):
                merged[key] = incoming[key]
        merged["closed"] = bool(current.get("closed") or incoming.get("closed"))
        merged["updated_at"] = incoming.get("updated_at") or current.get("updated_at") or ""
    # `total_votes`: prefere a contagem que vem no texto ("123 votos"); se não veio, mantém a anterior
    if incoming.get("meta_text") and _count_votes(str(incoming.get("meta_text"))):
        merged["total_votes"] = int(incoming.get("total_votes") or 0)
        merged["votes_text"] = incoming.get("votes_text") or ""
    elif current and current.get("total_votes") and not (incoming.get("meta_text") or "").strip():
        merged["total_votes"] = int(current.get("total_votes") or 0)
        merged.setdefault("votes_text", current.get("votes_text") or "")
    # a marcação local de "escolhido" só é válida enquanto o servidor ainda não confirmou outro voto
    if incoming.get("poll_type") and not merged.get("poll_type"):
        merged["poll_type"] = incoming["poll_type"]
    return merged


def poll_key(poll: dict | None) -> str:
    return str((poll or {}).get("id") or "")


def poll_subtitle(poll: dict | None) -> str:
    """Linha de contexto (autor • há X min • N votos) sem duplicar o texto quando já é só a contagem."""
    p = poll or {}
    meta = str(p.get("meta_text") or "").strip()
    parts = [x.strip() for x in meta.split("•") if x.strip()] if meta else []
    if len(parts) >= 2:
        return " • ".join(parts[:-1])
    if p.get("author"):
        return str(p.get("author")).strip()
    return ""


def short_question(poll: dict | None, limit: int = 70) -> str:
    return ellipsis(str((poll or {}).get("question") or "").replace("\n", " "), limit)
