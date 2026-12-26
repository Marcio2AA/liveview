"""Botão de copiar o link do vídeo/live para compartilhar."""

from __future__ import annotations

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from liveview import playerpage
from liveview.platforms.base import StreamRequest


class ShareUrlTests(unittest.TestCase):
    def test_usa_url_canonica_quando_existe(self) -> None:
        r = StreamRequest(platform="youtube", kind="video", id="abc123",
                          url="https://www.youtube.com/watch?v=abc123")
        self.assertEqual(r.share_url(), "https://www.youtube.com/watch?v=abc123")

    def test_fallback_por_plataforma(self) -> None:
        casos = [
            (StreamRequest(platform="kick", kind="live", channel_slug="fulano"),
             "https://kick.com/fulano"),
            (StreamRequest(platform="kick", kind="vod", id="v9", channel_slug="fulano"),
             "https://kick.com/fulano?video=v9"),
            (StreamRequest(platform="twitch", kind="live", channel_slug="ciclano"),
             "https://www.twitch.tv/ciclano"),
            (StreamRequest(platform="twitch", kind="vod", id="770"),
             "https://www.twitch.tv/videos/770"),
            (StreamRequest(platform="youtube", kind="live", id="LIVEID"),
             "https://www.youtube.com/watch?v=LIVEID"),
        ]
        for req, esperado in casos:
            with self.subTest(req.platform + "/" + req.kind):
                self.assertEqual(req.share_url(), esperado)

    def test_sem_dados_volta_vazio(self) -> None:
        self.assertEqual(StreamRequest(platform="kick", kind="live").share_url(), "")


class CopyButtonTests(unittest.TestCase):
    """Chama o handler da página com um controller/clipboard de mentira."""

    def _run(self, req):
        toasts: list[str] = []
        copied: list[str] = []
        fake = SimpleNamespace(controller=SimpleNamespace(
            selected_request=lambda: req,
            toastRequested=SimpleNamespace(emit=toasts.append),
        ))
        clip = SimpleNamespace(setText=copied.append)
        with mock.patch.object(playerpage.QGuiApplication, "clipboard", return_value=clip):
            playerpage.PlayerPage._on_copy_link(fake)
        return copied, toasts

    def test_copia_link_da_live(self) -> None:
        req = StreamRequest(platform="twitch", kind="live", live=True,
                            channel_slug="ciclano", url="https://www.twitch.tv/ciclano")
        copied, toasts = self._run(req)
        self.assertEqual(copied, ["https://www.twitch.tv/ciclano"])
        self.assertEqual(len(toasts), 1)
        self.assertIn("Link da live copiado", toasts[0])

    def test_copia_link_do_video(self) -> None:
        req = StreamRequest(platform="youtube", kind="video", id="abc",
                            url="https://www.youtube.com/watch?v=abc")
        copied, toasts = self._run(req)
        self.assertEqual(copied, ["https://www.youtube.com/watch?v=abc"])
        self.assertIn("Link do vídeo copiado", toasts[0])

    def test_sem_request_nao_faz_nada(self) -> None:
        copied, toasts = self._run(None)
        self.assertEqual(copied, [])
        self.assertEqual(toasts, [])

    def test_sem_link_avisa(self) -> None:
        req = StreamRequest(platform="kick", kind="live")  # sem slug nem url
        copied, toasts = self._run(req)
        self.assertEqual(copied, [])
        self.assertEqual(len(toasts), 1)
        self.assertIn("não tem um link", toasts[0])


if __name__ == "__main__":
    unittest.main()
