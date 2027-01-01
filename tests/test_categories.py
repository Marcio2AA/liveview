"""Testes das Categorias (Kick/Twitch): normalizadores e grade de categorias."""

import os
import unittest
from dataclasses import replace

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

    def test_categoria_vinda_da_busca(self) -> None:
        c = api.normalize_subcategory({
            "id": 3, "name": "Fortnite", "slug": "fortnite", "viewer_count": 5830,
            "thumbnail": {"src": "http://x/f.jpg"},
        })
        self.assertEqual((c["id"], c["viewers"], c["box_art"]), (3, 5830, "http://x/f.jpg"))


class KickPaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.api = api.KickAPI()
        self.calls: list[dict] = []

    def _reply(self, payload) -> None:
        def call(_method, _url, **kwargs):
            self.calls.append(kwargs.get("params") or {})
            return payload
        self.api._call = call

    def test_lives_enviam_filtros_e_devolvem_cursor(self) -> None:
        self._reply({"data": {
            "livestreams": [{"title": "oi", "viewer_count": 5, "tags": ["IRL"], "channel": {"id": 1, "slug": "a"}}],
            "pagination": {"next_cursor": "c2"}}})
        page = self.api.get_category_streams(15, cursor="c1", language="pt", sort="featured")
        self.assertEqual(page["cursor"], "c2")
        self.assertEqual(page["items"][0]["tags"], ["IRL"])
        self.assertEqual(self.calls[0], {
            "category_id": 15, "limit": 50, "sort": "featured", "language": "pt", "after": "c1"})

    def test_em_alta_continua_pelo_cursor(self) -> None:
        self._reply({"data": {"livestreams": [{"channel": {"id": 1, "slug": "a"}}], "pagination": {"next_cursor": "c2"}}})
        self.assertEqual(self.api.get_top_streams("pt", cursor="c1")["cursor"], "c2")
        self.assertEqual(self.calls[0], {"limit": 50, "sort": "featured", "language": "pt", "after": "c1"})

    def test_lives_ultima_pagina(self) -> None:
        self._reply({"data": {"livestreams": [], "pagination": {}}})
        self.assertEqual(self.api.get_category_streams(15), {"items": [], "cursor": ""})

    def test_categorias_param_quando_a_kick_repete_a_pagina(self) -> None:
        self._reply({"current_page": 20, "next_page_url": "x", "data": [{"name": "A", "slug": "a"}]})
        self.assertEqual(self.api.get_categories("20")["cursor"], "21")
        self.assertEqual(self.api.get_categories("21"), {"items": [], "cursor": ""})

    def test_seguir_barrado_pela_protecao(self) -> None:
        class Resp:
            status_code = 429
            headers = {"x-kpsdk-ct": "abc"}
        self.api._http = lambda *a, **k: Resp()
        with self.assertRaises(api.KickAPIError) as ctx:
            self.api.follow("xqc")
        self.assertTrue(ctx.exception.blocked)


class TwitchPaginationTests(unittest.TestCase):
    def setUp(self) -> None:
        from liveview.platforms.twitch import TwitchClient
        self.client = TwitchClient()

    def _page(self, more: bool) -> dict:
        return {"data": {"game": {"displayName": "IRL", "streams": {
            "pageInfo": {"hasNextPage": more},
            "edges": [{"cursor": "c2", "node": {
                "id": "1", "title": "oi", "viewersCount": 3, "freeformTags": [{"name": "Português"}],
                "broadcaster": {"id": "9", "login": "fulano"}}}]}}}}

    def test_lives_enviam_filtros_e_devolvem_cursor(self) -> None:
        sent: dict = {}
        self.client.gql = lambda _q, variables: (sent.update(variables), self._page(True))[1]
        page = self.client.category_streams("irl", cursor="c1", language="pt", sort="RECENT")
        self.assertEqual(page["cursor"], "c2")
        self.assertEqual(page["items"][0]["tags"], ["Português"])
        self.assertEqual(sent["after"], "c1")
        self.assertEqual(sent["options"], {"sort": "RECENT", "broadcasterLanguages": ["PT"]})

    def test_em_alta_continua_pelo_cursor(self) -> None:
        sent: dict = {}
        streams = self._page(True)["data"]["game"]["streams"]
        self.client.gql = lambda _q, variables: (sent.update(variables), {"data": {"streams": streams}})[1]
        page = self.client.top_streams(cursor="c1")
        self.assertEqual((page["cursor"], page["items"][0]["login"]), ("c2", "fulano"))
        self.assertEqual(sent, {"first": 30, "after": "c1"})            # a Twitch recusa mais de 30

    def test_sem_proxima_pagina(self) -> None:
        self.client.gql = lambda _q, _v: self._page(False)
        self.assertEqual(self.client.category_streams("irl")["cursor"], "")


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

    def test_anexar_preserva_cartoes(self) -> None:
        self.grid.set_items([{"name": "A", "slug": "a"}])
        first = self.grid._cards[0]
        self.grid.append_items([{"name": "B", "slug": "b"}])
        self.assertIs(self.grid._cards[0], first)
        self.assertEqual(len(self.grid._cards), 2)


class CardGridScrollTests(unittest.TestCase):
    def setUp(self) -> None:
        from liveview.cards import CardGrid
        self.grid = CardGrid(_StubLoader())
        self.grid.resize(1100, 700)
        self.grid.show()
        self.grid.set_items(self._items(0, 100))
        self._pump()

    def tearDown(self) -> None:
        self.grid.close()
        self._pump()  # sem isso a janela segue como a ativa e atrapalha outros testes
        self.grid.deleteLater()

    @staticmethod
    def _items(first: int, last: int) -> list[dict]:
        return [{"platform": "kick", "live": True, "channel_slug": f"c{i}", "title": str(i)}
                for i in range(first, last)]

    @staticmethod
    def _pump() -> None:
        for _ in range(5):
            _APP.processEvents()

    def test_cartoes_acompanham_a_rolagem(self) -> None:
        bar = self.grid.scroll.verticalScrollBar()
        for value in (0, bar.maximum() // 2, bar.maximum()):
            bar.setValue(value)
            self._pump()
            top, height = bar.value(), self.grid.scroll.viewport().height()
            visible = [c for c in self.grid._cards if c.y() < top + height and c.y() + c.height() > top]
            self.assertGreaterEqual(len(visible), 2 * self.grid._cols)
        self.assertIn(99, self.grid._built)

    def test_fim_da_rolagem_avisa_e_anexar_mantem_posicao(self) -> None:
        avisos: list[int] = []
        self.grid.nearEnd.connect(lambda: avisos.append(1))
        bar = self.grid.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.assertTrue(avisos)
        before = bar.value()
        self.grid.append_items(self._items(100, 200))
        self._pump()
        self.assertEqual(bar.value(), before)
        self.assertGreater(bar.maximum(), before)
        self.assertFalse(self.grid.is_near_end())


class CategoriesPageTests(unittest.TestCase):
    """Fluxo da página com uma plataforma falsa e run_async síncrono."""

    def setUp(self) -> None:
        from liveview import category_page
        self.module = category_page
        self.requests: list[dict] = []
        self.fail = False
        self._run_async = category_page.run_async

        def run_now(fn, on_done=None, on_error=None, **_k):
            try:
                result = fn()
            except Exception as exc:  # noqa: BLE001
                on_error(str(exc), "")
            else:
                on_done(result)
        category_page.run_async = run_now
        self.page = category_page.CategoriesPage(category_page.CategorySource(
            platform_name="Teste", sorts=(("Mais", "desc"), ("Menos", "asc")),
            categories=lambda cursor: {"items": [{"name": "IRL", "slug": "irl", "id": 1}], "cursor": ""},
            search_categories=lambda q: [{"name": q, "slug": q}],
            streams=self._streams, to_item=lambda it: it), _StubLoader())
        self.page.resize(1100, 700)
        self.page.show()
        self.page.on_show()

    def tearDown(self) -> None:
        self.module.run_async = self._run_async
        self.page.close()
        self._pump()
        self.page.deleteLater()

    def _streams(self, _category, *, cursor, limit, language, sort) -> dict:
        if self.fail:
            raise RuntimeError("sem rede")
        self.requests.append({"cursor": cursor, "language": language, "sort": sort})
        start = int(cursor or 0)
        items = [{"platform": "kick", "live": True, "channel_slug": f"canal{i}", "channel": f"Canal{i}",
                  "title": "Ação" if i % 50 == 7 else "outra", "tags": []} for i in range(start, start + limit)]
        return {"items": items, "cursor": str(start + limit) if start + limit < 3000 else ""}

    def _pump(self) -> None:
        for _ in range(5):
            _APP.processEvents()

    def test_rolar_carrega_mais(self) -> None:
        self.page.open_category({"name": "IRL", "slug": "irl"})
        self._pump()
        before = len(self.page.live_grid.items())
        bar = self.page.live_grid.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._pump()
        after = self.page.live_grid.items()
        self.assertGreater(len(after), before)
        self.assertEqual(len({it["channel_slug"] for it in after}), len(after))

    def test_filtros_vao_para_a_plataforma(self) -> None:
        self.page.open_category({"name": "IRL", "slug": "irl"})
        self.page.language.setCurrentIndex(1)
        self.page.sort.setCurrentIndex(1)
        self.assertEqual(self.requests[-1], {"cursor": "", "language": "pt", "sort": "asc"})

    def test_busca_ignora_acentos_e_puxa_mais_paginas(self) -> None:
        self.page.open_category({"name": "IRL", "slug": "irl"})
        self.page.live_search.setText("acao")
        self.page._on_live_search()
        self._pump()
        found = self.page.live_grid.items()
        self.assertGreater(len(found), 4)
        self.assertTrue(all(it["title"] == "Ação" for it in found))

    def test_busca_sem_resultado_para_e_oferece_continuar(self) -> None:
        self.page.open_category({"name": "IRL", "slug": "irl"})
        self.requests.clear()
        self.page.live_search.setText("inexistente")
        self.page._on_live_search()
        self._pump()
        self.assertEqual(len(self.requests), self.module.SEARCH_PAGES)
        self.assertFalse(self.page.live_more.isHidden())
        self.page.live_more.click()
        self._pump()
        self.assertGreater(len(self.requests), self.module.SEARCH_PAGES)

    def test_erro_oferece_tentar_de_novo(self) -> None:
        self.fail = True
        self.page.open_category({"name": "IRL", "slug": "irl"})
        self.assertIn("sem rede", self.page.live_status.text())
        self.fail = False
        self.page.live_more.click()
        self.assertTrue(self.page.live_grid.items())

    def test_categorias_enchem_a_tela_sem_rolagem(self) -> None:
        pages: list[str] = []

        def categories(cursor: str) -> dict:
            pages.append(cursor)
            start = int(cursor or 0)
            return {"items": [{"name": str(i), "slug": str(i)} for i in range(start, start + 5)],
                    "cursor": str(start + 5)}
        self.page.source = replace(self.page.source, categories=categories)
        self.page.reload_categories()
        self._pump()
        self.assertGreater(len(pages), 1)
        self.assertLess(len(pages), 20)

    def test_busca_de_categoria(self) -> None:
        self.page.cat_search.setText("fort")
        self.page._on_category_search()
        self.assertEqual([c["slug"] for c in self.page.cat_grid.items()], ["fort"])


if __name__ == "__main__":
    unittest.main()
