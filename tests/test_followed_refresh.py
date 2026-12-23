"""Testes da lista de seguidos: confirmação do Seguir pelo navegador e renovação automática."""

import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication

from liveview import api, mainwindow, workspace_base, workspace_kick, workspace_twitch
from liveview.platforms.kick import KickAdapter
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


class SidebarRefreshTests(unittest.TestCase):
    def _window(self, age: float, *, visible: bool = True, minimized: bool = False):
        calls: list = []
        win = SimpleNamespace(
            _platform="kick", isMinimized=lambda: minimized,
            sidebar=SimpleNamespace(isVisible=lambda: visible),
            _followed_state=lambda _pid: {"ts": time.time() - age},
            _load_followed=lambda pid, force: calls.append((pid, force)))
        win._refresh_followed = lambda max_age=0.0: mainwindow.MainWindow._refresh_followed(win, max_age)
        return win, calls

    def test_voltar_o_foco_renova_lista_velha(self) -> None:
        for age, expected in ((30, [("kick", True)]), (2, [])):
            win, calls = self._window(age)
            mainwindow.MainWindow._on_app_state(win, Qt.ApplicationActive)
            self.assertEqual(calls, expected)

    def test_janela_escondida_nao_consulta(self) -> None:
        for options in ({"visible": False}, {"minimized": True}):
            win, calls = self._window(100, **options)
            win._refresh_followed()
            self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
