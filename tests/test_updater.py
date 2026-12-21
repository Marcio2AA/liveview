"""Testes do live update (sem rede real): versões, assets, download e aplicação."""

from __future__ import annotations

import io
import os
import tarfile
import tempfile
import unittest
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


if __name__ == "__main__":
    unittest.main()
