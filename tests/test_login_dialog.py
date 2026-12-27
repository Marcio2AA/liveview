"""Testes da janela de login: só fecha com um clique e só importa do navegador instalado."""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QPushButton

from liveview import auth
from liveview.platforms.base import LoginCandidate
from liveview.platforms.kick import KickLoginSpec
from liveview.platforms.twitch import TwitchLoginSpec
from liveview.platforms.youtube import YouTubeLoginSpec

_APP = QApplication.instance() or QApplication([])
SPECS = (KickLoginSpec, TwitchLoginSpec, YouTubeLoginSpec)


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


def _candidate(token: str, browser: str, last_used: int = 1) -> LoginCandidate:
    return LoginCandidate(key=token, label=browser, browser=browser, last_used=last_used,
                          credentials={"token": token})


class LoginDialogTests(unittest.TestCase):
    PROFILES = (("Firefox", ""), ("Dia", "Default"), ("Dia", "Profile 1"))
    unreadable = False

    def setUp(self) -> None:
        for name, value in (("run_async", _run_now), ("monitored_summary", lambda: [("Firefox", 1)]),
                            ("access_hints", lambda: set()), ("is_unreadable", lambda *_a: self.unreadable),
                            ("all_profiles", lambda: [SimpleNamespace(browser=b, profile=p) for b, p in self.PROFILES])):
            patcher = mock.patch.object(auth, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _open(self, spec_cls, candidates: list, accounts: dict):
        spec = spec_cls(None)
        spec.candidates = lambda: list(candidates)

        def expand(creds):
            name = accounts.get(creds.get("token"))
            return [(creds, {"username": name})] if name else []

        spec.expand = expand
        dialog = auth.LoginDialog(spec, loader=_StubLoader())
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        logins: list = []
        dialog.authenticated.connect(lambda pid, creds, acc: logins.append((pid, creds, acc)))
        dialog.show()
        return dialog, logins

    def _poll(self, dialog, times: int = 4) -> None:
        for _ in range(times):
            dialog._check_candidates()
            _APP.processEvents()

    def _rows(self, dialog) -> list:
        return [r for r in dialog.choice_host.findChildren(auth._ChoiceRow) if r.parent() is dialog.choice_host]

    def test_does_not_close_until_account_is_clicked(self) -> None:
        for spec_cls in SPECS:
            with self.subTest(spec_cls.platform):
                dialog, logins = self._open(spec_cls, [_candidate("a", "Firefox")], {"a": "marcio"})
                self._poll(dialog)
                self.assertTrue(dialog.isVisible())
                self.assertEqual(logins, [])
                rows = self._rows(dialog)
                self.assertEqual(len(rows), 1)
                rows[0].clicked.emit()
                self.assertFalse(dialog.isVisible())
                self.assertEqual(logins, [(spec_cls.platform, {"token": "a"}, {"username": "marcio"})])

    def test_lists_every_account_and_skips_expired(self) -> None:
        for spec_cls in SPECS:
            with self.subTest(spec_cls.platform):
                cands = [_candidate("velho", "Chrome", 9), _candidate("a", "Firefox", 5), _candidate("b", "Zen", 3)]
                dialog, logins = self._open(spec_cls, cands, {"a": "um", "b": "dois"})
                self._poll(dialog)
                self.assertEqual(len(self._rows(dialog)), 2)
                self.assertTrue(dialog.isVisible())
                self.assertEqual(logins, [])
                self.assertIn("2 contas", dialog.status.text())

    def test_new_session_of_same_account_replaces_the_old_one(self) -> None:
        cands = [_candidate("a", "Firefox", 1)]
        dialog, logins = self._open(KickLoginSpec, cands, {"a": "marcio", "novo": "marcio"})
        self._poll(dialog)
        cands[:] = [_candidate("novo", "Firefox", 2)]
        self._poll(dialog)
        rows = self._rows(dialog)
        self.assertEqual(len(rows), 1)
        rows[0].clicked.emit()
        self.assertEqual(logins[0][1], {"token": "novo"})

    def test_user_picks_the_browser(self) -> None:
        for spec_cls in SPECS:
            with self.subTest(spec_cls.platform):
                cands = [_candidate("a", "Firefox", 5), _candidate("b", "Dia", 3)]
                cands[1].profile = "Profile 1"
                dialog, logins = self._open(spec_cls, cands, {"a": "um", "b": "dois"})
                combo = dialog.browser_combo
                self.assertEqual([combo.itemText(i) for i in range(combo.count())],
                                 ["Todos os navegadores", "Dia · Default", "Dia · Profile 1", "Firefox"])
                self._poll(dialog)
                self.assertEqual(len(self._rows(dialog)), 2)
                combo.setCurrentIndex(2)
                self._poll(dialog)
                rows = self._rows(dialog)
                self.assertEqual(len(rows), 1)
                rows[0].clicked.emit()
                self.assertEqual(logins[0][2], {"username": "dois"})

    def test_picked_browser_without_session_explains_why(self) -> None:
        for unreadable, text in ((False, "Nenhuma sessão"), (True, "não deixou")):
            self.unreadable = unreadable
            dialog, _logins = self._open(YouTubeLoginSpec, [_candidate("a", "Firefox")], {"a": "um"})
            dialog.browser_combo.setCurrentIndex(1)
            self._poll(dialog)
            self.assertEqual(self._rows(dialog), [])
            self.assertIn(text, dialog.status.text())
            self.assertIn("Dia", dialog.status.text())

    def test_only_imports_from_installed_browser(self) -> None:
        for spec_cls in SPECS:
            with self.subTest(spec_cls.platform):
                dialog, _logins = self._open(spec_cls, [], {})
                self._poll(dialog)
                texts = " ".join(b.text() for b in dialog.findChildren(QPushButton)).lower()
                self.assertNotIn("integrado", texts)
                self.assertNotIn("colar", texts)
                self.assertIn("no navegador", texts)


if __name__ == "__main__":
    unittest.main()
