import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.buttons import tile_text_width
from liveview.subscribe import SubscribeButton


_APP = QApplication.instance() or QApplication([])


class SubscribeButtonTests(unittest.TestCase):
    def test_estado_inicial(self) -> None:
        btn = SubscribeButton()
        btn.set_state(False, logged=True, channel="Canal X")
        self.assertFalse(btn.isChecked())
        self.assertTrue(btn.isEnabled())
        self.assertEqual(btn.text(), "Inscrever-se")
        self.assertFalse(btn.icon().isNull())
        self.assertIn("Canal X", btn.toolTip())
        self.assertIn("Inscrever-se", btn.accessibleName())

    def test_inscrito_e_dica_de_cancelar_no_hover(self) -> None:
        btn = SubscribeButton()
        btn.set_state(True, logged=True, channel="Canal X")
        self.assertTrue(btn.isChecked())
        self.assertEqual(btn.text(), "Inscrito")
        self.assertIn("cancelar a inscrição", btn.toolTip())
        self.assertIs(btn.property("subscribed"), True)

        btn._set_hover(True)
        self.assertEqual(btn.text(), "Cancelar inscrição")
        self.assertIs(btn.property("cancelHint"), True)
        btn._set_hover(False)
        self.assertEqual(btn.text(), "Inscrito")
        self.assertIs(btn.property("cancelHint"), False)

    def test_otimista_busy_e_loading(self) -> None:
        btn = SubscribeButton(compact=True)
        btn.set_state(True, busy=True, channel="Canal X")
        self.assertFalse(btn.isEnabled())
        self.assertEqual(btn.text(), "Inscrevendo…")
        btn.set_state(False, busy=True, channel="Canal X")
        self.assertEqual(btn.text(), "Cancelando…")
        btn.set_state(False, loading=True)
        self.assertFalse(btn.isEnabled())
        self.assertEqual(btn.text(), "Carregando…")
        btn.set_state(False, enabled=False)
        self.assertFalse(btn.isEnabled())
        self.assertEqual(btn.text(), "Inscrever-se")

    def test_deslogado(self) -> None:
        btn = SubscribeButton()
        btn.set_state(False, logged=False, channel="Canal X")
        self.assertIn("Entre na sua conta", btn.toolTip())
        self.assertIn("login", btn.accessibleName())

    def test_largura_estavel_entre_rotulos(self) -> None:
        btn = SubscribeButton()
        btn.set_state(False)
        w0 = btn.minimumWidth()
        btn.set_state(True)
        btn._set_hover(True)
        self.assertEqual(btn.minimumWidth(), w0)
        # o maior nome cabe inteiro, então o layout não pula
        self.assertGreaterEqual(btn.minimumWidth(), tile_text_width(["Cancelar inscrição"]))


if __name__ == "__main__":
    unittest.main()
