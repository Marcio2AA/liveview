"""Testes dos leitores de cookie específicos de plataforma:
- parser do formato Cookies.binarycookies do Safari (macOS);
- caminho defensivo do descriptografador App-Bound do Windows (fora do Windows).
"""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from liveview import browsers, safari_cookies, win_appbound


# ---------------------------------------------------------------------------
# Construtores do formato binarycookies (para o teste gerar um arquivo válido)
# ---------------------------------------------------------------------------

def _record(host: str, name: str, path: str, value: str,
            expiry_mac: float, creation_mac: float) -> bytes:
    header_len = 56
    strings = b""

    def add(text: str) -> int:
        nonlocal strings
        off = header_len + len(strings)
        strings += text.encode("utf-8") + b"\x00"
        return off

    url_off = add(host)
    name_off = add(name)
    path_off = add(path)
    value_off = add(value)
    size = header_len + len(strings)
    rec = struct.pack("<I", size)            # tamanho do registro
    rec += struct.pack("<I", 0)               # desconhecido
    rec += struct.pack("<I", 0)               # flags
    rec += struct.pack("<I", 0)               # desconhecido
    rec += struct.pack("<IIII", url_off, name_off, path_off, value_off)
    rec += struct.pack("<II", 0, 0)           # fim do cabeçalho (8 bytes)
    rec += struct.pack("<dd", expiry_mac, creation_mac)
    rec += strings
    assert len(rec) == size
    return rec


def _page(records: list[bytes]) -> bytes:
    num = len(records)
    page = b"\x00\x00\x01\x00" + struct.pack("<I", num)
    page_header_len = 8 + 4 * num
    pos = page_header_len
    offsets = []
    body = b""
    for r in records:
        offsets.append(pos)
        body += r
        pos += len(r)
    for o in offsets:
        page += struct.pack("<I", o)
    page += body
    return page


def _binarycookies(pages: list[bytes]) -> bytes:
    data = b"cook" + struct.pack(">I", len(pages))
    for p in pages:
        data += struct.pack(">I", len(p))
    for p in pages:
        data += p
    data += b"\x00" * 8
    return data


class SafariCookieTests(unittest.TestCase):
    def test_parse_extrai_cookies(self) -> None:
        blob = _binarycookies([
            _page([
                _record("twitch.tv", "auth-token", "/", "abc123def456",
                        expiry_mac=1_000_000_000.0, creation_mac=900_000_000.0),
                _record(".kick.com", "session_token", "/", "tok_kick_xyz",
                        expiry_mac=1_000_000_000.0, creation_mac=910_000_000.0),
            ]),
        ])
        cookies = safari_cookies.parse_binarycookies(blob)
        by_name = {c.name: c for c in cookies}
        self.assertEqual(set(by_name), {"auth-token", "session_token"})
        self.assertEqual(by_name["auth-token"].host, "twitch.tv")
        self.assertEqual(by_name["auth-token"].value, "abc123def456")
        # host com ponto à esquerda é normalizado
        self.assertEqual(by_name["session_token"].host, "kick.com")
        # creation_mac vira microssegundos desde 1970 (mac epoch + 978307200)
        self.assertEqual(
            by_name["session_token"].created_us,
            int((910_000_000.0 + 978_307_200) * 1_000_000),
        )

    def test_parse_rejeita_lixo(self) -> None:
        self.assertEqual(safari_cookies.parse_binarycookies(b""), [])
        self.assertEqual(safari_cookies.parse_binarycookies(b"not a cookie file"), [])


class MacKeychainTests(unittest.TestCase):
    """O segredo do Chrome no macOS deve ser buscado no login keychain explícito."""

    def setUp(self) -> None:
        browsers._MAC_SECRET_CACHE.clear()

    def tearDown(self) -> None:
        browsers._MAC_SECRET_CACHE.clear()

    def test_usa_login_keychain_explicito(self) -> None:
        login_kc = "/Users/x/Library/Keychains/login.keychain-db"
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            # Só devolve o segredo quando o login keychain é passado explicitamente
            # (reproduz o bug: a busca padrão não acha o item).
            if login_kc in cmd and "-s" in cmd:
                return SimpleNamespace(returncode=0, stdout="s3cr3t-base64\n", stderr="")
            return SimpleNamespace(returncode=44, stdout="", stderr="not found")

        with mock.patch.object(browsers, "_login_keychains", return_value=[login_kc]), \
             mock.patch.object(browsers.subprocess, "run", side_effect=fake_run):
            secret = browsers._macos_keychain_secret("chrome")

        self.assertEqual(secret, "s3cr3t-base64")
        self.assertTrue(any(login_kc in c for c in calls),
                        "deveria ter consultado o login keychain explicitamente")
        # O serviço correto do Chrome foi usado.
        self.assertTrue(any("Chrome Safe Storage" in c for c in calls))

    def test_para_no_primeiro_sucesso(self) -> None:
        # Se a busca padrão já acha a chave, não deve disparar mais chamadas
        # (cada chamada pode abrir um prompt de senha do Keychain).
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return SimpleNamespace(returncode=0, stdout="chave==\n", stderr="")

        with mock.patch.object(browsers, "_login_keychains",
                               return_value=["/x/login.keychain-db"]), \
             mock.patch.object(browsers.subprocess, "run", side_effect=fake_run):
            secret = browsers._macos_keychain_secret("chrome")

        self.assertEqual(secret, "chave==")
        self.assertEqual(len(calls), 1, "só a primeira busca deveria rodar")
        self.assertNotIn("/x/login.keychain-db", calls[0])

    def test_timeout_generoso(self) -> None:
        captured = {}

        def fake_run(cmd, **kwargs):
            captured["timeout"] = kwargs.get("timeout")
            return SimpleNamespace(returncode=0, stdout="k\n", stderr="")

        with mock.patch.object(browsers, "_login_keychains", return_value=[]), \
             mock.patch.object(browsers.subprocess, "run", side_effect=fake_run):
            browsers._macos_keychain_secret("chrome")
        self.assertGreaterEqual(captured.get("timeout", 0), 20)

    def test_sem_segredo_retorna_vazio(self) -> None:
        def fake_run(cmd, **kwargs):
            return SimpleNamespace(returncode=44, stdout="", stderr="not found")

        with mock.patch.object(browsers, "_login_keychains", return_value=[]), \
             mock.patch.object(browsers.subprocess, "run", side_effect=fake_run):
            self.assertEqual(browsers._macos_keychain_secret("chrome"), "")


class WinAppBoundTests(unittest.TestCase):
    def test_sem_windows_retorna_none(self) -> None:
        # Em Linux/macOS IS_WINDOWS é False: não deve explodir nem chamar COM.
        if win_appbound.IS_WINDOWS:
            self.skipTest("rodando no Windows")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(win_appbound.app_bound_key(Path(tmp), "chrome"))


if __name__ == "__main__":
    unittest.main()
