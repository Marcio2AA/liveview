"""Descriptografia de cookies do Chromium (Chrome/Chromium/Brave/Edge...).

Cobre o formato do Linux (v10 "peanuts" e v11 com chave do chaveiro/KWallet,
incluindo o prefixo de 32 bytes das versões novas) e a obtenção da chave pelo
KWallet no KDE, que é o que fazia o login do YouTube falhar nesses navegadores.
A lógica de decifrar é a mesma usada no Windows e no macOS (outra derivação de
chave, testada à parte); aqui garantimos o miolo AES-CBC e o encaixe da chave.
"""

from __future__ import annotations

import hashlib
import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from liveview import browsers


def _encrypt_linux(value: str, secret: str, host: str, *, prefix: bytes = b"v11",
                   with_host_hash: bool = False) -> bytes:
    """Monta um encrypted_value do Chromium (Linux) como o navegador faria."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = hashlib.pbkdf2_hmac("sha1", secret.encode("utf-8"), b"saltysalt", 1, 16)
    plain = value.encode("utf-8")
    if with_host_hash:
        plain = hashlib.sha256(host.encode("utf-8")).digest() + plain
    pad = 16 - (len(plain) % 16)
    plain += bytes([pad]) * pad
    enc = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).encryptor()
    return prefix + enc.update(plain) + enc.finalize()


class ChromiumLinuxDecryptTests(unittest.TestCase):
    def test_v10_peanuts(self) -> None:
        blob = _encrypt_linux("LOGIN_INFO_abc", "peanuts", "youtube.com", prefix=b"v10")
        got = browsers._decrypt_chromium(blob, "youtube.com", ["peanuts"], db_version=0)
        self.assertEqual(got, "LOGIN_INFO_abc")

    def test_v11_keyring_secret(self) -> None:
        secret = "Zm9vYmFyMTIzNDU2Nzg5"  # chave aleatória do chaveiro/KWallet
        blob = _encrypt_linux("sapisid_xyz", secret, "google.com")
        # Sem a chave certa, não decifra; com ela (vinda do chaveiro/KWallet), sim.
        self.assertEqual(browsers._decrypt_chromium(blob, "google.com", ["peanuts"], 0), "")
        self.assertEqual(
            browsers._decrypt_chromium(blob, "google.com", ["errada", secret, "peanuts"], 0),
            "sapisid_xyz",
        )

    def test_v11_strips_host_hash_on_new_versions(self) -> None:
        secret = "chave-kwallet-base64=="
        blob = _encrypt_linux("valor_real", secret, "youtube.com", with_host_hash=True)
        # version >= 24: os 32 bytes do sha256(host) no começo são removidos.
        self.assertEqual(
            browsers._decrypt_chromium(blob, "youtube.com", [secret], db_version=24),
            "valor_real",
        )
        # host errado => o prefixo não bate => não remove => valor não confere.
        self.assertNotEqual(
            browsers._decrypt_chromium(blob, "outrohost.com", [secret], db_version=24),
            "valor_real",
        )


class KWalletKeyTests(unittest.TestCase):
    """No KDE a chave do Chromium fica no KWallet; o secret-tool volta vazio."""

    def setUp(self) -> None:
        browsers._KWALLET_SECRET_CACHE.clear()
        browsers._SECRETS_CACHE.clear()
        browsers._KWALLET_NAME = None

    def tearDown(self) -> None:
        self.setUp()

    def _fake_run(self, key: str):
        def run(cmd, **kwargs):
            if cmd[0] in ("qdbus6", "qdbus-qt6", "qdbus"):
                return SimpleNamespace(returncode=0, stdout="kdewallet\n", stderr="")
            if cmd[0] == "kwallet-query":
                folder = cmd[cmd.index("-f") + 1]
                entry = cmd[cmd.index("-r") + 1]
                if folder == "Chromium Keys" and entry == "Chromium Safe Storage":
                    return SimpleNamespace(returncode=0, stdout=key + "\n", stderr="")
                return SimpleNamespace(returncode=4, stdout="não existe\n", stderr="")
            if cmd[0] == "secret-tool":
                return SimpleNamespace(returncode=1, stdout="", stderr="")  # KDE: vazio
            return SimpleNamespace(returncode=127, stdout="", stderr="")
        return run

    def test_kwallet_candidate_found(self) -> None:
        key = "chave-secreta-do-kwallet"
        with mock.patch.object(browsers, "IS_LINUX", True), \
             mock.patch.object(browsers.shutil, "which", lambda b: f"/usr/bin/{b}"), \
             mock.patch.object(browsers.subprocess, "run", side_effect=self._fake_run(key)):
            self.assertEqual(browsers._kwallet_secret_candidates("chromium"), [key])
            # e entra na lista geral de candidatos usada para decifrar
            cands = browsers._keyring_secret_candidates("chromium")
        self.assertIn(key, cands)
        self.assertIn("peanuts", cands)

    def test_kwallet_decrypts_v11_cookie(self) -> None:
        key = "AAAABBBBCCCCDDDD1234"
        blob = _encrypt_linux("LOGIN_INFO_do_youtube", key, "youtube.com")
        with mock.patch.object(browsers, "IS_LINUX", True), \
             mock.patch.object(browsers.shutil, "which", lambda b: f"/usr/bin/{b}"), \
             mock.patch.object(browsers.subprocess, "run", side_effect=self._fake_run(key)):
            secrets = browsers._keyring_secret_candidates("chromium")
        self.assertEqual(
            browsers._decrypt_chromium(blob, "youtube.com", secrets, db_version=24),
            "LOGIN_INFO_do_youtube",
        )

    def test_sem_kwallet_query_nao_quebra(self) -> None:
        with mock.patch.object(browsers, "IS_LINUX", True), \
             mock.patch.object(browsers.shutil, "which", lambda b: None):
            self.assertEqual(browsers._kwallet_secret_candidates("chromium"), [])


class DiscoveryTests(unittest.TestCase):
    """A descoberta de navegadores Flatpak/Snap ignora apps Electron (só Local State)."""

    def test_electron_sem_cookies_e_ignorado(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            # app Electron: tem Local State, não tem Cookies -> ignorado
            heroic = home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic"
            heroic.mkdir(parents=True)
            (heroic / "Local State").write_text("{}")
            # navegador Chromium de verdade: tem Default/Cookies -> descoberto
            browser = home / ".var" / "app" / "io.github.ungoogled_software.ungoogled_chromium" / "config" / "chromium"
            (browser / "Default").mkdir(parents=True)
            (browser / "Local State").write_text("{}")
            (browser / "Default" / "Cookies").write_text("x")
            with mock.patch.object(browsers, "_home", return_value=home):
                roots = browsers._discover_chromium_roots_linux()
        found = {str(p): (name, app) for p, name, app in roots}
        self.assertNotIn(str(heroic), found)
        self.assertIn(str(browser), found)
        self.assertEqual(found[str(browser)][1], "chromium")  # app do chaveiro

    def test_navegador_fora_da_lista_nos_tres_sistemas(self) -> None:
        import tempfile
        from pathlib import Path
        casos = (
            (browsers._discover_chromium_roots_linux, ".config/dia"),
            (browsers._discover_chromium_roots_macos, "Library/Application Support/Dia/User Data"),
            (browsers._discover_chromium_roots_windows, "AppData/Local/Dia/User Data"),
            (browsers._discover_chromium_roots_windows, "AppData/Local/Packages/X.Dia_1/LocalCache/Local/Dia/User Data"),
        )
        for descobre, pasta in casos:
            with self.subTest(pasta), tempfile.TemporaryDirectory() as tmp:
                perfil = Path(tmp) / pasta / "Default"
                perfil.mkdir(parents=True)
                (perfil / "Cookies").write_text("x")
                with mock.patch.object(browsers, "_home", return_value=Path(tmp)), \
                        mock.patch.dict("os.environ", {"LOCALAPPDATA": "", "APPDATA": ""}):
                    self.assertEqual(descobre(), [(Path(tmp) / pasta, "Dia", "chromium")])

    def test_so_navegador_entra_na_lista_do_firefox(self) -> None:
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            for pasta in (".thunderbird", "Backup", ".novo"):
                (Path(tmp) / pasta / "perfil").mkdir(parents=True)
                (Path(tmp) / pasta / "perfil" / "cookies.sqlite").write_text("x")
            with mock.patch.object(browsers, "_home", return_value=Path(tmp)):
                self.assertEqual([n for _p, n in browsers._discover_firefox_roots_linux()], ["Novo"])

    def test_chave_do_mac_usa_o_nome_do_navegador(self) -> None:
        self.assertEqual(browsers._macos_safe_storage_services("chromium", ("Dia",)),
                         ["Dia Safe Storage", "Chromium Safe Storage"])
        self.assertEqual(browsers._macos_safe_storage_services("brave", ("Brave-Browser",))[0], "Brave Safe Storage")


if __name__ == "__main__":
    unittest.main()
