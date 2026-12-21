import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.chat_utils import chips_html, render_message_html
from liveview.overlays import YouTubeLikeOverlay


_APP = QApplication.instance() or QApplication([])


class ChatBadgeVisibilityTests(unittest.TestCase):
    def test_badges_never_rendered_before_nick(self) -> None:
        cases = [
            {
                "platform": "twitch",
                "content": "oi",
                "badges_html": chips_html([("SUB 12", "#f59e0b")]),
                "sender": {"username": "Twitch-rec", "display_name": "Twitch-rec"},
            },
            {
                "platform": "youtube",
                "content": "oi",
                "badges_html": chips_html([("MEMBRO 6", "#22c55e"), ("VOCÊ", "#ff7a1a")]),
                "sender": {"username": "fulano"},
            },
            {
                "platform": "kick",
                "content": "oi",
                "sender": {
                    "username": "ciclano",
                    "identity": {
                        "badges": [{"type": "moderator", "name": "moderator"}],
                        "badges_v2": [{"name": "subscriber", "image_url": "https://cdn/badge.png"}],
                    },
                },
            },
        ]
        for msg in cases:
            html = render_message_html(msg)
            self.assertNotIn("SUB 12", html)
            self.assertNotIn("MEMBRO", html)
            self.assertNotIn("VOCÊ", html)
            self.assertNotIn("MOD", html)
            self.assertNotIn("badge:///", html)
            self.assertIn(msg["sender"]["username"], html)


class YouTubeLikeOverlayTests(unittest.TestCase):
    def test_overlay_state_and_text(self) -> None:
        ov = YouTubeLikeOverlay()
        ov.set_state(False, False, "1,2 mil")
        self.assertFalse(ov.like_btn.isChecked())
        self.assertEqual(ov.like_btn.text(), "Gostar  1,2 mil")
        self.assertTrue(ov.like_btn.isEnabled())
        ov.set_state(True, False, "1,3 mil", busy=True)
        self.assertTrue(ov.like_btn.isChecked())
        self.assertFalse(ov.dislike_btn.isChecked())
        self.assertEqual(ov.like_btn.text(), "Gostei  1,3 mil")
        self.assertFalse(ov.like_btn.isEnabled())
        self.assertFalse(ov.dislike_btn.isEnabled())
        ov.hide()
        ov.deleteLater()


if __name__ == "__main__":
    unittest.main()
