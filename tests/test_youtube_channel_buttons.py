"""Página do canal do YouTube: Assistir, Multiview, Inscrever-se e Atualizar."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from liveview import workspace_youtube as wy
from liveview.images import ImageLoader
from liveview.platforms.youtube import YouTubeAdapter

CID = "UC" + "a" * 22


class ChannelButtonsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.jobs: list = []
        patcher = mock.patch.object(
            wy, "run_async", lambda fn, on_done=None, on_error=None: self.jobs.append((fn, on_done, on_error)))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.yt = YouTubeAdapter()
        self.yt._later_ids, self.yt._subscribed_cache = set(), {}
        self.loader = ImageLoader(disk_cache=False)
        self.addCleanup(self.loader.close)
        self.ws = wy.YouTubeWorkspace(self.yt, self.loader, None)
        self.logged = True
        self.ws._logged = lambda: self.logged
        self.ws._ensure_later_known = lambda: None

    def _open(self, *, live: bool = False, videos: bool = True) -> None:
        self.ws.open_channel(CID)
        self.jobs.clear()
        vids = [{"video_id": "v1", "title": "novo"}, {"video_id": "v2", "title": "velho"}] if videos else []
        lives = [{"video_id": "l0", "title": "gravada"}] + ([{"video_id": "l1", "title": "no ar", "live": True}] if live else [])
        self.ws._on_channel((CID, {"title": "Canal X", "items": vids}, {"items": lives}), self.ws._channel_gen)

    def test_assistir_abre_a_live_ou_o_video_mais_recente(self) -> None:
        self._open(live=True)
        self.assertEqual((self.ws._channel_main_item()["id"], self.ws._channel_main_item()["kind"]), ("l1", "live"))
        self._open()
        self.assertEqual(self.ws._channel_main_item()["id"], "v1")
        self.assertIn("vídeo mais recente", self.ws.ch_watch_btn.toolTip())
        self._open(videos=False)
        self.assertTrue(self.ws.ch_watch_btn.isHidden())

    def test_descobre_a_inscricao_pelos_detalhes_do_video(self) -> None:
        self._open()
        self.assertEqual(self.ws.ch_sub_btn.text(), "Carregando…")
        _fn, done, _err = self.jobs.pop()
        self.yt._subscribed_cache[CID] = True
        done({})
        self.assertEqual(self.ws.ch_sub_btn.text(), "Inscrito")

    def test_inscrever_e_otimista_e_volta_se_falhar(self) -> None:
        self.yt._subscribed_cache[CID] = False
        self._open()
        self.ws.ch_sub_btn.click()
        self.assertEqual(self.ws.ch_sub_btn.text(), "Inscrevendo…")
        _fn, _done, err = self.jobs.pop()
        err("falhou", "")
        self.assertEqual((self.ws.ch_sub_btn.text(), self.ws.ch_sub_btn.isEnabled()), ("Inscrever-se", True))
        self.ws.ch_sub_btn.click()
        _fn, done, _err = self.jobs.pop()
        done(True)
        self.assertEqual(self.ws.ch_sub_btn.text(), "Inscrito")

    def test_deslogado_pede_login(self) -> None:
        self.logged = False
        self._open()
        asked: list = []
        self.ws.loginRequested.connect(asked.append)
        self.ws.ch_sub_btn.click()
        self.assertEqual((asked, self.jobs), (["youtube"], []))
        self.assertFalse(self.ws.ch_sub_btn.isChecked())


if __name__ == "__main__":
    unittest.main()
