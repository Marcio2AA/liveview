"""Estatísticas nerds: rolando até o fim, as últimas linhas aparecem inteiras."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication

from liveview.statspopup import StatsPopup

app = QApplication.instance() or QApplication([])


class StatsPopupTests(unittest.TestCase):
    def test_texto_cabe_inteiro_na_rolagem(self):
        janela = StatsPopup(mock.Mock())
        self.addCleanup(janela.deleteLater)
        janela.resize(486, 400)
        janela.show()
        for n in (30, 60):               # o texto cresce quando os dados da plataforma chegam
            janela.body.setText(janela._rows([(f"Linha {i}", "valor comprido que quebra em mais de uma linha " * 3) for i in range(n)]))
            for _ in range(5):
                app.processEvents()
            doc = QTextDocument()
            doc.setDefaultFont(janela.body.font())
            doc.setDocumentMargin(0)
            doc.setHtml(janela.body.text())
            doc.setTextWidth(janela.body.width())
            self.assertGreaterEqual(janela.body.height(), int(doc.size().height()))
            barra = janela.scroll.verticalScrollBar()
            self.assertGreaterEqual(barra.maximum() + janela.scroll.viewport().height(), janela.body.geometry().bottom())


if __name__ == "__main__":
    unittest.main()
