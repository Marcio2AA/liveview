"""Testes unitários rápidos e multiplataforma (sem rede e sem janela real)."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path


class PlatformSupportTests(unittest.TestCase):
    def test_config_and_cache_overrides(self) -> None:
        from liveview import config, platform_support as ps

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "cfg"
            cache = Path(tmp) / "cache"
            old_cfg = os.environ.get("LIVEVIEW_CONFIG_DIR")
            old_cache = os.environ.get("LIVEVIEW_CACHE_DIR")
            os.environ["LIVEVIEW_CONFIG_DIR"] = str(cfg)
            os.environ["LIVEVIEW_CACHE_DIR"] = str(cache)
            try:
                self.assertEqual(ps.config_dir(), cfg)
                self.assertEqual(ps.cache_dir(), cache)
                self.assertTrue(cfg.is_dir())
                self.assertTrue(cache.is_dir())
                self.assertEqual(config.config_dir(), cfg)
                self.assertEqual(config.cache_dir(), cache)
            finally:
                if old_cfg is None:
                    os.environ.pop("LIVEVIEW_CONFIG_DIR", None)
                else:
                    os.environ["LIVEVIEW_CONFIG_DIR"] = old_cfg
                if old_cache is None:
                    os.environ.pop("LIVEVIEW_CACHE_DIR", None)
                else:
                    os.environ["LIVEVIEW_CACHE_DIR"] = old_cache

    def test_bundle_dirs_contains_executable_parent(self) -> None:
        from liveview import platform_support as ps

        dirs = ps.bundle_dirs()
        self.assertTrue(dirs)
        self.assertIn(Path(os.sys.executable).resolve().parent, dirs)

    def test_platform_flags_are_exclusive(self) -> None:
        from liveview import platform_support as ps

        self.assertEqual(int(ps.IS_LINUX) + int(ps.IS_WINDOWS) + int(ps.IS_MACOS), 1)
        self.assertIn(ps.platform_name(), ("linux", "windows", "macos"))

    def test_prepend_bundled_tools_is_safe(self) -> None:
        from liveview import platform_support as ps

        ps.prepend_bundled_tools()  # não deve lançar exceção mesmo sem Deno empacotado


class BrowserTests(unittest.TestCase):
    def test_clean_value_and_cookie_header(self) -> None:
        from liveview.browsers import _clean_value
        from liveview.auth import parse_cookie_header, parse_token_input

        self.assertEqual(_clean_value('"abc%20def"'), "abc def")
        parsed = parse_cookie_header("Cookie: auth-token=xyz; foo=bar")
        self.assertEqual(parsed, {"auth-token": "xyz", "foo": "bar"})
        token, xsrf = parse_token_input("session_token=tok123; XSRF-TOKEN=x1")
        self.assertEqual(token, "tok123")
        self.assertEqual(xsrf, "x1")

    def test_profiles_discovery_does_not_fail(self) -> None:
        from liveview import browsers

        browsers.clear_cache()
        self.assertIsInstance(browsers.all_profiles(), list)
        self.assertIsInstance(browsers.find_cookie_hits(("kick.com",), {"session_token"}), list)
        self.assertIsInstance(browsers.monitored_summary(), list)
        self.assertIsInstance(browsers.find_kick_sessions(), list)

    def test_decrypt_linux_peanuts_v10(self) -> None:
        """Confirma o formato OSCrypt v10 (Linux) usando a senha fallback 'peanuts'."""
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        from liveview.browsers import _decrypt_chromium

        host = ".kick.com"
        value = "token-de-teste-123"
        key = hashlib.pbkdf2_hmac("sha1", b"peanuts", b"saltysalt", 1, 16)
        iv = b" " * 16
        plain = value.encode()
        pad = 16 - (len(plain) % 16)
        data = plain + bytes([pad]) * pad
        enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
        blob = b"v10" + enc.update(data) + enc.finalize()
        self.assertEqual(_decrypt_chromium(blob, host, ["peanuts"], 0), value)


class BackendTests(unittest.TestCase):
    def test_backend_selection(self) -> None:
        from liveview import platform_support as ps
        from liveview.video import use_libmpv_backend

        old = os.environ.get("LIVEVIEW_VIDEO_BACKEND")
        try:
            os.environ.pop("LIVEVIEW_VIDEO_BACKEND", None)
            self.assertEqual(use_libmpv_backend(), not ps.IS_LINUX)
            os.environ["LIVEVIEW_VIDEO_BACKEND"] = "libmpv"
            self.assertTrue(use_libmpv_backend())
            os.environ["LIVEVIEW_VIDEO_BACKEND"] = "x11"
            self.assertFalse(use_libmpv_backend())
        finally:
            if old is None:
                os.environ.pop("LIVEVIEW_VIDEO_BACKEND", None)
            else:
                os.environ["LIVEVIEW_VIDEO_BACKEND"] = old

    def test_selftest_media_asset_exists(self) -> None:
        path = Path(__file__).resolve().parent / "assets" / "sample.mp4"
        self.assertTrue(path.is_file())
        self.assertGreater(path.stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
