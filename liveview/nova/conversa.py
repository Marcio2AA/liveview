"""Chat de uma tela: recebe os sinais do ChatAdapter e entrega mensagens prontas para desenhar."""

from __future__ import annotations

import html
import re
import uuid
from collections import OrderedDict
from html.parser import HTMLParser

from .. import chat_utils as cu
from ..emotes import external_map_from_sections, unicode_emotes
from ..polls import poll_key, poll_subtitle
from ..util import ellipsis, format_clock, safe_color
from PySide6.QtCore import QObject, QTimer, Signal

GUARDADAS = 400              # com o chat na tela; nos outros chats abertos, só as últimas
GUARDADAS_ATRAS = 80
LENTO_MS = 3000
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


def regras_do_chat(canal: dict | None) -> str:
    canal = canal or {}
    modos = canal.get("chat_modes") or []
    if isinstance(modos, str):
        modos = [modos]
    sala = canal.get("chatroom") if isinstance(canal.get("chatroom"), dict) else {}
    if not modos and sala:                              # Kick
        modos = [nome for chave, nome in (("emotes_mode", "só emotes"), ("subscribers_mode", "só inscritos"),
                                          ("followers_mode", "só seguidores")) if sala.get(chave)]
        if sala.get("slow_mode"):
            modos.append(f"modo lento {sala.get('message_interval') or 5}s")
    return " · ".join(str(m) for m in modos)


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
        self.ativa = True                   # é o chat que está na tela
        self._fixada_oculta = ""
        self.enquete: dict | None = None
        self._enquetes_ocultas: set[str] = set()
        self._enquetes_vistas: set[str] = set()
        self._voto: tuple[str, int, int] | None = None      # enquete, opção pedida, opção marcada antes
        self._voto_falhou = -1
        self._voto_erro = ""
        self.raid: dict | None = None       # para onde este canal mandou a raid
        self._feitas = self._total = 0      # partes já mandadas e o total deste envio
        self.secoes: list[dict] = []
        self._externos = None
        self._brutas: OrderedDict[str, dict] = OrderedDict()
        self._refs: dict[str, str] = {}
        self._fila: OrderedDict[str, dict] = OrderedDict()
        self._n = 0
        self._partes: list[str] = []        # partes que faltam de uma mensagem longa
        self.por_devolver = ""              # texto recusado que ainda não voltou para o campo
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
        self._lento = QTimer(self)
        self._lento.setSingleShot(True)
        self._lento.setInterval(LENTO_MS)
        self._lento.timeout.connect(self._esta_lento)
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
        a.raidSent.connect(self._raid)
        a.streamEvent.connect(self._evento)
        a.pollUpdated.connect(self._enquete)
        a.voteFinished.connect(self._votou)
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
                "logado": logado, "dica": dica.split(" (Enter")[0], "fixada": self.fixada,
                "regras": regras_do_chat(getattr(self.adapter, "channel", None)),
                "restricao": str(getattr(self.adapter, "restricao", "") or ""), "enquete": self._cartao_enquete(logado),
                "envio": [self._feitas, self._total], "nEmotes": sum(len(s.get("emotes") or []) for s in self.secoes),
                "vazio": str(getattr(self.adapter, "empty_history_text", "") or "Nenhuma mensagem ainda.") if self._carregou else ""}

    def mensagens(self) -> list[dict]:
        return [self._pronta(k, m) for k, m in self._brutas.items()]

    def emotes(self) -> list[dict]:
        secoes = [{"titulo": s.get("title") or "", "emotes": [
                      {"nome": e.name, "u": e.url, "insere": e.token, "inscritos": bool(e.subscribers_only)}
                      for e in s.get("emotes") or [] if e.url]}
                  for s in self.secoes if s.get("key") != "unicode"]
        return [s for s in secoes if s["emotes"]] + [{"titulo": "Unicode", "emotes": [
            {"nome": e.name, "u": "", "insere": e.name} for e in unicode_emotes()]}]

    def partes(self, texto: str) -> dict:
        limites = getattr(self.adapter, "message_limits", (500, 2048)) or (500, 2048)
        plano = cu.plan_chunks(texto, int(limites[0]), int(limites[1]))
        return {"partes": plano["chunks"], "letras": plano["chars"], "limite": int(limites[0])}

    def _pronta(self, chave: str, m: dict) -> dict:
        if m.get("_nota"):
            return {"id": chave, "nota": m["_nota"], "tom": m.get("_tom") or "muted", "raid": m.get("_raid") or ""}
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
            autor = autor if isinstance(autor, dict) else {}
            if isinstance(orig, dict) and orig:
                resp = {"username": autor.get("username"), "text": cu.plain_content(str(orig.get("content") or ""))}
        alto = m.get("highlight") if isinstance(m.get("highlight"), dict) else {}
        return {
            "id": chave, "hora": format_clock(m.get("created_at")) or str(m.get("time_text") or ""),
            "autor": str(m.get("display_name") or s.get("display_name") or s.get("username") or "desconhecido"),
            "cor": cor_legivel(m.get("color") or ident.get("color"), "#e8b48c"),
            "partes": partes_de(corpo), "rodape": "enviando… o servidor está demorando" if m.get("_pendente") and m.get("_lento")
            else html.unescape(re.sub(r"<[^>]+>", "", str(m.get("meta_html") or ""))),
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
        self._corta()
        if len(self._refs) > 400:
            self._refs = {k: v for k, v in self._refs.items() if v in self._brutas}
        self._fila[chave] = m
        if not self._solta.isActive():
            self._solta.start()

    def _corta(self) -> None:
        while len(self._brutas) > (GUARDADAS if self.ativa else GUARDADAS_ATRAS):
            velha, _ = self._brutas.popitem(last=False)
            self._fila.pop(velha, None)

    def na_tela(self, sim: bool) -> None:
        self.ativa = sim
        self._corta()

    def _evento(self, tipo: str, _dados) -> None:
        if tipo == "offline":
            self.encerrada.emit(self.tela, "A live terminou.")
        elif tipo == "modes":
            self.mudou.emit(self.tela)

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

    def _raid(self, d: dict) -> None:
        """Cada fase da raid tira o aviso anterior e entra no fim do chat, à vista."""
        chave = f"raid:{d['id']}"
        self._apaga(chave)
        self.raid = None if d["cancelada"] else {**d, "chave": chave, "plataforma": self.adapter.platform}
        self._guarda({"id": chave, "_nota": d["texto"], "_tom": "muted" if d["cancelada"] else "accent",
                      "_raid": "" if d["cancelada"] else d["nome"]})

    def _apaga(self, mid: str) -> None:
        chave = self._refs.get("#" + str(mid), str(mid))
        self._fila.pop(chave, None)
        if self._brutas.pop(chave, None) is not None:
            self.apagada.emit(self.tela, chave)

    def _limpa(self) -> None:
        self._brutas.clear()
        self._fila.clear()
        self.fixada = None
        self.limpa.emit(self.tela)
        self.mudou.emit(self.tela)
        self._nota("O chat foi limpo pelo moderador.", "muted")

    def _fixa(self, m) -> None:
        pronta = self._pronta("fixada", m) if isinstance(m, dict) else None
        self.fixada = pronta if pronta and any(p["v"].strip() for p in pronta["partes"]) else None
        if self.fixada and self._marca(self.fixada) == self._fixada_oculta:
            self.fixada = None
        self.mudou.emit(self.tela)

    @staticmethod
    def _marca(m: dict) -> str:
        return m["autor"] + "".join(p["v"] for p in m["partes"])

    def esconde_fixada(self) -> None:
        if self.fixada:
            self._fixada_oculta, self.fixada = self._marca(self.fixada), None
            self.mudou.emit(self.tela)

    # ---- enquetes ------------------------------------------------------------
    def _enquete(self, enquete: dict) -> None:
        pid = poll_key(enquete) if isinstance(enquete, dict) else ""
        if not pid:
            return
        fechada = bool(enquete.get("closed")) or enquete.get("event") == "close"
        opcoes = [dict(c) for c in enquete.get("choices") or []]
        if self._voto and self._voto[0] == pid:            # o voto a caminho continua marcado
            for c in opcoes:
                c["selected"] = int(c.get("index") or 0) == self._voto[1]
        if fechada and not enquete.get("meta_text") and not any(c.get("has_vote_data") or c.get("selected") for c in opcoes):
            if self.enquete and poll_key(self.enquete) == pid:
                self.enquete = None                        # terminou sem resultado: só some
            return self.mudou.emit(self.tela)
        if self.enquete is None or poll_key(self.enquete) != pid:
            self._voto_erro, self._voto_falhou = "", -1
        self.enquete = {**enquete, "closed": fechada, "choices": opcoes}
        if pid not in self._enquetes_ocultas and enquete.get("event") == "open" and pid not in self._enquetes_vistas:
            self._enquetes_vistas.add(pid)
            self._nota(f"Nova enquete no chat: {ellipsis(str(enquete.get('question') or ''), 90)}", "accent")
        self.mudou.emit(self.tela)

    def _cartao_enquete(self, logado: bool) -> dict | None:
        q = self.enquete
        if not q or poll_key(q) in self._enquetes_ocultas:
            return None
        votos, fechada = int(q.get("total_votes") or 0), bool(q["closed"])
        votou = any(c.get("selected") for c in q["choices"])
        votando = bool(self._voto and self._voto[0] == poll_key(q))
        mostra = fechada or votou or votos > 0
        if fechada:
            texto = "Enquete encerrada. Este é o resultado final."
        elif self._voto_erro:
            texto = self._voto_erro
        elif not logado:
            texto = "Entre na sua conta para votar."
        elif votando:
            texto = "Registrando seu voto…"
        else:
            texto = "Você votou. O resultado se atualiza sozinho." if votou else "Escolha uma opção para votar."
        return {
            "id": poll_key(q), "fechada": fechada, "pode": logado and not fechada and not votando, "logado": logado, "texto": texto,
            "erro": bool(self._voto_erro) and not fechada, "refazer": self._voto_falhou if self._voto_erro and logado and not fechada else -1,
            "sobre": " · ".join(t for t in (poll_subtitle(q), f"{votos} voto{'s' if votos != 1 else ''}" if votos > 0 else "sem votos ainda") if t),
            "pergunta": partes_de(str(q.get("question_html") or html.escape(str(q.get("question") or "")))),
            "opcoes": [{"i": int(c.get("index") or 0), "partes": partes_de(str(c.get("html") or html.escape(str(c.get("text") or "")))),
                        "minha": bool(c.get("selected")), "pct": int(c.get("percent") or 0) if mostra else -1} for c in q["choices"]],
        }

    def votar(self, opcao: int) -> None:
        q = self.enquete
        if not q or q["closed"] or self._voto:
            return
        antes = next((int(c.get("index") or 0) for c in q["choices"] if c.get("selected")), -1)
        if antes == opcao:
            return
        self._voto, self._voto_erro, self._voto_falhou = (poll_key(q), opcao, antes), "", -1
        self._marca_opcao(opcao)
        try:
            self.adapter.vote(poll_key(q), opcao)
        except Exception as exc:  # noqa: BLE001
            self._votou(poll_key(q), opcao, False, str(exc))

    def _marca_opcao(self, opcao: int) -> None:
        self.enquete = {**self.enquete, "choices": [{**c, "selected": int(c.get("index") or 0) == opcao} for c in self.enquete["choices"]]}
        self.mudou.emit(self.tela)

    def _votou(self, pid: str, _opcao: int, certo: bool, erro: str) -> None:
        if not self._voto or self._voto[0] != pid:
            return
        (_pid, pedida, antes), self._voto = self._voto, None
        atual = poll_key(self.enquete) == pid
        if certo:
            if atual:
                self._nota(f"Voto registrado na enquete: {ellipsis(str(self.enquete.get('question') or ''), 70)}", "accent")
            return self.mudou.emit(self.tela)
        erro = erro or "Não foi possível registrar o voto."
        if atual:
            self._voto_erro, self._voto_falhou = erro, pedida
            self._marca_opcao(antes)
        if SESSAO_RECUSADA.search(erro):
            self.sessaoInvalida.emit(erro)

    def esconde_enquete(self) -> None:
        if self.enquete:
            self._enquetes_ocultas.add(poll_key(self.enquete))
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
        novas = cu.split_message(texto, int(limites[0]), int(limites[1]), manter_linhas=getattr(self.adapter, "multilinha", False) is True)
        self._partes += novas
        self._total += len(novas)
        if not self._no_ar and not self._proxima.isActive():
            self._envia_parte()

    def _envia_parte(self) -> None:
        if not self._partes or not self._viva:
            return
        parte, ref = self._partes.pop(0), str(uuid.uuid4())
        self._refs[ref] = self._no_ar = ref
        self._guarda(dict(self.adapter.pending_message(parte, self.conta), ref=ref, _pendente=True, _texto=parte))
        self._feitas += 1
        self.mudou.emit(self.tela)
        self._prazo.start()
        self._lento.start()
        try:
            self.adapter.send(parte, ref)
        except Exception as exc:  # noqa: BLE001
            self._falhou(ref, str(exc))

    def _segue(self, ref: str) -> None:
        if ref == self._no_ar:
            self._no_ar = ""
            self._prazo.stop()
            self._lento.stop()
            if self._partes:
                self._proxima.start()
            else:
                self._feitas = self._total = 0
                self.mudou.emit(self.tela)

    def _esta_lento(self) -> None:
        m = self._brutas.get(self._no_ar)
        if m is not None and m.get("_pendente"):
            self._guarda({**m, "_lento": True})

    def _demorou(self) -> None:
        # não é erro: a confirmação ainda pode chegar, então a fila segue e a mensagem fica à espera
        ref = self._no_ar
        m = self._brutas.get(ref)
        if m is not None and m.get("_pendente"):
            self._guarda({**m, "_erro": "aguardando confirmação do servidor", "_lento": False})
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
        for t in (self._solta, self._prazo, self._lento, self._proxima):
            t.stop()
        self.adapter.blockSignals(True)
        try:
            self.adapter.stop()
        except Exception:  # noqa: BLE001
            pass
        self.adapter.deleteLater()
        self.deleteLater()
