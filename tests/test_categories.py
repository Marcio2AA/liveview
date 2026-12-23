"""Testes das Categorias (Kick/Twitch): normalizadores e grade de categorias."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from liveview import api

_APP = QApplication.instance() or QApplication([])


class _StubLoader(QObject):
    loaded = Signal(str, object)

    def get(self, url):  # pragma: no cover - sem rede nos testes
        return None


class KickNormalizersTests(unittest.TestCase):
    def test_subcategoria_valida(self) -> None:
        c = api.normalize_subcategory({
            "name": "Just Chatting", "slug": "just-chatting", "viewers": 300000,
            "banner": {"url": "http://x/b.webp"}, "category": {"icon": "IRL"},
        })
        self.assertEqual(c["slug"], "just-chatting")
        self.assertEqual(c["name"], "Just Chatting")
        self.assertEqual(c["viewers"], 300000)
        self.assertEqual(c["box_art"], "http://x/b.webp")

    def test_subcategoria_sem_slug_descartada(self) -> None:
        self.assertIsNone(api.normalize_subcategory({"name": "X"}))
        self.assertIsNone(api.normalize_subcategory("nao-dict"))

    def test_stream_de_categoria(self) -> None:
        n = api.normalize_category_livestream({
            "session_title": "oi", "viewers": 62519,
            "thumbnail": {"src": "http://x/t.jpg"}, "language": "Spanish",
            "channel": {"id": 669746, "slug": "westcol",
                        "user": {"username": "Westcol", "profilepic": "http://x/p.webp"}},
            "categories": [{"name": "IRL", "slug": "irl"}],
        })
        self.assertEqual(n["slug"], "westcol")
        self.assertEqual(n["username"], "Westcol")
        self.assertEqual(n["title"], "oi")
        self.assertEqual(n["category"], "IRL")
        self.assertEqual(n["viewers"], 62519)
        self.assertEqual(n["thumbnail"], "http://x/t.jpg")
        self.assertTrue(n["is_live"])

    def test_stream_thumbnail_fallback_por_id(self) -> None:
        n = api.normalize_category_livestream({
            "session_title": "t", "channel": {"id": 42, "slug": "ch", "user": {"username": "Ch"}},
        })
        self.assertIn("/channels/42/thumbnail", n["thumbnail"])

    def test_stream_sem_canal_descartado(self) -> None:
        self.assertIsNone(api.normalize_category_livestream({"session_title": "x"}))
        self.assertIsNone(api.normalize_category_livestream(None))


class CategoryGridTests(unittest.TestCase):
    def setUp(self) -> None:
        from liveview.cards import CategoryGrid
        self.loader = _StubLoader()
        self.grid = CategoryGrid(self.loader)
        self.grid.resize(900, 600)

    def tearDown(self) -> None:
        self.grid.deleteLater()

    def test_set_items_constroi_cartoes(self) -> None:
        self.grid.set_items([
            {"name": "Just Chatting", "slug": "just-chatting", "viewers": 300000, "box_art": "http://x/b.webp"},
            {"name": "GTA", "slug": "gta", "viewers": 100, "box_art": ""},
        ])
        self.assertEqual(len(self.grid._cards), 2)
        self.assertGreater(self.grid._cols, 0)
        self.assertEqual(len(self.grid.items()), 2)

    def test_clique_emite_categoria(self) -> None:
        recebido: dict = {}
        self.grid.categoryClicked.connect(lambda d: recebido.update(d))
        self.grid.set_items([{"name": "IRL", "slug": "irl", "viewers": 10, "box_art": ""}])
        self.grid._cards[0].clicked.emit()
        self.assertEqual(recebido.get("slug"), "irl")

    def test_estado_vazio(self) -> None:
        self.grid.set_items([], empty_text="Nada aqui.")
        self.assertEqual(self.grid._cards, [])
        self.assertIsNotNone(self.grid._empty_label)


if __name__ == "__main__":
    unittest.main()
