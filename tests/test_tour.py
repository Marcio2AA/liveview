"""Tour de boas-vindas: abre sozinho para quem é novo e respeita a escolha da pessoa."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from liveview import config
from liveview.nova.ponte import Ponte


class TourTests(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        troca = mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": pasta.name})
        troca.start()
        self.addCleanup(troca.stop)

    def ligado(self):
        return Ponte._tour_ligado(config.load_settings())

    def test_novo_usuario_ve_ate_desligar(self):
        self.assertTrue(self.ligado())
        config.save_settings({**config.load_settings(), "last_platform": "kick"})
        self.assertTrue(self.ligado())
        Ponte.m_tour(None, 0, False)
        self.assertFalse(self.ligado())
        Ponte.m_tour(None, 0, True)
        self.assertTrue(self.ligado())
        self.assertEqual(config.load_settings()["last_platform"], "kick")

    def test_quem_ja_usava_nao_e_interrompido(self):
        config.save_settings({"last_platform": "twitch"})
        self.assertFalse(self.ligado())


if __name__ == "__main__":
    unittest.main()
