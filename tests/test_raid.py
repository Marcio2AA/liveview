"""Raid nas três plataformas: a que chega e a que sai do canal que está aberto."""
import asyncio
import json
import os
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.nova import ponte
from liveview.nova.conversa import Conversa
from liveview.platforms.kick import KickAdapter, KickChatAdapter
from liveview.platforms.twitch import TwitchChatAdapter, TwitchClient
from liveview.platforms.youtube import YouTubeChatAdapter

_APP = QApplication.instance() or QApplication([])


def ouve(ad):
    ad.avisos, ad.saidas, ad.fixadas = [], [], []
    ad.noticeReceived.connect(lambda t, _tom: ad.avisos.append(t))
    ad.raidSent.connect(ad.saidas.append)
    ad.pinnedChanged.connect(ad.fixadas.append)
    return ad


# formato visto no site em 28/12/2026, com nomes trocados
def do_site(tipo, destino="destino", rid="r1"):
    return {"type": "notification", "notification": {"type": "pubsub", "pubsub": json.dumps({"type": tipo, "raid": {
        "id": rid, "source_id": "1", "target_id": "2", "target_login": destino, "target_display_name": destino.title(),
        "transition_jitter_seconds": 0, "force_raid_now_seconds": 90, "viewer_count": 70}})}}


class Twitch(unittest.TestCase):
    def setUp(self):
        self.ad = ouve(TwitchChatAdapter(TwitchClient()))
        self.ad._channel_login = "canal"

    def chega(self, linha):
        asyncio.run(self.ad._handle_line(None, linha, self.ad._gen, ""))

    def test_recebida(self):
        self.chega("@display-name=Fulana;login=fulana;msg-id=raid;msg-param-displayName=Fulana;msg-param-login=fulana;"
                   "msg-param-viewerCount=15;system-msg=15\\sraiders\\sfrom\\sFulana\\shave\\sjoined! :tmi.twitch.tv USERNOTICE #canal")
        self.assertEqual(self.ad.avisos, ["📺 Fulana trouxe uma raid com 15 espectadores!"])

    def test_cancelada_no_chat(self):
        linha = "@msg-id=unraid;system-msg=The\\sraid\\shas\\sbeen\\scanceled. :tmi.twitch.tv USERNOTICE #canal"
        self.chega(linha)
        self.assertEqual(self.ad.avisos, ["A raid foi cancelada."])
        self.ad._ouve_raids = True            # quem conta é o aviso com o nome do destino
        self.chega(linha)
        self.assertEqual(len(self.ad.avisos), 1)

    def test_enviada_nao_repete_a_contagem(self):
        for tipo in ("raid_update_v2",) * 5 + ("raid_go_v2",) * 2:
            self.ad._aviso_do_site(do_site(tipo), self.ad._gen)
        self.assertEqual([d["texto"] for d in self.ad.saidas],
                         ["📺 O canal vai fazer uma raid para Destino.", "📺 O canal fez uma raid para Destino."])
        self.assertEqual(self.ad.saidas[-1]["destino"], "destino")

    def test_enviada_cancelada_e_lixo(self):
        self.ad._aviso_do_site(do_site("raid_cancel_v2"), self.ad._gen)
        self.assertTrue(self.ad.saidas[0]["cancelada"])
        for ruim in ({}, {"notification": {"pubsub": "x"}}, {"notification": {"pubsub": "[]"}}, do_site("outro"), do_site("raid_go_v2", "")):
            self.ad._aviso_do_site(ruim, self.ad._gen)
        self.ad._aviso_do_site(do_site("raid_go_v2"), self.ad._gen - 1)      # de um canal já fechado
        self.assertEqual(len(self.ad.saidas), 1)

    def test_assina_o_canal_aberto(self):
        parar, pedidos = threading.Event(), []
        filas = [json.dumps({"type": "subscribeResponse", "subscribeResponse": {"result": "ok"}}), json.dumps(do_site("raid_go_v2"))]

        class Site:
            async def __aenter__(self): return self
            async def __aexit__(self, *_a): pass
            async def send(self, t): pedidos.append(json.loads(t))

            async def recv(self):
                if len(filas) == 1:
                    parar.set()
                return filas.pop(0)

        with mock.patch("websockets.connect", lambda *_a, **_k: Site()):
            async def roda():
                t = asyncio.create_task(self.ad._loop_raids(self.ad._gen, threading.Event(), "123", "canal"))
                while not parar.is_set():
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.05)
                t.cancel()
            asyncio.run(roda())
        self.assertEqual(pedidos[0]["subscribe"]["pubsub"]["topic"], "raid.123")
        self.assertEqual(self.ad.saidas[0]["destino"], "destino")


class Kick(unittest.TestCase):       # recebida: formato visto em raids reais em 28/12/2026; enviada: só descrita pela comunidade
    def setUp(self):
        self.ad = ouve(KickChatAdapter(mock.Mock()))
        self.ad._channel = {"id": 20, "chatroom_id": 10}

    def test_recebida_uma_vez_so(self):
        self.ad._on_publication("chatrooms.10.v2", "StreamHostEvent",
                                {"chatroom_id": 10, "optional_message": "", "number_viewers": 264, "host_username": "Fulana"})
        self.ad._on_publication("chatrooms.10", "StreamHostedEvent",
                                {"message": {"numberOfViewers": 264, "optionalMessage": None}, "user": {"username": "Fulana"}})
        self.assertEqual(self.ad.avisos, ["📺 Fulana trouxe uma raid com 264 espectadores!"])

    def test_recebida_com_recado_e_sem_campos(self):
        self.ad._on_publication("x", "StreamHostedEvent",
                                {"message": {"numberOfViewers": 1, "optionalMessage": "bora"}, "user": {"username": "Fulana"}})
        self.assertEqual(self.ad.avisos, ["📺 Fulana trouxe uma raid com 1 espectador!", "Fulana: bora"])
        self.ad._on_publication("x", "StreamHostEvent", {})
        self.assertEqual(self.ad.avisos[-1], "📺 Alguém trouxe uma raid!")

    def test_enviada(self):
        self.ad._on_publication("channel.20", "ChatMoveToSupportedChannelEvent",
                                {"slug": "destino", "hosted": {"id": 2, "username": "Destino", "slug": "destino"}})
        self.assertEqual((self.ad.saidas[0]["destino"], self.ad.saidas[0]["nome"]), ("destino", "Destino"))
        self.ad._on_publication("channel.20", "ChatMoveToSupportedChannelEvent", {})
        self.assertEqual(len(self.ad.saidas), 1)


def cartao(runs, video="", ident="red1"):
    r = {"bannerMessage": {"runs": runs}}
    if video:
        r["inlineActionButton"] = {"buttonRenderer": {"command": {"watchEndpoint": {"videoId": video}}}}
    return {"addBannerToLiveChatCommand": {"bannerRenderer": {"liveChatBannerRenderer": {
        "actionId": ident, "contents": {"liveChatBannerRedirectRenderer": r}}}}}


class YouTube(unittest.TestCase):    # formato da engenharia reversa publicada (YouTube.js, YTLiveChat)
    def setUp(self):
        self.ad = ouve(YouTubeChatAdapter(mock.Mock()))

    def acoes(self, *lista):
        ops = []
        self.ad._process_actions(self.ad._gen, list(lista), ops)
        for op in ops:
            op()

    def test_recebida(self):
        c = cartao([{"text": "@origem", "bold": True}, {"text": " and their viewers just joined. Say hello!"}])
        self.acoes(c, c)
        self.assertEqual(self.ad.avisos, ["📺 @origem trouxe uma raid!"])
        self.assertEqual((self.ad.saidas, self.ad.fixadas), ([], []))

    def test_enviada(self):
        self.acoes(cartao([{"text": "People are going to watch something from "}, {"text": "@destino", "bold": True}], "abcdefghijk"))
        self.assertEqual((self.ad.saidas[0]["video"], self.ad.saidas[0]["nome"]), ("abcdefghijk", "@destino"))

    def test_sem_destaque_e_vazio(self):
        self.acoes(cartao([{"text": "Oi, @origem. chegou"}], ident="a"), cartao([], ident="b"))
        self.assertEqual(self.ad.avisos, ["📺 @origem trouxe uma raid!"])

    def test_sair_o_cartao_mantem_a_fixada(self):
        fixa = {"addBannerToLiveChatCommand": {"bannerRenderer": {"liveChatBannerRenderer": {"actionId": "f", "contents": {
            "liveChatTextMessageRenderer": {"message": {"runs": [{"text": "regras"}]}}}}}}}
        tira = lambda i: {"removeBannerForLiveChatCommand": {"targetActionId": i}}  # noqa: E731
        self.acoes(fixa, cartao([{"text": "@origem", "bold": True}]), tira("red1"))
        self.assertIsNotNone(self.ad.fixadas[-1])
        self.acoes(tira("f"))
        self.assertIsNone(self.ad.fixadas[-1])


class Convite(unittest.TestCase):
    """O aviso no chat e o botão que leva à live de destino."""

    def setUp(self):
        self.ad = KickChatAdapter(mock.Mock())
        self.ad.start = mock.Mock()
        self.c = Conversa(2, self.ad, {"slug": "origem"}, None)
        self.addCleanup(self.c.fechar)

    def manda(self, fase):
        self.ad._raid_enviada("1", "destino", "Destino", fase=fase)

    def test_cada_fase_troca_o_aviso(self):
        self.manda("vai")
        self.manda("foi")
        m = self.c.mensagens()
        self.assertEqual([(x["nota"], x["raid"]) for x in m], [("📺 O canal fez uma raid para Destino.", "Destino")])
        self.manda("cancelada")
        self.assertEqual([x["raid"] for x in self.c.mensagens()], [""])
        self.assertIsNone(self.c.raid)

    def _ponte(self, conversas):
        mv = mock.Mock(slots=[SimpleNamespace(status="playing")] * 4)
        mv.find_slot_for_request.return_value = None
        mv.load_stream.side_effect = lambda _r, slot=0: slot
        return SimpleNamespace(conversas=conversas, _raid_final=None, mv=mv, adaptadores={"kick": KickAdapter()}, agenda_estado=mock.Mock(),
                               _responde=mock.Mock(), aviso=mock.Mock(), emite=mock.Mock(), _toca_na_atual=mock.Mock(return_value=0))

    def test_assistir_abre_na_mesma_tela(self):
        self.manda("foi")
        p = self._ponte({2: self.c})
        ponte.Ponte.m_raid(p, 9, 2, "raid:1")
        self.assertEqual(p.mv.load_stream.call_args.args[0].key(), "kick:live:destino")
        p._responde.assert_called_once_with(9, 2)
        with self.assertRaises(ValueError):
            ponte.Ponte.m_raid(p, 9, 2, "raid:outra")

    def test_convite_continua_quando_a_live_acaba(self):
        p = self._ponte({2: self.c})
        ponte.Ponte._live_acabou(p, 2, "A live terminou.")
        p.aviso.assert_called_once_with("A live terminou.")
        self.manda("foi")
        ponte.Ponte._live_acabou(p, 2)
        p.emite.assert_called_once_with("raid", {"tela": 2, "chave": "raid:1", "nome": "Destino"})
        p.conversas = {}
        ponte.Ponte.m_raid(p, 9, 2, "raid:1")
        self.assertEqual(p._toca_na_atual.call_args.args[0].channel_slug, "destino")


if __name__ == "__main__":
    unittest.main()
