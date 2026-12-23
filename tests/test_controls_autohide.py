"""Testes do auto-hide da barra de controles inferior do multiview."""

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])


class _StubAdapter:
    def resolve(self, *a, **k):  # pragma: no cover - nunca chamado nos testes
        raise RuntimeError("sem rede nos testes")


class AutoHideTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get("LIVEVIEW_CONFIG_DIR")
        os.environ["LIVEVIEW_CONFIG_DIR"] = self._tmp.name
        from liveview.multiview import MultiViewWidget
        self.mv = MultiViewWidget(_StubAdapter())

    def tearDown(self) -> None:
        self.mv.deleteLater()
        if self._old is None:
            os.environ.pop("LIVEVIEW_CONFIG_DIR", None)
        else:
            os.environ["LIVEVIEW_CONFIG_DIR"] = self._old
        self._tmp.cleanup()

    def test_default_desligado_e_barra_visivel(self) -> None:
        self.assertFalse(self.mv.autohide_enabled())
        self.assertTrue(self.mv._bar_shown)
        self.assertFalse(self.mv._autohide_timer.isActive())

    def test_ativar_com_tela_ocupada_inicia_timer_e_oculta_ocioso(self) -> None:
        self.mv.resize(1000, 700)
        self.mv._empty = False
        self.mv.set_autohide(True)
        self.assertTrue(self.mv.autohide_enabled())
        self.assertTrue(self.mv._autohide_timer.isActive())
        self.assertTrue(self.mv._bar_shown)
        # Cursor fora da área por tempo suficiente → barra some.
        self.mv._last_cursor = None
        for _ in range(12):  # 12 × 250ms = 3s > 2500ms
            self.mv._autohide_step(QPoint(-100, -100))
        self.assertFalse(self.mv._bar_shown)
        # Cursor voltando ao rodapé → barra reaparece.
        self.mv._autohide_step(QPoint(500, 695))
        self.assertTrue(self.mv._bar_shown)

    def test_desativar_forca_barra_visivel(self) -> None:
        self.mv._empty = False
        self.mv.set_autohide(True)
        self.mv._set_bar_visible(False)
        self.mv.set_autohide(False)
        self.assertTrue(self.mv._bar_shown)
        self.assertFalse(self.mv._autohide_timer.isActive())

    def test_preferencia_persistida(self) -> None:
        from liveview import config
        self.mv.set_autohide(True)
        self.assertTrue(config.load_settings().get("controls_autohide"))
        self.mv.set_autohide(False)
        self.assertFalse(config.load_settings().get("controls_autohide"))

    def test_sem_telas_barra_fica_visivel(self) -> None:
        self.mv._empty = False
        self.mv.set_autohide(True)
        self.mv._set_bar_visible(False)
        # Ficar vazio deve reexibir a barra mesmo com auto-hide ligado.
        self.mv._empty = True
        self.mv._apply_autohide()
        self.assertTrue(self.mv._bar_shown)
        self.assertFalse(self.mv._autohide_timer.isActive())


if __name__ == "__main__":
    unittest.main()
