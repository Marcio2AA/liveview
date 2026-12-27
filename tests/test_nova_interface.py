"""Interface nova: links, mensagens do chat, contas e cartões, sem rede e sem página."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QWidget

from liveview.platforms.base import ChatAdapter
from liveview import app as entrada
from liveview import video
from liveview.nova import ponte as modulo_ponte
from liveview.nova.conversa import Conversa, cor_legivel, partes_de
from liveview.nova.itens import Registro, ler_abertura, ler_link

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
            "https://www.youtube.com/@LofiGirl": None, "https://www.youtube.com/@AbcdefghijK": None,
            "https://www.youtube.com/playlist?list=PLabcdefghi": None,
            "https://kick.com/Gaules": ("canal", "kick", "gaules"), "twitch.tv/alanzoka": ("canal", "twitch", "alanzoka"),
            "https://www.twitch.tv/videos/123456": None, "gaules": None, "watch dogs legion": None,
        }.items():
            self.assertEqual(ler_link(texto), certo, texto)

    def test_abertura_pela_linha_de_comando(self):
        for texto, certo in {
            "": None, "xqc": ("canal", "kick", "xqc"), "@Gaules": ("canal", "kick", "Gaules"),
            "twitch:Alanzoka": ("canal", "twitch", "alanzoka"), "youtube:dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"),
            "dQw4w9WgXcQ": ("video", "youtube", "dQw4w9WgXcQ"), "youtube:@LofiGirl": ("canal", "youtube", "@LofiGirl"),
            "https://www.youtube.com/@LofiGirl": ("canal", "youtube", "https://www.youtube.com/@LofiGirl"),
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
        a.historyReady.emit([{"id": str(i), "platform": "twitch", "content": "m"} for i in range(400)])
        self.assertEqual(len(c.mensagens()), 250)
        a.chatCleared.emit()
        self.assertEqual(c.mensagens(), [])

    def test_registro(self):
        r = Registro()
        c = r.cartao({"platform": "youtube", "kind": "video", "id": "abc", "title": "t", "duration_text": "1:00"})
        self.assertTrue(c["tocavel"])
        self.assertEqual(r.pega(c["chave"])["id"], "abc")


class JanelaFalsa(QWidget):
    cheia, barra_visivel, loader = False, True, None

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

    def test_comando_desconhecido_nao_derruba(self):
        self.ponte.canal.chamar("nao_existe", "[]", 7)
        self.assertFalse(self.eventos[-1][1]["ok"])


class EntradaTests(unittest.TestCase):
    def test_sem_webengine_abre_a_interface_atual(self):
        with mock.patch.dict("sys.modules", {"PySide6.QtWebEngineCore": None, "liveview.nova.janela": None}):
            self.assertIsNone(entrada._load_new_interface())


if __name__ == "__main__":
    unittest.main()
