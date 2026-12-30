"""Restrições do chat do YouTube: o aviso fica junto ao campo e explica a mensagem que não saiu."""
import base64
import json
import os
import threading
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.nova.conversa import Conversa
from liveview.platforms import youtube
from liveview.platforms.youtube import YouTubeChatAdapter, YouTubeClient, regras_do_chat

_APP = QApplication.instance() or QApplication([])

# textos, ícones e formatos lidos em lives públicas, sem login, em 30/12/2026
SO_INSCRITOS = "Modo exclusivo para inscritos. As mensagens que aparecem são de pessoas que se inscreveram neste canal há 1 ano ou mais."
DIRETRIZES = "Curta o chat ao vivo! Não se esqueça de proteger sua privacidade e seguir nossas diretrizes da comunidade."


def aviso(tipo, *textos):
    nome = f"{tipo}_VEM2026/12/30-09:57:02.944".encode()
    ident = base64.b64encode(b"\n" + bytes([len(nome) + 2]) + b"\n" + bytes([len(nome)]) + nome).decode().replace("=", "%3D")
    return {"addChatItemAction": {"item": {"liveChatViewerEngagementMessageRenderer": {
        "id": ident, "icon": {"iconType": "YOUTUBE_ROUND"}, "message": {"runs": [{"text": t} for t in textos]}}}}}


INSCRITOS = aviso("SUBSCRIBERS_ONLY", SO_INSCRITOS.split("1 ano")[0], "1 ano", " ou mais.")
ABERTO = aviso("COMMUNITY_GUIDELINES", DIRETRIZES)
CAMPO = {"liveChatMessageInputRenderer": {"sendButton": {}}}


def modo(icone, titulo, regra):
    return {"addChatItemAction": {"item": {"liveChatModeChangeMessageRenderer": {
        "id": "x", "icon": {"iconType": icone}, "text": {"runs": [{"text": titulo, "bold": True}]}, "subtext": {"runs": [{"text": regra}]}}}}}


SO_4_SEMANAS = modo("TAB_SUBSCRIPTIONS", "@canal ativou o modo exclusivo para inscritos", "Somente inscritos no canal há 4 semanas ou mais podem enviar mensagens")
SEM_INSCRITOS = modo("QUESTION_ANSWER", "@canal desativou o modo exclusivo para inscritos", "Todos podem enviar mensagens")
MEMBROS = modo("MEMBERSHIPS", 'O modo "Somente membros" está ativado', "Apenas membros deste canal podem enviar mensagens")
LENTO = modo("SLOW_MODE", "Um moderador ativou o modo de restrição de chat", "Enviar mensagem a cada 2 minutos")
SEM_LENTO = modo("QUESTION_ANSWER", "O modo de restrição de chat está desativado", "Converse à vontade!")
T_INSCRITOS = "Somente inscritos no canal há 4 semanas ou mais podem enviar mensagens"
T_MEMBROS = "Apenas membros deste canal podem enviar mensagens"
T_LENTO = "Modo lento: enviar mensagem a cada 2 minutos"
DESATIVADO = "O chat está desativado para esta transmissão ao vivo."


class LeituraTests(unittest.TestCase):
    def test_so_inscritos_com_o_tempo_minimo(self):
        self.assertEqual(regras_do_chat({"actionPanel": CAMPO, "actions": [ABERTO, INSCRITOS]}), (SO_INSCRITOS, ""))
        self.assertEqual(regras_do_chat({"actionPanel": CAMPO, "actions": [SO_4_SEMANAS, INSCRITOS]}), (T_INSCRITOS, ""))

    def test_o_tipo_nao_depende_do_idioma(self):
        self.assertEqual(regras_do_chat({"actions": [aviso("SUBSCRIBERS_ONLY", "Subscribers-only mode.")]}), ("Subscribers-only mode.", ""))

    def test_so_membros_depois_de_desligar_o_de_inscritos(self):
        self.assertEqual(regras_do_chat({"actionPanel": CAMPO, "actions": [SEM_INSCRITOS, MEMBROS, ABERTO]}), (T_MEMBROS, ""))

    def test_modo_lento_sozinho_e_junto_com_inscritos(self):
        self.assertEqual(regras_do_chat({"actionPanel": CAMPO, "actions": [SEM_LENTO, LENTO]}), ("", T_LENTO))
        self.assertEqual(regras_do_chat({"actionPanel": CAMPO, "actions": [LENTO, INSCRITOS]}), (SO_INSCRITOS, T_LENTO))

    def test_desligar_um_modo_nao_apaga_o_outro(self):
        antes = (T_INSCRITOS, T_LENTO)
        self.assertEqual(regras_do_chat({"actions": []}, antes), antes)
        self.assertEqual(regras_do_chat({"actions": [SEM_LENTO]}, antes), (T_INSCRITOS, ""))
        self.assertEqual(regras_do_chat({"actions": [SEM_INSCRITOS]}, antes), ("", T_LENTO))
        self.assertEqual(regras_do_chat({"actionPanel": CAMPO, "actions": [ABERTO]}, antes), ("", ""))

    def test_chat_sem_restricao(self):
        for lcc in ({}, {"actionPanel": CAMPO, "actions": [ABERTO]}, {"actionPanel": None, "actions": None},
                    {"actions": [{"addChatItemAction": {"item": {"liveChatViewerEngagementMessageRenderer": {"id": "é", "message": {}}}}}]}):
            self.assertEqual(regras_do_chat(lcc), ("", ""))

    def test_o_que_vale_para_a_conta_vem_antes(self):
        barrada = {"liveChatRestrictedParticipationRenderer": {"message": {"runs": [{"text": "Você não pode conversar aqui."}]}}}
        self.assertEqual(regras_do_chat({"actionPanel": barrada, "actions": [INSCRITOS]})[0], "Você não pode conversar aqui.")
        recado = {"liveChatMessageInputRenderer": {"interactionMessage": {"messageRenderer": {"text": {"simpleText": "Recado"}}}}}
        self.assertEqual(regras_do_chat({"actionPanel": recado}), ("Recado", ""))

    def test_recusa_traz_o_motivo_do_youtube(self):
        r = {"errorMessage": {"liveChatErrorMessageRenderer": {"errorText": {"runs": [{"text": "Só inscritos."}]}}}, "actions": [{"dimChatItemAction": {}}]}
        self.assertEqual(YouTubeClient._live_chat_refusal(r), "O YouTube não aceitou a mensagem: Só inscritos.")
        self.assertEqual(YouTubeClient._live_chat_refusal({"errorMessage": {"outro": {}}}), "O YouTube não aceitou a mensagem.")


class ChatTests(unittest.TestCase):
    def setUp(self):
        self.ad = YouTubeChatAdapter(YouTubeClient())
        self.ad.start = lambda canal, conta: (setattr(self.ad, "channel", canal), setattr(self.ad, "account", conta))
        self.c = Conversa(0, self.ad, {"username": "canal"}, {"username": "eu", "name": "eu"})
        self.addCleanup(self.c.fechar)
        self.ad._video_id = "v"
        self.mudancas = []
        self.ad.streamEvent.connect(lambda tipo, dados: self.mudancas.append((tipo, dados)))

    def le(self, *leituras, replay=False):
        """Roda o laço do chat com estas respostas; devolve quantas vezes o chat foi reaberto."""
        stop, fila, aberturas = threading.Event(), list(leituras), []

        def next_info(*_a, **_k):
            aberturas.append(1)
            return {"channel_id": "UCx", "chat_available": True, "chat_continuation": "t", "chat_replay": replay}

        def innertube(*_a, **_k):
            lcc = fila.pop(0)
            if not fila:
                stop.set()
            return {"continuationContents": {"liveChatContinuation": {"continuations": [
                {"invalidationContinuationData": {"continuation": "t", "timeoutMs": 10}}], **lcc}}}
        with mock.patch.object(self.ad.client, "next_info", next_info), mock.patch.object(self.ad.client, "innertube", innertube):
            self.ad._poll_loop(self.ad._gen, stop, "v")
        _APP.processEvents()
        return len(aberturas)

    def envia(self, resposta):
        def na_hora(fn, on_done=None, on_error=None):
            on_done(fn())
        with mock.patch.object(YouTubeClient, "logged_in", True), mock.patch.object(youtube, "run_async", na_hora), \
                mock.patch.object(self.ad.client, "innertube", return_value=resposta), \
                mock.patch.object(youtube.QTimer, "singleShot", lambda _ms, fn: fn()):
            self.c.enviar("oi")
        return self.c.mensagens()[-1]

    def test_aviso_fixo_sem_repetir_no_meio_do_chat(self):
        self.le({"actionPanel": CAMPO, "actions": [INSCRITOS]}, {"actions": []})
        r = self.c.resumo()
        self.assertEqual((r["restricao"], r["logado"]), (SO_INSCRITOS, True))
        self.assertEqual(self.c.mensagens(), [])
        self.assertEqual(self.mudancas, [("modes", [SO_INSCRITOS])])
        json.dumps(r)

    def test_chat_aberto_nao_mostra_restricao(self):
        self.le({"actionPanel": CAMPO, "actions": [ABERTO]})
        self.assertEqual((self.c.resumo()["restricao"], self.mudancas), ("", []))
        self.assertEqual([m["nota"] for m in self.c.mensagens()], [DIRETRIZES])

    def test_mudanca_de_regra_no_meio_da_live(self):
        aberturas = self.le({"actionPanel": CAMPO, "actions": [ABERTO]}, {"actions": [MEMBROS]}, {"actions": [LENTO]}, {"actions": []}, {"actions": [SEM_LENTO]})
        self.assertEqual([d for _t, d in self.mudancas], [[f"{T_MEMBROS}."], [f"{T_MEMBROS}. {T_LENTO}."], [f"{T_MEMBROS}."]])
        self.assertEqual(aberturas, 1)                       # não precisa reabrir o chat

    def test_chat_desativado_avisa_e_nao_tenta_enviar(self):
        stop = threading.Event()
        info = {"channel_id": "UCx", "chat_available": False, "chat_continuation": "", "chat_message": DESATIVADO}
        with mock.patch.object(self.ad.client, "next_info", return_value=info):
            self.ad._poll_loop(self.ad._gen, stop, "v")
        _APP.processEvents()
        self.assertEqual((self.c.resumo()["restricao"], self.c.estado, self.c.mensagens()), (DESATIVADO, "offline", []))
        with mock.patch.object(self.ad.client, "send_live_chat_message") as envio:
            self.assertEqual(self.envia({})["erro"], DESATIVADO)
        envio.assert_not_called()

    def test_gravacao_nao_mostra_restricao(self):
        self.le({"actionPanel": CAMPO, "actions": [INSCRITOS]}, replay=True)
        self.assertEqual(self.c.resumo()["restricao"], "")

    def test_mensagem_que_nao_saiu_diz_o_motivo(self):
        self.le({"actionPanel": CAMPO, "actions": [INSCRITOS]})
        self.assertEqual(self.envia({"actions": [{"dimChatItemAction": {}}]})["erro"], f"A mensagem não apareceu no chat. {SO_INSCRITOS}")

    def test_sem_restricao_o_erro_continua_o_mesmo(self):
        self.assertIn("pode não ter aceitado", self.envia({"actions": [{"dimChatItemAction": {}}]})["erro"])

    def test_quem_e_inscrito_envia_normalmente(self):
        self.le({"actionPanel": CAMPO, "actions": [INSCRITOS]})
        m = self.envia({"actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {"id": "m1"}}}}]})
        self.assertEqual((m["erro"], m["pendente"]), ("", False))


if __name__ == "__main__":
    unittest.main()
