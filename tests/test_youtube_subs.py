"""Inscrições do YouTube: a lista não pode ficar presa numa live antiga.

A aba é um retrato do feed FEsubscriptions; antes ela só era buscada uma vez por sessão
(`_subs_loaded=True` para sempre) e continuava mostrando uma live já encerrada mesmo depois
de o canal entrar ao vivo de novo. Agora: TTL + recarga em segundo plano ao entrar na aba,
timer enquanto a aba está aberta e invalidação quando uma live do app começa ou termina.
"""

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.images import ImageLoader
from liveview.platforms.base import PlaybackPlan, StreamRequest
from liveview.platforms.youtube import YouTubeAdapter, YouTubeClient, YouTubeChatAdapter
from liveview.workspace_youtube import SUBS_TTL_S, YouTubeWorkspace

_APP = QApplication.instance() or QApplication([])


class SubsClient(YouTubeClient):
    def __init__(self):
        super().__init__()
        self.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}


def _live(vid="LIVE1", title="Live antiga", channel="Canal"):
    return {"video_id": vid, "title": title, "channel": channel, "live": True}


class SubsFreshnessTests(unittest.TestCase):
    def setUp(self) -> None:
        self.yt = YouTubeAdapter()
        self.yt.client = SubsClient()
        self.yt.account = {"username": "eu"}
        self.yt._later_ids, self.yt._subscribed_cache = set(), {}
        self.feed = [_live()]
        self.calls = 0
        self.gate = None

        def fake_feed():
            self.calls += 1
            if self.gate is not None:
                self.gate.wait(2.0)
            return list(self.feed)

        self.yt.subscriptions_feed = fake_feed

        class _Player:
            mv = None
            chat_hub = None

        self.ws = YouTubeWorkspace(self.yt, ImageLoader(), _Player())

    def _pump(self, cond, timeout=3.0) -> bool:
        t0 = time.time()
        while not cond() and time.time() - t0 < timeout:
            time.sleep(0.02)
            _APP.processEvents()
        return bool(cond())

    def test_first_visit_loads_and_second_visit_does_not_reload(self) -> None:
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded and not ws._subs_loading))
        self.assertEqual(len(ws.subs_grid.items()), 1)
        self.assertFalse(ws._subs_is_stale())
        # sair e voltar logo em seguida (lista "fresca") não dispara outra busca
        ws.show_page("home")
        ws.show_page("subscriptions")
        self._pump(lambda: False, 0.15)
        self.assertEqual(self.calls, 1)

    def test_stale_list_reloads_when_reopening_the_tab(self) -> None:
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded))
        # simula o tempo passando: a live do feed já terminou e o canal entrou ao vivo de novo
        ws._subs_loaded_at -= SUBS_TTL_S + 1.0
        self.feed[:] = [_live(vid="LIVE2", title="Live nova")]
        self.assertTrue(ws._subs_is_stale())
        ws.show_page("home")
        ws.show_page("subscriptions")   # reabre a aba com a lista velha
        self.assertTrue(self._pump(lambda: self.calls == 2 and not ws._subs_loading))
        self.assertEqual([it["id"] for it in ws.subs_grid.items()], ["LIVE2"])
        self.assertFalse(ws._subs_is_stale())

    def test_auto_tick_refreshes_only_when_stale_and_tab_is_open(self) -> None:
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded))
        ws._subs_auto_tick()            # fresca: não faz nada
        self._pump(lambda: False, 0.1)
        self.assertEqual(self.calls, 1)
        ws._subs_loaded_at -= SUBS_TTL_S + 1.0
        self.feed[:] = [_live(vid="LIVE2", title="Live nova")]
        ws._subs_auto_tick()            # velha e aba aberta: rebusca
        self.assertTrue(self._pump(lambda: self.calls == 2 and not ws._subs_loading))
        self.assertEqual([it["id"] for it in ws.subs_grid.items()], ["LIVE2"])
        # com a aba fechada o tick não busca nada, mesmo velha
        ws.show_page("home")
        ws._subs_loaded_at -= SUBS_TTL_S + 1.0
        ws._subs_auto_tick()
        self._pump(lambda: False, 0.1)
        self.assertEqual(self.calls, 2)

    def test_live_closed_in_app_invalidates_and_refreshes_open_tab(self) -> None:
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded))
        self.feed[:] = [_live(vid="LIVE2", title="Live nova")]
        # a live que estava tocando no app terminou (ou o usuário fechou a tela)
        req = StreamRequest(platform="youtube", kind="live", id="LIVE1", url="u", title="Live antiga",
                            channel="Canal", live=True)
        ws.on_playback_closed(req, 12.0)
        self.assertTrue(self._pump(lambda: self.calls == 2 and not ws._subs_loading))
        self.assertEqual([it["id"] for it in ws.subs_grid.items()], ["LIVE2"])

    def test_live_started_in_app_invalidates_and_refreshes_open_tab(self) -> None:
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded))
        self.feed[:] = [_live(vid="LIVE2", title="Live nova")]
        req = StreamRequest(platform="youtube", kind="live", id="LIVE2", url="u", title="Live nova",
                            channel="Canal", live=True)
        plan = PlaybackPlan(url="u", title="Live nova", is_live=True)
        ws.on_player_stream(req, plan)
        self.assertTrue(self._pump(lambda: self.calls == 2 and not ws._subs_loading))
        self.assertEqual([it["id"] for it in ws.subs_grid.items()], ["LIVE2"])

    def test_background_refresh_keeps_current_items_on_screen(self) -> None:
        """Ao rebuscar, a grade atual continua na tela (sem piscar vazia) até a nova chegar."""
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded))
        ws._subs_loaded_at -= SUBS_TTL_S + 1.0
        gate = __import__("threading").Event()
        self.gate = gate
        self.feed[:] = [_live(vid="LIVE2", title="Live nova")]
        ws._subs_auto_tick()            # recarga em andamento, segura no gate
        self._pump(lambda: False, 0.1)
        self.assertEqual([it["id"] for it in ws.subs_grid.items()], ["LIVE1"])   # ainda a lista anterior
        self.assertEqual(ws.subs_stack.currentIndex(), 0)
        gate.set()
        self.assertTrue(self._pump(lambda: self.calls == 2 and not ws._subs_loading))
        self.assertEqual([it["id"] for it in ws.subs_grid.items()], ["LIVE2"])

    def test_live_close_does_not_reload_for_vod(self) -> None:
        """Fechar um vídeo comum não mexe nas Inscrições (só o histórico)."""
        ws = self.ws
        ws.show_page("subscriptions")
        self.assertTrue(self._pump(lambda: self.calls == 1 and ws._subs_loaded))
        req = StreamRequest(platform="youtube", kind="video", id="VID1", url="u", title="Vídeo",
                            channel="Canal", live=False)
        ws.on_playback_closed(req, 5.0)
        self._pump(lambda: False, 0.15)
        self.assertEqual(self.calls, 1)


if __name__ == "__main__":
    unittest.main()
