"""Tela fechada encerra o player depois de um tempo, e o encerramento pede ``quit`` ao mpv."""

from __future__ import annotations

import json
import os
import socket
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from liveview import video
from liveview.multiview import RELEASE_DELAY_MS, MultiViewWidget
from liveview.platforms.base import StreamRequest
from liveview.player import MpvController


class ReleaseClosedSlotTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": tmp.name}),
                  mock.patch.object(video, "_x11_load", lambda: False)):
            p.start()
            self.addCleanup(p.stop)
        self.mv = MultiViewWidget(None)
        self.addCleanup(lambda: _APP.sendPostedEvents(None, QEvent.DeferredDelete))
        self.addCleanup(self.mv.shutdown)
        self.slot = self.mv.slots[0]
        self.request = StreamRequest(platform="youtube", kind="video", id="abc")
        self.slot.player = mock.Mock()
        self.slot.request = self.request
        self.slot.occupied = self.slot._started = True

    def test_fechar_agenda_e_depois_encerra_o_player(self) -> None:
        self.mv.close_slot(0)
        self.slot.player.stop.assert_called_once()
        self.slot.player.shutdown.assert_not_called()
        self.assertTrue(self.slot._release_timer.isActive())
        self.assertEqual(self.slot._release_timer.interval(), RELEASE_DELAY_MS)
        self.slot._release_timer.timeout.emit()
        self.slot.player.shutdown.assert_called_once()
        self.assertFalse(self.slot._started)

    def test_abrir_outro_video_antes_do_prazo_mantem_o_player(self) -> None:
        self.mv.close_slot(0)
        self.slot.begin_resolve(self.request, initial=True)
        self.assertFalse(self.slot._release_timer.isActive())
        self.slot._release_player()  # mesmo um disparo atrasado não derruba a tela ocupada
        self.slot.player.shutdown.assert_not_called()
        self.assertTrue(self.slot._started)

    def test_tela_que_nunca_tocou_nao_agenda(self) -> None:
        self.mv.slots[1].reset()
        self.assertFalse(self.mv.slots[1]._release_timer.isActive())

    def test_encerrar_envia_quit_ao_mpv(self) -> None:
        ours, theirs = socket.socketpair()
        self.addCleanup(theirs.close)
        ctl = MpvController()
        ctl._sock, ctl._connected = ours, True
        ctl.shutdown()
        theirs.settimeout(2)
        self.assertEqual(json.loads(theirs.recv(4096))["command"], ["quit"])


if __name__ == "__main__":
    unittest.main()
