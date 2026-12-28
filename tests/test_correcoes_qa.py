"""Regressões achadas no teste completo da 0.8.33 (back-end)."""
import asyncio
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview import api, auth, chat_utils, config, images, player, polls, relatorio, updater, util
from liveview.nova import itens
from liveview.platforms import twitch, youtube
from liveview.platforms.base import LoginCandidate
from liveview.platforms.kick import KickAdapter, KickChatAdapter, KickLoginSpec
from liveview.platforms.twitch import TwitchAdapter, TwitchChatAdapter, TwitchClient
from liveview.platforms.youtube import YouTubeAdapter, YouTubeChatAdapter, YouTubeClient

_APP = QApplication.instance() or QApplication([])


class PastaPropria(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name)
        for nome in ("config_dir", "cache_dir", "_legacy_dir"):
            alvo = self.pasta / ("antiga" if nome == "_legacy_dir" else "")
            p = mock.patch.object(config, nome, lambda alvo=alvo: alvo)
            p.start()
            self.addCleanup(p.stop)


class SessaoTests(PastaPropria):
    def test_conferir_um_candidato_nao_mexe_na_sessao_atual(self):
        c = TwitchClient()
        c.set_auth("atual")
        usados = []

        def post(_url, headers, **_k):
            usados.append(headers["Authorization"])
            c.set_auth("escolhida")                  # a pessoa clicou enquanto a outra era conferida
            return SimpleNamespace(status_code=200, json=lambda: {"data": {"currentUser": {"login": "x"}}})
        c.session = SimpleNamespace(post=post)
        self.assertEqual(c.current_user(token="candidata")["username"], "x")
        self.assertEqual((usados, c.auth_token), (["OAuth candidata"], "escolhida"))

    def test_sair_durante_a_conferencia_nao_traz_a_conta_de_volta(self):
        for ad, chave, alvo in ((TwitchAdapter(), "auth_token", "client.current_user"), (KickAdapter(), "session_token", "api.get_me")):
            with self.subTest(ad.id):
                ad.apply_login({chave: "tok"}, {"username": "eu"})
                dono, metodo = alvo.split(".")

                def responde(*_a, ad=ad, **_k):
                    ad.logout()
                    return {"username": "eu"}
                setattr(getattr(ad, dono), metodo, responde)
                ad.validate_session()
                self.assertIsNone(ad.account)
                self.assertEqual(config.load_auth(ad.id), {})

    def test_youtube_sair_durante_a_conferencia(self):
        ad = YouTubeAdapter()
        ad.apply_login({"cookies": {"LOGIN_INFO": "a", "SAPISID": "b"}}, {"name": "Eu", "handle": "@eu"})
        ad._browser_cookie_groups = lambda: []

        def confere(*_a, **_k):
            ad.logout()
            return {"name": "Eu", "handle": "@eu"}
        ad._probe_account = confere
        ad.validate_session()
        self.assertEqual((ad.account, config.load_auth("youtube")), (None, {}))

    def test_403_de_pagina_publica_nao_e_sessao_vencida(self):
        c = api.KickAPI()
        c._http = lambda *_a, **_k: SimpleNamespace(status_code=403, json=lambda: {"message": "Forbidden"}, headers={})
        with self.assertRaises(api.KickAPIError) as e:
            c.get_channel("xqc")
        self.assertFalse(e.exception.auth_error)
        with self.assertRaises(api.KickAPIError) as e:
            c._call("GET", "x", auth=True)
        self.assertTrue(e.exception.auth_error)
        c._http = lambda *_a, **_k: SimpleNamespace(status_code=401, json=lambda: {}, headers={})
        self.assertIsNone(KickLoginSpec(c).validate({"session_token": "vencida"}))

    def test_contas_gravadas_ao_mesmo_tempo(self):
        for _ in range(20):
            config.clear_auth()
            ts = [threading.Thread(target=config.save_auth, args=(p, {"t": p})) for p in config.PLATFORMS]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(set(config.load_all_auth()), set(config.PLATFORMS))
        self.assertEqual([f.name for f in self.pasta.iterdir() if f.is_file()], ["auth.json"])

    def test_arquivo_de_contas_estragado_vira_copia(self):
        (self.pasta / "auth.json").write_text('{"kick": {"session_tok', encoding="utf-8")
        config.save_auth("twitch", {"auth_token": "x"})
        self.assertIn("session_tok", (self.pasta / "auth.json.corrompido").read_text(encoding="utf-8"))
        self.assertEqual(set(config.load_all_auth()), {"twitch"})

    def test_falha_em_um_candidato_nao_trava_os_outros(self):
        d = SimpleNamespace(_finished=False, _validating=False, _tried=set(), _processed=set(), _valid={}, _adiados={"ruim": 1},
                            _rebuild_choices=lambda: None, _validate=mock.Mock())
        ruim, bom = LoginCandidate(key="ruim", label="A"), LoginCandidate(key="bom", label="B")
        auth.LoginDialog._usa_candidatos(d, [ruim, bom])
        d._validate.assert_called_once_with(bom)


class ChatTests(PastaPropria):
    def _twitch(self):
        ad = TwitchChatAdapter(TwitchClient())
        ad._channel_login = "canal"
        self.msgs, self.apagadas = [], []
        ad.messageReceived.connect(lambda m: self.msgs.append(m["content"]))
        ad.messageDeleted.connect(self.apagadas.append)
        return ad, lambda linha: asyncio.run(ad._handle_line(None, linha, ad._gen, ""))

    def test_twitch_banido_some_e_texto_da_reinscricao_aparece(self):
        _ad, chega = self._twitch()
        chega("@id=m1;user-id=7 :spam!s@s PRIVMSG #canal :oi")
        chega("@id=m2;user-id=8 :bom!s@s PRIVMSG #canal :olá")
        chega("@target-user-id=7;ban-duration=600 :tmi.twitch.tv CLEARCHAT #canal :spam")
        self.assertEqual(self.apagadas, ["m1"])
        chega("@id=m3;user-id=9;login=fa;msg-id=resub;system-msg=fa\\sassinou :tmi.twitch.tv USERNOTICE #canal :adoro esta live")
        self.assertEqual(self.msgs[-1], "adoro esta live")

    def test_twitch_escapes(self):
        for cru, certo in (("a\\\\sb", "a\\sb"), ("a\\sb", "a b"), ("x\\:y", "x;y"), ("fim\\", "fim")):
            self.assertEqual(twitch._irc_unescape(cru), certo)

    def test_twitch_conexao_muda_e_refeita(self):
        ad, _ = self._twitch()
        enviados, estados = [], []
        ad.statusChanged.connect(lambda e, _d: estados.append(e))
        parar = threading.Event()

        class Mudo:
            async def send(self, t):
                enviados.append(t)

            async def recv(self):
                await asyncio.sleep(30)

            async def close(self):
                parar.set()

        async def conecta(*_a, **_k):
            return Mudo()
        with mock.patch("websockets.connect", conecta), mock.patch.object(twitch, "IRC_SILENCIO_S", 0.5), \
                mock.patch.object(twitch, "IRC_RESPOSTA_S", 1.0):
            asyncio.run(asyncio.wait_for(ad._run(ad._gen, parar, "", ""), 10))
        self.assertEqual(enviados.count("PING :liveview"), 1)

    def test_kick_banido_some(self):
        ad = KickChatAdapter(api.KickAPI())
        ad._channel, apagadas = {"id": 1}, []
        ad.messageDeleted.connect(apagadas.append)
        ad._on_publication("", "ChatMessageEvent", {"id": "a", "sender": {"id": 5}})
        ad._on_publication("", "ChatMessageEvent", {"id": "b", "sender": {"id": 6}})
        ad._on_publication("", "UserBannedEvent", {"user": {"id": 5, "username": "x"}})
        self.assertEqual(apagadas, ["a"])

    def test_youtube_guarda_o_autor(self):
        ad = YouTubeChatAdapter(YouTubeClient())
        ad._process_renderer(ad._gen, {"id": "1", "authorExternalChannelId": "UCx", "message": {"runs": [{"text": "oi"}]}}, [])
        self.assertEqual(ad._authors, {"1": "UCx"})

    def test_youtube_conferindo_o_envio_nao_vira_aviso(self):
        c = YouTubeClient()
        ad = YouTubeChatAdapter(c)
        ad.account, ad._video_id = {"name": "eu"}, "v"
        falhas, certas, chegou = [], [], []
        ad.sendFailed.connect(lambda r, m: falhas.append(r))
        ad.sendSucceeded.connect(lambda r, _m: certas.append(r))
        ad.messageReceived.connect(lambda m: chegou.append(m.get("echo_ref")))

        def na_hora(fn, on_done=None, on_error=None):
            on_done(fn())
        esperas = []
        with mock.patch.object(YouTubeClient, "logged_in", True), mock.patch.object(youtube, "run_async", na_hora), \
                mock.patch.object(c, "innertube", return_value={"actions": [{"runAttestationCommand": {}}]}), \
                mock.patch.object(youtube.QTimer, "singleShot", lambda _ms, fn: esperas.append(fn)):
            ad.send("oi", "r1")
            self.assertEqual((falhas, certas), ([], []))
            ad._process_renderer(ad._gen, {"id": "1", "message": {"runs": [{"text": "oi"}]}}, [])
            self.assertEqual((certas, chegou), (["r1"], ["r1"]))       # troca o "enviando…", sem duplicar
            esperas.pop()()
            self.assertEqual(falhas, [])
            ad.send("sumiu", "r2")
            esperas.pop()()
            self.assertEqual(falhas, ["r2"])                           # nunca apareceu: aí sim avisa

    def test_links_e_linhas(self):
        for texto, url in (("&lt;https://a.com/x&gt; ok", "https://a.com/x"), ("https://a.com/?a=1&amp;b=2", "https://a.com/?a=1&amp;b=2")):
            self.assertIn(f'href="{url}"', chat_utils._linkify(texto))
        self.assertEqual(chat_utils.split_message("um\ndois"), ["um dois"])
        self.assertEqual(chat_utils.split_message("um  a \n dois", manter_linhas=True), ["um a\ndois"])

    def test_votos_abreviados(self):
        for t, n in (("1.234 votos", 1234), ("1,2 mil votos", 1200), ("3 mi de votos", 3_000_000), ("1.5K votes", 1500), ("1 voto", 1), ("", 0)):
            self.assertEqual(polls._count_votes(t), n, t)


class RestoTests(PastaPropria):
    def test_seguidos_com_erro_parcial_da_twitch(self):
        c = TwitchClient()
        c.set_auth("x")
        no = {"node": {"login": "a", "stream": {"viewersCount": 1}}}
        resposta = {"errors": [{"message": "service timeout"}], "data": {"currentUser": {"id": "1", "follows": None, "followedLiveUsers": {"edges": [no]}}}}
        c.session = SimpleNamespace(post=lambda *_a, **_k: SimpleNamespace(status_code=200, json=lambda: resposta))
        self.assertEqual([x["login"] for x in c.get_followed()], ["a"])

    def test_recarregar_pede_link_novo(self):
        for ad in (KickAdapter(), TwitchAdapter()):
            ad._play_cache["live:x"] = {"master": "velho", "variants": [], "ts": time.monotonic()}
            ad.esquece_links()
            self.assertEqual(ad._play_cache, {})

    def test_imagem_que_falhou_volta_a_ser_pedida(self):
        loader = images.ImageLoader()
        self.addCleanup(loader.close)
        loader._submit = mock.Mock()
        loader._on_error("https://x/a")
        loader.get("https://x/a")
        loader._submit.assert_not_called()
        loader._failed["https://x/a"] -= images.FALHA_ESPERA_S
        loader.get("https://x/a")
        loader._submit.assert_called_once()

    def test_atualizacao_sem_lista_de_hashes_nao_instala(self):
        nova = SimpleNamespace(version="9.0.0", assets={"SHA256SUMS.txt": "https://x/s"})
        for r in (SimpleNamespace(status_code=500, text=""), SimpleNamespace(status_code=200, text="0" * 64 + "  outro.zip")):
            with mock.patch.object(updater.requests, "get", return_value=r), self.assertRaises(updater.UpdateError):
                updater._expected_sha256(nova, "pacote.zip")
        self.assertEqual(updater._expected_sha256(SimpleNamespace(version="9", assets={}), "pacote.zip"), "")

    def test_canal_de_11_letras_nao_e_video(self):
        self.assertEqual(itens.ler_abertura("trainwrecks"), ("canal", "kick", "trainwrecks"))
        self.assertEqual(itens.ler_abertura("dQw4w9WgXcQ"), ("video", "youtube", "dQw4w9WgXcQ"))

    def test_numeros(self):
        self.assertEqual([util.format_count(n) for n in (999, 999_949, 999_950, 1_000_000)], ["999", "999,9 mil", "1 mi", "1 mi"])

    def test_youtube_sem_rede_nao_grava_a_emergencia(self):
        c = YouTubeClient()
        c.session = mock.Mock()
        c.session.get.side_effect = OSError("sem rede")
        self.assertTrue(c.boot()["emergencia"])
        self.assertFalse(c._boot_file().exists())
        c._boot["ts"] -= 61
        c.boot()
        self.assertEqual(c.session.get.call_count, 2)
        c._boot_file().write_text(json.dumps({"key": "k", "visitor": "v", "ts": time.time()}), encoding="utf-8")
        self.assertIsNone(c._load_boot_cache())

    def test_relatorio_cookie_e_registro_antigo(self):
        with mock.patch.object(config, "load_all_auth", dict), mock.patch.object(relatorio, "_falhas", None):
            t = relatorio.limpa("Cookie: LOGIN_INFO=aaaa; SAPISID=bb; HSID=curto1\nresto \ud800")
            self.assertNotIn("curto1", t)
            self.assertIn("resto", t)
            (self.pasta / "relatorio.json").write_text('[{"erro": "velho"}]', encoding="utf-8")
            self.assertIn("velho", relatorio.texto())

    def test_links_da_linha_de_comando_e_da_busca(self):
        u = "123e4567-e89b-12d3-a456-426614174000"
        for t in (f"https://kick.com/xqc?video={u}", f"https://kick.com/xqc/videos/{u}"):
            self.assertEqual(itens.ler_link(t), ("video", "kick", f"xqc?video={u}"))
        self.assertIsNone(itens.ler_abertura("twitch:"))
        self.assertIsNone(itens.ler_abertura("https://exemplo.com/abc"))
        ad = mock.Mock(id="kick")
        ad.get_channel.side_effect = ad.get_channel_videos.side_effect = OSError()
        reg = itens.Registro()
        self.assertEqual(ad.get_channel.call_count, 0)
        c = itens.video_do_link(ad, reg, f"xqc?video={u}")
        self.assertEqual(KickAdapter().request_from_item(reg._itens[c["chave"]]).id, u)

    def test_apagar_registro_mantem_o_que_a_pessoa_escreveu(self):
        falha = [{"origem": "Player", "erro": "quebrou", "quando": "hoje", "versao": "1", "detalhe": "rastro"}]
        with mock.patch.object(relatorio, "_falhas", falha):
            antes = relatorio.texto()
        with mock.patch.object(relatorio, "_falhas", []):
            novo = relatorio.texto()
        depois = relatorio._sem_registro(antes.replace("### Sistema", "abri a live\n\n### Sistema") + "\nno fim\n", antes, novo)
        self.assertIn("abri a live", depois)
        self.assertIn("no fim", depois)
        self.assertNotIn("quebrou", depois)
        self.assertNotIn("rastro", depois)

    def test_vod_que_sumiu_da_kick(self):
        c = api.KickAPI()
        c._http = lambda *_a, **_k: SimpleNamespace(status_code=404, json=lambda: {"error": "NOT_FOUND"}, headers={}, text="")
        with self.assertRaisesRegex(api.KickAPIError, "mais disponível"):
            c.get_vod_playback("x")
        self.assertFalse(relatorio.registra_tela("t", "Este vídeo não está mais disponível na Kick."))


class TelasTests(PastaPropria):
    def setUp(self):
        super().setUp()
        from liveview.multiview import MultiViewWidget
        from liveview.platforms.base import PlaybackPlan, StreamRequest
        self.mv = MultiViewWidget(mock.Mock())
        self.addCleanup(self.mv.shutdown)
        self.pedidos = []
        self.mv._run_resolve = lambda i, *_a, **_k: self.pedidos.append(i)
        self.req = StreamRequest(platform="youtube", kind="video", id="a")
        self.mv.load_stream(self.req)
        self.s = self.mv.slots[0]
        self.plano = PlaybackPlan(url="x", is_live=False)
        self.s.plan = self.plano

    def test_clicar_de_novo_no_que_falhou_ou_terminou(self):
        self.s.status = "playing"
        self.mv.load_stream(self.req)
        self.assertEqual(self.pedidos, [0])
        for estado, abre in (("error", self.mv.load_stream), ("ended", self.mv.add_to_multiview)):
            self.s.status = estado
            self.assertEqual(abre(self.req), 0)
        self.assertEqual(self.pedidos, [0, 0, 0])

    def test_barra_de_tempo_depois_do_fim_volta_a_tocar(self):
        self.s._started, self.s.player = True, mock.Mock(duration=100.0, time_pos=100.0)
        self.s.status = "ended"
        self.mv.seek_slot(self.s, 40)
        self.assertEqual(self.s.status, "playing")
        self.s.player.seek.assert_called_once_with(40)
        self.s._started = False

    def test_pausado_continua_pausado(self):
        self.s._started, self.s.player = True, mock.Mock(paused=True)
        self.s.apply_plan(self.plano, initial=False)
        self.s.apply_plan(self.plano, initial=False)          # segunda troca antes de a primeira abrir
        self.s._on_file_loaded()
        self.s.player.set_pause.assert_called_with(True)
        self.s.player.paused = False
        self.s.apply_plan(self.plano, initial=False)
        self.s.player.paused = True                           # o próprio carregamento pausa
        self.s.apply_plan(self.plano, initial=False)
        self.s._on_file_loaded()
        self.s.player.set_pause.assert_called_with(False)
        self.s._started = False


if __name__ == "__main__":
    unittest.main()
