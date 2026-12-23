import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.buttons import label_width
from liveview.subscribe import SubscribeButton


_APP = QApplication.instance() or QApplication([])


class SubscribeButtonTests(unittest.TestCase):
    def test_estado_inicial(self) -> None:
        btn = SubscribeButton()
        btn.set_subscription(False, logged=True, channel="Canal X")
        self.assertFalse(btn.isChecked())
        self.assertTrue(btn.isEnabled())
        self.assertEqual(btn.text(), "Inscrever-se")
        self.assertFalse(btn.icon().isNull())
        self.assertIn("Canal X", btn.toolTip())
        self.assertIn("Inscrever-se", btn.accessibleName())

    def test_inscrito_e_dica_de_cancelar_no_hover(self) -> None:
        btn = SubscribeButton()
        btn.set_subscription(True, logged=True, channel="Canal X")
        self.assertTrue(btn.isChecked())
        self.assertEqual(btn.text(), "Inscrito")
        self.assertIn("cancelar a inscrição", btn.toolTip())
        self.assertIs(btn.property("active"), True)

        btn._set_hover(True)
        self.assertEqual(btn.text(), "Cancelar")
        self.assertEqual(btn.property("kind"), "danger")
        btn._set_hover(False)
        self.assertEqual(btn.text(), "Inscrito")
        self.assertEqual(btn.property("kind"), "")

    def test_otimista_busy_e_loading(self) -> None:
        btn = SubscribeButton()
        btn.set_subscription(True, busy=True, channel="Canal X")
        self.assertFalse(btn.isEnabled())
        self.assertEqual(btn.text(), "Inscrevendo…")
        btn.set_subscription(False, busy=True, channel="Canal X")
        self.assertEqual(btn.text(), "Cancelando…")
        btn.set_subscription(False, loading=True)
        self.assertFalse(btn.isEnabled())
        self.assertEqual(btn.text(), "Carregando…")
        btn.set_subscription(False, enabled=False)
        self.assertFalse(btn.isEnabled())
        self.assertEqual(btn.text(), "Inscrever-se")

    def test_deslogado(self) -> None:
        btn = SubscribeButton()
        btn.set_subscription(False, logged=False, channel="Canal X")
        self.assertIn("Entre na sua conta", btn.toolTip())
        self.assertIn("login", btn.accessibleName())

    def test_largura_estavel_entre_rotulos(self) -> None:
        btn = SubscribeButton()
        btn.set_subscription(False)
        w0 = btn.minimumWidth()
        btn.set_subscription(True)
        btn._set_hover(True)
        self.assertEqual(btn.minimumWidth(), w0)
        # o maior nome cabe inteiro, então o layout não pula
        self.assertGreaterEqual(btn.minimumWidth(), label_width(["Inscrevendo…", "Cancelando…", "Inscrever-se"]))


if __name__ == "__main__":
    unittest.main()
