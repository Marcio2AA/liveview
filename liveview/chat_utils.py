"""Utilitários de chat: parsing de emotes, split de mensagens longas e HTML rico."""

from __future__ import annotations

import html
import json
import re
import unicodedata
from urllib.parse import quote, unquote

from .emote_providers import ExternalEmote, ExternalEmoteSet
from .util import ellipsis, format_clock, safe_color

# Regex usada pelo próprio site do Kick para emotes: [emote:ID:NOME]
EMOTE_TOKEN_RE = re.compile(r"\[emote:(\d+):?([a-zA-Z0-9_!-]*):?\]")
# Versão mais permissiva, usada para manter tokens inteiros ao dividir mensagens
_ATOM_EMOTE_RE = re.compile(r"\[emote:\d+[^\]]*\]")
URL_RE = re.compile(r"https?://[^\s<>\"']+")

MAX_MESSAGE_GRAPHEMES = 500
MAX_MESSAGE_BYTES = 2048


# ---------------------------------------------------------------------------
# Recursos de imagem (emotes / badges) usados no HTML dos QTextBrowser
# ---------------------------------------------------------------------------

def emote_res_url(emote_id, name: str = "") -> str:
    # Três barras (host vazio): com host numérico o QTextDocument interpreta o ID
    # como endereço IPv4 e normaliza (ex.: 1730752 -> 0.26.104.192).
    return f"emote:///{emote_id}/{quote(name or 'emote', safe='')}"


def badge_res_url(url: str) -> str:
    return "badge:///" + quote(url, safe="")


def parse_resource_url(qurl: str) -> tuple[str, str] | None:
    """'emote:///123/abc' -> ('emote', 'https://files.kick.com/emotes/123/fullsize')"""
    if qurl.startswith("emote:///"):
        rest = qurl[len("emote:///"):]
        emote_id = rest.split("/", 1)[0]
        if emote_id.isdigit():
            return "emote", f"https://files.kick.com/emotes/{emote_id}/fullsize"
        return None
    if qurl.startswith("emote://"):
        # compatibilidade: host que virou IPv4 (ex.: emote://0.26.104.192/abc)
        rest = qurl[len("emote://"):]
        host = rest.split("/", 1)[0]
        parts = host.split(".")
        if len(parts) == 4 and all(p.isdigit() for p in parts):
            num = 0
            for p in parts:
                num = (num << 8) + int(p)
            if num > 0:
                return "emote", f"https://files.kick.com/emotes/{num}/fullsize"
        if host.isdigit():
            return "emote", f"https://files.kick.com/emotes/{host}/fullsize"
        return None
    if qurl.startswith("badge:///"):
        real = unquote(qurl[len("badge:///"):])
        if real.startswith("http"):
            return "badge", real
    return None


# ---------------------------------------------------------------------------
# Emotes no texto
# ---------------------------------------------------------------------------

def plain_content(content: str) -> str:
    """Troca tokens de emote por :nome: (para citações e textos simples)."""
    def repl(m: re.Match) -> str:
        name = m.group(2)
        return f":{name}:" if name else ""
    return EMOTE_TOKEN_RE.sub(repl, content or "")


def _linkify(escaped_text: str) -> str:
    """Recebe texto JÁ escapado em HTML e transforma URLs em links."""
    out: list[str] = []
    pos = 0
    for m in URL_RE.finditer(escaped_text):
        start, end = m.span()
        url = m.group(0)
        trailing = ""
        fim = re.search(r"&(?:gt|lt|quot|#x27|#39)(?:;|$)", url)     # <https://…>: o ">" não é do endereço
        if fim:
            url, trailing = url[:fim.start()], url[fim.start():]
        while url and url[-1] in ".,;:!?)":
            # mantém ')' se houver '(' correspondente dentro da URL
            if url[-1] == ")" and url.count("(") >= url.count(")"):
                break
            trailing = url[-1] + trailing
            url = url[:-1]
        if url.endswith("&amp") and trailing.startswith(";"):
            url, trailing = url[:-4], "&amp" + trailing
        out.append(escaped_text[pos:start])
        if url:
            out.append(f'<a href="{url}" style="color:#6cb6ff; text-decoration:none;">{url}</a>')
        out.append(trailing)
        pos = end
    out.append(escaped_text[pos:])
    return "".join(out)


def _as_external_set(external) -> ExternalEmoteSet | None:
    """Aceita um ExternalEmoteSet, um dict {código: Emote/url} ou None."""
    if external is None:
        return None
    if isinstance(external, ExternalEmoteSet):
        return external if bool(external) else None
    if isinstance(external, dict):
        if not external:
            return None
        items: list[ExternalEmote] = []
        for code, val in external.items():
            if isinstance(val, ExternalEmote):
                items.append(val)
            elif isinstance(val, str):
                items.append(ExternalEmote(code=str(code), url=val))
            else:
                url = str(getattr(val, "url", "") or "")
                if url:
                    items.append(ExternalEmote(
                        code=str(getattr(val, "name", code) or code),
                        url=url,
                        animated=bool(getattr(val, "animated", False)),
                        provider=str(getattr(val, "provider", "") or getattr(val, "section", "") or ""),
                    ))
        ext = ExternalEmoteSet(items)
        return ext if bool(ext) else None
    if isinstance(external, (list, tuple, set)):
        ext = ExternalEmoteSet(external)
        return ext if bool(ext) else None
    return None


def _text_and_external_html(text: str, external: ExternalEmoteSet | None, emote_height: int) -> str:
    """Texto escapado + links + emotes externos (7TV/BTTV/FFZ) como imagens."""
    if not external:
        return _text_to_html(text)
    out: list[str] = []
    for kind, value in external.split_text(text):
        if kind == "emote":
            emote: ExternalEmote = value  # type: ignore[assignment]
            alt = html.escape(emote.code, quote=True)
            out.append(f'<img src="{image_res_url(emote.url)}" height="{emote_height}" alt="{alt}">')
        else:
            out.append(_text_to_html(str(value)))
    return "".join(out)


def render_content_html(content: str, *, emote_height: int = 32, external=None) -> str:
    """Converte o conteúdo de uma mensagem em HTML (emotes como imagens, links clicáveis)."""
    content = content or ""
    ext = _as_external_set(external)
    parts: list[str] = []
    pos = 0
    for m in EMOTE_TOKEN_RE.finditer(content):
        if m.start() > pos:
            parts.append(_text_and_external_html(content[pos:m.start()], ext, emote_height))
        eid, name = m.group(1), m.group(2)
        alt = html.escape(name or "emote", quote=True)
        parts.append(
            f'<img src="{emote_res_url(eid, name)}" height="{emote_height}" alt="{alt}">'
        )
        pos = m.end()
    if pos < len(content):
        parts.append(_text_and_external_html(content[pos:], ext, emote_height))
    return "".join(parts) if parts else ""


def _text_to_html(text: str) -> str:
    escaped = html.escape(text, quote=False)
    escaped = _linkify(escaped)
    return escaped.replace("\r\n", "\n").replace("\n", "<br>")


# ---------------------------------------------------------------------------
# Emojis / badges do remetente
# ---------------------------------------------------------------------------

_BADGE_CHIPS = {
    "moderator": ("MOD", "#3b82f6"),
    "verified": ("✓", "#8b5cf6"),
    "verified_channel": ("✓", "#8b5cf6"),
    "partner": ("✓", "#22c55e"),
    "vip": ("VIP", "#e11d48"),
    "subscriber": ("SUB", "#f59e0b"),
    "founder": ("★", "#f59e0b"),
    "broadcaster": ("LIVE", "#eb0400"),
    "staff": ("STAFF", "#0ea5e9"),
    "admin": ("ADMIN", "#0ea5e9"),
    "bot": ("BOT", "#64748b"),
    "og": ("OG", "#a855f7"),
    "king": ("♛", "#f59e0b"),
    "ambassador": ("★", "#14b8a6"),
    "gifter": ("🎁", "#ec4899"),
}


def _chip(label: str, color: str, height: int = 16) -> str:
    return (
        f'<span style="background-color:{color}; color:#ffffff; font-size:8pt; '
        f'font-weight:700;">&nbsp;{html.escape(label)}&nbsp;</span>'
    )


def _badge_image(v2: dict) -> str:
    for key in ("image_url", "image", "src", "url"):
        v = v2.get(key)
        if isinstance(v, str) and v.startswith("http"):
            return v
        if isinstance(v, dict) and isinstance(v.get("src"), str):
            return v["src"]
        if isinstance(v, dict) and isinstance(v.get("url"), str):
            return v["url"]
    bi = v2.get("badge_image")
    if isinstance(bi, dict) and isinstance(bi.get("src"), str):
        return bi["src"]
    return ""


def render_badges_html(identity: dict | None) -> str:
    if not isinstance(identity, dict):
        return ""
    out: list[str] = []
    seen: set[str] = set()
    badges_v2 = identity.get("badges_v2") or []
    if isinstance(badges_v2, list):
        for b in badges_v2:
            if not isinstance(b, dict):
                continue
            name = str(b.get("name") or b.get("type") or "").lower()
            if name in seen:
                continue
            img = _badge_image(b)
            if img:
                alt = html.escape(str(b.get("name") or "badge"), quote=True)
                out.append(f'<img src="{badge_res_url(img)}" height="16" alt="{alt}">&nbsp;')
                seen.add(name or img)
    badges = identity.get("badges") or []
    if isinstance(badges, list):
        for b in badges:
            if not isinstance(b, dict):
                continue
            btype = str(b.get("type") or "").lower()
            name = str(b.get("name") or "").lower()
            if (btype and btype in seen) or (name and name in seen):
                continue
            chip = _BADGE_CHIPS.get(btype) or _BADGE_CHIPS.get(name)
            if chip:
                out.append(_chip(*chip) + "&nbsp;")
            else:
                text = str(b.get("text") or b.get("name") or btype or "").strip()
                if text:
                    out.append(_chip(text[:14], "#4b5563") + "&nbsp;")
            seen.add(btype or name)
    return "".join(out)


def parse_metadata(metadata) -> dict:
    if isinstance(metadata, dict):
        return metadata
    if isinstance(metadata, str) and metadata.strip():
        try:
            data = json.loads(metadata)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return {}


# ---------------------------------------------------------------------------
# HTML de mensagens
# ---------------------------------------------------------------------------

def sender_of(msg: dict) -> dict:
    s = msg.get("sender")
    return s if isinstance(s, dict) else {}


def message_ref_of(msg: dict) -> str:
    meta = parse_metadata(msg.get("metadata"))
    ref = meta.get("message_ref")
    return str(ref) if ref else ""


def image_res_url(url: str) -> str:
    """URL de imagem (emote/badge de qualquer plataforma) para usar em <img src>."""
    return badge_res_url(url)


def body_from_parts(parts, *, emote_height: int = 28, external=None) -> str:
    """Monta o HTML do corpo de uma mensagem a partir de partes normalizadas.

    Partes aceitas (tuplas):
      ("text", "texto com link https://…")  -> escapado + links clicáveis (+ emotes externos)
      ("img", "https://cdn/…/emote.png", "alt") -> imagem (emote/badge/emoji) via cache assíncrono
      ("chip", "rótulo", "#f59e0b")          -> etiqueta colorida (ex.: valor de Super Chat/bits)
    """
    out: list[str] = []
    ext = _as_external_set(external)
    for part in parts or []:
        if not isinstance(part, (tuple, list)) or not part:
            continue
        kind = part[0]
        if kind == "text":
            out.append(_text_and_external_html(str(part[1] if len(part) > 1 else ""), ext, emote_height))
        elif kind == "img":
            url = str(part[1] if len(part) > 1 else "")
            alt = html.escape(str(part[2] if len(part) > 2 else "emote"), quote=True)
            if url.startswith("http"):
                out.append(f'<img src="{image_res_url(url)}" height="{emote_height}" alt="{alt}">')
            else:
                out.append(html.escape(alt))
        elif kind == "chip":
            label = str(part[1] if len(part) > 1 else "")
            color = str(part[2] if len(part) > 2 else "#f59e0b")
            out.append(_chip(label, color, height=16))
        elif kind == "emoji":
            out.append(html.escape(str(part[1] if len(part) > 1 else "")))
    return "".join(out)


def chips_html(chips) -> str:
    """Etiquetas de badge: lista de (rótulo, cor) ou (rótulo, cor, altura)."""
    out: list[str] = []
    for c in chips or []:
        if isinstance(c, (tuple, list)) and len(c) >= 2:
            out.append(_chip(str(c[0]), str(c[1])) + "&nbsp;")
    return "".join(out)


def render_message_html(msg: dict, *, pending: bool = False, emote_height: int = 28,
                        external_emotes=None) -> str:
    """Renderiza uma mensagem normalizada de qualquer plataforma.

    Campos opcionais para plataformas diferentes do Kick:
      platform: "kick" (usa tokens [emote:id:nome]) | "twitch" | "youtube" | ...
      body_html: corpo já montado pelo adaptador (HTML confiável)
      badges_html: badges já montados pelo adaptador
      reply: {"username": str, "text": str}
      highlight: {"label": str, "color": str}  (ex.: bits, Super Chat, inscrição)
    """
    platform = str(msg.get("platform") or "kick")
    sender = sender_of(msg)
    identity = sender.get("identity") if isinstance(sender.get("identity"), dict) else {}
    username = str(msg.get("display_name") or sender.get("display_name") or sender.get("username") or "desconhecido")
    color = safe_color(msg.get("color") or identity.get("color"), "#dcdce0")
    # Selos/etiquetas de cargo (MOD, SUB 12, MEMBRO, VOCÊ etc.) não são exibidos
    # antes do nick do remetente em nenhuma plataforma.
    clock = format_clock(msg.get("created_at")) or str(msg.get("time_text") or "")
    time_html = f'<span style="color:#7a7a85; font-size:9pt;">{html.escape(clock)}</span> ' if clock else ""
    reply_html = ""
    if msg.get("type") == "reply":
        reply = msg.get("reply") if isinstance(msg.get("reply"), dict) else None
        if reply:
            orig_user = str(reply.get("username") or "?")
            orig_text = ellipsis(str(reply.get("text") or "").replace("\n", " "), 160)
            reply_html = (
                '<div style="color:#8b949e; font-size:9pt;">↪ respondendo a '
                f'<b>@{html.escape(orig_user)}</b>: {html.escape(orig_text)}</div>'
            )
        else:
            meta = parse_metadata(msg.get("metadata"))
            orig = meta.get("original_message") if isinstance(meta.get("original_message"), dict) else {}
            orig_sender = meta.get("original_sender") if isinstance(meta.get("original_sender"), dict) else {}
            orig_user = str(orig_sender.get("username") or "?")
            orig_text = plain_content(str(orig.get("content") or ""))
            orig_text = ellipsis(orig_text.replace("\n", " "), 160)
            if orig:
                reply_html = (
                    '<div style="color:#8b949e; font-size:9pt;">↪ respondendo a '
                    f'<b>@{html.escape(orig_user)}</b>: {html.escape(orig_text)}</div>'
                )
    highlight_html = ""
    highlight = msg.get("highlight")
    if isinstance(highlight, dict) and highlight.get("label"):
        highlight_html = _chip(str(highlight["label"]), str(highlight.get("color") or "#f59e0b")) + " "
    content = str(msg.get("content") or "")
    ext = _as_external_set(external_emotes)
    parts = msg.get("body_parts")
    if ext and isinstance(parts, (list, tuple)):
        body = body_from_parts(parts, emote_height=emote_height, external=ext)
    elif msg.get("body_html") is not None:
        body = str(msg.get("body_html"))
    elif platform == "kick":
        body = render_content_html(content, emote_height=emote_height, external=ext)
    else:
        body = _text_and_external_html(content, ext, emote_height)
    suffix = ' <span style="color:#7a7a85; font-size:9pt;">(enviando…)</span>' if pending else ""
    meta_html = str(msg.get("meta_html") or "")
    meta_part = f' <span style="color:#7a7a85; font-size:9pt;">{meta_html}</span>' if meta_html else ""
    return (
        f'{reply_html}{time_html}{highlight_html}'
        f'<b style="color:{color};">{html.escape(username)}</b>'
        f'<span style="color:#7a7a85;">:</span> {body}{suffix}{meta_part}'
    )


def render_notice_html(text: str, color: str = "#9aa4b2", icon: str = "") -> str:
    prefix = f'<span style="color:{color};">{icon}</span> ' if icon else ""
    return f'{prefix}<span style="color:{color};">{html.escape(text)}</span>'


# ---------------------------------------------------------------------------
# Divisão de mensagens longas (sem perder emotes/emojis)
# ---------------------------------------------------------------------------

def _is_extend(cp: int) -> bool:
    if cp in (0xFE0E, 0xFE0F, 0x20E3):
        return True
    if 0x1F3FB <= cp <= 0x1F3FF:  # tons de pele
        return True
    if 0xE0020 <= cp <= 0xE007F:  # tag characters (bandeiras de subdivisão)
        return True
    ch = chr(cp)
    cat = unicodedata.category(ch)
    return cat in ("Mn", "Me", "Mc")


def _is_regional(cp: int) -> bool:
    return 0x1F1E6 <= cp <= 0x1F1FF


def grapheme_clusters(text: str) -> list[str]:
    """Aproximação de UAX #29 suficiente para emojis/acentos (ZWJ, VS16, tons de pele, bandeiras)."""
    clusters: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        cp = ord(text[i])
        buf = [text[i]]
        i += 1
        if _is_regional(cp):
            if i < n and _is_regional(ord(text[i])):
                buf.append(text[i])
                i += 1
            clusters.append("".join(buf))
            continue
        while i < n:
            c = ord(text[i])
            if c == 0x200D:  # ZWJ: gruda o próximo caractere e seus modificadores
                buf.append(text[i])
                i += 1
                if i < n:
                    buf.append(text[i])
                    i += 1
                continue
            if _is_extend(c):
                buf.append(text[i])
                i += 1
                continue
            break
        clusters.append("".join(buf))
    return clusters


def _atoms(text: str) -> list[tuple[str, bool]]:
    """Quebra o texto em átomos indivisíveis: tokens de emote ou grafemas."""
    atoms: list[tuple[str, bool]] = []
    pos = 0
    for m in _ATOM_EMOTE_RE.finditer(text):
        if m.start() > pos:
            for g in grapheme_clusters(text[pos:m.start()]):
                atoms.append((g, g.isspace()))
        atoms.append((m.group(0), False))
        pos = m.end()
    if pos < len(text):
        for g in grapheme_clusters(text[pos:]):
            atoms.append((g, g.isspace()))
    return atoms


def split_message(text: str, max_graphemes: int = MAX_MESSAGE_GRAPHEMES,
                  max_bytes: int = MAX_MESSAGE_BYTES, *, manter_linhas: bool = False) -> list[str]:
    """Divide uma mensagem longa em pedaços aceitos pelo Kick (<=500 grafemas e <=2048 bytes).

    - O chat do Kick é de uma linha só: quebras de linha/tabs viram espaço.
    - Tokens [emote:ID:NOME] nunca são partidos.
    - Quando possível o corte é feito em um espaço (sem cortar palavras).
    """
    if manter_linhas:                     # comentários do YouTube aceitam mais de uma linha
        normalized = re.sub(r" *\n *", "\n", re.sub(r"[^\S\n]+", " ", (text or "").replace("\r\n", "\n"))).strip()
    else:
        normalized = re.sub(r"\s+", " ", text or "").strip()
    if not normalized:
        return []
    atoms = _atoms(normalized)
    n = len(atoms)
    chunks: list[str] = []
    i = 0
    while i < n:
        while i < n and atoms[i][1]:
            i += 1
        if i >= n:
            break
        j = i
        gcount = 0
        bcount = 0
        last_space = -1
        while j < n:
            a = atoms[j][0]
            ag = len(a)  # cada átomo não-emote é 1 grafema; token de emote conta o tamanho bruto
            ab = len(a.encode("utf-8"))
            if j > i and (gcount + ag > max_graphemes or bcount + ab > max_bytes):
                break
            gcount += ag
            bcount += ab
            if atoms[j][1]:
                last_space = j
            j += 1
        if j < n and not atoms[j][1] and last_space > i:
            # cortaríamos no meio de uma palavra: prefere o último espaço
            j = last_space
        if j <= i:
            j = i + 1
        chunk = "".join(a for a, _ in atoms[i:j]).strip()
        if chunk:
            chunks.append(chunk)
        i = j
    return chunks


def plan_chunks(text: str, max_graphemes: int = MAX_MESSAGE_GRAPHEMES,
                max_bytes: int = MAX_MESSAGE_BYTES) -> dict:
    """Resumo para o contador da interface."""
    raw = text or ""
    chunks = split_message(raw, max_graphemes, max_bytes)
    return {
        "chunks": len(chunks),
        "chars": len(raw),
        "bytes": len(raw.encode("utf-8")),
        "lists": chunks,
    }
