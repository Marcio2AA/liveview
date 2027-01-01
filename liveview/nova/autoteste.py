"""Autoteste da interface: `liveview --self-test [MIDIA]`.

Abre a janela com uma plataforma de mentira (sem rede e sem as contas do usuário), espera a página
desenhar os cartões e, com um vídeo local, clica em um deles e confere se a imagem aparece no lugar
que a página pediu. Depois abre o YouTube Music, toca o mesmo arquivo só com áudio e confere a barra
e a fila. Roda no CI e nos pacotes de Linux, Windows e macOS.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time


def roda(midia: str, saida: str = "") -> int:
    r: dict = {"ok": False, "sistema": sys.platform, "etapa": "abrir"}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as pasta:
        os.environ["LIVEVIEW_CONFIG_DIR"] = pasta
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        if os.environ["QT_QPA_PLATFORM"] == "offscreen":
            os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")   # não há tela para a GPU
        os.environ.setdefault("LIVEVIEW_VIDEO_BACKEND", "libmpv")   # no Linux o mpv externo exige X11
        os.environ["LIVEVIEW_SEM_SOM"] = "1"
        try:
            _testa(midia, r)
        except Exception as exc:  # noqa: BLE001
            r["erro"] = f"{type(exc).__name__}: {exc}"
    if saida:
        with open(saida, "w", encoding="utf-8") as fh:
            json.dump(r, fh, ensure_ascii=False, indent=2)
    print("SELFTEST " + json.dumps(r, ensure_ascii=False), flush=True)
    return 0 if r["ok"] else 1


def _testa(midia: str, r: dict) -> None:
    if midia and not os.path.isfile(midia):
        raise FileNotFoundError(midia)
    from .janela import Janela                       # o QtWebEngine vem antes do QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from ..platforms.base import PlaybackPlan, StreamRequest
    from . import itens, musica, ponte

    class Plataforma:
        color, account = "#53fc18", None

        def load_saved_account(self): return None
        def request_from_item(self, i): return StreamRequest(platform=i["platform"], kind="vod", id=i["id"], title=i["title"], channel="teste")
        def resolve(self, _req, **_k): return PlaybackPlan(url=os.path.abspath(midia), is_live=False, title="Vídeo de teste")
        def create_chat(self, _req): return None
        def is_live(self, _req): return True
        def resolve_audio(self, _v, _q="alta"): return self.resolve(None)
        client = None

    def plataforma(ident):
        return type(ident, (Plataforma,), {"id": ident, "name": ident.title()})

    faixas = [{"tipo": "faixa", "id": f"musica0000{i}", "titulo": f"Música {i}", "sub": "Banda", "artistas": [{"nome": "Banda", "ref": "UCx"}], "artista": "Banda", "album": None,
               "capa": "", "dur": "0:02", "extra": "", "lista": "", "params": "", "explicito": False, "gostei": "", "svid": "", "fora": False, "video": False} for i in range(3)]

    class ClienteMusica:
        def __init__(self, _yt): pass
        def navega(self, _ref, _params=""):
            return {"cab": {}, "mais": "", "assuntos": [], "paises": None, "aviso": "", "secoes": [
                {"titulo": "Músicas", "acima": "", "forma": "faixas", "itens": faixas, "mais": None, "tudo": None, "continua": ""}]}
        def fila(self, **_k): return {"faixas": faixas, "atual": 0, "lista": "RDteste", "mais": "", "radio": None, "abas": {"letra": "L"}, "gostei": ""}
        def letra(self, _ref): return {"linhas": [[0.0, 1.0, "Verso 1"], [1.0, 2.0, "Verso 2"]], "texto": "", "fonte": "Teste"}

    musica.MusicClient = ClienteMusica
    ponte.KickAdapter, ponte.TwitchAdapter, ponte.YouTubeAdapter = map(plataforma, ("kick", "twitch", "youtube"))
    itens.seguidos = lambda _ad, _reg: []
    ponte.youtube.detalhes = lambda _ad, _reg, vid: {
        "id": vid, "titulo": "Vídeo de teste", "dados": "10 visualizações", "aovivo": False, "canal": "teste", "ref": "UCx", "avatar": "", "inscritos": "1 mil inscritos",
        "inscrito": False, "gostei": "INDIFFERENT", "curtidas": "10", "sobre": "Descrição", "proximos": []}

    def vitrine(ad, reg, _idioma="pt", cursor=""):
        """Três cartões; na Twitch, três páginas de doze, com o último de uma repetido na seguinte."""
        n = int(cursor or 0)
        faixa = range(max(0, n * 12 - 1), n * 12 + 12) if ad.id == "twitch" else range(3)
        return {"titulo": "Teste", "cursor": str(n + 1) if ad.id == "twitch" and n < 2 else "", "itens": [
            reg.cartao({"platform": ad.id, "kind": "vod", "id": f"v{i}", "title": f"Vídeo {i}", "channel": "teste"}) for i in faixa],
            **({"assuntos": [{"nome": "Tudo", "token": ""}], "shorts": [reg.cartao({"platform": ad.id, "kind": "video", "id": "curto", "title": "Curto", "channel": "teste", "short": True})]} if ad.id == "youtube" else {})}

    itens.vitrine = vitrine

    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings, True)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    janela = Janela()
    janela.resize(1200, 760)
    janela.show()

    def espera(etapa: str, pronto, prazo: float = 30.0):
        r["etapa"] = etapa
        fim = time.monotonic() + prazo
        while time.monotonic() < fim:
            app.processEvents()
            valor = pronto()
            if valor:
                return valor
            time.sleep(0.02)
        raise TimeoutError(f"não terminou: {etapa}")

    def js(codigo: str):
        caixa: list = []
        janela._pagina.runJavaScript(codigo, caixa.append)
        espera(r["etapa"], lambda: caixa, 10)
        return caixa[0]

    try:
        r["etapa"] = "página"
        espera("página", lambda: js("document.querySelectorAll('.cartao').length") == 3)
        r["cartoes"] = 3
        espera("tour na primeira abertura", lambda: js("tourAberto()"))

        def percorre_tour(area: str) -> int:             # `area`: o retângulo de onde o diálogo não pode sair
            passos = int(js("T.passos.length"))
            for i in range(passos):
                if js("T.i") != i or not js(f"((c, a) => c.x >= a.x && c.y >= a.y && c.right <= a.right && c.bottom <= a.bottom)(document.getElementById('tourCaixa').getBoundingClientRect(), {area})"):
                    raise AssertionError(f"o passo {i + 1} do tour não aparece inteiro")
                js("document.querySelector('#tourCaixa .bt.forte').click()")
            espera("fechar o tour", lambda: not js("tourAberto()"))
            return passos

        r["tour"] = percorre_tour("{x: 0, y: 0, right: innerWidth, bottom: innerHeight}")
        if midia:
            mv = janela.ponte.mv
            js("document.querySelector('.cartao .capa').click()")
            espera("vídeo tocando", lambda: mv.slots[0].status == "playing" and mv.isVisible())
            lugar = json.loads(js("JSON.stringify(document.getElementById('palco').getBoundingClientRect())"))
            g = mv.geometry()
            r["pedido"], r["video"] = [round(lugar[k]) for k in ("x", "y", "width", "height")], [g.x(), g.y(), g.width(), g.height()]
            r["etapa"] = "posição do vídeo"
            if any(abs(a - b) > 2 for a, b in zip(r["pedido"], r["video"])):
                raise AssertionError("o vídeo não está onde a página pediu")

            def imagem() -> bool:
                q = mv.grab().toImage()
                return any(q.pixel(x, y) & 0xFFFFFF for x in range(20, q.width() - 20, 40) for y in range(20, q.height() - 20, 40))

            espera("imagem do vídeo", imagem)
            js("document.getElementById('fecharTela').click()")
            espera("fechar a tela", lambda: mv.is_empty() and not mv.isVisible())
            js("[...document.querySelectorAll('#plataformas button')].at(-1).click()")
            espera("vídeos do YouTube", lambda: js("A.plataforma === 'youtube' && document.querySelectorAll('.cartao').length === 3"))
            js("document.querySelector('.cartao .capa').click()")
            espera("tour do vídeo do YouTube", lambda: js("tourAberto() && T.passos === PASSOS_VIDEO"))
            r["tour_video"] = percorre_tour("document.getElementById('painel').getBoundingClientRect()")
            js("mostra('inicio')")
            espera("Short com o botão de nova tela", lambda: js("document.querySelectorAll('.short .mais').length") == 1)
            js("document.querySelector('.short .mais').click()")
            espera("Short em nova tela", lambda: js("A.st.telas.length") == 2 and all(x.status in ("playing", "ended") for x in mv.slots[:2])
                   and [x.request.id for x in mv.slots[:2]] == ["v0", "curto"])   # o vídeo de 2 s pode já ter acabado
            r["short_em_nova_tela"] = True
            for resta in (1, 0):
                js("document.getElementById('fecharTela').click()")
                espera("fechar o vídeo do YouTube", lambda: js("A.st.telas.length") == resta)
            espera("esconder o vídeo", lambda: mv.is_empty() and not mv.isVisible())
        js("vaiPara('twitch')")
        espera("primeira página do Em alta", lambda: js("A.plataforma === 'twitch' && document.querySelectorAll('.cartao').length") >= 12)

        def rola() -> bool:
            js("document.getElementById('inicio').scrollTop = 1e6")
            return js("document.querySelector('#corpo .situacao span').textContent.endsWith('fim da lista')")

        espera("mais lives ao rolar", rola)
        r["rolagem"] = int(js("document.querySelectorAll('.cartao').length"))
        if r["rolagem"] != 36:
            raise AssertionError(f"a rolagem trouxe {r['rolagem']} cartões em vez de 36")
        r["etapa"] = "YouTube Music"
        js("[...document.querySelectorAll('#plataformas button')].at(-1).click()")       # YouTube
        js("[...document.querySelectorAll('#secoes button')].at(-1).click()")            # YouTube Music
        espera("músicas na página", lambda: js("document.querySelectorAll('.mLinha').length") == 3)
        if midia:
            t = janela.ponte.musica.t
            js("document.querySelector('.mLinha .mNome').click()")
            espera("música tocando", lambda: t.tocando and not t.carregando and t.posicao()[0] > 0.2 and js("!document.getElementById('musica').hidden"))
            js("document.getElementById('mAbre').click()")
            espera("fila na página", lambda: js("document.querySelectorAll('#tFila .mLinha').length") == 3)
            js("document.querySelector('[data-taba=letra]').click()")
            espera("letra acompanhando", lambda: js("(document.querySelector('.verso.on') || {}).textContent"))
            espera("música seguinte", lambda: t.i >= 1)
            js("document.getElementById('mFecha').click()")
            espera("fechar a música", lambda: not t.fila and js("document.getElementById('musica').hidden"))
            r["musica"] = True
        r["ok"], r["etapa"] = True, "fim"
    finally:
        janela.close()
        janela.libera_pagina()
