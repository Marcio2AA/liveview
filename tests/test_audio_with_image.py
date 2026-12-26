"""O som só começa com a imagem na tela, e o painel de emojis fechado não trava a abertura."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from liveview import video
from liveview.emotes import EmoteButton, EmotesPanel
from liveview.multiview import MultiViewWidget
from liveview.platforms.base import PlaybackPlan, StreamRequest


class _Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _limpa(self) -> None:
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)


class AudioWithImageTests(_Base):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": tmp.name}),
                  mock.patch.object(video, "_x11_load", lambda: False)):
            p.start()
            self.addCleanup(p.stop)
        self.mv = MultiViewWidget(None)
        self.addCleanup(self._limpa)
        self.addCleanup(self.mv.shutdown)

    def test_carrega_pausado_e_toca_so_com_a_imagem(self) -> None:
        s = self.mv.slots[0]
        s.request = StreamRequest(platform="youtube", kind="video", id="abc")
        s.occupied = True
        passos = []
        with (mock.patch.object(s.player, "start"),
              mock.patch.object(s.player, "load", side_effect=lambda *a, **k: passos.append(("load", k.get("pause")))),
              mock.patch.object(s.player, "set_pause", side_effect=lambda v: passos.append(
                  ("pause", v, s.stack.currentWidget() is s.video_page)))):
            s.apply_plan(PlaybackPlan(url="x", title="t"), initial=True)
            s.player.paused = True
            self.mv._sync_play_button()
            self.assertEqual(self.mv.play_btn.toolTip(), "Pausar a tela selecionada (espaço)")
            self.assertEqual(passos, [("load", True)])
            s.player.fileLoaded.emit()
            self.assertEqual(passos, [("load", True), ("pause", False, True)])


class EmotesPanelTests(_Base):
    def test_grade_so_e_montada_quando_o_painel_abre(self) -> None:
        p = EmotesPanel(None)
        self.addCleanup(self._limpa)
        self.addCleanup(p.close)
        p.set_loading("canal")
        p.set_sections([])
        self.assertEqual(p.findChildren(EmoteButton), [])
        p.show()
        self.assertTrue(p.findChildren(EmoteButton))


if __name__ == "__main__":
    unittest.main()
