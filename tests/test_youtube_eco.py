"""Eco do chat do YouTube: a mensagem que apareceu na live não pode virar aviso de falha."""
import os
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.platforms import youtube
from liveview.platforms.youtube import YouTubeChatAdapter, YouTubeClient

_APP = QApplication.instance() or QApplication([])


def emoji(ident, *atalhos, proprio=False):
    return {"emoji": {"emojiId": ident, "shortcuts": list(atalhos), "isCustomEmoji": proprio,
                      "image": {"thumbnails": [{"url": "https://exemplo/e.svg"}]}}}


# formatos lidos em lives públicas, sem login, em 31/12/2026
RISO = emoji("😂", ":face_with_tears_of_joy:", ":joy:")
CORACAO = emoji("❤", ":red_heart:", ":heart:", "<3")
LINGUA = emoji("😛", ":face_with_tongue:", ":stuck_out_tongue:", ":P", ":-P")
DO_YOUTUBE = emoji("UCkszU2WH9gy1mb0dV-11UJg/hm5IY4W-H9SO5QS6n4CwCA", ":face-blue-heart-eyes:", proprio=True)


def t(texto):
    return {"text": texto}


def chega(*runs, cid="de-outro", mid="M1"):
    return {"addChatItemAction": {"clientId": cid, "item": {"liveChatTextMessageRenderer": {
        "id": mid, "authorName": {"simpleText": "@eu"}, "authorExternalChannelId": "UCeu", "message": {"runs": list(runs)}}}}}


class EcoTests(unittest.TestCase):
    def setUp(self):
        cliente = YouTubeClient()
        cliente.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}
        self.enviados = []
        self.resposta = {"refused": "", "message_id": "", "verificando": True}

        def envia(_vid, _cid, _texto, client_id):
            self.enviados.append(client_id)
            return self.resposta

        cliente.send_live_chat_message = envia
        self.a = YouTubeChatAdapter(cliente)
        self.a.account, self.a._video_id = {"name": "eu"}, "V"
        self.ok, self.falhas, self.msgs = [], [], []
        self.a.sendSucceeded.connect(lambda ref, mid: self.ok.append(ref))
        self.a.sendFailed.connect(lambda ref, erro: self.falhas.append(ref))
        self.a.messageReceived.connect(self.msgs.append)
        p = mock.patch.object(youtube, "VERIFICACAO_MS", 120)
        p.start()
        self.addCleanup(p.stop)

    def roda(self, seg):
        fim = time.time() + seg
        while time.time() < fim:
            _APP.processEvents()
            time.sleep(0.005)

    def manda(self, texto, ref="r1"):
        n = len(self.enviados)
        self.a.send(texto, ref)
        fim = time.time() + 3
        while len(self.enviados) == n and time.time() < fim:
            self.roda(0.01)
        self.roda(0.03)

    def recebe(self, *acoes):
        ops = []
        self.a._process_actions(self.a._gen, list(acoes), ops)
        for op in ops:
            op()

    def test_reconhece_o_texto_com_emoji(self):
        casos = [
            ("Olá 😂", [t("Olá "), RISO]),
            ("😂😂", [RISO, RISO]),
            ("te amo ❤️", [t("te amo "), CORACAO]),              # o YouTube tira o seletor invisível
            ("te amo <3", [t("te amo "), CORACAO]),
            ("boa :P valeu", [t("boa "), LINGUA, t(" valeu")]),
            ("oi :joy:", [t("oi "), RISO]),
            (":face-blue-heart-eyes: oi", [DO_YOUTUBE, t(" oi")]),
            ("dois  espaços", [t("dois espaços")]),
            ("(a+b)* é.", [t("(a+b)* é.")]),
        ]
        for i, (texto, runs) in enumerate(casos):
            with self.subTest(texto):
                self.manda(texto, f"r{i}")
                self.recebe(chega(*runs, mid=f"M{i}"))
                self.assertEqual(self.msgs[-1].get("echo_ref"), f"r{i}")
        self.roda(0.2)
        self.assertEqual((self.falhas, len(set(self.ok))), ([], len(casos)))

    def test_reconhece_pelo_client_id_mesmo_com_outro_texto(self):
        self.manda("texto que o YouTube mudou")
        self.recebe(chega(t("outro"), cid=self.enviados[0]))
        self.roda(0.2)
        self.assertEqual((self.ok, self.falhas), (["r1"], []))

    def test_reconhece_pelo_id_que_veio_na_resposta(self):
        self.resposta = {"refused": "", "message_id": "M9", "verificando": True}
        self.manda("texto que o YouTube mudou")
        self.recebe(chega(t("outro"), mid="M9"))
        self.roda(0.2)
        self.assertEqual((self.ok, self.falhas), (["r1"], []))

    def test_a_resposta_em_verificacao_guarda_o_id(self):
        c = YouTubeClient()
        c.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}
        c.innertube = lambda *a, **k: {"actions": [chega(t("oi"), mid="M9"), {"dimChatItemAction": {}}]}
        self.assertEqual(c.send_live_chat_message("V", "UC", "oi", "c1"), {"refused": "", "message_id": "M9", "verificando": True})

    def test_mensagem_diferente_nao_confirma(self):
        self.manda("Olá 😂")
        self.recebe(chega(t("Olá")), chega(t("Olá "), CORACAO, mid="M2"), chega(RISO, mid="M3"))
        self.assertEqual(self.ok, [])
        self.roda(0.2)
        self.assertEqual(self.falhas, ["r1"])                     # não apareceu mesmo: o aviso continua

    def test_depois_de_confirmada_o_mesmo_texto_de_outra_pessoa_nao_e_nosso(self):
        self.manda("😂")
        self.recebe(chega(RISO, cid=self.enviados[0]), chega(RISO, mid="M2"))
        self.assertEqual([m.get("echo_ref") for m in self.msgs], ["r1", None])

    def test_duas_iguais_confirmam_cada_uma(self):
        self.manda("😂", "r1")
        self.manda("😂", "r2")
        self.recebe(chega(RISO, mid="M1"), chega(RISO, mid="M2"))
        self.roda(0.2)
        self.assertEqual((self.ok, self.falhas), (["r1", "r2"], []))

    def test_o_conteudo_traz_o_simbolo_e_nao_o_atalho(self):
        self.assertEqual(youtube._yt_text_of_runs([t("oi "), RISO, DO_YOUTUBE]), "oi 😂:face-blue-heart-eyes:")


if __name__ == "__main__":
    unittest.main()
