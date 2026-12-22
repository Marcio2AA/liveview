"""Renovação de sessão do YouTube: cookies rotacionados e recuperação sem logout forçado."""

import json
import os
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from liveview.mainwindow import MainWindow
from liveview.platforms.youtube import (
    COOKIE_NAMES,
    YouTubeAdapter,
    YouTubeAPIError,
    YouTubeClient,
    _cookies_from_hits,
)


class FakeCookie:
    def __init__(self, name, value, expires=None):
        self.name = name
        self.value = value
        self.expires = expires

    def is_expired(self, now=None):
        return bool(self.expires and self.expires <= (now or time.time()))


class FakeResponse:
    def __init__(self, status=200, data=None, text="", cookies=None):
        self.status_code = status
        self._data = data if data is not None else {}
        self.text = text if text else json.dumps(self._data)
        self.cookies = cookies or []

    def json(self):
        return self._data


def _client(cookies=None):
    c = YouTubeClient()
    c.boot = lambda force=False: {"key": "k", "cv": "2.test", "visitor": "", "sts": 1, "ctx": {"client": {}}}
    c.set_auth(cookies or {"LOGIN_INFO": "login", "SAPISID": "sid", "__Secure-3PSIDTS": "old-ts"}, "0", "")
    return c


class CookieRotationTests(unittest.TestCase):
    def test_rotated_set_cookie_updates_jar_persists_and_next_request_uses_it(self) -> None:
        c = _client()
        saved = []
        c.on_cookies_changed = saved.append
        seen = []

        def post(url, headers, json, timeout):
            seen.append(dict(headers))
            if len(seen) == 1:
                return FakeResponse(200, {}, cookies=[FakeCookie("__Secure-3PSIDTS", "new-ts")])
            return FakeResponse(200, {"ok": True})

        c.session.post = post
        self.assertEqual(c.innertube("browse", {"browseId": "x"}, auth=True), {})
        self.assertEqual(c.cookies["__Secure-3PSIDTS"], "new-ts")
        self.assertTrue(saved and saved[-1]["__Secure-3PSIDTS"] == "new-ts")
        self.assertEqual(c.innertube("browse", {"browseId": "x"}, auth=True), {"ok": True})
        self.assertIn("__Secure-3PSIDTS=new-ts", seen[1]["Cookie"])

    def test_deleted_cookie_is_removed_from_jar(self) -> None:
        old = dict(cookies={"LOGIN_INFO": "login", "SAPISID": "sid", "SIDCC": "old"})
        c = _client(old)
        c.session.post = lambda *a, **k: FakeResponse(
            200, {}, cookies=[FakeCookie("SIDCC", "", expires=time.time() - 10)]
        )
        c.innertube("browse", {"browseId": "x"}, auth=True)
        self.assertNotIn("SIDCC", c.cookies)


class AuthRetryTests(unittest.TestCase):
    def test_401_refreshes_cookies_and_retries_once(self) -> None:
        c = _client()
        seen = []
        responses = [
            FakeResponse(401, {"error": {"status": "UNAUTHENTICATED"}}),
            FakeResponse(200, {"ok": 1}),
        ]

        def post(url, headers, json, timeout):
            seen.append(dict(headers))
            return responses.pop(0)

        def refresh() -> bool:
            c.cookies["__Secure-3PSIDTS"] = "fresh-ts"
            return True

        c.on_auth_refresh = refresh
        c.session.post = post
        self.assertEqual(c.innertube("browse", {"browseId": "x"}, auth=True), {"ok": 1})
        self.assertEqual(len(seen), 2)
        self.assertIn("__Secure-3PSIDTS=fresh-ts", seen[1]["Cookie"])

    def test_401_without_refresh_raises_auth_error_without_loop(self) -> None:
        c = _client()
        calls = []
        c.on_auth_refresh = lambda: False

        def post(url, headers, json, timeout):
            calls.append(1)
            return FakeResponse(401, {"error": {"status": "UNAUTHENTICATED"}})

        c.session.post = post
        with self.assertRaises(YouTubeAPIError) as ctx:
            c.innertube("browse", {"browseId": "x"}, auth=True)
        self.assertTrue(ctx.exception.auth_error)
        self.assertEqual(len(calls), 1)

    def test_logged_in_zero_response_refreshes_and_retries(self) -> None:
        c = _client()
        responses = [
            FakeResponse(200, {"responseContext": {"serviceTrackingParams": [
                {"params": [{"key": "logged_in", "value": "0"}]}],
            }}),
            FakeResponse(200, {"ok": 2}),
        ]

        def refresh() -> bool:
            c.cookies["__Secure-3PSIDTS"] = "fresh-ts"
            return True

        c.on_auth_refresh = refresh
        c.session.post = lambda *a, **k: responses.pop(0)
        self.assertEqual(c.innertube("browse", {"browseId": "x"}, auth=True), {"ok": 2})

    def test_403_permission_denied_does_not_drop_login(self) -> None:
        c = _client()
        calls = []
        body = {"error": {"code": 403, "message": "Forbidden", "status": "PERMISSION_DENIED"}}
        c.on_auth_refresh = lambda: True

        def post(url, headers, json, timeout):
            calls.append(1)
            return FakeResponse(403, body)

        c.session.post = post
        with self.assertRaises(YouTubeAPIError) as ctx:
            c.innertube("like/like", {"target": {"videoId": "v"}}, auth=True)
        self.assertFalse(ctx.exception.auth_error)
        self.assertEqual(ctx.exception.status, 403)
        self.assertEqual(len(calls), 1)
        self.assertTrue(c.logged_in)


class HitSelectionTests(unittest.TestCase):
    def test_newest_cookie_wins_between_hosts_and_tie_prefers_youtube(self) -> None:
        def hit(host, name, value, last_used):
            return SimpleNamespace(host=host, name=name, value=value, path="/",
                                   last_used=last_used, expires=0)

        hits = [
            hit(".youtube.com", "__Secure-3PSIDTS", "yt-old", 100),
            hit(".google.com", "__Secure-3PSIDTS", "google-new", 200),
            hit(".youtube.com", "SAPISID", "yt-sid", 50),
            hit(".google.com", "SAPISID", "google-sid", 50),
            hit(".youtube.com", "LOGIN_INFO", "login", 10),
        ]
        cookies = _cookies_from_hits(hits)
        self.assertEqual(cookies["__Secure-3PSIDTS"], "google-new")
        self.assertEqual(cookies["SAPISID"], "yt-sid")
        self.assertEqual(cookies["LOGIN_INFO"], "login")


def _saved_auth(**overrides):
    data = {
        "cookies": {"LOGIN_INFO": "login", "SAPISID": "sid", "__Secure-3PSIDTS": "saved-ts"},
        "authuser": "0", "page_id": "", "browser": "Zen", "profile": "Default",
        "username": "@me", "name": "Me", "handle": "@me", "email": "me@example.com",
    }
    data.update(overrides)
    return data


def _hits(host, name, value, last_used=100, browser="Zen", profile="Default"):
    return SimpleNamespace(host=host, name=name, value=value, path="/",
                           last_used=last_used, expires=0, browser=browser, profile=profile)


def _make_adapter(saved):
    with patch("liveview.platforms.youtube.config.load_auth", return_value=saved):
        a = YouTubeAdapter()
    a.client._boot = {"key": "k", "cv": "2.test", "visitor": "", "sts": 1, "ctx": {"client": {}}}
    return a


class AdapterRefreshTests(unittest.TestCase):
    def test_validate_session_prefers_fresh_browser_cookies(self) -> None:
        a = _make_adapter(_saved_auth())
        hits = [
            _hits(".youtube.com", "LOGIN_INFO", "login", 200),
            _hits(".youtube.com", "SAPISID", "sid", 200),
            _hits(".google.com", "__Secure-3PSIDTS", "fresh-ts", 300),
        ]
        seen = []

        def probe(cookies, authuser, page_id):
            seen.append(dict(cookies))
            if cookies.get("__Secure-3PSIDTS") == "fresh-ts":
                return {"name": "Me", "handle": "@me", "email": "me@example.com"}
            return None

        a._probe_account = probe
        saved_calls = []
        with patch("liveview.platforms.youtube.browsers.find_cookie_hits", return_value=hits), \
                patch("liveview.platforms.youtube.config.save_auth",
                      side_effect=lambda _p, d: saved_calls.append(d)):
            acc = a.validate_session()
        self.assertIsInstance(acc, dict)
        self.assertEqual(a.client.cookies["__Secure-3PSIDTS"], "fresh-ts")
        self.assertTrue(saved_calls and saved_calls[-1]["cookies"]["__Secure-3PSIDTS"] == "fresh-ts")
        self.assertEqual(seen[0]["__Secure-3PSIDTS"], "fresh-ts")

    def test_validate_session_falls_back_to_saved_snapshot_when_browser_is_stale(self) -> None:
        a = _make_adapter(_saved_auth())
        hits = [
            _hits(".youtube.com", "LOGIN_INFO", "login", 400),
            _hits(".youtube.com", "SAPISID", "sid", 400),
            _hits(".youtube.com", "__Secure-3PSIDTS", "browser-stale-ts", 400),
        ]
        saved_calls = []

        def probe(cookies, authuser, page_id):
            if cookies.get("__Secure-3PSIDTS") == "saved-ts":
                return {"name": "Me", "handle": "@me", "email": "me@example.com"}
            return None

        a._probe_account = probe
        with patch("liveview.platforms.youtube.browsers.find_cookie_hits", return_value=hits), \
                patch("liveview.platforms.youtube.config.save_auth",
                      side_effect=lambda _p, d: saved_calls.append(d)):
            acc = a.validate_session()
        self.assertIsInstance(acc, dict)
        self.assertEqual(a.client.cookies["__Secure-3PSIDTS"], "saved-ts")
        self.assertFalse(any(d["cookies"]["__Secure-3PSIDTS"] == "browser-stale-ts" for d in saved_calls))

    def test_validate_session_rejects_cookies_from_another_account(self) -> None:
        a = _make_adapter(_saved_auth())
        hits = [
            _hits(".youtube.com", "LOGIN_INFO", "login", 400),
            _hits(".youtube.com", "SAPISID", "sid", 400),
            _hits(".youtube.com", "__Secure-3PSIDTS", "other-ts", 400),
        ]
        a._probe_account = lambda *a, **k: {"name": "Outra", "handle": "@outra", "email": "outra@example.com"}
        with patch("liveview.platforms.youtube.browsers.find_cookie_hits", return_value=hits), \
                patch("liveview.platforms.youtube.config.save_auth"):
            self.assertIsNone(a.validate_session())
        self.assertEqual(a.client.cookies["__Secure-3PSIDTS"], "saved-ts")

    def test_validate_session_propagates_network_error(self) -> None:
        a = _make_adapter(_saved_auth())

        def probe(*_a, **_k):
            raise YouTubeAPIError("Falha de rede ao falar com o YouTube: timeout", status=None)

        a._probe_account = probe
        with patch("liveview.platforms.youtube.browsers.find_cookie_hits", return_value=[]):
            with self.assertRaises(YouTubeAPIError) as ctx:
                a.validate_session()
        self.assertIsNone(ctx.exception.status)

    def test_recover_session_refreshes_rotated_cookies_mid_session(self) -> None:
        a = _make_adapter(_saved_auth())
        hits = [
            _hits(".youtube.com", "LOGIN_INFO", "login", 100),
            _hits(".youtube.com", "SAPISID", "sid", 100),
            _hits(".google.com", "__Secure-3PSIDTS", "recovered-ts", 500),
        ]
        a._probe_account = lambda cookies, *_a: (
            {"name": "Me", "handle": "@me", "email": "me@example.com"}
            if cookies.get("__Secure-3PSIDTS") == "recovered-ts" else None
        )
        saved_calls = []
        with patch("liveview.platforms.youtube.browsers.find_cookie_hits", return_value=hits), \
                patch("liveview.platforms.youtube.config.save_auth",
                      side_effect=lambda _p, d: saved_calls.append(d)):
            self.assertTrue(a.recover_session())
        self.assertEqual(a.client.cookies["__Secure-3PSIDTS"], "recovered-ts")
        self.assertTrue(saved_calls and saved_calls[-1]["cookies"]["__Secure-3PSIDTS"] == "recovered-ts")
        self.assertTrue(callable(a.client.on_auth_refresh))


class MainWindowRecoveryTests(unittest.TestCase):
    class Dummy:
        def __init__(self, adapter):
            self.adapters = {"youtube": adapter}
            self._auth_recovering = set()
            self.applied = []
            self.toasts = []

        def _apply_account(self, platform):
            self.applied.append(platform)

        def show_toast(self, message):
            self.toasts.append(message)

    class FakeAdapter:
        name = "YouTube"

        def __init__(self, result=False, exc=None):
            self.account = {"name": "Me"}
            self.result = result
            self.exc = exc
            self.logged_out = False

        def recover_session(self):
            if self.exc is not None:
                raise self.exc
            return self.result

        def logout(self):
            self.logged_out = True
            self.account = None

    @staticmethod
    def _run_sync(fn, on_done=None, on_error=None, **_k):
        try:
            res = fn()
        except Exception as exc:  # noqa: BLE001
            if on_error is not None:
                on_error(str(exc), "")
        else:
            if on_done is not None:
                on_done(res)

    def test_successful_recovery_does_not_logout(self) -> None:
        adapter = self.FakeAdapter(result=True)
        dummy = self.Dummy(adapter)
        with patch("liveview.mainwindow.run_async", self._run_sync):
            MainWindow._on_auth_invalid(dummy, "youtube", "Sessão expirou")
        self.assertFalse(adapter.logged_out)
        self.assertEqual(dummy.applied, ["youtube"])
        self.assertFalse(any("expirou" in t for t in dummy.toasts))

    def test_failed_recovery_logs_out(self) -> None:
        adapter = self.FakeAdapter(result=False)
        dummy = self.Dummy(adapter)
        with patch("liveview.mainwindow.run_async", self._run_sync):
            MainWindow._on_auth_invalid(dummy, "youtube", "Sessão expirou")
        self.assertTrue(adapter.logged_out)
        self.assertTrue(any("expirou" in t for t in dummy.toasts))

    def test_network_error_during_recovery_keeps_session(self) -> None:
        adapter = self.FakeAdapter(exc=RuntimeError("timeout"))
        dummy = self.Dummy(adapter)
        with patch("liveview.mainwindow.run_async", self._run_sync):
            MainWindow._on_auth_invalid(dummy, "youtube", "Sessão expirou")
        self.assertFalse(adapter.logged_out)
        self.assertTrue(any("renovar" in t for t in dummy.toasts))


if __name__ == "__main__":
    unittest.main()
