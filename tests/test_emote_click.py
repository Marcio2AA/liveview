"""Clicar num emoji Unicode ou num emote do seletor insere o texto no campo de mensagem."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from liveview.chat import ChatPanel
from liveview.emotes import Emote, EmoteButton
from liveview.images import ImageLoader


class EmoteClickTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.loader = ImageLoader()
        self.panel = ChatPanel(self.loader)
        self.panel.resize(360, 700)
        self.panel.edit.setEnabled(True)
        self.panel.show()
        self.panel.emote_panel.show()
        self.addCleanup(self._limpa)

    def _limpa(self) -> None:
        self.panel.shutdown()
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def _clica(self, btn: EmoteButton) -> None:
        for tipo, botoes in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
            pos = QPointF(btn.rect().center())
            self.app.sendEvent(btn, QMouseEvent(tipo, pos, btn.mapToGlobal(pos), Qt.LeftButton, botoes, Qt.NoModifier))

    def test_emoji_unicode(self) -> None:
        botoes = self.panel.emote_panel.findChildren(EmoteButton)[:2]
        for b in botoes:
            self.assertEqual(b.emote.section, "unicode")
            self._clica(b)
        self.assertEqual(self.panel.edit.toPlainText(), "".join(b.emote.name for b in botoes))

    def test_emote_com_imagem_insere_uma_vez(self) -> None:
        emote = Emote(id="1", name="Kappa", url="", section="global", insert_text="Kappa")
        self.panel.emote_panel.set_sections([{"key": "global", "title": "Globais", "emotes": [emote]}])
        btn = next(b for b in self.panel.emote_panel.findChildren(EmoteButton) if b.emote is emote)
        self._clica(btn)
        self.assertEqual(self.panel.edit.toPlainText(), "Kappa ")


if __name__ == "__main__":
    unittest.main()
