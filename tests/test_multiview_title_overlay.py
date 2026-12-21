import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from liveview.overlays import MultiviewTitleOverlay, MultiviewTitleOverlayManager


_APP = QApplication.instance() or QApplication([])


class _FakeSlot:
    def __init__(self, x: int, y: int, w: int, h: int, title: str, *, plan_title: str = "") -> None:
        self.occupied = True
        self._rect = QRect(x, y, w, h)
        self.request = SimpleNamespace(title=title, channel="Canal", channel_slug="canal")
        self.plan = SimpleNamespace(title=plan_title)
        self.visible = True

    def isVisible(self) -> bool:
        return self.visible

    def mapToGlobal(self, _pt: QPoint) -> QPoint:
        return self._rect.topLeft()

    def size(self) -> QSize:
        return self._rect.size()


class _FakeWindow:
    def __init__(self) -> None:
        self.visible = True
        self.minimized = False

    def isVisible(self) -> bool:
        return self.visible

    def isMinimized(self) -> bool:
        return self.minimized


class _FakeMV(QObject):
    slotClosed = Signal(int)
    emptyChanged = Signal(bool)
    loadStarted = Signal(int, object)

    def __init__(self, slots, *, count: int | None = None) -> None:
        super().__init__()
        self.slots = slots
        self._win = _FakeWindow()
        self.visible = True
        self.count = len(slots) if count is None else count

    def window(self):
        return self._win

    def isVisible(self) -> bool:
        return self.visible

    def stream_count(self) -> int:
        return self.count


class MultiviewTitleOverlayTests(unittest.TestCase):
    def test_scrim_no_topo_texto_a_esquerda_e_escala(self) -> None:
        ov = MultiviewTitleOverlay()
        self.assertTrue(ov.testAttribute(Qt.WA_TranslucentBackground))
        self.assertTrue(ov.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertTrue(bool(ov.windowFlags() & Qt.WindowTransparentForInput))
        ov.set_title("Título da live")
        ov.resize(600, MultiviewTitleOverlay.height_for_width(600))
        img = QImage(ov.size(), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        ov.render(img)
        # topo com scrim escuro translúcido, base totalmente transparente
        self.assertGreater(img.pixelColor(300, 0).alpha(), 140)
        self.assertLessEqual(img.pixelColor(300, ov.height() - 1).alpha(), 8)
        # texto fica à esquerda (área segura), não centralizado
        left_has_text = any(
            img.pixelColor(x, y).lightness() > 200
            for y in range(ov.height()) for x in range(150)
        )
        right_has_text = any(
            img.pixelColor(x, y).lightness() > 200
            for y in range(ov.height()) for x in range(400, 600)
        )
        self.assertTrue(left_has_text)
        self.assertFalse(right_has_text)
        # fonte cresce com a largura da tela e fica limitada a 11–18 px
        self.assertEqual(MultiviewTitleOverlay.font_px_for_width(320), 11)
        self.assertEqual(MultiviewTitleOverlay.font_px_for_width(600), 12)
        self.assertEqual(MultiviewTitleOverlay.font_px_for_width(940), 18)
        self.assertEqual(MultiviewTitleOverlay.font_px_for_width(1600), 18)
        self.assertGreaterEqual(MultiviewTitleOverlay.side_margin(400), 14)
        ov.hide()
        ov.deleteLater()

    def test_aparece_so_em_multiview_sob_o_mouse(self) -> None:
        s0 = _FakeSlot(0, 0, 400, 225, "Live A")
        s1 = _FakeSlot(403, 0, 400, 225, "Live B", plan_title="Título do plano")
        mv = _FakeMV([s0, s1])
        class _FakeController(QObject):
            pass

        controller = _FakeController()
        controller.mv = mv
        mgr = MultiviewTitleOverlayManager(controller)
        mgr._timer.stop()
        try:
            with mock.patch("liveview.overlays.QCursor.pos", return_value=QPoint(450, 20)):
                mgr.sync()
            self.assertTrue(mgr.overlay.isVisible())
            self.assertEqual(mgr.overlay.title(), "Título do plano")
            self.assertEqual(mgr.overlay.geometry(), QRect(403, 0, 400, MultiviewTitleOverlay.height_for_width(400)))

            with mock.patch("liveview.overlays.QCursor.pos", return_value=QPoint(50, 20)):
                mgr.sync()
            self.assertEqual(mgr.overlay.title(), "Live A")
            self.assertEqual(mgr.overlay.geometry().topLeft(), QPoint(0, 0))

            # fora das telas esconde
            with mock.patch("liveview.overlays.QCursor.pos", return_value=QPoint(900, 900)):
                mgr.sync()
            self.assertFalse(mgr.overlay.isVisible())

            # com uma tela só (não é multiview) não aparece
            mv.count = 1
            with mock.patch("liveview.overlays.QCursor.pos", return_value=QPoint(50, 20)):
                mgr.sync()
            self.assertFalse(mgr.overlay.isVisible())
        finally:
            mgr.shutdown()


if __name__ == "__main__":
    unittest.main()
