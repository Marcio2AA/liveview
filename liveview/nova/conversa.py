"""Chat de uma tela: recebe os sinais do ChatAdapter e entrega mensagens prontas para desenhar."""

from __future__ import annotations

import html
import re
import uuid
from collections import OrderedDict
from html.parser import HTMLParser

from .. import chat_utils as cu
from ..emotes import external_map_from_sections
from ..util import format_clock, safe_color
from PySide6.QtCore import QObject, QTimer, Signal

GUARDADAS = 250
ENTRE_PARTES_MS = 650         # os mesmos tempos do chat da interface atual
SEM_RESPOSTA_MS = 60000
SESSAO_RECUSADA = re.compile(r"sessão expirou|autenticad|entre na sua conta|unauth", re.I)


class _Partes(HTMLParser):
    """HTML do corpo (montado pelo app) -> lista simples de texto, imagem e link."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.partes: list[dict] = []
        self._link = ""

    def handle_starttag(self, tag, attrs) -> None:
        a = dict(attrs)
        if tag == "img":
            src = a.get("src") or ""
            real = cu.parse_resource_url(src)
            url = real[1] if real else src
            if url.startswith("https://"):
                self.partes.append({"t": "img", "u": url, "v": a.get("alt") or ""})
            elif a.get("alt"):
                self._texto(a["alt"])
        elif tag == "a":
            self._link = a.get("href") or ""
        elif tag == "br":
            self._texto("\n")

    def handle_endtag(self, tag) -> None:
        if tag == "a":
            self._link = ""

    def handle_data(self, data) -> None:
        if self._link.startswith(("https://", "http://")):
            self.partes.append({"t": "link", "u": self._link, "v": data})
        else:
            self._texto(data)

    def _texto(self, v: str) -> None:
        if self.partes and self.partes[-1]["t"] == "txt":
            self.partes[-1]["v"] += v
        else:
            self.partes.append({"t": "txt", "v": v})


def partes_de(html: str) -> list[dict]:
    p = _Partes()
    p.feed(html or "")
    p.close()
    return p.partes


def cor_legivel(cor, padrao: str) -> str:
    """Clareia a cor do nome até dar contraste sobre o fundo escuro (azul-escuro e preto somem)."""
    cor = safe_color(cor, padrao).lstrip("#")
    if len(cor) in (3, 4):
        cor = "".join(c * 2 for c in cor)
    rgb = [int(cor[i:i + 2], 16) for i in (0, 2, 4)]
    while 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2] < 125:
        rgb = [min(255, c + 14) for c in rgb]
    return "#%02x%02x%02x" % tuple(rgb)


class Conversa(QObject):
    novas = Signal(int, list)          # tela, mensagens (id repetido = substitui)
    apagada = Signal(int, str)
    limpa = Signal(int)
    mudou = Signal(int)                # cabeçalho, conta ou estado
    encerrada = Signal(int, str)
    sessaoInvalida = Signal(str)
    aviso = Signal(str)
    devolve = Signal(int, str)         # texto que não foi enviado volta para o campo

    def __init__(self, tela: int, adapter, canal: dict, conta: dict | None, parent=None) -> None:
        super().__init__(parent)
        self.tela, self.adapter, self.conta = tela, adapter, conta
        self.estado, self.detalhe, self.fixada = "connecting", "", None
        self.secoes: list[dict] = []
        self._externos = None
        self._brutas: OrderedDict[str, dict] = OrderedDict()
        self._refs: dict[str, str] = {}
        self._fila: OrderedDict[str, dict] = OrderedDict()
        self._n = 0
        self._partes: list[str] = []        # partes que faltam de uma mensagem longa
        self._no_ar = ""                    # ref da parte que espera a resposta do servidor
        self._carregou = False
        self._prazo = QTimer(self)
        self._prazo.setSingleShot(True)
        self._prazo.setInterval(SEM_RESPOSTA_MS)
        self._prazo.timeout.connect(self._demorou)
        self._proxima = QTimer(self)
        self._proxima.setSingleShot(True)
        self._proxima.setInterval(ENTRE_PARTES_MS)
        self._proxima.timeout.connect(self._envia_parte)
        self._viva = True
        nome = canal.get("username") or canal.get("title") or canal.get("slug") or ""
        self.titulo = f"{getattr(adapter, 'panel_title_prefix', 'Chat') or 'Chat'} · {nome}"
        self._solta = QTimer(self)
        self._solta.setSingleShot(True)
        self._solta.setInterval(120)
        self._solta.timeout.connect(self._descarrega)

        a = adapter
        a.historyReady.connect(self._historico)
        a.messageReceived.connect(self._recebe)
        a.messageDeleted.connect(self._apaga)
        a.chatCleared.connect(self._limpa)
        a.pinnedChanged.connect(self._fixa)
        a.noticeReceived.connect(lambda t, tom: self._nota(t, tom))
        a.statusChanged.connect(self._status)
        a.emotesReady.connect(self._emotes)
        a.sendSucceeded.connect(self._enviada)
        a.sendFailed.connect(self._falhou)
        a.streamEvent.connect(lambda k, _p: self.encerrada.emit(self.tela, "A live terminou.") if k == "offline" else None)
        a.chatEnded.connect(lambda m: self.encerrada.emit(self.tela, m or "A live terminou."))
        a.authInvalid.connect(self.sessaoInvalida.emit)
        a.start(canal, conta)

    # ---- leitura -----------------------------------------------------------
    def resumo(self) -> dict:
        logado = bool(self.conta and self.conta.get("username"))
        dica = "Escreva no chat…"
        if not logado:
            dica = getattr(self.adapter, "logged_out_hint", "") or "Entre na sua conta para participar."
        else:
            dica = getattr(self.adapter, "composer_placeholder", "") or dica
        return {"tela": self.tela, "titulo": self.titulo, "estado": self.estado, "detalhe": self.detalhe,
                "logado": logado, "dica": dica.split(" (Enter")[0], "fixada": self.fixada, "temEmotes": bool(self.secoes),
                "vazio": str(getattr(self.adapter, "empty_history_text", "") or "Nenhuma mensagem ainda.") if self._carregou else ""}

    def mensagens(self) -> list[dict]:
        return [self._pronta(k, m) for k, m in self._brutas.items()]

    def emotes(self) -> list[dict]:
        return [{"titulo": s.get("title") or "", "emotes": [
                    {"nome": e.name, "u": e.url, "insere": e.token}
                    for e in s.get("emotes") or [] if e.url][:240]}
                for s in self.secoes if s.get("key") != "unicode"]

    def _pronta(self, chave: str, m: dict) -> dict:
        if m.get("_nota"):
            return {"id": chave, "nota": m["_nota"], "tom": m.get("_tom") or "muted"}
        s = cu.sender_of(m)
        ident = s.get("identity") if isinstance(s.get("identity"), dict) else {}
        ext = cu._as_external_set(self._externos)
        if ext and isinstance(m.get("body_parts"), (list, tuple)):
            corpo = cu.body_from_parts(m["body_parts"], external=ext)
        elif m.get("body_html") is not None:
            corpo = str(m["body_html"])
        elif (m.get("platform") or "kick") == "kick":
            corpo = cu.render_content_html(str(m.get("content") or ""), external=ext)
        else:
            corpo = cu._text_and_external_html(str(m.get("content") or ""), ext, 28)
        resp = m.get("reply") if isinstance(m.get("reply"), dict) else None
        if resp is None and m.get("type") == "reply":
            meta = cu.parse_metadata(m.get("metadata"))
            orig, autor = meta.get("original_message") or {}, meta.get("original_sender") or {}
            if isinstance(orig, dict) and orig:
                resp = {"username": autor.get("username"), "text": cu.plain_content(str(orig.get("content") or ""))}
        alto = m.get("highlight") if isinstance(m.get("highlight"), dict) else {}
        return {
            "id": chave, "hora": format_clock(m.get("created_at")) or str(m.get("time_text") or ""),
            "autor": str(m.get("display_name") or s.get("display_name") or s.get("username") or "desconhecido"),
            "cor": cor_legivel(m.get("color") or ident.get("color"), "#e8b48c"),
            "partes": partes_de(corpo), "rodape": html.unescape(re.sub(r"<[^>]+>", "", str(m.get("meta_html") or ""))),
            "resposta": f"{resp.get('username') or '?'}: {str(resp.get('text') or '')[:140]}" if resp else "",
            "selo": str(alto.get("label") or ""), "seloCor": safe_color(alto.get("color"), "#f59e0b"),
            "pendente": bool(m.get("_pendente")), "erro": str(m.get("_erro") or ""),
        }

    # ---- sinais do adaptador -------------------------------------------------
    def _guarda(self, m: dict) -> None:
        ref = str(m.get("ref") or cu.message_ref_of(m) or m.get("echo_ref") or "")
        mid = str(m.get("id") or "")
        chave = self._refs.get(ref) or (self._refs.get("#" + mid) if mid else None) or mid
        if not chave:
            self._n += 1
            chave = f"l{self._n}"
        if mid and chave != mid:
            self._refs["#" + mid] = chave
        self._brutas[chave] = m
        while len(self._brutas) > GUARDADAS:
            velha, _ = self._brutas.popitem(last=False)
            self._fila.pop(velha, None)
        if len(self._refs) > 400:
            self._refs = {k: v for k, v in self._refs.items() if v in self._brutas}
        self._fila[chave] = m
        if not self._solta.isActive():
            self._solta.start()

    def _descarrega(self) -> None:
        fila, self._fila = self._fila, OrderedDict()
        if fila and self._viva:
            self.novas.emit(self.tela, [self._pronta(k, m) for k, m in fila.items()])

    def _historico(self, lista: list) -> None:
        for m in lista or []:
            if isinstance(m, dict):
                self._recebe(m)
        self._carregou = True
        self.mudou.emit(self.tela)

    def _recebe(self, m: dict) -> None:
        if not isinstance(m, dict):
            return
        if m.get("type") in ("notice", "system"):
            self._nota(str(m.get("content") or m.get("text") or ""), str(m.get("tone") or "muted"))
        else:
            self._guarda(m)

    def _nota(self, texto: str, tom: str) -> None:
        if texto:
            self._guarda({"_nota": texto, "_tom": tom})

    def _apaga(self, mid: str) -> None:
        chave = self._refs.get("#" + str(mid), str(mid))
        self._fila.pop(chave, None)
        if self._brutas.pop(chave, None) is not None:
            self.apagada.emit(self.tela, chave)

    def _limpa(self) -> None:
        self._brutas.clear()
        self._fila.clear()
        self.limpa.emit(self.tela)

    def _fixa(self, m) -> None:
        pronta = self._pronta("fixada", m) if isinstance(m, dict) else None
        self.fixada = pronta if pronta and any(p["v"].strip() for p in pronta["partes"]) else None
        self.mudou.emit(self.tela)

    def _status(self, chave: str, detalhe: str) -> None:
        self.estado, self.detalhe = chave, detalhe
        self.mudou.emit(self.tela)

    def _emotes(self, secoes: list) -> None:
        self.secoes = [s for s in secoes or [] if isinstance(s, dict)]
        self._externos = external_map_from_sections(self.secoes) or None
        if self._externos and self._brutas:   # os emotes chegaram depois das mensagens: redesenha
            self._fila = OrderedDict(self._brutas)
            self._solta.start()
        self.mudou.emit(self.tela)

    # ---- envio ---------------------------------------------------------------
    def enviar(self, texto: str) -> None:
        limites = getattr(self.adapter, "message_limits", (500, 2048)) or (500, 2048)
        self._partes += cu.split_message(texto, int(limites[0]), int(limites[1]))
        if not self._no_ar and not self._proxima.isActive():
            self._envia_parte()

    def _envia_parte(self) -> None:
        if not self._partes or not self._viva:
            return
        parte, ref = self._partes.pop(0), str(uuid.uuid4())
        self._refs[ref] = self._no_ar = ref
        self._guarda(dict(self.adapter.pending_message(parte, self.conta), ref=ref, _pendente=True, _texto=parte))
        self._prazo.start()
        try:
            self.adapter.send(parte, ref)
        except Exception as exc:  # noqa: BLE001
            self._falhou(ref, str(exc))

    def _segue(self, ref: str) -> None:
        if ref == self._no_ar:
            self._no_ar = ""
            self._prazo.stop()
            if self._partes:
                self._proxima.start()

    def _demorou(self) -> None:
        # não é erro: a confirmação ainda pode chegar, então a fila segue e a mensagem fica à espera
        ref = self._no_ar
        m = self._brutas.get(ref)
        if m is not None and m.get("_pendente"):
            self._guarda({**m, "_erro": "aguardando confirmação do servidor"})
        self._segue(ref)

    def _enviada(self, ref: str, mid: str) -> None:
        m = self._brutas.get(ref)
        if m is not None:
            if mid:
                self._refs["#" + str(mid)] = ref
            if m.get("_pendente"):
                self._guarda({**m, "_pendente": False, "_erro": ""})
        self._segue(ref)

    def _falhou(self, ref: str, erro: str) -> None:
        m = self._brutas.get(ref)
        if m is not None and not m.get("_pendente"):
            return self._segue(ref)          # recusa atrasada de uma mensagem que já apareceu no chat
        erro = erro or "A mensagem não foi enviada."
        volta = ([str(m["_texto"])] if m is not None and m.get("_texto") else []) + (self._partes if ref == self._no_ar else [])
        if m is not None:
            self._guarda({**m, "_pendente": False, "_erro": erro})
        if ref == self._no_ar:
            self._partes = []
        self._segue(ref)
        if volta:
            self.devolve.emit(self.tela, " ".join(volta))
        self.aviso.emit(erro)
        if SESSAO_RECUSADA.search(erro):
            self.sessaoInvalida.emit(erro)

    def troca_conta(self, conta: dict | None) -> None:
        self.conta = conta
        try:
            self.adapter.set_account(conta)
        except Exception:  # noqa: BLE001
            pass
        self.mudou.emit(self.tela)

    def fechar(self) -> None:
        self._viva = False
        for t in (self._solta, self._prazo, self._proxima):
            t.stop()
        self.adapter.blockSignals(True)
        try:
            self.adapter.stop()
        except Exception:  # noqa: BLE001
            pass
        self.adapter.deleteLater()
        self.deleteLater()
