"""Clicar numa tela sem vídeo à mostra (concluído, erro, carregando) seleciona e permite fechá-la."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QMainWindow

from liveview import video
from liveview.multiview import MultiViewWidget
from liveview.platforms.base import PlaybackPlan, StreamRequest


class SelectEndedSlotTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": tmp.name}),
                  mock.patch.object(video, "_x11_load", lambda: False)):
            p.start()
            self.addCleanup(p.stop)
        self.win = QMainWindow()
        self.mv = MultiViewWidget(None)
        self.win.setCentralWidget(self.mv)
        self.win.resize(1000, 620)
        self.win.show()
        self.addCleanup(self._limpa)
        self.addCleanup(self.win.close)
        self.addCleanup(self.mv.shutdown)
        self._ocupa(0, live=False)
        self._ocupa(1, live=True)
        self.mv.select_slot(1)
        self.app.processEvents()

    def _limpa(self) -> None:
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def _ocupa(self, i: int, *, live: bool) -> None:
        s = self.mv.slots[i]
        s.request = StreamRequest(platform="youtube", kind="live" if live else "video", channel_slug=f"canal{i}")
        s.plan = PlaybackPlan(url="x", title=f"Vídeo {i}", is_live=live)
        s.occupied = True
        s.status = "playing"
        s._show_video()

    def _clica(self, i: int, pos: QPoint | None = None) -> None:
        # entrega à janela, como o mouse de verdade: o Qt decide qual widget recebe
        s = self.mv.slots[i]
        ponto = s.mapTo(self.win, pos or s.rect().center())
        for tipo, botoes in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            ev = QMouseEvent(tipo, QPointF(ponto), QPointF(self.win.mapToGlobal(ponto)),
                             Qt.LeftButton, botoes, Qt.NoModifier)
            self.app.sendEvent(self.win.windowHandle(), ev)
        self.app.processEvents()

    def test_video_concluido_pode_ser_selecionado_e_fechado(self) -> None:
        s = self.mv.slots[0]
        s._on_eof()
        self.app.processEvents()
        self.assertEqual(s.status, "ended")
        self._clica(0, s.ph_title.mapTo(s, s.ph_title.rect().center()))  # em cima do texto
        self.assertEqual(self.mv.selected, 0)
        self.mv._close_selected()
        self.assertFalse(s.occupied)
        self.assertTrue(self.mv.slots[1].occupied)

    def test_area_vazia_do_aviso_tambem_seleciona(self) -> None:
        self.mv.slots[0]._on_eof()
        self.app.processEvents()
        self._clica(0, QPoint(20, 20))
        self.assertEqual(self.mv.selected, 0)

    def test_tela_com_erro_pode_ser_selecionada(self) -> None:
        self.mv.slots[0]._fail("Falhou")
        self.app.processEvents()
        self._clica(0)
        self.assertEqual(self.mv.selected, 0)


if __name__ == "__main__":
    unittest.main()
