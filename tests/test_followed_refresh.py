"""Testes da lista de seguidos: confirmação do Seguir pelo navegador e renovação automática."""

import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from liveview import api, workspace_base, workspace_kick, workspace_twitch
from liveview.platforms.kick import KickAdapter
from liveview.platforms import twitch, youtube
from liveview.platforms.twitch import TwitchAdapter, TwitchClient

_APP = QApplication.instance() or QApplication([])


class _StubLoader(QObject):
    loaded = Signal(str, object)

    def get(self, _url):
        return None


def _run_now(fn, on_done=None, on_error=None, **_k):
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001
        if on_error:
            on_error(str(exc), "")
    else:
        if on_done:
            on_done(result)


class FollowInBrowserTests(unittest.TestCase):
    CASES = ((workspace_kick, "KickWorkspace", KickAdapter, "_channel_slug"),
             (workspace_twitch, "TwitchWorkspace", TwitchAdapter, "_channel_login"))

    def _check(self, module, cls, adapter_cls, key) -> None:
        adapter = adapter_cls()
        adapter.get_followed = lambda: list(self.followed)
        adapter.is_following = lambda _channel: self.answer
        self.followed, self.answer = [], False
        with mock.patch.object(module, "run_async", _run_now), \
                mock.patch.object(workspace_base, "run_async", _run_now), \
                mock.patch.object(workspace_base.QDesktopServices, "openUrl", return_value=True):
            ws = getattr(module, cls)(adapter, _StubLoader())
            ws.account = {"username": "eu"}
            setattr(ws, key, "xqc")
            changed: list[int] = []
            ws.followedChanged.connect(lambda: changed.append(1))
            ws.follow_in_browser("https://exemplo/xqc", "xqc", True)
            self.assertTrue(ws._follow_timer.isActive())
            ws._check_pending_follow()              # ainda não clicou em Seguir
            self.assertIsNotNone(ws._pending_follow)
            self.assertFalse(changed)
            self.answer = True
            self.followed = [{"slug": "xqc", "login": "xqc", "username": "xqc"}]
            ws._check_pending_follow()              # sem precisar de um novo foco na janela
            self.assertIsNone(ws._pending_follow)
            self.assertFalse(ws._follow_timer.isActive())
            self.assertTrue(ws._channel_following)
            self.assertTrue(changed)
            self.assertEqual(len(ws._following_rows), 1)

            # sem resposta direta, a lista decide
            self.answer, self.followed = None, []
            ws.follow_in_browser("https://exemplo/xqc", "xqc", False)
            ws._check_pending_follow()
            self.assertIsNone(ws._pending_follow)
            self.assertFalse(ws._channel_following)

            # reabrir a página Seguindo busca a lista de novo
            self.followed = [{"slug": "novo", "login": "novo", "username": "novo"}]
            ws.show_page("following")
            self.assertEqual(len(ws._following_rows), 1)
            ws.deleteLater()

    def test_kick(self) -> None:
        self._check(*self.CASES[0])

    def test_twitch(self) -> None:
        self._check(*self.CASES[1])


class IsFollowingTests(unittest.TestCase):
    def test_kick(self) -> None:
        client = api.KickAPI()
        for reply, expected in (({"is_following": True}, True), ({"is_following": False}, False), ({}, None)):
            client._call = lambda *_a, reply=reply, **_k: reply
            self.assertIs(client.is_following("xqc"), expected)

    def test_twitch(self) -> None:
        client = TwitchClient()
        for me, expected in (({"follower": {"followedAt": "x"}}, True), ({"follower": None}, False), (None, None)):
            client.gql = lambda *_a, me=me, **_k: {"data": {"user": {"id": "1", "self": me}}}
            self.assertIs(client.is_following("xqc"), expected)


def _no(login, vivo):
    return {"node": {"id": login, "login": login, "displayName": login,
                     "stream": {"viewersCount": 5, "game": None} if vivo else None}}


class TwitchFollowedTests(unittest.TestCase):
    """Quem segue mais de 100 canais via só os ao vivo dos 100 seguidos mais recentes."""

    def _cliente(self, *, live_falha=False, mais=True):
        client = TwitchClient()
        client.auth_token = "x"
        self.consultas = []

        def gql(query, _v=None, **_k):
            self.consultas.append(query)
            if "followedLiveUsers" in query:
                if live_falha:
                    raise twitch.TwitchAPIError("service error")
                campo = {"followedLiveUsers": {"edges": [_no("novo", True), _no("antigo", True), _no("meio", True)]}}
            elif "order: ASC" in query:
                campo = {"follows": {"edges": [_no("antigo", False), _no("antigo2", False)]}}
            else:
                campo = {"follows": {"edges": [_no("novo", True), _no("novo2", False)], "pageInfo": {"hasNextPage": mais}}}
            return {"data": {"currentUser": campo}}
        client.gql = gql
        return client

    def test_ao_vivo_fora_dos_100_aparece(self) -> None:
        client = self._cliente()
        lista = client.get_followed()
        self.assertEqual({c["login"] for c in lista if c["is_live"]}, {"novo", "antigo", "meio"})
        self.assertEqual({c["login"] for c in lista if not c["is_live"]}, {"novo2", "antigo2"})
        self.assertTrue(client.followed_truncated)

    def test_sem_a_lista_ao_vivo_a_principal_continua(self) -> None:
        client = self._cliente(live_falha=True, mais=False)
        self.assertEqual([c["login"] for c in client.get_followed()], ["novo", "novo2"])
        self.assertFalse(any("order: ASC" in q for q in self.consultas))


class YouTubeGuideTests(unittest.TestCase):
    def test_menu_lateral(self) -> None:
        def entrada(cid, vivo):
            return {"guideEntryRenderer": {
                "formattedTitle": {"simpleText": f"Canal {cid[-1]} "}, "badges": {"liveBroadcasting": vivo},
                "thumbnail": {"thumbnails": [{"url": "https://a/b"}]},
                "navigationEndpoint": {"browseEndpoint": {"browseId": cid, "canonicalBaseUrl": "/@c"}}}}
        client = youtube.YouTubeClient()
        client.innertube = lambda *_a, **_k: {"items": [
            entrada("UC1", True), entrada("UC2", False), {"guideEntryRenderer": {"navigationEndpoint": {"browseEndpoint": {"browseId": "UCmusica"}}}}]}
        client._assert_logged_in = lambda _d: None
        canais = {c["channel_id"]: c for c in client.subscribed_channels()}
        self.assertEqual({k: c["live"] for k, c in canais.items()}, {"UC1": True, "UC2": False})
        self.assertEqual((canais["UC1"]["channel"], canais["UC1"]["channel_ref"], canais["UC1"]["avatar"]), ("Canal 1", "@c", "https://a/b"))


if __name__ == "__main__":
    unittest.main()
