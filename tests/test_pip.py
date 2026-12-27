"""Picture-in-picture: o vídeo sai para a janela flutuante e volta sem trocar de player."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtWidgets import QApplication, QMainWindow

from liveview import multiview, pip, video
from liveview.multiview import MultiViewWidget
from liveview.pip import PipWindow, edges_at, height_for, initial_geometry, resized
from liveview.platforms.base import PlaybackPlan, StreamRequest

TELA = QRect(0, 0, 1920, 1080)


class GeometryTests(unittest.TestCase):
    def test_bordas(self) -> None:
        self.assertFalse(edges_at(QPoint(200, 100), 448, 252))
        self.assertEqual(edges_at(QPoint(2, 2), 448, 252), Qt.LeftEdge | Qt.TopEdge)
        self.assertEqual(edges_at(QPoint(447, 251), 448, 252), Qt.RightEdge | Qt.BottomEdge)

    def test_redimensiona_em_16_9_com_o_lado_oposto_parado(self) -> None:
        ini = QRect(500, 400, 480, 270)
        r = resized(ini, Qt.LeftEdge | Qt.TopEdge, QPoint(-160, 0), 1920)
        self.assertEqual((r.width(), r.height()), (640, 360))
        self.assertEqual((r.x() + r.width(), r.y() + r.height()), (980, 670))
        self.assertEqual(resized(ini, Qt.BottomEdge, QPoint(0, 90), 1920).size().toTuple(), (640, 360))
        self.assertEqual(resized(ini, Qt.RightEdge, QPoint(-9999, 0), 1920).width(), pip.MIN_WIDTH)
        self.assertEqual(resized(ini, Qt.RightEdge, QPoint(9999, 0), 1920).width(), 1920)

    def test_posicao_salva_so_vale_dentro_de_um_monitor(self) -> None:
        self.assertEqual(initial_geometry([10, 20, 480], [TELA], TELA), QRect(10, 20, 480, 270))
        for ruim in (None, [], ["a", 1, 2], [5000, 20, 480]):
            r = initial_geometry(ruim, [TELA], TELA)
            self.assertTrue(TELA.contains(r), ruim)
            self.assertGreater(r.x(), 960)


class OpacaTests(unittest.TestCase):
    def test_video_do_mpv_nao_deixa_a_janela_transparente(self) -> None:
        """O quadro vem com o byte de transparência zerado; no macOS isso deixava a PiP transparente e sem arrasto."""
        QApplication.instance() or QApplication([])
        dados = bytearray(b"\x10\x20\xc8\x00" * (64 * 36))
        quadro = QImage(dados, 64, 36, 64 * 4, QImage.Format_RGB32)

        class Player:
            def paint_current(self, painter, rect):
                painter.drawImage(rect, quadro)
                return True

        for sem_moldura in (False, True):
            tela = video.LibMpvVideoSurface()
            tela.setWindowFlag(Qt.FramelessWindowHint, sem_moldura)
            tela.resize(64, 36)
            tela.set_player(Player())
            destino = QImage(64, 36, QImage.Format_ARGB32_Premultiplied)
            destino.fill(0)
            tela.render(destino)
            ponto = destino.pixelColor(30, 18)
            if sem_moldura:
                self.assertEqual((ponto.red(), ponto.green(), ponto.blue(), ponto.alpha()), (0xC8, 0x20, 0x10, 255))
            else:
                self.assertEqual(ponto.alpha(), 0, "sem a correção o defeito precisa aparecer neste teste")


class _Backends:
    """Os mesmos cenários para a superfície X11 (Linux) e a libmpv (Windows/macOS)."""

    surface: type
    libmpv: bool

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": tmp.name}),
                  mock.patch.object(multiview, "VideoFrame", self.surface),
                  # offscreen não tem janelas X de verdade: os ids não valem no servidor X da sessão
                  mock.patch.object(video, "_x11_load", lambda: False),
                  mock.patch.object(pip, "use_libmpv_backend", lambda: self.libmpv)):
            p.start()
            self.addCleanup(p.stop)
        self.win = QMainWindow()
        self.mv = MultiViewWidget(None)
        self.win.setCentralWidget(self.mv)
        self.win.resize(1000, 620)
        self.win.show()
        self.addCleanup(self.win.close)
        self.addCleanup(self._limpa)
        self.addCleanup(self.mv.shutdown)
        for i in (0, 1):
            self._ocupa(i)
        self.mv.select_slot(0)

    def _limpa(self) -> None:
        # sem laço de eventos o deleteLater fica pendente, e o offscreen cai ao sair com janelas vivas
        self.app.processEvents()
        self.app.sendPostedEvents(None, QEvent.DeferredDelete)

    def _ocupa(self, i: int) -> None:
        s = self.mv.slots[i]
        s.request = StreamRequest(platform="twitch", kind="live", channel_slug=f"canal{i}")
        s.plan = PlaybackPlan(url="x", title=f"Live {i}", is_live=True)
        s.occupied = True
        s.status = "playing"
        s._show_video()

    def _mouse(self, kind, pos: QPoint, glob: QPoint, buttons=Qt.LeftButton) -> None:
        frame = self.mv.slots[0].video_frame
        botao = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        QApplication.sendEvent(frame, QMouseEvent(kind, QPointF(pos), QPointF(glob), botao, buttons, Qt.NoModifier))

    def test_vai_e_volta_com_a_mesma_superficie_e_player(self) -> None:
        s = self.mv.slots[0]
        frame, player = s.video_frame, s.player
        antes = frame.prepare_for_player()
        self.mv.toggle_pip()
        w = self.mv._pip
        self.assertIsInstance(w, PipWindow)
        self.assertIs(frame.window(), w)
        self.assertTrue(w.windowFlags() & Qt.WindowStaysOnTopHint)
        self.assertNotEqual(w.windowType(), Qt.Tool)
        self.app.processEvents()
        self.assertEqual(frame.size(), w.size())
        self.mv.sync_native_video()  # o relayout do app não pode mexer no vídeo destacado
        self.assertEqual(frame.size(), w.size())
        self.mv.toggle_pip()
        self.assertIs(frame.window(), self.win)
        self.assertIs(s.player, player)
        self.assertEqual(frame.prepare_for_player(), antes)
        self.assertFalse(s.pip_page.isVisible())

    def test_fechar_a_tela_fecha_a_janela(self) -> None:
        for fecha in (lambda: self.mv.close_slot(0), lambda: self.mv.end_live_slot(0),
                      self.mv.close_all, self.mv.shutdown):
            self._ocupa(0)
            self.mv.select_slot(0)
            self.mv.toggle_pip()
            w = self.mv._pip
            fecha()
            self.assertFalse(self.mv.pip_active())
            self.assertFalse(w.isVisible())
            self.assertIs(self.mv.slots[0].video_frame.window(), self.win)

    def test_fechar_pelo_sistema_devolve_o_video(self) -> None:
        voltou = []
        self.mv.pipReturned.connect(lambda: voltou.append(1))
        self.mv.toggle_pip()
        self.mv._pip.close()
        self.app.processEvents()
        self.assertFalse(self.mv.pip_active())
        self.assertEqual(voltou, [1])
        self.assertTrue(self.mv.slots[0].occupied)

    def test_arrastar_redimensionar_e_clique_duplo(self) -> None:
        self.mv.toggle_pip()
        w = self.mv._pip
        w.setGeometry(100, 100, 480, 270)
        self._mouse(QEvent.MouseButtonPress, QPoint(200, 100), QPoint(300, 200))
        self._mouse(QEvent.MouseMove, QPoint(200, 100), QPoint(350, 240))
        self._mouse(QEvent.MouseButtonRelease, QPoint(200, 100), QPoint(350, 240), Qt.NoButton)
        self.assertEqual(w.geometry(), QRect(150, 140, 480, 270))
        self.assertTrue(w.bar.isVisible())
        self._mouse(QEvent.MouseButtonPress, QPoint(478, 268), QPoint(628, 408))
        self._mouse(QEvent.MouseMove, QPoint(478, 268), QPoint(788, 408))
        self._mouse(QEvent.MouseButtonRelease, QPoint(478, 268), QPoint(788, 408), Qt.NoButton)
        self.assertEqual(w.geometry(), QRect(150, 140, 640, height_for(640)))
        cheia = []
        self.mv.fullscreenRequested.connect(lambda: cheia.append(1))
        self._mouse(QEvent.MouseButtonDblClick, QPoint(200, 100), QPoint(350, 240))
        self.assertFalse(self.mv.pip_active())
        self.assertEqual(cheia, [])
        self.mv.toggle_pip()  # reabre onde estava
        self.assertEqual(self.mv._pip.geometry().getRect(), (150, 140, 640, 360))

    def test_som_da_pip_no_multiview(self) -> None:
        self.mv.toggle_pip()
        self.mv.select_slot(1)
        self.mv._pip.muteRequested.emit()
        self.assertEqual(self.mv.selected, 0)
        self.assertFalse(self.mv._muted)

    def test_superficie_recriada_religa_o_player(self) -> None:
        s = self.mv.slots[0]
        s._started = True
        with mock.patch.object(s.video_frame, "prepare_for_player", side_effect=[1, 2]), \
                mock.patch.object(self.mv, "reload_slot") as reload_slot:
            self.mv._move_surface(s, lambda: None)
        s._started = False
        reload_slot.assert_called_once()


class LibMpvPipTests(_Backends, unittest.TestCase):
    surface = video.LibMpvVideoSurface
    libmpv = True


@unittest.skipUnless(video.IS_LINUX, "janela nativa X11 só existe no Linux")
class X11PipTests(_Backends, unittest.TestCase):
    surface = video.X11VideoSurface
    libmpv = False

    def test_volta_sem_tornar_nativos_os_paineis_do_app(self) -> None:
        # Regressão: a pilha voltava como janela nativa, arrastava os pais junto e o vídeo era
        # posicionado fora da tela (tela preta, só com som).
        s = self.mv.slots[0]
        self.mv.move(260, 56)  # como no app, com barra lateral e barra superior
        origem = s.video_frame._local_origin()
        self.assertNotEqual(origem, (0, 0))
        for _ in range(3):
            self.mv.toggle_pip()
            self.mv._pip._reveal_bar()
            self.app.processEvents()
            self.assertEqual(s.video_frame._local_origin(), (0, 0))
            self.mv.toggle_pip()
            self.mv.move(260, 56)
            self.assertIs(s.video_frame.nativeParentWidget(), self.win)
            for w in (s.stack, s, self.mv.video_area, self.mv):
                self.assertFalse(w.internalWinId(), w)
            self.assertEqual(s.video_frame._local_origin(), origem)


if __name__ == "__main__":
    unittest.main()
