"""Interface nova: links, mensagens do chat, contas e cartões, sem rede e sem página."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from liveview.platforms.base import ChatAdapter, PlaybackPlan, StreamRequest
from liveview import app as entrada
from liveview import updater, video
from liveview.nova import historico, youtube
from liveview.nova import ponte as modulo_ponte
from liveview.nova.conversa import Conversa, cor_legivel, partes_de, regras_do_chat
from liveview.nova.itens import Registro, buscar, canal, categorias, ler_abertura, ler_link, lives_da_categoria, seguidos, vitrine
from liveview.nova.seguir import segue
from liveview.platforms.youtube import YouTubeAdapter, _proxima, parse_channel_renderer

_APP = QApplication.instance() or QApplication([])


class Falso(ChatAdapter):
    platform = "twitch"

    def start(self, canal, conta): self.enviadas = []
    def stop(self): pass
    def send(self, texto, ref): self.enviadas.append((texto, ref))


class NovaInterfaceTests(unittest.TestCase):
    def conversa(self):
        c = Conversa(0, Falso(), {"username": "x"}, {"username": "eu"})
        saida = []
        c.novas.connect(lambda _t, m: saida.extend(m))
        return c, c.adapter, saida

    def test_links(self):
        for texto, certo in {
            "https://www.youtube.com/watch?v=dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"),
            "https://www.youtube.com/watch?app=desktop&v=dQw4w9WgXcQ&t=3": ("video", "youtube", "dQw4w9WgXcQ"),
            "https://youtu.be/dQw4w9WgXcQ?si=abc": ("video", "youtube", "dQw4w9WgXcQ"),
            "youtube.com/shorts/dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"),
            "https://www.youtube.com/@LofiGirl": ("canal", "youtube", "@LofiGirl"), "https://www.youtube.com/@AbcdefghijK": ("canal", "youtube", "@AbcdefghijK"),
            "https://www.youtube.com/playlist?list=PLabcdefghi": None,
            "https://kick.com/Gaules": ("canal", "kick", "gaules"), "twitch.tv/alanzoka": ("canal", "twitch", "alanzoka"),
            "https://www.twitch.tv/videos/123456": ("video", "twitch", "123456"), "gaules": None, "watch dogs legion": None,
        }.items():
            self.assertEqual(ler_link(texto), certo, texto)

    def test_links_de_canal_e_video(self):
        uc = "UC" + "x" * 22
        for texto, certo in {
            "https://www.youtube.com/@LofiGirl": ("canal", "youtube", "@LofiGirl"),
            "https://www.youtube.com/@LofiGirl/streams": ("canal", "youtube", "@LofiGirl"),
            "https://www.youtube.com/c/abcdefghijk": ("canal", "youtube", "c/abcdefghijk"),
            f"youtube.com/channel/{uc}/videos": ("canal", "youtube", uc),
            "https://www.youtube.com/embed/abcdefghijk": ("video", "youtube", "abcdefghijk"),
            "https://www.twitch.tv/videos/2300000000": ("video", "twitch", "2300000000"),
            "https://www.twitch.tv/gaules/video/2300000000?t=1h": ("video", "twitch", "2300000000"),
            "https://clips.twitch.tv/Abc": None,
            "https://www.twitch.tv/gaules": ("canal", "twitch", "gaules"),
        }.items():
            self.assertEqual(ler_link(texto), certo, texto)
        self.assertEqual(ler_abertura("https://www.twitch.tv/videos/23"), ("video", "twitch", "23"))

    def test_canal_de_nome_exato_vem_primeiro(self):
        ad = mock.Mock(id="twitch", account=None)
        ad.search.return_value = [{"login": "alanzokafan", "is_live": True}, {"login": "alanzoka", "is_live": False}]
        from liveview.nova.itens import buscar
        self.assertEqual([c["ref"] for c in buscar(ad, Registro(), "Alanzoka")["canais"]], ["alanzoka", "alanzokafan"])

    def test_abertura_pela_linha_de_comando(self):
        for texto, certo in {
            "": None, "xqc": ("canal", "kick", "xqc"), "@Gaules": ("canal", "kick", "Gaules"),
            "twitch:Alanzoka": ("canal", "twitch", "alanzoka"), "youtube:dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"),
            "dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"), "youtube:@LofiGirl": ("canal", "youtube", "@LofiGirl"),
            "https://www.youtube.com/@LofiGirl": ("canal", "youtube", "@LofiGirl"),
            "https://kick.com/xqc": ("canal", "kick", "xqc"), "https://youtu.be/dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"),
            "youtube:lofi hip hop": ("busca", "youtube", "lofi hip hop"),
        }.items():
            self.assertEqual(ler_abertura(texto), certo, texto)

    def test_nomes_escuros_ficam_legiveis(self):
        for cor in ("#000", "#0000ff", "#400000"):
            r, g, b = (int(cor_legivel(cor, "#fff")[i:i + 2], 16) for i in (1, 3, 5))
            self.assertGreaterEqual(0.2126 * r + 0.7152 * g + 0.0722 * b, 125)
        self.assertEqual(cor_legivel("#ff7a1a", "#fff"), "#ff7a1a")

    def test_partes_nao_carregam_html(self):
        p = partes_de('<b>oi</b> &lt;script&gt; <a href="javascript:x">mau</a> <a href="https://a.b">bom</a><img src="http://x/y.png" alt="z">')
        self.assertEqual([x["t"] for x in p], ["txt", "link", "txt"])
        self.assertIn("<script>", p[0]["v"])

    def test_envio_eco_e_falha(self):
        c, a, saida = self.conversa()
        c.enviar("olá")
        ref = a.enviadas[0][1]
        self.assertTrue(c.mensagens()[0]["pendente"])
        a.sendSucceeded.emit(ref, "77")
        a.messageReceived.emit({"id": "77", "platform": "twitch", "content": "olá", "sender": {"username": "eu"}})
        self.assertEqual(len(c.mensagens()), 1)
        self.assertFalse(c.mensagens()[0]["pendente"])
        a.messageDeleted.emit("77")
        self.assertEqual(c.mensagens(), [])
        c.enviar("de novo")
        a.sendFailed.emit(a.enviadas[1][1], "modo lento")
        self.assertEqual(c.mensagens()[0]["erro"], "modo lento")

    def test_limite_e_limpeza(self):
        c, a, _ = self.conversa()
        a.historyReady.emit([{"id": str(i), "platform": "twitch", "content": "m"} for i in range(450)])
        self.assertEqual(len(c.mensagens()), 400)
        a.chatCleared.emit()
        self.assertEqual([m.get("nota") for m in c.mensagens()], ["O chat foi limpo pelo moderador."])

    def test_registro(self):
        r = Registro()
        c = r.cartao({"platform": "youtube", "kind": "video", "id": "abc", "title": "t", "duration_text": "1:00"})
        self.assertTrue(c["tocavel"])
        self.assertEqual(r.pega(c["chave"])["id"], "abc")


class JanelaFalsa(QWidget):
    cheia, barra_visivel, some, loader = False, True, False, None

    def vigia_barra(self, no_player=None): pass

    def titulo(self, canal): self.canal = canal
    def sai_da_cheia(self): pass
    def alterna_cheia(self): pass


class ContasTests(unittest.TestCase):
    """A sessão salva é a mesma da interface atual: só pode ser apagada quando venceu de verdade."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tarefas = []
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": tmp.name}),
                  mock.patch.object(video, "_x11_load", lambda: False),
                  mock.patch.object(modulo_ponte, "run_async", lambda fn, **k: self.tarefas.append((fn, k)))):
            p.start()
            self.addCleanup(p.stop)
        janela = JanelaFalsa()
        self.addCleanup(lambda: _APP.sendPostedEvents(None, QEvent.DeferredDelete))
        self.ponte = modulo_ponte.Ponte(janela, "twitch:alanzoka")
        self.addCleanup(self.ponte.encerrar)
        self.ad = mock.Mock(id="kick", account={"username": "eu"})
        self.ad.name, self.ad.color = "Kick", "#53fc18"
        self.ad.display_name.return_value = "eu"
        self.ad.account_subtitle.return_value = "Conta conectada"
        self.ponte.adaptadores["kick"] = self.ad
        self.eventos = []
        self.ponte.canal.evento.connect(lambda n, d: self.eventos.append((n, json.loads(d))))

    def termina(self, resultado):
        self.tarefas.pop()[1]["on_done"](resultado)

    def test_sessao_valida_nao_sai_da_conta(self):
        self.ponte._valida_sessao("kick")
        self.termina({"username": "eu"})
        self.ad.logout.assert_not_called()
        self.ponte._valida_sessao("kick")
        self.assertEqual(self.tarefas, [])          # uma conferência por execução

    def test_sessao_vencida_pede_novo_login(self):
        self.ponte._valida_sessao("kick")
        self.termina(None)
        self.ad.logout.assert_called_once()
        self.assertIn("aviso", [n for n, _ in self.eventos])

    def test_falha_de_rede_nao_sai_da_conta(self):
        self.ponte._valida_sessao("kick")
        self.tarefas.pop()[1]["on_error"]("sem rede", "")
        self.ponte._sessao_invalida("kick")
        self.tarefas.pop()[1]["on_error"]("sem rede", "")
        self.ad.logout.assert_not_called()

    def test_pedido_recusado_renova_antes_de_sair(self):
        self.ponte._sessao_invalida("kick")
        self.ponte._sessao_invalida("kick")
        self.assertEqual(len(self.tarefas), 1)      # uma renovação de cada vez
        self.termina(True)
        self.ad.logout.assert_not_called()
        self.ponte._sessao_invalida("kick")
        self.assertEqual(self.tarefas, [])          # conta recém-confirmada: não entra em laço com a página
        self.ponte._renovou.clear()
        self.ponte._sessao_invalida("kick")
        self.termina(False)
        self.ad.logout.assert_called_once()

    def test_troca_de_conta_durante_a_conferencia(self):
        self.ponte._valida_sessao("kick")
        self.ad.account = {"username": "outro"}
        self.termina(None)
        self.ad.logout.assert_not_called()

    def test_inicio_leva_o_canal_da_linha_de_comando_uma_vez(self):
        for certo in ({"tipo": "canal", "plataforma": "twitch", "alvo": "alanzoka"}, None):
            self.ponte.canal.chamar("iniciar", "[]", 1)
            self.assertEqual(next(d for n, d in reversed(self.eventos) if n == "resposta")["dados"]["abrir"], certo)

    def test_vale_o_ultimo_clique_de_qualidade(self):
        mv, s = self.ponte.mv, self.ponte.mv.slots[0]
        s.request, s.plan, s.variant_id, s.status = StreamRequest(platform="kick", kind="live", id="1"), PlaybackPlan(url="x"), None, "playing"
        pedidos = []
        mv._run_resolve = lambda _i, _g, _r, qualidade, _a, **_k: pedidos.append(qualidade)
        s.occupied = True
        for q in ("480", "480", "", "480"):
            self.ponte.m_qualidade(0, q)
        self.assertEqual(pedidos, ["480", None, "480"])
        self.assertEqual((self.ponte._qualidade(s), self.ponte._pendente(s)), ("480", True))
        mv.streamReloaded.emit(0, s.plan)
        self.assertEqual((self.ponte._qualidade(s), self.ponte._pendente(s)), ("", False))
        self.ponte.m_qualidade(0, "720")
        mv._on_resolve_error(0, s.generation - 1, s.request, "antiga", initial=False)
        self.assertTrue(self.ponte._pendente(s))
        mv._on_resolve_error(0, s.generation, s.request, "falhou", initial=False)
        self.assertEqual((self.ponte._qualidade(s), self.ponte._pendente(s)), ("", False))

    def test_bloqueio_abre_o_navegador_e_confirma_sozinho(self):
        erro = OSError("só pelo navegador")
        erro.blocked = True
        self.ad.follow.side_effect = erro
        with mock.patch("liveview.nova.seguir.QDesktopServices.openUrl", return_value=True) as abre, \
                mock.patch("liveview.nova.seguir.run_async", lambda fn, **k: self.tarefas.append((fn, k))):
            self.ponte.canal.chamar("seguir", json.dumps(["kick", "gaules", True]), 7)
            fn, k = self.tarefas.pop()
            k["on_done"](fn())
            self.assertEqual(abre.call_args[0][0].toString(), "https://kick.com/gaules")
            self.assertIn({"id": 7, "ok": True, "dados": None}, [d for n, d in self.eventos if n == "resposta"])
            for resposta in (False, True):                     # ainda não clicou; clicou
                self.ad.is_following.return_value = resposta
                self.ponte._navegador._confere()
                fn, k = self.tarefas.pop()
                self.assertNotIn("seguiu", [n for n, _ in self.eventos])
                k["on_done"](fn())
        self.assertIn(("seguiu", {"plataforma": "kick", "ref": "gaules", "seguindo": True}), self.eventos)
        self.assertIsNone(self.ponte._navegador._espera)

    def test_erro_comum_ao_seguir_nao_abre_o_navegador(self):
        erro = OSError("sem rede")
        self.ad.follow.side_effect = erro
        with mock.patch("liveview.nova.seguir.QDesktopServices.openUrl") as abre:
            self.ponte.canal.chamar("seguir", json.dumps(["kick", "gaules", True]), 7)
            with self.assertRaises(OSError):
                self.tarefas.pop()[0]()
        abre.assert_not_called()

    def test_segue_confere_pela_lista_quando_nao_ha_resposta(self):
        self.ad.is_following.return_value = None
        self.ad.get_followed.return_value = [{"slug": "Gaules"}]
        self.assertTrue(segue(self.ad, "gaules"))
        self.assertFalse(segue(self.ad, "outro"))

    def test_categorias_e_lives(self):
        r = Registro()
        self.ad.get_categories.return_value = {"cursor": "2", "items": [{"id": 5, "slug": "irl", "name": "IRL", "viewers": 1200, "box_art": "https://x/a.jpg"}, {"name": "sem slug"}]}
        d = categorias(self.ad)
        self.assertEqual((d["cursor"], [c["nome"] for c in d["itens"]]), ("2", ["IRL"]))
        self.ad.search_categories.return_value = []
        self.assertEqual(categorias(self.ad, "2", "irl"), {"cursor": "", "itens": []})
        self.ad.get_category_streams.return_value = {"cursor": "abc", "items": [{"slug": "joao", "username": "João", "title": "Olá", "tags": ["Ação"], "viewers": 3}]}
        d = lives_da_categoria(self.ad, r, {"id": 5}, "", 50, "pt", "featured")
        self.ad.get_category_streams.assert_called_with(5, cursor="", limit=50, language="pt", sort="featured")
        self.assertEqual((d["cursor"], d["itens"][0]["texto"]), ("abc", "joao joao ola acao"))
        self.assertIsNotNone(r.pega(d["itens"][0]["chave"]))

    def test_sobre_do_canal(self):
        self.ad.is_following.return_value = True
        self.ad.get_channel_videos.return_value = []
        self.ad.get_channel.return_value = {
            "id": 9, "slug": "gaules", "username": "Gaules", "verified": True, "followers": 10, "is_live": True, "bio": "oi",
            "live": {"title": "t", "language": "pt", "tags": ["cs"]}, "socials": [("X", "https://x.com/g"), ("Y", "")],
            "chatroom": {"followers_mode": True, "following_min_duration": 5, "slow_mode": True, "message_interval": 3}}
        d = canal(self.ad, Registro(), "gaules")
        self.assertTrue(d["verificado"] and d["seguindo"])
        self.assertEqual(d["live"], "PT · Tags: cs")
        self.assertIn("Regras do chat: somente seguidores há 5 min, modo lento (3s)", d["linhas"])
        self.assertEqual(d["redes"], [{"nome": "X", "url": "https://x.com/g"}])

    def fase(self):
        return (self.ponte._atualizacao or {}).get("fase")

    def test_atualizacao_baixa_reinicia_e_fecha(self):
        versao, plano = updater.ReleaseInfo("9.9.9", "v9.9.9"), updater.PreparedUpdate("9.9.9", "teste", mock.Mock())
        self.ponte._procura_versao(False)
        self.ponte._procura_versao(False)                      # uma procura por vez
        self.assertEqual(len(self.tarefas), 1)
        self.termina(versao)
        self.assertEqual(self.ponte._atualizacao, {"fase": "nova", "versao": "9.9.9"})
        self.ponte.canal.chamar("atualizar_app", "[]", 0)
        self.ponte.canal.chamar("atualizar_app", "[]", 0)      # clique repetido não baixa duas vezes
        self.assertEqual(len(self.tarefas), 1)
        self.ponte._baixou.emit(43, "Baixando… 43%")
        self.assertEqual((self.fase(), self.ponte._atualizacao["pct"]), ("baixando", 43))
        self.ponte.canal.chamar("dispensar_versao", "[]", 0)
        self.assertEqual(self.fase(), "baixando")
        with mock.patch.object(modulo_ponte.QTimer, "singleShot") as depois:
            self.termina(plano)
        self.assertEqual(self.fase(), "pronta")
        self.ponte.janela.close = mock.Mock()
        with mock.patch.object(modulo_ponte, "QCoreApplication") as app:
            depois.call_args[0][1]()
        plano.launch.assert_called_once()
        self.ponte.janela.close.assert_called_once()
        app.instance.return_value.quit.assert_called_once()

    def test_atualizacao_que_falha_pode_ser_repetida_e_dispensada(self):
        self.ponte._procura_versao(True)
        self.termina(updater.ReleaseInfo("9.9.9", "v9.9.9"))
        for _ in range(2):
            self.ponte.canal.chamar("atualizar_app", "[]", 0)
            self.tarefas.pop()[1]["on_error"]("sem rede", "")
            self.assertEqual(self.fase(), "erro")
        plano = updater.PreparedUpdate("9.9.9", "teste", mock.Mock())
        plano.launch.side_effect = OSError("bloqueado")
        self.ponte.janela.close = mock.Mock()
        self.ponte._reinicia(plano)
        self.assertEqual(self.fase(), "erro")
        self.ponte.janela.close.assert_not_called()            # sem versão nova aberta, o app continua
        self.ponte.canal.chamar("dispensar_versao", "[]", 0)
        self.assertIsNone(self.fase())

    def test_sem_versao_nova_avisa_so_quando_pedido(self):
        self.ponte._procura_versao(False)
        self.termina(None)
        self.assertEqual(self.eventos, [])
        self.ponte.canal.chamar("procurar_versao", "[]", 0)
        self.termina(None)
        self.assertIn("última versão", self.eventos[-1][1]["texto"])

    def test_contas_das_tres_plataformas(self):
        self.ad.account_subtitle.return_value = "Kick · @canal"
        contas = self.ponte._contas()
        self.assertEqual(contas["kick"], {"nome": "eu", "avatar": "", "detalhe": "@canal"})
        self.assertEqual((contas["twitch"], contas["youtube"]), (None, None))

    def test_pip_e_estatisticas_usam_as_janelas_da_interface_atual(self):
        janela = self.ponte.janela
        janela.sai_da_cheia, janela.traz_para_frente = mock.Mock(), mock.Mock()
        with mock.patch.object(self.ponte.mv, "toggle_pip") as pip:
            self.ponte.canal.chamar("pip", "[]", 0)
            pip.assert_called_once()
        self.ponte.mv.pipChanged.emit(True)
        janela.sai_da_cheia.assert_called_once()
        self.ponte.mv.pipReturned.emit()
        janela.traz_para_frente.assert_called_once()
        self.assertIn("clique", [n for n, _ in self.eventos])
        self.ponte.canal.chamar("estatisticas", "[]", 0)
        self.assertIn("Abra uma live", self.eventos[-1][1]["texto"])
        with mock.patch.object(self.ponte.mv, "is_empty", return_value=False), \
                mock.patch("liveview.statspopup.StatsPopup.show_for") as mostra:
            self.ponte.canal.chamar("estatisticas", "[]", 0)
            mostra.assert_called_once_with(janela)

    def test_saltar_para_o_fim_deixa_o_video_terminar(self):
        tela = mock.Mock()
        for dur, alvo, certo in ((100, 100, 99), (100, 50, 50), (0, 30, 30), (100, -5, 0)):
            tela.player.duration = dur
            self.ponte.mv.seek_slot(tela, alvo)
            tela.player.seek.assert_called_with(certo)

    def abre(self, tela, canal="canal"):
        mv, s = self.ponte.mv, self.ponte.mv.slots[tela]
        s.request = StreamRequest(platform="kick", kind="live", channel_slug=canal, live=True, extra={"viewers": 1500})
        s.plan = PlaybackPlan(url="x", title="Live", is_live=True)
        s.occupied, s.status = True, "playing"
        self.ad.create_chat.side_effect = lambda _r: ChatFalso()
        mv.streamStarted.emit(tela, s.request, s.plan)
        return s.request

    def telas(self):
        self.ponte._envia_estado()
        return [d for n, d in self.eventos if n == "estado"][-1]["telas"]

    def test_fechar_so_o_chat_deixa_a_tela_tocando(self):
        req = self.abre(0)
        self.assertEqual([(t["chat"], t["publico"]) for t in self.telas()], [("aberto", "1,5 mil assistindo")])
        self.ponte.m_fechar_chat(0, 0)
        self.assertEqual([t["chat"] for t in self.telas()], ["fechado"])
        self.ponte.mv.streamStarted.emit(0, req, None)            # recarregar não traz o chat de volta
        self.assertNotIn(0, self.ponte.conversas)
        self.ponte.m_abrir_chat(0, 0)
        self.assertEqual([t["chat"] for t in self.telas()], ["aberto"])
        self.ponte.m_fechar_chat(0, 0)
        self.abre(0, "outro")                                     # outra live mostra o chat dela
        self.assertIn(0, self.ponte.conversas)

    def test_fechar_todas(self):
        self.abre(0)
        self.abre(1, "outro")
        self.assertEqual(len(self.telas()), 2)
        self.ponte.m_fechar_todas(0)
        self.assertEqual((self.telas(), self.ponte.conversas), ([], {}))

    def test_escolhas_de_aparencia_ficam_salvas(self):
        self.ponte.m_some_barra(0, True)
        self.ponte.m_sem_topo(0, True)
        s = modulo_ponte.config.load_settings()
        self.assertEqual((s["controls_autohide"], s["nova_sem_topo"], self.ponte.janela.some), (True, True, True))

    def test_gostei_fica_so_na_aba_video(self):
        self.assertFalse(hasattr(self.ponte.sobre, "gostei"))

    def test_escudo_fica_dentro_da_tela_e_nao_abre_janela(self):
        self.abre(0)
        tela, selos = self.ponte.mv.slots[0], self.ponte.sobre.escudo._badges
        sessao = mock.Mock()
        tela.plan.extra["adblock_session"] = sessao
        with mock.patch.object(type(self.ponte.mv), "isVisible", return_value=True), \
                mock.patch.object(type(self.ponte.mv.window()), "isVisible", return_value=True), \
                mock.patch.object(type(tela.video_frame), "isVisible", return_value=True):
            sessao.is_blocking_ad.return_value = True
            self.ponte.sobre.escudo.sync()
            self.assertFalse(selos[0].isWindow())
            self.assertIs(selos[0].parent(), tela.video_page)
            sessao.is_blocking_ad.return_value = False
            self.ponte.sobre.escudo.sync()
        self.assertEqual(selos, {})

    def test_comando_desconhecido_nao_derruba(self):
        self.ponte.canal.chamar("nao_existe", "[]", 7)
        self.assertFalse(self.eventos[-1][1]["ok"])


class ChatFalso(QObject):
    historyReady, messageReceived, messageDeleted, chatCleared = Signal(list), Signal(dict), Signal(str), Signal()
    pinnedChanged, noticeReceived, statusChanged = Signal(object), Signal(str, str), Signal(str, str)
    emotesReady, sendSucceeded, sendFailed = Signal(list), Signal(str, str), Signal(str, str)
    streamEvent, chatEnded, authInvalid = Signal(str, object), Signal(str), Signal(str)
    pollUpdated, voteFinished, raidSent = Signal(dict), Signal(str, int, bool, str), Signal(dict)
    message_limits = (10, 100)
    platform = "kick"

    def start(self, _canal, _conta): self.enviadas = []
    def stop(self): pass
    def send(self, texto, ref): self.enviadas.append((texto, ref))
    def vote(self, pid, opcao): self.votos = [*getattr(self, "votos", []), (pid, opcao)]
    def pending_message(self, texto, _conta): return {"content": texto, "sender": {"username": "eu"}}


class EnvioTests(unittest.TestCase):
    def setUp(self):
        self.chat = ChatFalso()
        self.c = Conversa(0, self.chat, {"username": "canal"}, {"username": "eu"})
        self.addCleanup(self.c.fechar)
        self.voltou = []
        self.c.devolve.connect(lambda _t, texto: self.voltou.append(texto))

    def test_mensagem_longa_vai_uma_parte_por_vez(self):
        self.c.enviar("primeira segunda terceira")
        self.assertEqual([t for t, _ in self.chat.enviadas], ["primeira"])
        self.chat.sendSucceeded.emit(self.chat.enviadas[0][1], "s1")
        self.assertTrue(self.c._proxima.isActive())
        self.c._envia_parte()
        self.assertEqual([t for t, _ in self.chat.enviadas], ["primeira", "segunda"])

    def test_falha_devolve_o_que_nao_foi(self):
        self.c.enviar("primeira segunda terceira")
        self.chat.sendSucceeded.emit(self.chat.enviadas[0][1], "s1")
        self.c._envia_parte()
        self.chat.sendFailed.emit(self.chat.enviadas[1][1], "modo lento")
        self.assertEqual(self.voltou, ["segunda terceira"])
        self.assertEqual(self.c.mensagens()[-1]["erro"], "modo lento")
        self.assertEqual((self.c._partes, self.c._no_ar), ([], ""))

    def test_sem_resposta_a_fila_segue_e_a_confirmacao_atrasada_vale(self):
        self.c.enviar("primeira segunda")
        ref = self.chat.enviadas[0][1]
        self.c._demorou()
        self.assertIn("aguardando", self.c.mensagens()[0]["erro"])
        self.assertTrue(self.c._proxima.isActive())
        self.chat.sendSucceeded.emit(ref, "s1")
        m = self.c.mensagens()[0]
        self.assertEqual((m["erro"], m["pendente"]), ("", False))

    def test_recusa_atrasada_nao_marca_erro(self):
        self.c.enviar("oi")
        ref = self.chat.enviadas[0][1]
        self.chat.messageReceived.emit({"id": "s1", "ref": ref, "content": "oi", "sender": {"username": "eu"}})
        self.chat.sendFailed.emit(ref, "tarde demais")
        self.assertEqual((self.voltou, self.c.mensagens()[0]["erro"]), ([], ""))
        self.assertEqual(self.c._no_ar, "")

    def test_texto_de_chat_vazio_so_depois_de_carregar(self):
        self.assertEqual(self.c.resumo()["vazio"], "")
        self.chat.empty_history_text = "Os comentários estão desativados neste vídeo."
        self.chat.historyReady.emit([])
        self.assertIn("desativados", self.c.resumo()["vazio"])


    def test_envio_mostra_progresso_e_demora(self):
        self.c.enviar("primeira segunda")
        self.assertEqual(self.c.resumo()["envio"], [1, 2])
        self.c._esta_lento()
        self.assertIn("demorando", self.c.mensagens()[0]["rodape"])
        self.chat.sendSucceeded.emit(self.chat.enviadas[0][1], "s1")
        self.assertEqual(self.c.mensagens()[0]["rodape"], "")
        self.c._envia_parte()
        self.chat.sendSucceeded.emit(self.chat.enviadas[1][1], "s2")
        self.assertEqual(self.c.resumo()["envio"], [0, 0])
        self.assertEqual(self.c.partes("primeira segunda")["partes"], 2)

    def test_chat_de_tras_guarda_menos(self):
        for i in range(120):
            self.chat.messageReceived.emit({"id": str(i), "content": "x"})
        self.c.na_tela(False)
        self.assertEqual(len(self.c.mensagens()), 80)

    def test_limpar_avisa_e_fixada_escondida_nao_volta(self):
        fixa = {"content": "leia", "sender": {"username": "mod"}}
        self.chat.pinnedChanged.emit(fixa)
        self.c.esconde_fixada()
        self.chat.pinnedChanged.emit(fixa)
        self.assertIsNone(self.c.resumo()["fixada"])
        self.chat.pinnedChanged.emit({**fixa, "content": "outra"})
        self.assertIsNotNone(self.c.resumo()["fixada"])
        self.chat.chatCleared.emit()
        self.assertIsNone(self.c.resumo()["fixada"])
        self.assertIn("limpo", self.c.mensagens()[-1]["nota"])

    def test_regras_do_chat(self):
        self.assertEqual(regras_do_chat({"chat_modes": ["só emotes", "modo lento 5s"]}), "só emotes · modo lento 5s")
        self.assertEqual(regras_do_chat({"chatroom": {"followers_mode": True, "slow_mode": True, "message_interval": 9}}), "só seguidores · modo lento 9s")
        self.assertEqual(regras_do_chat(None), "")


class EnqueteTests(unittest.TestCase):
    def setUp(self):
        self.chat = ChatFalso()
        self.c = Conversa(0, self.chat, {"username": "canal"}, {"username": "eu"})
        self.addCleanup(self.c.fechar)

    def manda(self, evento="open", marcada=-1, **extra):
        self.chat.pollUpdated.emit({"id": "p", "event": evento, "question": "Qual?", "total_votes": 4, "meta_text": "4 votos", "choices": [
            {"index": i, "text": t, "percent": p, "has_vote_data": True, "selected": i == marcada} for i, (t, p) in enumerate((("A", 75), ("B", 25)))], **extra})

    def cartao(self):
        return self.c.resumo()["enquete"]

    def marcadas(self):
        return [o["i"] for o in self.cartao()["opcoes"] if o["minha"]]

    def test_mostra_e_avisa_uma_vez(self):
        self.manda()
        self.manda("update")
        q = self.cartao()
        self.assertEqual((q["sobre"], [o["pct"] for o in q["opcoes"]], q["pode"]), ("4 votos", [75, 25], True))
        self.assertEqual(len([m for m in self.c.mensagens() if "Nova enquete" in m.get("nota", "")]), 1)

    def test_voto_marca_na_hora_e_confirma(self):
        self.manda()
        self.c.votar(1)
        self.c.votar(0)                       # um voto por vez
        self.manda("update")                  # a contagem que chega no meio não desmarca
        self.assertEqual((self.chat.votos, self.marcadas(), self.cartao()["pode"]), ([("p", 1)], [1], False))
        self.chat.voteFinished.emit("p", 1, True, "")
        self.assertEqual((self.marcadas(), self.cartao()["pode"]), ([1], True))

    def test_voto_recusado_volta_ao_anterior_e_oferece_tentar(self):
        self.manda(marcada=0)
        self.c.votar(1)
        self.manda("update", marcada=1)
        self.chat.voteFinished.emit("p", 1, False, "sem rede")
        q = self.cartao()
        self.assertEqual((self.marcadas(), q["texto"], q["refazer"]), ([0], "sem rede", 1))

    def test_ocultar_encerrar_e_sem_conta(self):
        self.c.conta = None
        self.manda()
        self.assertFalse(self.cartao()["pode"])
        self.manda("close")
        self.assertTrue(self.cartao()["fechada"])
        self.c.esconde_enquete()
        self.assertIsNone(self.cartao())


class HistoricoTests(unittest.TestCase):
    def setUp(self):
        self.ad = mock.Mock(account={"username": "eu"})
        self.ad.client.record_playback_start.return_value = {"tracking": {}}
        p = mock.patch.object(historico, "run_async", lambda fn, on_done, on_error: on_done(fn()))
        p.start()
        self.addCleanup(p.stop)
        self.h = historico.HistoricoYouTube(self.ad)

    def test_video_entra_no_historico_uma_vez(self):
        req = StreamRequest(platform="youtube", kind="video", id="abc")
        for _ in range(2):
            self.h.comecou(req)
        self.h.andou(req, 15)
        self.h.acabou(req, 20)
        self.h.acabou(req, 20)
        c = self.ad.client
        self.assertEqual((c.record_playback_start.call_count, c.record_playback_watchtime.call_count,
                          c.record_playback_end.call_count), (1, 1, 1))

    def test_visto_agora_fica_no_topo_ate_o_youtube_listar(self):
        self.h.comecou(StreamRequest(platform="youtube", kind="video", id="abc", title="Novo"))
        self.assertEqual([i["id"] for i in self.h.junta([{"id": "velho"}])], ["abc", "velho"])
        self.assertEqual([i["id"] for i in self.h.junta([{"id": "abc"}, {"id": "velho"}])], ["abc", "velho"])
        self.assertEqual([i["id"] for i in self.h.junta([{"id": "velho"}])], ["velho"])

    def test_visto_agora_nao_fica_no_topo_para_sempre(self):
        self.h.comecou(StreamRequest(platform="youtube", kind="video", id="abc"))
        self.h._recentes = [(t - 1000, i) for t, i in self.h._recentes]
        self.assertEqual(self.h.junta([]), [])

    def test_live_outra_plataforma_e_sem_conta_nao_registram(self):
        self.h.comecou(StreamRequest(platform="youtube", kind="live", id="abc"))
        self.h.comecou(StreamRequest(platform="twitch", kind="vod", id="1"))
        self.ad.account = None
        self.h.comecou(StreamRequest(platform="youtube", kind="video", id="abc"))
        self.ad.client.record_playback_start.assert_not_called()


class CanalTests(unittest.TestCase):
    def test_canal_do_youtube_traz_a_live_e_a_inscricao(self):
        inscrito = {}
        ad = mock.Mock(id="youtube", account={"username": "eu"})
        ad.get_channel.side_effect = lambda _c, aba="videos": {"title": "Canal", "items": [
            {"video_id": "L" * 11, "title": "Live", "live": True}] if aba == "live" else [{"video_id": "V" * 11, "title": "Vídeo"}]}
        ad.cached_subscribed.side_effect = inscrito.get
        ad.video_details.side_effect = lambda _v: inscrito.update(UCx=True)
        d = canal(ad, Registro(), "UCx")
        self.assertEqual((d["aovivo"]["titulo"], [i["titulo"] for i in d["itens"]], d["seguindo"]), ("Live", ["Vídeo"], True))

    def test_erro_nos_videos_nao_vira_canal_sem_videos(self):
        ad = mock.Mock(id="kick", account=None)
        ad.get_channel.return_value = {"username": "x", "id": 1}
        ad.get_channel_videos.side_effect = OSError("sem rede")
        self.assertTrue(canal(ad, Registro(), "x")["falhou"])


class YouTubeTests(unittest.TestCase):
    def setUp(self):
        self.ad, self.reg = mock.Mock(id="youtube", account={"username": "eu"}), Registro()
        self.v = {"video_id": "V" * 11, "title": "Vídeo", "channel": "Canal"}
        self.s = {"video_id": "S" * 11, "title": "Curto", "channel": "Canal", "short": True}

    def test_inicio_separa_shorts_e_traz_os_assuntos(self):
        self.ad.home_bundle.return_value = {"items": [self.v, self.s], "chips": [{"title": "Tudo"}, {"title": "Música", "token": "m"}]}
        d = youtube.inicio(self.ad, self.reg)
        self.assertEqual(([i["titulo"] for i in d["itens"]], [i["titulo"] for i in d["shorts"]]), (["Vídeo"], ["Curto"]))
        self.assertEqual(d["assuntos"], [{"nome": "Tudo", "token": ""}, {"nome": "Música", "token": "m"}])

    def test_inicio_e_assuntos_continuam_pelo_cursor(self):
        self.ad.id = "youtube"
        self.ad.home_bundle.return_value = {"items": [self.v], "chips": [], "cursor": "c1"}
        self.ad.home_more.return_value = {"items": [self.v, self.s], "cursor": "c2"}
        self.assertEqual(vitrine(self.ad, self.reg)["cursor"], "c1")
        d = vitrine(self.ad, self.reg, "pt", "c1")
        self.assertEqual((d["cursor"], len(d["itens"]), len(d["shorts"])), ("c2", 1, 1))
        self.ad.home_more.assert_called_once_with("c1")

    def test_inicio_sem_conta_continua_a_busca(self):
        self.ad.id, self.ad.account = "youtube", None
        self.ad.search_live.return_value = {"videos": [self.v], "cursor": "c1"}
        self.ad.search_more.return_value = {"videos": [self.v], "cursor": ""}
        self.assertEqual([vitrine(self.ad, self.reg, "pt", c)["cursor"] for c in ("", "c1")], ["c1", ""])

    def test_ficha_da_proxima_pagina(self):
        ficha = {"continuationItemRenderer": {"continuationEndpoint": {"continuationCommand": {"token": "t"}}}}
        for dados in ({"contents": {"richGridRenderer": {"contents": [{"richItemRenderer": {}}, ficha]}}},
                      {"contents": {"sectionListRenderer": {"contents": [{"itemSectionRenderer": {}}, ficha]}}},
                      {"onResponseReceivedActions": [{"appendContinuationItemsAction": {"continuationItems": [ficha]}}]}):
            self.assertEqual(_proxima(dados), "t")
        self.assertEqual(_proxima({"contents": {"richGridRenderer": {"contents": [{"richItemRenderer": {}}]}}}), "")

    def test_kick_sem_lives_no_idioma_usa_as_em_destaque(self):
        self.ad.id = "kick"
        self.ad.get_top_streams.return_value = {"items": [], "cursor": ""}
        self.ad.get_featured.return_value = [{"slug": "a"}]
        self.assertEqual([i["ref"] for i in vitrine(self.ad, self.reg, "es")["itens"]], ["a"])

    def test_listas_da_conta(self):
        hist = mock.Mock()
        hist.junta.side_effect = lambda i: i
        self.ad.subscriptions_feed.return_value = self.ad.history_feed.return_value = self.ad.watch_later.return_value = [self.v]
        for tipo in ("inscricoes", "historico", "depois"):
            self.assertEqual([i["id"] for i in youtube.lista(self.ad, self.reg, tipo, hist)["itens"]], ["V" * 11])
        hist.junta.assert_called_once()
        with self.assertRaises(ValueError):
            youtube.lista(self.ad, self.reg, "outra", hist)

    def test_shorts_sem_canal_nao_viram_inscricao(self):
        self.ad.subscriptions_feed.return_value = [{**self.v, "channel_id": "UCx"}, self.s]
        self.assertEqual([i["canal"] for i in seguidos(self.ad, self.reg)], ["Canal"])

    def test_live_fora_do_feed_vem_do_menu_lateral(self):
        c = {"channel_ref": "@x", "avatar": "a"}
        self.ad.subscriptions_feed.return_value = [{**self.v, "channel_id": "UCfeed"}]
        self.ad.subscribed_channels.return_value = [
            {**c, "channel_id": "UCfeed", "channel": "Canal", "live": False}, {**c, "channel_id": "UClive", "channel": "Longa", "live": True},
            {**c, "channel_id": "UCoff", "channel": "Parado", "live": False}, {**c, "channel_id": "UCsem", "channel": "Sem vídeo", "live": True}]
        self.ad.get_channel.side_effect = lambda cid, _aba: {"items": [{"video_id": "L" * 11, "title": "24h", "live": True}] if cid == "UClive" else []}
        lista = {i["canal"]: (i["aovivo"], i["tocavel"], i["id"]) for i in seguidos(self.ad, self.reg)}
        self.assertEqual(lista, {"Longa": (True, True, "L" * 11), "Sem vídeo": (True, False, ""),
                                 "Canal": (False, False, "V" * 11), "Parado": (False, False, "")})

    def test_so_ao_vivo_usa_a_busca_de_lives(self):
        self.ad.search_live.return_value = {"videos": [self.v]}
        self.assertEqual(len(buscar(self.ad, self.reg, "lofi", True)["itens"]), 1)
        self.ad.search.assert_not_called()

    def test_avaliar_espera_a_contagem_nova(self):
        self.ad.video_details.side_effect = [{"like_status": "INDIFFERENT", "like_count": "10"}, {"like_status": "LIKE", "like_count": "11"}]
        self.assertEqual(youtube.avalia(self.ad, "v", "like", 0), {"gostei": "LIKE", "curtidas": "11"})
        self.ad.set_rating.assert_called_once_with("v", "like")

    def test_avaliacao_aceita_vale_mesmo_sem_a_contagem(self):
        self.ad.video_details.side_effect = RuntimeError("rede")
        self.assertEqual(youtube.avalia(self.ad, "v", "none", 0), {"gostei": "INDIFFERENT", "curtidas": None})


class PaginaDoCanalTests(unittest.TestCase):
    @staticmethod
    def pagina(url, itens):
        def carta(vid, textos, selo=""):
            return {"lockupViewModel": {"contentId": vid, "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                "contentImage": {"thumbnailViewModel": {"overlays": [{"thumbnailBottomOverlayViewModel": {"badges": [
                    {"thumbnailBadgeViewModel": {"text": selo, "badgeStyle": "THUMBNAIL_OVERLAY_BADGE_STYLE_" + ("LIVE" if selo == "AO VIVO" else "DEFAULT")}}]}}]}},
                "metadata": {"lockupMetadataViewModel": {"title": {"content": vid}, "metadata": {"contentMetadataViewModel": {"metadataRows": [
                    {"metadataParts": [{"text": {"content": t}} for t in textos]}]}}}}}}
        return {"metadata": {"channelMetadataRenderer": {"title": "Canal", "externalId": "UCx"}}, "contents": {"twoColumnBrowseResultsRenderer": {"tabs": [
            {"tabRenderer": {"selected": True, "endpoint": {"commandMetadata": {"webCommandMetadata": {"url": url}}}, "content": [carta(*i) for i in itens]}}]}}}

    def le(self, aba, url, itens):
        cli = YouTubeAdapter().client
        with mock.patch.object(cli, "innertube", return_value=self.pagina(url, itens)):
            return cli.get_channel("UCx", aba)["items"]

    def test_visualizacoes_nao_viram_o_nome_do_canal(self):
        v = self.le("videos", "/@c/videos", [("V" * 11, ["9 mil visualizações", "há 6 meses"], "1:00")])[0]
        self.assertEqual((v["channel"], v["views_text"], v["published"]), ("Canal", "9 mil visualizações", "há 6 meses"))

    def test_foto_do_canal_na_busca_tem_endereco_completo(self):
        c = parse_channel_renderer({"channelId": "UCx", "thumbnail": {"thumbnails": [{"url": "//yt3.exemplo/a"}]}})
        self.assertEqual(c["avatar"], "https://yt3.exemplo/a")

    def test_canal_sem_aba_de_lives_so_mostra_o_que_esta_no_ar(self):
        itens = [("V" * 11, ["9 mil visualizações", "há 6 meses"], "1:00"), ("L" * 11, ["5 assistindo"], "AO VIVO")]
        self.assertEqual([i["video_id"] for i in self.le("live", "/@c/featured", itens)], ["L" * 11])
        self.assertEqual(len(self.le("live", "/@c/streams", itens)), 2)


class EntradaTests(unittest.TestCase):
    def test_sandbox_bloqueado_abre_a_interface_atual(self):
        def sistema(restrito, perfil):
            dados = {"/proc/sys/kernel/apparmor_restrict_unprivileged_userns": restrito, "/proc/self/attr/current": perfil}

            def abre(caminho, *_a, **_k):
                if caminho not in dados:
                    raise FileNotFoundError(caminho)
                return io.StringIO(dados[caminho])
            return mock.patch("builtins.open", abre)

        ambiente = mock.patch.dict(os.environ, {"QTWEBENGINE_DISABLE_SANDBOX": "0"})
        with ambiente, mock.patch.object(entrada.ps, "IS_LINUX", True):
            for restrito, perfil, bloqueia in (("1\n", "unconfined\n", True), ("1\n", "liveview (unconfined)\n", False), ("0\n", "unconfined\n", False)):
                with self.subTest(perfil=perfil, restrito=restrito), sistema(restrito, perfil):
                    self.assertIs(entrada._web_sandbox_blocked(), bloqueia)
            with sistema("1", "unconfined"):
                self.assertIsNone(entrada._load_new_interface())

    def test_sem_webengine_abre_a_interface_atual(self):
        with mock.patch.dict("sys.modules", {"PySide6.QtWebEngineCore": None, "liveview.nova.janela": None}):
            self.assertIsNone(entrada._load_new_interface())


if __name__ == "__main__":
    unittest.main()
