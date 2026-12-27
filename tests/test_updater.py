"""Testes do live update (sem rede real): versões, assets, download e aplicação."""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import tarfile
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from liveview import updater


def _release(version: str = "9.9.9", tag: str | None = None) -> updater.ReleaseInfo:
    tag = tag or f"v{version}"
    return updater.ReleaseInfo(
        version=version,
        tag=tag,
        html_url=f"https://github.com/Marcio2AA/liveview/releases/tag/{tag}",
        assets={
            f"LiveView-{version}-x86_64.AppImage": "https://example/AppImage",
            f"LiveView-Setup-{version}-x64.exe": "https://example/Setup.exe",
            f"LiveView-{version}-windows-x64-portable.zip": "https://example/portable.zip",
            f"LiveView-{version}-macos-arm64.dmg": "https://example/macos.dmg",
            f"liveview-{version}-1-any.pkg.tar.zst": "https://example/arch.pkg",
            "SHA256SUMS.txt": "https://example/SHA256SUMS.txt",
        },
    )


class VersionAndReleaseTests(unittest.TestCase):
    def test_version_comparison(self) -> None:
        self.assertTrue(updater.is_newer("0.9.0", "0.8.0"))
        self.assertTrue(updater.is_newer("v0.10.0", "0.9.9"))
        self.assertTrue(updater.is_newer("1.0", "0.99.99"))
        self.assertFalse(updater.is_newer("0.8.0", "0.8.0"))
        self.assertFalse(updater.is_newer("0.7.9", "0.8.0"))
        self.assertFalse(updater.is_newer("0.8.0-beta.1", "0.8.0"))

    def test_parse_github_response(self) -> None:
        payload = {
            "tag_name": "v1.2.3",
            "name": "LiveView 1.2.3",
            "body": "notas",
            "html_url": "https://github.com/Marcio2AA/liveview/releases/tag/v1.2.3",
            "published_at": "2026-12-21T00:00:00Z",
            "assets": [
                {"name": "LiveView-1.2.3-x86_64.AppImage", "browser_download_url": "https://x/a"},
                {"name": "SHA256SUMS.txt", "browser_download_url": "https://x/s"},
            ],
        }

        class Resp:
            status_code = 200

            def json(self):
                return payload

        with mock.patch.object(updater.requests, "get", return_value=Resp()):
            rel = updater.fetch_latest_release()
        self.assertEqual(rel.version, "1.2.3")
        self.assertEqual(rel.tag, "v1.2.3")
        self.assertEqual(rel.notes, "notas")
        self.assertEqual(rel.asset_url("LiveView-1.2.3-x86_64.AppImage"), "https://x/a")

    def test_check_for_update_none_when_current_is_latest(self) -> None:
        rel = _release("0.8.0")
        with mock.patch.object(updater, "fetch_latest_release", return_value=rel):
            self.assertIsNone(updater.check_for_update("0.8.0"))
        with mock.patch.object(updater, "fetch_latest_release", return_value=rel):
            self.assertIsNotNone(updater.check_for_update("0.7.0"))

    def test_asset_selection_per_install_kind(self) -> None:
        rel = _release("1.2.3")
        self.assertEqual(updater.select_asset(rel, "appimage")[0], "LiveView-1.2.3-x86_64.AppImage")
        self.assertEqual(updater.select_asset(rel, "windows-installed")[0], "LiveView-Setup-1.2.3-x64.exe")
        self.assertEqual(
            updater.select_asset(rel, "windows-portable")[0], "LiveView-1.2.3-windows-x64-portable.zip"
        )
        self.assertEqual(updater.select_asset(rel, "macos-app")[0], "LiveView-1.2.3-macos-arm64.dmg")
        self.assertEqual(updater.select_asset(rel, "arch-package")[0], "liveview-1.2.3-1-any.pkg.tar.zst")
        name, url = updater.select_asset(rel, "source")
        self.assertIn("source", name)
        self.assertTrue(url.endswith("/archive/refs/tags/v1.2.3.tar.gz"))

    def test_missing_asset_raises(self) -> None:
        rel = updater.ReleaseInfo(version="1.2.3", tag="v1.2.3", assets={})
        with self.assertRaises(updater.UpdateError):
            updater.select_asset(rel, "appimage")


class DownloadTests(unittest.TestCase):
    def test_download_with_progress_and_sha(self) -> None:
        data = b"conteudo-de-teste" * 100
        import hashlib

        digest = hashlib.sha256(data).hexdigest()
        seen: list[tuple[int, str]] = []

        class Resp:
            status_code = 200
            headers = {"Content-Length": str(len(data))}

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def iter_content(self, chunk_size=1):
                for i in range(0, len(data), 64):
                    yield data[i:i + 64]

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pkg.bin"
            with mock.patch.object(updater.requests, "get", return_value=Resp()):
                updater.download_file(
                    "https://example/pkg", dest,
                    progress=lambda p, m: seen.append((p, m)),
                    expected_sha256=digest,
                )
            self.assertEqual(dest.read_bytes(), data)
            self.assertTrue(seen)
            self.assertEqual(seen[-1][0], 78)

            bad = digest.replace("0", "1", 1) if digest[0] == "0" else "0" + digest[1:]
            with mock.patch.object(updater.requests, "get", return_value=Resp()):
                with self.assertRaises(updater.UpdateError):
                    updater.download_file("https://example/pkg", Path(tmp) / "bad.bin", expected_sha256=bad)


class ApplyUpdateTests(unittest.TestCase):
    def test_source_update_replaces_package_and_prepares_relaunch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "liveview"
            (pkg / "platforms").mkdir(parents=True)
            (pkg / "__init__.py").write_text('__version__ = "0.8.0"\n', encoding="utf-8")
            (pkg / "old.py").write_text("x = 1\n", encoding="utf-8")

            # tarball no formato do GitHub: liveview-9.9.9/liveview/...
            tar_path = root / "source.tar.gz"
            new_init = '__version__ = "9.9.9"\n'
            with tarfile.open(tar_path, "w:gz") as tf:
                for name, content in (
                    ("liveview-9.9.9/liveview/__init__.py", new_init),
                    ("liveview-9.9.9/liveview/new_module.py", "y = 2\n"),
                    ("liveview-9.9.9/liveview/platforms/base.py", "z = 3\n"),
                ):
                    raw = content.encode("utf-8")
                    info = tarfile.TarInfo(name)
                    info.size = len(raw)
                    tf.addfile(info, io.BytesIO(raw))

            def fake_download(url, dest, **kwargs):
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(tar_path.read_bytes())
                return dest

            old_file = updater.__file__
            try:
                updater.__file__ = str(pkg / "updater.py")
                with mock.patch.object(updater, "download_file", side_effect=fake_download):
                    plan = updater.prepare_update(_release(), progress=None, kind="source")
                self.assertEqual(plan.version, "9.9.9")
                self.assertEqual(plan.kind, "source")
                self.assertIn('__version__ = "9.9.9"', (pkg / "__init__.py").read_text(encoding="utf-8"))
                self.assertEqual((pkg / "new_module.py").read_text(encoding="utf-8"), "y = 2\n")
                self.assertEqual((pkg / "platforms" / "base.py").read_text(encoding="utf-8"), "z = 3\n")
                with mock.patch.object(updater, "_spawn_now") as spawn:
                    plan.launch()
                    spawn.assert_called_once()
                    cmd = spawn.call_args[0][0]
                    self.assertEqual(cmd[1:3], ["-m", "liveview"])
            finally:
                updater.__file__ = old_file

    def test_appimage_update_replaces_file_and_relaunches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "LiveView-0.8.0-x86_64.AppImage"
            target.write_bytes(b"old")
            old_env = {k: os.environ.get(k) for k in ("APPIMAGE", "LIVEVIEW_APPIMAGE")}
            os.environ["APPIMAGE"] = str(target)
            os.environ.pop("LIVEVIEW_APPIMAGE", None)

            def fake_download(url, dest, **kwargs):
                dest.write_bytes(b"new-appimage")
                return dest

            try:
                with mock.patch.object(updater, "download_file", side_effect=fake_download):
                    with mock.patch.object(updater, "_expected_sha256", return_value=""):
                        plan = updater.prepare_update(_release(), kind="appimage")
                self.assertEqual(plan.kind, "appimage")
                self.assertEqual(target.read_bytes(), b"old")  # só troca no launch
                spawned: list[list[str]] = []
                with mock.patch.object(updater, "_spawn_now", side_effect=lambda cmd: spawned.append(cmd)):
                    plan.launch()
                self.assertEqual(target.read_bytes(), b"new-appimage")
                self.assertEqual(spawned[0][0], str(target))
                if os.name != "nt":
                    self.assertTrue(target.stat().st_mode & 0o111)
            finally:
                for k, v in old_env.items():
                    if v is None:
                        os.environ.pop(k, None)
                    else:
                        os.environ[k] = v


class WindowsScriptUnitTests(unittest.TestCase):
    def test_detached_kwargs_windows_flags_and_stdio(self) -> None:
        with mock.patch.object(updater.ps, "IS_WINDOWS", True):
            kwargs = updater._detached_kwargs()
        flags = kwargs["creationflags"]
        self.assertEqual(flags & 0x00000008, 0)  # sem DETACHED_PROCESS
        self.assertTrue(flags & 0x08000000)      # CREATE_NO_WINDOW
        self.assertTrue(flags & 0x00000200)      # CREATE_NEW_PROCESS_GROUP
        self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
        self.assertIs(kwargs["stdout"], subprocess.DEVNULL)
        self.assertIs(kwargs["stderr"], subprocess.DEVNULL)

    def test_detect_install_kind_accepts_numbered_uninstallers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe_dir = Path(tmp)
            exe = exe_dir / "LiveView.exe"
            exe.write_bytes(b"exe")
            env = {"APPIMAGE": "", "LIVEVIEW_APPIMAGE": ""}
            with mock.patch.dict(os.environ, env), \
                 mock.patch.object(updater.ps, "IS_WINDOWS", True), \
                 mock.patch.object(updater.ps, "is_frozen", return_value=True), \
                 mock.patch.object(updater.sys, "executable", str(exe)):
                self.assertEqual(updater.detect_install_kind(), "windows-portable")
                for n in ("unins000.exe", "unins001.exe", "unins002.exe", "unins012.exe"):
                    (exe_dir / n).write_bytes(b"unins")
                    self.assertEqual(updater.detect_install_kind(), "windows-installed")
                    (exe_dir / n).unlink()

    def test_installed_script_has_bom_unicode_paths_and_exit_check(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = (Path(tmp) / "Usuário Ação").resolve()
            work = root / "work"
            work.mkdir(parents=True)
            install_dir = root / "Programas" / "LiveView"
            install_dir.mkdir(parents=True)
            exe = install_dir / "LiveView.exe"
            exe.write_bytes(b"exe")
            setup_name = "LiveView-Setup-0.9.0-x64.exe"
            setup = work / setup_name

            def fake_download(url, dest, **kwargs):
                dest.write_bytes(b"setup")
                return dest

            with mock.patch.dict(os.environ, {"LIVEVIEW_CACHE_DIR": str(root / "cache")}), \
                 mock.patch.object(updater, "_expected_sha256", return_value=""), \
                 mock.patch.object(updater, "download_file", side_effect=fake_download), \
                 mock.patch.object(updater, "_current_pid", return_value=4242), \
                 mock.patch.object(updater.sys, "executable", str(exe)):
                plan = updater._prepare_windows_installed(
                    _release("0.9.0"), "https://x/Setup.exe", setup_name, None, work,
                )

            script = work / "liveview-update.ps1"
            raw = script.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "script .ps1 precisa de UTF-8 BOM")
            text = raw.decode("utf-8-sig")
            self.assertIn(str(setup), text)
            self.assertIn(str(exe), text)
            self.assertIn("Set-Location -LiteralPath $env:TEMP", text)
            self.assertIn("[Environment]::CurrentDirectory = $env:TEMP", text)
            self.assertIn("-PassThru -Wait", text)
            self.assertIn("/VERYSILENT", text)
            self.assertIn(f'/DIR="{install_dir}"', text)
            self.assertIn("ExitCode", text)
            self.assertIn("exit 1", text)
            self.assertIn("Atualização concluída.", text)
            self.assertIn("Start-Process -FilePath $exe -WorkingDirectory", text)
            self.assertNotIn("$ErrorActionPreference = 'SilentlyContinue'", text)
            self.assertIn("update.log", text)
            self.assertEqual(plan.kind, "windows-installed")

            with mock.patch.object(updater.ps, "IS_WINDOWS", True), \
                 mock.patch.object(updater.subprocess, "Popen") as popen:
                plan.launch()
            cmd = popen.call_args[0][0]
            self.assertTrue(str(cmd[0]).lower().endswith("powershell.exe"))
            self.assertIn("-NonInteractive", cmd)
            self.assertIn("-File", cmd)
            self.assertEqual(Path(cmd[-1]), script)
            kwargs = popen.call_args[1]
            self.assertEqual(kwargs["creationflags"] & 0x00000008, 0)
            self.assertIs(kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(Path(kwargs["cwd"]), Path(tempfile.gettempdir()))

    def test_portable_script_has_bom_unicode_paths_and_safe_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = (Path(tmp) / "Pasta Ácida").resolve()
            work = root / "work"
            work.mkdir(parents=True)
            old_dir = root / "LiveView"
            old_dir.mkdir(parents=True)
            exe = old_dir / "LiveView.exe"
            exe.write_bytes(b"old")
            archive_name = "LiveView-0.9.0-windows-x64-portable.zip"

            def fake_download(url, dest, **kwargs):
                with zipfile.ZipFile(dest, "w") as zf:
                    zf.writestr("LiveView/LiveView.exe", b"new-exe")
                    zf.writestr("LiveView/novo.txt", b"novo")
                return dest

            with mock.patch.dict(os.environ, {"LIVEVIEW_CACHE_DIR": str(root / "cache")}), \
                 mock.patch.object(updater, "_expected_sha256", return_value=""), \
                 mock.patch.object(updater, "download_file", side_effect=fake_download), \
                 mock.patch.object(updater, "_current_pid", return_value=4343), \
                 mock.patch.object(updater.sys, "executable", str(exe)):
                plan = updater._prepare_windows_portable(
                    _release("0.9.0"), "https://x/portable.zip", archive_name, None, work,
                )

            script = work / "liveview-update.ps1"
            raw = script.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), "script .ps1 precisa de UTF-8 BOM")
            text = raw.decode("utf-8-sig")
            self.assertIn(f"$old = {updater._ps_quote(str(old_dir))}", text)
            self.assertIn(updater._ps_quote(str(work / "staging" / "LiveView")), text)
            self.assertIn("Set-Location -LiteralPath $env:TEMP", text)
            self.assertIn("[Environment]::CurrentDirectory = $env:TEMP", text)
            self.assertIn("Rename-Item -LiteralPath $old", text)
            self.assertIn("Move-Item -LiteralPath $new -Destination $old", text)
            self.assertIn("Get-ChildItem -LiteralPath $new -Force | ForEach-Object { Copy-Item", text)
            self.assertIn("Get-ChildItem -LiteralPath $backup -Force | ForEach-Object { Copy-Item", text)
            self.assertIn("Rollback", text)
            self.assertIn("Start-Process -FilePath $exe -WorkingDirectory $old", text)
            self.assertIn("Atualização concluída.", text)
            self.assertNotIn("$ErrorActionPreference = 'SilentlyContinue'", text)
            self.assertEqual(plan.kind, "windows-portable")

    def test_scripts_reopen_the_interface_in_use(self) -> None:
        p = Path("/x")
        builders = (
            lambda: updater._build_windows_installed_script(1, p, p, p, "l", "0.9.0"),
            lambda: updater._build_windows_portable_script(1, p, p, p, "l", "0.9.0"),
            lambda: updater._build_macos_script(1, p, p, p, "l", "0.9.0"),
        )
        with mock.patch.object(sys, "argv", ["liveview"]):
            for build in builders:
                self.assertNotIn("nova-interface", build())
        with mock.patch.object(sys, "argv", ["liveview", "--nova-interface"]):
            # nova versão e volta para a anterior em caso de falha
            for build in builders:
                self.assertEqual(build().count("--nova-interface"), 2)

    def test_macos_script_logs_backs_up_and_restores(self) -> None:
        script = updater._build_macos_script(
            1234,
            Path("/Applications/LiveView.app"),
            Path("/tmp/liveview-update/staging/LiveView.app"),
            Path("/tmp/liveview-update"),
            "/Users/Usuário/Library/Caches/LiveView/updates/update.log",
            "0.9.0",
        )
        self.assertIn("mv \"$TARGET\" \"$BACKUP\"", script)
        self.assertIn("ditto \"$STAGING\" \"$TARGET\"", script)
        self.assertIn("mv \"$BACKUP\" \"$TARGET\"", script)
        self.assertIn("xattr -dr com.apple.quarantine", script)
        self.assertIn("open \"$TARGET\"", script)
        self.assertIn("Atualização concluída.", script)
        if os.name != "nt" and shutil.which("sh"):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "update.sh"
                path.write_text(script, encoding="utf-8")
                res = subprocess.run([shutil.which("sh"), "-n", str(path)], capture_output=True, text=True)
                self.assertEqual(res.returncode, 0, res.stderr)

    def test_fetch_latest_release_uses_api_override(self) -> None:
        seen: list[str] = []

        class Resp:
            status_code = 200

            def json(self):
                return {
                    "tag_name": "v1.2.3",
                    "name": "LiveView 1.2.3",
                    "assets": [
                        {"name": "LiveView-1.2.3-x86_64.AppImage", "browser_download_url": "https://x/a"},
                    ],
                }

        def fake_get(url, **kwargs):
            seen.append(url)
            return Resp()

        with mock.patch.dict(os.environ, {"LIVEVIEW_GITHUB_API": "http://127.0.0.1:9999/"}):
            with mock.patch.object(updater.requests, "get", side_effect=fake_get):
                rel = updater.fetch_latest_release()
        self.assertEqual(seen, ["http://127.0.0.1:9999/releases/latest"])
        self.assertEqual(rel.version, "1.2.3")


class UpdateSelftestTests(unittest.TestCase):
    def test_run_update_selftest_reports_result_and_launches(self) -> None:
        from liveview import selftest

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            plan = updater.PreparedUpdate("9.9.9", "appimage", mock.Mock(), "/tmp/a")
            with mock.patch.object(updater, "fetch_latest_release", return_value=_release("9.9.9")), \
                 mock.patch.object(updater, "prepare_update", return_value=plan):
                code = selftest.run_update_selftest("", str(out))
            self.assertEqual(code, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(data["ok"])
            self.assertEqual(data["prepared_version"], "9.9.9")
            plan.launch.assert_called_once()

    def test_run_update_selftest_fails_when_already_latest(self) -> None:
        from liveview import selftest

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.json"
            current = updater.__version__
            with mock.patch.object(updater, "fetch_latest_release", return_value=_release(current)):
                code = selftest.run_update_selftest("", str(out))
            self.assertEqual(code, 2)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertFalse(data["ok"])
            self.assertIn("sem versão nova", data["error"])


_STUB_CS = r"""
using System;
using System.IO;
class Stub {
    static int Main(string[] args) {
        string log = Environment.GetEnvironmentVariable("LIVEVIEW_FAKE_LOG");
        if (!string.IsNullOrEmpty(log)) {
            File.AppendAllText(log, "args=" + string.Join("|", args) + "\n");
        }
        string marker = Environment.GetEnvironmentVariable("LIVEVIEW_FAKE_MARKER");
        if (!string.IsNullOrEmpty(marker)) {
            File.AppendAllText(marker, "started\n");
        }
        int code = 0;
        int.TryParse(Environment.GetEnvironmentVariable("LIVEVIEW_FAKE_EXIT") ?? "0", out code);
        return code;
    }
}
"""


def _find_csc() -> str:
    windir = os.environ.get("WINDIR") or r"C:\Windows"
    for base in ("Framework64", "Framework"):
        candidate = Path(windir) / "Microsoft.NET" / base / "v4.0.30319" / "csc.exe"
        if candidate.is_file():
            return str(candidate)
    return shutil.which("csc.exe") or shutil.which("csc") or ""


@unittest.skipUnless(os.name == "nt", "integração real dos scripts PowerShell requer Windows")
class WindowsPowerShellIntegrationTests(unittest.TestCase):
    """Executa de verdade os scripts .ps1 gerados (roda no windows-latest do CI)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        # No Windows o tempfile pode vir no formato curto 8.3 (RUNNER~1); o
        # updater usa Path.resolve(), então comparamos sempre caminhos resolvidos.
        self.root = Path(self._tmp.name).resolve()
        self.powershell = shutil.which("powershell.exe") or shutil.which("powershell")
        if not self.powershell:
            self.skipTest("powershell.exe indisponível")
        csc = _find_csc()
        if not csc:
            self.skipTest("csc.exe indisponível para compilar o executável de teste")
        src = self.root / "stub.cs"
        src.write_text(_STUB_CS, encoding="utf-8")
        self.stub = self.root / "stub.exe"
        res = subprocess.run(
            [csc, "/nologo", "/target:exe", f"/out:{self.stub}", str(src)],
            capture_output=True, text=True, timeout=120,
        )
        if res.returncode != 0 or not self.stub.is_file():
            self.skipTest(f"falha ao compilar stub: {res.stdout}\n{res.stderr}")

    def _env(self) -> dict[str, str]:
        env = os.environ.copy()
        env["LIVEVIEW_FAKE_LOG"] = str(self.root / "setup-args.txt")
        env["LIVEVIEW_FAKE_MARKER"] = str(self.root / "marker.txt")
        env["LIVEVIEW_FAKE_EXIT"] = "0"
        env["LIVEVIEW_CACHE_DIR"] = str(self.root / "cache")
        return env

    def _read_log(self) -> str:
        log = self.root / "cache" / "updates" / "update.log"
        return log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""

    def _run_script(self, script: Path, cwd: Path, env: dict[str, str]):
        return subprocess.run(
            [self.powershell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(script)],
            cwd=str(cwd), env=env, capture_output=True, text=True, timeout=120,
        )

    def test_portable_update_when_script_inherits_cwd_inside_old_dir(self) -> None:
        old_dir = self.root / "LiveView"
        old_dir.mkdir()
        shutil.copyfile(self.stub, old_dir / "LiveView.exe")
        (old_dir / "old.txt").write_text("old", encoding="utf-8")
        work = self.root / "work"
        work.mkdir()
        archive_name = "LiveView-99.0.0-windows-x64-portable.zip"

        def fake_download(url, dest, **kwargs):
            with zipfile.ZipFile(dest, "w") as zf:
                zf.writestr("LiveView/LiveView.exe", self.stub.read_bytes())
                zf.writestr("LiveView/new.txt", b"new")
            return dest

        with mock.patch.dict(os.environ, {"LIVEVIEW_CACHE_DIR": str(self.root / "cache")}), \
             mock.patch.object(updater, "_expected_sha256", return_value=""), \
             mock.patch.object(updater, "download_file", side_effect=fake_download), \
             mock.patch.object(updater, "_current_pid", return_value=999999), \
             mock.patch.object(updater.sys, "executable", str(old_dir / "LiveView.exe")):
            updater._prepare_windows_portable(
                _release("99.0.0"), "https://x/portable.zip", archive_name, None, work,
            )

        script = work / "liveview-update.ps1"
        res = self._run_script(script, old_dir, self._env())
        log = self._read_log()
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}\nlog={log}")
        self.assertEqual((old_dir / "new.txt").read_text(encoding="utf-8"), "new")
        self.assertFalse((old_dir / "old.txt").exists())
        self.assertIn("started", (self.root / "marker.txt").read_text(encoding="utf-8"))
        self.assertIn("Atualização concluída.", log)
        self.assertIn("Nova versão iniciada.", log)
        self.assertEqual(list(self.root.glob("LiveView.old-*")), [])

    def test_installed_update_runs_setup_waits_and_relaunches(self) -> None:
        old_dir = self.root / "LiveView"
        old_dir.mkdir()
        shutil.copyfile(self.stub, old_dir / "LiveView.exe")
        work = self.root / "work"
        work.mkdir()
        setup_name = "LiveView-Setup-99.0.0-x64.exe"

        def fake_download(url, dest, **kwargs):
            dest.write_bytes(self.stub.read_bytes())
            return dest

        with mock.patch.dict(os.environ, {"LIVEVIEW_CACHE_DIR": str(self.root / "cache")}), \
             mock.patch.object(updater, "_expected_sha256", return_value=""), \
             mock.patch.object(updater, "download_file", side_effect=fake_download), \
             mock.patch.object(updater, "_current_pid", return_value=999999), \
             mock.patch.object(updater.sys, "executable", str(old_dir / "LiveView.exe")):
            updater._prepare_windows_installed(
                _release("99.0.0"), "https://x/Setup.exe", setup_name, None, work,
            )

        script = work / "liveview-update.ps1"
        res = self._run_script(script, old_dir, self._env())
        log = self._read_log()
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}\nlog={log}")
        args = (self.root / "setup-args.txt").read_text(encoding="utf-8")
        for expected in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                         "/CLOSEAPPLICATIONS", "/SP-", f"/DIR={old_dir}"):
            self.assertIn(expected, args)
        self.assertIn("started", (self.root / "marker.txt").read_text(encoding="utf-8"))
        self.assertIn("Instalador finalizado com código 0.", log)
        self.assertIn("Atualização concluída.", log)

    def test_installed_update_failure_relaunches_previous_version(self) -> None:
        old_dir = self.root / "LiveView"
        old_dir.mkdir()
        shutil.copyfile(self.stub, old_dir / "LiveView.exe")
        work = self.root / "work"
        work.mkdir()
        setup_name = "LiveView-Setup-99.0.0-x64.exe"

        def fake_download(url, dest, **kwargs):
            dest.write_bytes(self.stub.read_bytes())
            return dest

        with mock.patch.dict(os.environ, {"LIVEVIEW_CACHE_DIR": str(self.root / "cache")}), \
             mock.patch.object(updater, "_expected_sha256", return_value=""), \
             mock.patch.object(updater, "download_file", side_effect=fake_download), \
             mock.patch.object(updater, "_current_pid", return_value=999999), \
             mock.patch.object(updater.sys, "executable", str(old_dir / "LiveView.exe")):
            updater._prepare_windows_installed(
                _release("99.0.0"), "https://x/Setup.exe", setup_name, None, work,
            )

        env = self._env()
        env["LIVEVIEW_FAKE_EXIT"] = "1"
        script = work / "liveview-update.ps1"
        res = self._run_script(script, old_dir, env)
        log = self._read_log()
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Instalador retornou código 1", log)
        self.assertIn("Versão anterior relançada.", log)
        self.assertIn("started", (self.root / "marker.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
