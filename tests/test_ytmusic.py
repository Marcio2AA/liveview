"""YouTube Music: leitura das respostas reais (aparadas, com a letra trocada) e o corpo dos pedidos. Sem rede."""

from __future__ import annotations

import json
import threading
import unittest
from pathlib import Path
from unittest import mock

from liveview.nova.itens import ler_abertura
from liveview.platforms import ytmusic as ym
from liveview.platforms.base import PlaybackPlan
from liveview.platforms.youtube import YouTubeAdapter, YouTubeAPIError, YouTubeClient

PASTA = Path(__file__).parent / "assets" / "ytmusic"


def le(nome: str) -> dict:
    return json.loads((PASTA / f"{nome}.json").read_text(encoding="utf-8"))


class LeituraTests(unittest.TestCase):
    def test_inicio(self):
        p = ym.pagina(le("home"))
        self.assertTrue(p["mais"])
        self.assertEqual(len(p["assuntos"]), 11)
        self.assertTrue(all(a["params"] for a in p["assuntos"]))
        self.assertEqual([s["forma"] for s in p["secoes"][:2]], ["colunas", "fila"])
        lista = p["secoes"][1]["itens"][0]
        self.assertEqual((lista["tipo"], lista["ref"][:2]), ("playlist", "VL"))
        self.assertTrue(lista["toca"])

    def test_todo_item_abre_ou_toca(self):
        for nome in ("home", "charts", "moods", "search", "s_songs", "artist", "album", "playlist", "podcast"):
            for s in ym.pagina(le(nome))["secoes"]:
                for i in s["itens"]:
                    with self.subTest(nome=nome, item=i["titulo"]):
                        self.assertTrue(i["titulo"])
                        self.assertTrue(i.get("id") or i.get("ref") or i.get("toca") or i.get("fora"))
                        self.assertTrue(not i.get("capa") or i["capa"].startswith("https://"))

    def test_paradas_tem_paises(self):
        p = ym.pagina(le("charts"))
        self.assertEqual(p["paises"]["atual"], "BR")
        self.assertGreater(len(p["paises"]["opcoes"]), 50)
        artista = p["secoes"][1]["itens"][0]
        self.assertEqual((artista["tipo"], artista["n"], artista["tendencia"]), ("artista", "1", "sobe"))

    def test_busca(self):
        p = ym.pagina(le("search"))
        self.assertEqual(p["secoes"][0]["forma"], "destaque")
        s = ym.pagina(le("s_songs"))["secoes"][0]
        self.assertTrue(s["continua"])
        f = s["itens"][0]
        self.assertEqual((f["titulo"], f["artista"], f["album"]["nome"], f["dur"]), ("Tempo Perdido", "Legião Urbana", "Dois (Remasterizado)", "5:03"))
        c = ym.continuacao(le("s2"))
        self.assertTrue(c["itens"] and c["mais"])

    def test_artista_album_playlist_podcast(self):
        a = ym.pagina(le("artist"))["cab"]
        self.assertEqual((a["tipo"], a["titulo"]), ("artista", "Legiao Urbana"))
        self.assertTrue(a["canal"] and a["aleatorio"] and a["radio"])
        d = ym.pagina(le("album"))
        self.assertTrue(d["cab"]["lista"].startswith("OLAK5uy_"))
        self.assertEqual([f["n"] for f in d["secoes"][0]["itens"]], ["1", "2"])
        p = ym.pagina(le("playlist"))
        self.assertTrue(p["cab"]["lista"].startswith("PL"))
        self.assertFalse(p["cab"].get("minha"))
        self.assertEqual(ym.pagina(le("podcast"))["secoes"][0]["itens"][0]["tipo"], "episodio")

    def test_biblioteca_sem_conta_explica(self):
        p = ym.pagina(le("lib"))
        self.assertFalse(p["secoes"])
        self.assertIn("login", p["aviso"])

    def test_biblioteca_com_conta_tem_duas_abas(self):
        def aba(sel, lista): return {"tabRenderer": {"selected": sel, "content": {"sectionListRenderer": lista}}}
        cartao = {"musicTwoRowItemRenderer": {"title": {"runs": [{"text": "Minha", "navigationEndpoint": {"browseEndpoint": {"browseId": "VLPLx"}}}]},
                                              "navigationEndpoint": {"browseEndpoint": {"browseId": "VLPLx"}}}}
        nova = {"musicTwoRowItemRenderer": {"title": {"runs": [{"text": "Nova playlist"}]}, "navigationEndpoint": {"createPlaylistEndpoint": {}}}}
        cheia = aba(True, {"contents": [{"gridRenderer": {"items": [nova, cartao]}}]})
        vazia = aba(False, {"continuations": [{"reloadContinuationData": {"continuation": "R"}}]})
        for abas in ([cheia, vazia], [vazia, cheia]):
            p = ym.pagina({"contents": {"singleColumnBrowseResultsRenderer": {"tabs": abas}}})
            self.assertEqual([i["ref"] for s in p["secoes"] for i in s["itens"]], ["VLPLx"])
            self.assertEqual(p["mais"], "")
        self.assertEqual(ym.pagina({"contents": {"singleColumnBrowseResultsRenderer": {"tabs": [vazia]}}})["mais"], "")      # recarregar não é continuar

    def test_mix_salvo_toca_em_vez_de_abrir(self):
        ponto = {"browseEndpoint": {"browseId": "VLRDEMabc"}}
        i = ym.itens_de([{"musicTwoRowItemRenderer": {"title": {"runs": [{"text": "Mix", "navigationEndpoint": ponto}]}, "navigationEndpoint": ponto}}])[0]
        self.assertEqual((i["tipo"], i["ref"], i["toca"]), ("mix", "", "RDEMabc"))

    def test_fila(self):
        f = ym.fila(le("next"))
        self.assertTrue(f["mais"] and f["abas"]["letra"] and f["abas"]["relacionados"])
        a = ym.fila(le("q_alb"))
        self.assertEqual((len(a["faixas"]), a["atual"]), (12, 3))
        self.assertTrue(a["radio"]["lista"].startswith("RDAMPL"))

    def test_letra(self):
        t = ym.letra_com_tempo(le("lyrics_t"))
        self.assertEqual(t["linhas"][1], [18.87, 22.85, "Verso 2"])
        self.assertEqual(ym.letra_simples(le("lyrics"))["texto"], "Verso 1\nVerso 2")
        self.assertIsNone(ym.letra_com_tempo({}))
        self.assertIsNone(ym.letra_simples({}))

    def test_sugestoes(self):
        s = ym.sugestoes(le("sugg"))
        self.assertIn("legião urbana", s["termos"])
        self.assertEqual([i["tipo"] for i in s["itens"][:2]], ["artista", "faixa"])

    def test_resposta_vazia_ou_estranha_nao_quebra(self):
        for d in ({}, {"contents": None}, {"contents": {"singleColumnBrowseResultsRenderer": {"tabs": []}}}, {"contents": []}):
            self.assertEqual(ym.pagina(d)["secoes"], [])
            self.assertEqual(ym.fila(d)["faixas"], [])
            self.assertEqual(ym.continuacao(d)["itens"], [])
            self.assertEqual(ym.sugestoes(d), {"termos": [], "itens": []})

    def test_links(self):
        self.assertEqual(ym.ler_link("https://music.youtube.com/watch?v=lYBUbBu4W08&si=x")["id"], "lYBUbBu4W08")
        self.assertEqual(ym.ler_link("https://music.youtube.com/playlist?list=PLabcdefghi")["ref"], "VLPLabcdefghi")
        self.assertEqual(ym.ler_link("music.youtube.com/browse/MPREb_x0Gs2")["ref"], "MPREb_x0Gs2")
        self.assertIsNone(ym.ler_link("https://www.youtube.com/watch?v=lYBUbBu4W08"))
        self.assertIsNone(ym.ler_link("legião urbana"))
        self.assertEqual(ler_abertura("https://music.youtube.com/watch?v=lYBUbBu4W08"), ("busca", "music", "https://music.youtube.com/watch?v=lYBUbBu4W08"))


class RemoverTests(unittest.TestCase):
    """O comando de remover e o alvo do Gostei, no formato que o YouTube Music manda numa conta conectada."""

    def linha(self, ponto, alvo="clipe000000"):
        return {"musicResponsiveListItemRenderer": {
            "flexColumns": [{"musicResponsiveListItemFlexColumnRenderer": {"text": {"runs": [{"text": "Música"}]}}}],
            "playlistItemData": {"videoId": "audio000000", "playlistSetVideoId": "S1"},
            "menu": {"menuRenderer": {
                "items": [{"menuServiceItemRenderer": {"icon": {"iconType": "REMOVE_FROM_PLAYLIST"}, "serviceEndpoint": ponto}}],
                "topLevelButtons": [{"likeButtonRenderer": {"target": {"videoId": alvo}, "likeStatus": "LIKE"}}]}}}}

    def test_musicas_que_gostei_remove_o_gostei_do_video_certo(self):
        i = ym.itens_de([self.linha({"likeEndpoint": {"status": "INDIFFERENT", "target": {"videoId": "clipe000000"}}})])[0]
        self.assertEqual((i["id"], i["gostei"], i["curte"], i["tirar"]), ("audio000000", "LIKE", "clipe000000", {"curte": "clipe000000"}))

    def test_playlist_da_conta_remove_pela_edicao(self):
        acao = {"action": "ACTION_REMOVE_VIDEO", "setVideoId": "S1", "removedVideoId": "audio000000"}
        i = ym.itens_de([self.linha({"playlistEditEndpoint": {"playlistId": "PLx", "actions": [acao]}})])[0]
        self.assertEqual(i["tirar"], {"lista": "PLx", "video": "audio000000", "svid": "S1"})

    def test_o_player_diz_onde_fica_o_gostei(self):
        r = ym.fila({"playerOverlays": {"x": {"actions": [{"likeButtonRenderer": {"target": {"videoId": "clipe000000"}, "likeStatus": "LIKE"}}]}}})
        self.assertEqual((r["gostei"], r["curte"]), ("LIKE", "clipe000000"))


class PedidosTests(unittest.TestCase):
    def cliente(self, logado=True, resposta=None):
        yt = YouTubeClient.__new__(YouTubeClient)
        yt.cookies, yt.authuser, yt.page_id, yt._auth_lock = {"LOGIN_INFO": "l", "SAPISID": "s"} if logado else {}, "0", "", threading.Lock()
        yt.on_cookies_changed = yt.on_auth_refresh = None
        c = ym.MusicClient(yt)
        c.innertube = mock.Mock(return_value=resposta if resposta is not None else {})
        c._assert_logged_in = lambda _d: None
        return yt, c

    def pedido(self, c):
        return c.innertube.call_args.args

    def test_a_conta_e_a_mesma_do_youtube(self):
        yt, c = self.cliente()
        self.assertTrue(c.logged_in)
        yt.cookies = {}
        self.assertFalse(c.logged_in)
        c.cookies = {"SAPISID": "novo"}
        self.assertEqual(yt.cookies, {"SAPISID": "novo"})
        self.assertNotEqual(c._boot_file(), yt._boot_file())

    def test_sem_conta_as_acoes_nao_saem(self):
        _yt, c = self.cliente(False)
        for faz in (lambda: c.avalia("like", video="a"), lambda: c.ficha("x"), lambda: c.inscreve("UC", True), lambda: c.cria_playlist("a"), lambda: c.apaga_playlist("VLPL"),
                    lambda: c.adiciona("PL", "v"), lambda: c.tira("PL", "v", "s"), lambda: c.move("PL", "a", "b"), lambda: c.biblioteca("playlists"), c.ouvidas, c.minhas_playlists):
            with self.assertRaises(YouTubeAPIError) as e:
                faz()
            self.assertTrue(e.exception.auth_error)
        c.innertube.assert_not_called()

    def test_avaliar_e_salvar(self):
        _yt, c = self.cliente()
        c.avalia("like", video="v")
        self.assertEqual(self.pedido(c), ("like/like", {"target": {"videoId": "v"}}))
        c.avalia("none", lista="VLPLx")
        self.assertEqual(self.pedido(c), ("like/removelike", {"target": {"playlistId": "PLx"}}))
        c.inscreve("UC1", False)
        self.assertEqual(self.pedido(c), ("subscription/unsubscribe", {"channelIds": ["UC1"]}))

    def test_ficha_recusada_vira_erro(self):
        _yt, c = self.cliente(resposta={"feedbackResponses": [{"isProcessed": False}]})
        with self.assertRaises(YouTubeAPIError):
            c.ficha("x")

    def test_playlists(self):
        _yt, c = self.cliente(resposta={"playlistId": "PLn", "status": "STATUS_SUCCEEDED"})
        self.assertEqual(c.cria_playlist(" Minha ", "d", "UNLISTED", ["a"]), "PLn")
        self.assertEqual(self.pedido(c), ("playlist/create", {"title": "Minha", "description": "d", "privacyStatus": "UNLISTED", "videoIds": ["a"]}))
        c.move("VLPLn", "s1", "s2")
        self.assertEqual(self.pedido(c)[1], {"playlistId": "PLn", "actions": [{"action": "ACTION_MOVE_VIDEO_BEFORE", "setVideoId": "s1", "movedSetVideoIdSuccessor": "s2"}]})
        c.tira("PLn", "v", "s")
        self.assertEqual(self.pedido(c)[1]["actions"][0]["setVideoId"], "s")
        for errado in (lambda: c.cria_playlist("  "), lambda: c.cria_playlist("a", privacidade="X"), lambda: c.edita_playlist("PLn", "", "", "PUBLIC")):
            self.assertRaises(ValueError, errado)
        c.innertube.return_value = {"status": "STATUS_FAILED"}
        self.assertRaises(YouTubeAPIError, lambda: c.adiciona("PLn", "v"))

    def test_playlist_da_conta_ganha_a_lista_do_endereco(self):
        d = le("playlist")
        ym._find_first(d, "musicResponsiveHeaderRenderer")["buttons"] = []
        _yt, c = self.cliente(True, d)
        self.assertEqual(c.navega("VLPLminha")["cab"]["lista"], "PLminha")

    def test_podcast_ganha_a_lista_do_endereco(self):
        _yt, c = self.cliente(False, le("podcast"))
        self.assertEqual(c.navega("MPSPPLabc")["cab"]["lista"], "PLabc")


class AudioTests(unittest.TestCase):
    def test_qualidade_do_audio(self):
        som = lambda i, cod, abr: {"format_id": i, "url": f"https://a/{i}", "protocol": "https", "vcodec": "none", "acodec": cod, "abr": abr}      # noqa: E731
        ad = mock.Mock()
        ad.resolve.return_value = PlaybackPlan(url="https://v", is_live=False, audio_url="https://a/251", selected_audio="und")
        ad._get_cached_playback.return_value = {"formats": [som("139", "mp4a.40.5", 48), som("249", "opus", 50), som("251", "opus", 105), {**som("18", "opus", 1), "vcodec": "avc1"}]}
        self.assertEqual(YouTubeAdapter.resolve_audio(ad, "v").url, "https://a/251")
        self.assertEqual(YouTubeAdapter.resolve_audio(ad, "v", "baixa").url, "https://a/249")
        ad._get_cached_playback.return_value = None
        self.assertEqual(YouTubeAdapter.resolve_audio(ad, "v", "baixa").url, "https://a/251")


if __name__ == "__main__":
    unittest.main()
