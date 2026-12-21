"""Testes de emotes nativos/externos (7TV, BTTV, FFZ), renderização e animação."""

from __future__ import annotations

import os
import time
import unittest
from io import BytesIO
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QTextDocument
from PySide6.QtWidgets import QApplication

from liveview.emote_providers import (
    ExternalEmote,
    ExternalEmoteSet,
    _7tv_items,
    _bttv_item,
    _ffz_item,
    _ffz_sets,
    load_external_emotes,
)
from liveview.emotes import Emote, build_emote_sections, external_extras, external_sections
from liveview.images import Animation, decode_animation_bytes, decode_first_frame
from liveview.chat_utils import body_from_parts, render_content_html, render_message_html


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _gif_bytes(colors=("red", "green", "blue"), size=(20, 20), duration=100) -> bytes:
    frames = [Image.new("RGB", size, c) for c in colors]
    buf = BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:],
                   duration=duration, loop=0)
    return buf.getvalue()


def _png_bytes(color="blue", size=(16, 16)) -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class ExternalEmoteSetTests(unittest.TestCase):
    def test_split_text_respects_word_boundaries_and_punctuation(self) -> None:
        ext = ExternalEmoteSet([
            ExternalEmote("Kappa", "https://cdn/k.png"),
            ExternalEmote(":tf:", "https://cdn/t.png"),
            ExternalEmote("PepeHands", "https://cdn/p.gif", True, "7tv"),
        ])
        parts = ext.split_text("Kappa Kappa123 xKappa :tf: PepeHands!")
        self.assertEqual([k for k, _ in parts], ["emote", "text", "emote", "text", "emote", "text"])
        self.assertEqual(parts[0][1].code, "Kappa")
        self.assertEqual(parts[1][1], " Kappa123 xKappa ")
        self.assertEqual(parts[2][1].code, ":tf:")
        self.assertEqual(parts[4][1].code, "PepeHands")
        self.assertTrue(parts[4][1].animated)
        self.assertEqual(parts[5][1], "!")

    def test_longest_code_wins(self) -> None:
        ext = ExternalEmoteSet([
            ExternalEmote("Cat", "https://cdn/cat.png"),
            ExternalEmote("CatJAM", "https://cdn/catjam.gif"),
        ])
        parts = ext.split_text("CatJAM Cat")
        self.assertEqual([v.code for k, v in parts if k == "emote"], ["CatJAM", "Cat"])

    def test_dict_conversion_in_rendering(self) -> None:
        html = render_content_html(
            "oi Kappa [emote:42:fire]",
            external={"Kappa": "https://cdn/k.png"},
        )
        self.assertIn("badge:///https%3A%2F%2Fcdn%2Fk.png", html)
        self.assertIn("emote:///42/fire", html)
        self.assertIn("oi ", html)


class ProviderParsingTests(unittest.TestCase):
    def test_7tv_items_use_animated_webp_and_flags(self) -> None:
        raw = {"emotes": [
            {"name": "SteerR", "data": {
                "id": "01FHPDFPMG000DWASEV07BSCYM", "name": "SteerR", "animated": True,
                "host": {"url": "//cdn.7tv.app/emote/01FHPDFPMG000DWASEV07BSCYM",
                         "files": [{"name": "2x.gif"}, {"name": "2x.webp"}]},
            }},
            {"name": "Fallback", "data": {"id": "abc", "name": "Fallback", "animated": False}},
        ]}
        items = _7tv_items(raw)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].code, "SteerR")
        self.assertTrue(items[0].animated)
        self.assertEqual(items[0].url, "https://cdn.7tv.app/emote/01FHPDFPMG000DWASEV07BSCYM/2x.webp")
        self.assertEqual(items[1].url, "https://cdn.7tv.app/emote/abc/2x.webp")
        self.assertFalse(items[1].animated)

    def test_7tv_user_emote_set(self) -> None:
        raw = {"emote_set": {"emotes": [
            {"name": "Clap", "data": {"id": "x1", "name": "Clap", "animated": True,
                                      "host": {"url": "https://cdn.7tv.app/emote/x1",
                                               "files": [{"name": "2x.webp"}]}}},
        ]}}
        items = _7tv_items(raw)
        self.assertEqual([e.code for e in items], ["Clap"])
        self.assertEqual(items[0].provider, "7tv")

    def test_bttv_item_animated(self) -> None:
        item = _bttv_item({"id": "566ca38765dbbdab32ec0560", "code": "SourPls",
                           "imageType": "gif", "animated": True})
        self.assertIsNotNone(item)
        self.assertEqual(item.code, "SourPls")
        self.assertTrue(item.animated)
        self.assertEqual(item.url, "https://cdn.betterttv.net/emote/566ca38765dbbdab32ec0560/2x.gif")
        self.assertEqual(item.provider, "bttv")
        self.assertIsNone(_bttv_item({"code": "sem-id"}))

    def test_ffz_item_static_animated_and_hidden(self) -> None:
        static = _ffz_item({"name": "YooHoo", "urls": {"1": "https://cdn/1", "2": "https://cdn/2"}})
        self.assertEqual(static.url, "https://cdn/2")
        self.assertFalse(static.animated)
        anim = _ffz_item({"name": "Dança", "urls": {"2": "https://cdn/static"},
                          "animated": {"1": "https://cdn/a1", "2": "https://cdn/a2"}})
        self.assertEqual(anim.url, "https://cdn/a2")
        self.assertTrue(anim.animated)
        self.assertIsNone(_ffz_item({"name": "X", "hidden": True, "urls": {"2": "u"}}))
        self.assertIsNone(_ffz_item({"name": "Mod", "modifier": True, "urls": {"2": "u"}}))

    def test_ffz_sets_default_only(self) -> None:
        raw = {
            "default_sets": [3],
            "sets": {
                "3": {"emoticons": [{"name": "Global", "urls": {"2": "u1"}}]},
                "9": {"emoticons": [{"name": "Other", "urls": {"2": "u2"}}]},
            },
        }
        self.assertEqual([e.code for e in _ffz_sets(raw, default_only=True)], ["Global"])
        self.assertEqual([e.code for e in _ffz_sets(raw, default_only=False)], ["Global", "Other"])

    def test_load_external_emotes_uses_platform_ids_and_priority(self) -> None:
        calls: list[tuple] = []

        def fake_cached(key, fn):
            calls.append(key)
            return {
                ("7tv", "global"): [ExternalEmote("Global7", "u1", False, "7tv")],
                ("bttv", "global"): [ExternalEmote("GlobalB", "u2", False, "bttv")],
                ("ffz", "global"): [],
                ("7tv", "twitch", "123"): [ExternalEmote("Chan7", "u3", True, "7tv")],
                ("bttv", "twitch", "123"): [ExternalEmote("Global7", "u-override", False, "bttv")],
                ("ffz", "room", "login"): [ExternalEmote("RoomF", "u4", False, "ffz")],
                ("7tv", "kick", "999"): [ExternalEmote("Kick7", "u5", True, "7tv")],
            }.get(key, [])

        with mock.patch("liveview.emote_providers._cached", side_effect=fake_cached):
            twitch_items = load_external_emotes("twitch", channel_id="123", channel_login="Login")
            by_code = {e.code: e for e in twitch_items}
            self.assertEqual(by_code["Global7"].url, "u-override")
            self.assertEqual(by_code["Chan7"].url, "u3")
            self.assertEqual(by_code["RoomF"].url, "u4")
            self.assertIn(("7tv", "twitch", "123"), calls)
            self.assertIn(("bttv", "twitch", "123"), calls)
            self.assertIn(("ffz", "room", "login"), calls)

            calls.clear()
            kick_items = load_external_emotes("kick", channel_id="999")
            by_code = {e.code: e for e in kick_items}
            self.assertEqual(by_code["Kick7"].url, "u5")
            self.assertIn(("7tv", "kick", "999"), calls)
            self.assertNotIn(("bttv", "twitch", "999"), calls)

    def test_external_sections_and_extras(self) -> None:
        items = [
            ExternalEmote("Bttv1", "u1", False, "bttv"),
            ExternalEmote("Seven1", "u2", True, "7tv"),
        ]
        sections = external_sections(items)
        self.assertEqual([s["key"] for s in sections], ["7tv", "bttv"])
        extras = external_extras(items)
        self.assertEqual(list(extras), ["7tv", "bttv"])
        self.assertTrue(extras["7tv"][1][0].match_text)
        self.assertEqual(extras["7tv"][1][0].insert_text, "Seven1")
        merged = build_emote_sections([], [], include_unicode=True, extras=extras)
        self.assertEqual([s["key"] for s in merged], ["7tv", "bttv", "unicode"])


class AnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_app()

    def test_decode_animated_gif_and_frame_index(self) -> None:
        data = _gif_bytes()
        first, count, animated = decode_first_frame(data)
        self.assertFalse(first.isNull())
        self.assertEqual(count, 3)
        self.assertTrue(animated)
        anim = decode_animation_bytes(data)
        self.assertIsNotNone(anim)
        self.assertEqual(len(anim.frames), 3)
        self.assertTrue(all(d > 0 for d in anim.delays))
        self.assertEqual(anim.total_duration, sum(anim.delays))
        self.assertEqual(anim.frame_index(0), 0)
        self.assertEqual(anim.frame_index(anim.delays[0] + 1), 1)
        self.assertEqual(anim.frame_index(anim.total_duration + 1), 0)

    def test_static_png_is_not_animation(self) -> None:
        data = _png_bytes()
        first, count, animated = decode_first_frame(data)
        self.assertFalse(first.isNull())
        self.assertEqual(count, 1)
        self.assertFalse(animated)
        self.assertIsNone(decode_animation_bytes(data))

    def test_animation_scales_large_frames(self) -> None:
        data = _gif_bytes(size=(120, 80))
        anim = decode_animation_bytes(data, max_dim=56)
        self.assertIsNotNone(anim)
        self.assertLessEqual(max(anim.frames[0].width(), anim.frames[0].height()), 56)


class RenderMessageExternalTests(unittest.TestCase):
    def test_twitch_body_parts_rerendered_with_external(self) -> None:
        msg = {
            "platform": "twitch",
            "content": "Kappa oi",
            "body_html": "<span>fallback-sem-externo</span>",
            "body_parts": [
                ("text", "Kappa oi "),
                ("img", "https://static-cdn.jtvnw.net/emoticons/v2/25/default/dark/2.0", "Kappa"),
            ],
            "sender": {"username": "u"},
        }
        ext = {"Kappa": ExternalEmote("Kappa", "https://cdn/7tv/kappa.webp", True, "7tv")}
        html = render_message_html(msg, external_emotes=ext)
        self.assertNotIn("fallback-sem-externo", html)
        self.assertIn("badge:///https%3A%2F%2Fcdn%2F7tv%2Fkappa.webp", html)
        self.assertIn("badge:///https%3A%2F%2Fstatic-cdn.jtvnw.net%2Femoticons%2Fv2%2F25%2Fdefault%2Fdark%2F2.0", html)
        self.assertIn("alt=\"Kappa\"", html)
        fallback = render_message_html(msg, external_emotes=None)
        self.assertIn("fallback-sem-externo", fallback)

    def test_body_from_parts_external_text(self) -> None:
        html = body_from_parts(
            [("text", "PepeHands"), ("img", "https://cdn/x.png", "x")],
            external=[ExternalEmote("PepeHands", "https://cdn/p.gif", True, "bttv")],
        )
        self.assertIn("badge:///https%3A%2F%2Fcdn%2Fp.gif", html)
        self.assertIn("badge:///https%3A%2F%2Fcdn%2Fx.png", html)

    def test_kick_message_with_external(self) -> None:
        msg = {
            "platform": "kick",
            "content": "Kappa [emote:37222:yay]",
            "sender": {"username": "u"},
        }
        html = render_message_html(
            msg, external_emotes={"Kappa": Emote("Kappa", "Kappa", "https://cdn/k.png", "7tv",
                                                 insert_text="Kappa ", match_text=True)},
        )
        self.assertIn("badge:///https%3A%2F%2Fcdn%2Fk.png", html)
        self.assertIn("emote:///37222/yay", html)


class _FakeLoader(QObject):
    loaded = Signal(str, QImage)
    animationLoaded = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.anims: dict[str, Animation] = {}

    def get(self, url):
        return None

    def get_animation(self, url):
        return self.anims.get(url)


class _FakeAdapter:
    """Adaptador mínimo só para exercitar o ChatPanel sem rede."""

    from PySide6.QtCore import QObject as _QObject

    def __init__(self):
        from liveview.platforms.base import ChatAdapter

        self._adapter = ChatAdapter()
        self.platform = "twitch"
        self.platform_name = "Twitch"
        self.supports_emotes = True
        self.message_limits = (500, 2048)

    def __getattr__(self, name):
        return getattr(self._adapter, name)

    def start(self, channel, account):
        self.channel = channel

    def stop(self):
        pass

    def send(self, content, ref):
        pass

    def pending_message(self, content, account):
        return None

    def deleteLater(self):
        pass


class MessageViewAnimationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = _ensure_app()

    def _frames(self):
        a = QImage(10, 10, QImage.Format_ARGB32)
        a.fill(QColor("red"))
        b = QImage(10, 10, QImage.Format_ARGB32)
        b.fill(QColor("green"))
        return Animation(frames=[a, b], delays=[100, 100])

    def test_message_view_attach_and_tick(self) -> None:
        from liveview.chat import MessageView

        view = MessageView(None)
        view.set_html('<img src="badge:///https%3A%2F%2Fx%2Fa.gif" height="20"> oi')
        anim = self._frames()
        self.assertTrue(view.attach_animation("https://x/a.gif", anim))
        self.assertTrue(view.has_animations)
        start = view._anims["https://x/a.gif"].start_ms
        self.assertTrue(view.tick_animations(start + 120))
        self.assertEqual(view._anims["https://x/a.gif"].frame_idx, 1)
        img = view.loadResource(QTextDocument.ImageResource, QUrl("badge:///https%3A%2F%2Fx%2Fa.gif"))
        self.assertEqual(img.pixelColor(5, 5).name(), "#008000")
        self.assertFalse(view.tick_animations(start + 130))
        self.assertFalse(view.attach_animation("https://x/missing.gif", anim))
        view.deleteLater()

    def test_chat_panel_rerenders_and_animates_external_emotes(self) -> None:
        from liveview.chat import ChatPanel
        from liveview.chat_utils import image_res_url

        loader = _FakeLoader()
        panel = ChatPanel(loader)
        adapter = _FakeAdapter()
        panel.open(adapter, {"slug": "canal", "id": 1}, None)
        try:
            msg = {
                "id": "m1", "platform": "twitch", "content": "Kappa",
                "body_html": "<span>sem-externo</span>",
                "body_parts": [("text", "Kappa")],
                "sender": {"username": "u"},
            }
            adapter.messageReceived.emit(msg)
            view = panel._msg_views["m1"]
            self.assertIn("sem-externo", view._html)

            emote = Emote(id="Kappa", name="Kappa", url="https://cdn/k.gif", section="7tv",
                          insert_text="Kappa ", match_text=True, animated=True, provider="7tv")
            sections = [{"key": "7tv", "title": "7TV", "emotes": [emote]}]
            adapter.emotesReady.emit(sections)
            self.assertIn(image_res_url("https://cdn/k.gif"), view._html)

            anim = self._frames()
            loader.anims["https://cdn/k.gif"] = anim
            loader.animationLoaded.emit("https://cdn/k.gif")
            self.assertTrue(view.has_animations)
            self.assertTrue(panel._anim_timer.isActive())
            panel._on_anim_tick()
            self.assertEqual(view._anims["https://cdn/k.gif"].frame_idx, 0)
            self.assertTrue(panel._anim_timer.isActive())
        finally:
            panel.close()
            panel.deleteLater()
        self.assertFalse(panel._anim_timer.isActive())


if __name__ == "__main__":
    unittest.main()
