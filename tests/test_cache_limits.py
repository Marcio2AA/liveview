"""Limites de memória: cache de rede do mpv por tela e cache de imagens decodificadas."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from liveview import libmpv_backend, player
from liveview.images import MAX_IMAGE_BYTES, ImageLoader


class MpvCacheTests(unittest.TestCase):
    def test_mpv_externo_recebe_os_limites(self) -> None:
        ctl = player.MpvController()
        with (mock.patch.object(ctl, "find_mpv", return_value="mpv"),
              mock.patch.dict(os.environ, {"DISPLAY": ":0"}),
              mock.patch.object(player.subprocess, "Popen", side_effect=OSError("teste")) as popen):
            with self.assertRaises(RuntimeError):
                ctl.start(1)
        self.addCleanup(ctl.shutdown)
        args = popen.call_args.args[0]
        self.assertIn("--demuxer-max-bytes=64MiB", args)
        self.assertIn("--demuxer-max-back-bytes=32MiB", args)

    def test_libmpv_recebe_os_limites(self) -> None:
        lib = mock.Mock()
        lib.mpv_create.return_value = 1
        lib.mpv_set_option_string.return_value = 0
        lib.mpv_initialize.return_value = -1  # para logo depois das opções
        lib.mpv_error_string.return_value = b"teste"
        ctl = libmpv_backend.LibMpvController()
        with mock.patch.object(libmpv_backend, "load_libmpv", return_value=lib):
            with self.assertRaises(RuntimeError):
                ctl.start(mock.Mock())
        opts = {c.args[1].decode(): c.args[2].decode() for c in lib.mpv_set_option_string.call_args_list}
        self.assertEqual({k: opts.get(k) for k in libmpv_backend.MPV_CACHE_OPTIONS}, libmpv_backend.MPV_CACHE_OPTIONS)


class ImageCacheTests(unittest.TestCase):
    def test_capas_respeitam_o_limite_e_a_descartada_volta_do_disco(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            loader = ImageLoader(disk_dir=tmp)
            self.addCleanup(loader.close)
            for i in range(120):
                img = QImage(720, 405, QImage.Format_RGB32)
                img.fill(i)
                with loader._lock:
                    loader._put_cache_locked(f"u{i}", img)
            self.assertLessEqual(loader._cache_bytes, MAX_IMAGE_BYTES)
            self.assertIn("u119", loader._cache)
            self.assertNotIn("u0", loader._cache)
            src = os.path.join(tmp, "x.png")
            img.save(src)
            with open(src, "rb") as fh:
                loader._disk_write("u0", fh.read())
            with mock.patch.object(loader._session, "get", side_effect=AssertionError("não deveria usar a rede")):
                self.assertEqual(loader._fetch_first("u0")[0].width(), 720)


if __name__ == "__main__":
    unittest.main()
