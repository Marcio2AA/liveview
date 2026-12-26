"""O vídeo X11 acompanha a escala da tela (sem encolher até sumir)."""

from __future__ import annotations

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from liveview import video


def qt_round(value: float) -> int:
    return int(value + 0.5)


class NativeRectTests(unittest.TestCase):
    def test_escala_100_nao_muda_nada(self) -> None:
        self.assertEqual(video.to_native_rect(260, 56, 865, 798, 1.0), (260, 56, 865, 798))

    def test_escala_115_vira_pixels_fisicos(self) -> None:
        # valores medidos no X11 com Xft.dpi 110 (WildOS, monitor em 115%)
        self.assertEqual(video.to_native_rect(260, 56, 865, 798, 110 / 96), (298, 64, 991, 914))

    def test_posicao_negativa(self) -> None:
        self.assertEqual(video.to_native_rect(-3, -1, 10, 10, 1.5), (-5, -2, 15, 15))

    def test_ida_e_volta_estavel_em_qualquer_escala(self) -> None:
        """O Qt lê o tamanho nativo de volta e divide pela escala: tem de dar a mesma medida."""
        for pct in range(100, 401, 5):
            ratio = pct / 100
            for size in range(1, 2600, 7):
                native = video.to_native_rect(0, 0, size, size, ratio)[2]
                self.assertEqual(qt_round(native / ratio), size, f"{pct}% tamanho {size}")


class SyncTests(unittest.TestCase):
    def test_sync_manda_pixels_fisicos_ao_x11(self) -> None:
        surface = mock.Mock()
        surface.isVisible.return_value = True
        surface.window.return_value.isMinimized.return_value = False
        surface.winId.return_value = 42
        surface._local_origin.return_value = (260, 56)
        surface.width.return_value = 800
        surface.height.return_value = 600
        surface.devicePixelRatioF.return_value = 1.25
        with mock.patch.object(video, "_x11_move_window_local") as move, \
                mock.patch.object(video, "_x11_sync_mpv_children") as children:
            video.X11VideoSurface.sync_native_children(surface)
        move.assert_called_once_with(42, 325, 70, 1000, 750)
        children.assert_called_once_with(42, 1000, 750)


if __name__ == "__main__":
    unittest.main()
