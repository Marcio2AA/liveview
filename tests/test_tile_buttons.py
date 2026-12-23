"""Testes do botão padrão (ícone com nome embaixo) e do conjunto de ícones."""

import glob
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from liveview import icons
from liveview.buttons import TileButton, set_follow_state, tile_text_width
from liveview.cards import LiveCard
from liveview.images import ImageLoader

ROOT = Path(__file__).resolve().parent.parent


class TileButtonTests(unittest.TestCase):
    def test_nome_visivel_e_largura_estavel(self) -> None:
        btn = TileButton("play", "Pausar", "Pausar (espaço)", labels=("Reproduzir",))
        width = btn.width()
        self.assertGreaterEqual(width, tile_text_width(["Reproduzir"]))
        btn.set_state(icon_name="play", label="Reproduzir", tip="Reproduzir (espaço)")
        self.assertEqual((btn.width(), btn.text(), btn.accessibleName()), (width, "Reproduzir", "Reproduzir"))

    def test_seguir_e_seguindo(self) -> None:
        btn = TileButton("heart", "Seguir", labels=("Seguindo",))
        set_follow_state(btn, True, logged=True, busy=False)
        self.assertEqual((btn.text(), btn.property("active"), btn.isEnabled()), ("Seguindo", True, True))
        set_follow_state(btn, False, logged=False, busy=False)
        self.assertEqual((btn.text(), btn.property("active"), btn.isEnabled()), ("Seguir", False, True))
        self.assertIn("Entre na sua conta", btn.toolTip())
        set_follow_state(btn, False, logged=True, busy=True)
        self.assertFalse(btn.isEnabled())

    def test_todos_os_icones_usados_existem(self) -> None:
        pattern = re.compile(r'(?:(?<![\w.])icon|TileButton)\(\s*("[a-z_]+"(?: if [^,]+? else "[a-z_]+")?)|icon_name="([a-z_]+)"(?: if [^,]+? else "([a-z_]+)")?')
        for path in glob.glob(str(ROOT / "liveview" / "*.py")):
            for match in pattern.finditer(Path(path).read_text(encoding="utf-8")):
                names = re.findall(r'"([a-z_]+)"', match.group(1) or "") + [g for g in match.groups()[1:] if g]
                for name in names:
                    self.assertFalse(icons.icon(name).isNull(), f"{name} em {path}")

    def test_card_estreito_mostra_so_icones(self) -> None:
        loader = ImageLoader(disk_cache=False)
        self.addCleanup(loader.close)
        card = LiveCard({"kind": "live", "title": "t"}, loader, show_later=True)
        card.show()
        for width, compact in ((200, True), (300, False)):
            card.setFixedWidth(width)
            _APP.processEvents()
            self.assertEqual({b.is_compact for b in card._tiles}, {compact}, width)
            self.assertLessEqual(card.action_bar.layout().minimumSize().width(), width - 16)

    def test_barra_do_player_se_adapta_a_largura(self) -> None:
        from liveview.multiview import MultiViewWidget
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, LIVEVIEW_CONFIG_DIR=tmp):
            mv = MultiViewWidget(mock.Mock())
            mv.show()
            self.addCleanup(mv.deleteLater)
            for width, compact in ((1400, False), (870, True), (1400, False)):
                mv.resize(width, 600)
                _APP.processEvents()
                self.assertEqual({b.is_compact for b in mv._tiles}, {compact}, width)
            self.assertTrue(mv.chat_btn.property("active"))
            mv.set_chat_visible(False)
            self.assertFalse(mv.chat_btn.property("active"))


if __name__ == "__main__":
    unittest.main()
