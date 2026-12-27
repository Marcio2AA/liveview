"""Chat ocultado pelo usuário continua oculto ao trocar de tela no multiview."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from liveview import video
from liveview.playerpage import PlayerController
from tests.test_nova_interface import ChatFalso


class ChatOcultoTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(video, "_x11_load", lambda: False)
        p.start()
        self.addCleanup(p.stop)
        self.c = PlayerController({}, mock.Mock())
        self.addCleanup(self.c.shutdown)
        self.c.mv.is_empty = lambda: False
        for tela in (0, 1):
            self.c.chat_hub.open_chat(tela, ChatFalso(), {"username": f"canal{tela}"}, None, label=f"KICK · canal{tela}", platform="kick")
        self.c._sync_chat_visibility()

    def visivel(self) -> tuple[bool, bool]:
        return not self.c.chat_hub.isHidden(), self.c.mv._chat_visible

    def test_trocar_de_tela_nao_traz_o_chat_de_volta(self):
        self.assertEqual(self.visivel(), (True, True))
        self.c.toggle_chat()
        self.assertEqual(self.visivel(), (False, False))
        for tela in (0, 1, 0):
            self.c._on_mv_selection(tela)
            self.assertEqual(self.visivel(), (False, False))
        self.c.toggle_chat()
        self.assertEqual(self.visivel(), (True, True))
        self.assertEqual(self.c.chat_hub._current, 0)       # volta já no chat da tela escolhida

    def test_fechar_uma_tela_nao_traz_o_chat_de_volta(self):
        self.c.toggle_chat()
        self.c._on_slot_closed(1)
        self.assertEqual(self.visivel(), (False, False))

    def test_fechar_a_ultima_aba_esconde_o_painel(self):
        for tela in (0, 1):
            self.c.chat_hub._on_tab_close(tela)
        self.assertTrue(self.c.chat_hub.isHidden())


if __name__ == "__main__":
    unittest.main()
