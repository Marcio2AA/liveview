"""Testes do botão padrão (ícone com o nome ao lado) e do conjunto de ícones."""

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
from liveview.buttons import ActionButton, set_follow_state, label_width
from liveview.cards import LiveCard, VideoRow
from liveview.images import ImageLoader

ROOT = Path(__file__).resolve().parent.parent


class ActionButtonTests(unittest.TestCase):
    def test_nome_visivel_e_largura_estavel(self) -> None:
        btn = ActionButton("play", "Pausar", "Pausar (espaço)", labels=("Reproduzir",))
        width = btn.width()
        self.assertGreaterEqual(width, label_width(["Reproduzir"]))
        btn.set_state(icon_name="play", label="Reproduzir", tip="Reproduzir (espaço)")
        self.assertEqual((btn.width(), btn.text(), btn.accessibleName()), (width, "Reproduzir", "Reproduzir"))

    def test_seguir_e_seguindo(self) -> None:
        btn = ActionButton("heart", "Seguir", labels=("Seguindo",))
        set_follow_state(btn, True, logged=True, busy=False)
        self.assertEqual((btn.text(), btn.property("active"), btn.isEnabled()), ("Seguindo", True, True))
        set_follow_state(btn, False, logged=False, busy=False)
        self.assertEqual((btn.text(), btn.property("active"), btn.isEnabled()), ("Seguir", False, True))
        self.assertIn("Entre na sua conta", btn.toolTip())
        set_follow_state(btn, False, logged=True, busy=True)
        self.assertFalse(btn.isEnabled())

    def test_todos_os_icones_usados_existem(self) -> None:
        pattern = re.compile(r'(?:(?<![\w.])icon|ActionButton)\(\s*("[a-z_]+"(?: if [^,]+? else "[a-z_]+")?)|icon_name="([a-z_]+)"(?: if [^,]+? else "([a-z_]+)")?')
        for path in glob.glob(str(ROOT / "liveview" / "*.py")):
            for match in pattern.finditer(Path(path).read_text(encoding="utf-8")):
                names = re.findall(r'"([a-z_]+)"', match.group(1) or "") + [g for g in match.groups()[1:] if g]
                for name in names:
                    self.assertFalse(icons.icon(name).isNull(), f"{name} em {path}")

    def test_todo_icon_name_condicional_existe(self) -> None:
        for name in ("check", "watch_later", "notifications_off", "focus_layout", "autohide", "multiview"):
            self.assertFalse(icons.icon(name).isNull(), name)

    def test_miniatura_so_icones_e_linha_estreita_esconde_nomes(self) -> None:
        loader = ImageLoader(disk_cache=False)
        self.addCleanup(loader.close)
        item = {"kind": "live", "title": "t"}
        card = LiveCard(item, loader, show_later=True)
        self.assertEqual({(b.is_icon_only, b.text()) for b in card._buttons}, {(True, "")})
        self.assertEqual(card.multi_btn.accessibleName(), "Multiview")
        row = VideoRow(item, loader, show_later=True)
        row.show()
        for width, only in ((1100, False), (420, True), (1100, False)):
            row.setFixedWidth(width)
            _APP.processEvents()
            self.assertEqual({b.is_icon_only for b in row._buttons}, {only}, width)

    def test_barra_do_player_mostra_so_icones(self) -> None:
        from liveview.multiview import MultiViewWidget
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, LIVEVIEW_CONFIG_DIR=tmp):
            mv = MultiViewWidget(mock.Mock())
            self.addCleanup(mv.deleteLater)
            self.assertEqual((mv.close_btn.text(), mv.close_btn.accessibleName()), ("", "Fechar"))
            self.assertTrue(mv.chat_btn.property("active"))
            mv.set_chat_visible(False)
            self.assertFalse(mv.chat_btn.property("active"))

    def test_titulo_da_barra_lateral_cabe_ao_lado_de_atualizar(self) -> None:
        from liveview.sidebar import FOLLOWED_TITLES, Sidebar
        from liveview.theme import QSS
        # a largura muda com a fonte do sistema: o título nunca é cortado, com ou sem o nome no botão
        side = Sidebar()
        side.setStyleSheet(QSS)
        side.show()
        self.addCleanup(side.deleteLater)
        for platform, title in FOLLOWED_TITLES.items():
            side.section_title.setText(title)
            _APP.processEvents()
            self.assertGreaterEqual(side.section_title.width(), side.section_title.sizeHint().width(), platform)
        side.section_title.setText("INSCRIÇÕES DO YOUTUBE")
        _APP.processEvents()
        self.assertTrue(side.refresh_btn.is_icon_only)
        side.section_title.setText("OK")
        _APP.processEvents()
        self.assertEqual(side.refresh_btn.text(), "Atualizar")

    def test_ajuste_automatico_nao_entra_em_laco(self) -> None:
        # um LayoutRequest não pode gerar outro sem fim: isso prendia um núcleo em 100% com o app parado
        from PySide6.QtCore import QEvent, QObject
        from liveview.sidebar import Sidebar

        class Counter(QObject):
            total = 0

            def eventFilter(self, obj, event) -> bool:  # noqa: N802
                self.total += event.type() == QEvent.LayoutRequest
                return False

        side = Sidebar()
        side.show()
        self.addCleanup(side.deleteLater)
        for title in ("OK", "INSCRIÇÕES DO YOUTUBE"):  # com o nome no botão e só com o ícone
            side.section_title.setText(title)
            for _ in range(20):
                _APP.processEvents()
            counter = Counter()
            side.installEventFilter(counter)
            for _ in range(50):
                _APP.processEvents()
            side.removeEventFilter(counter)
            self.assertEqual(counter.total, 0, title)


if __name__ == "__main__":
    unittest.main()
