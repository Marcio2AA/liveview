"""YouTube: resolução rápida com uma única extração do yt-dlp e cache para trocas.

Antes, ``resolve()`` chamava o yt-dlp duas vezes (uma para listar formatos e outra
para gerar as URLs), além de esperar ``available_at``. Agora a primeira extração já
fornece todas as URLs; trocas de qualidade/áudio usam um cache curto.
"""

import time
import unittest
from unittest.mock import patch

from liveview.platforms.base import StreamRequest
from liveview.platforms.youtube import YouTubeAPIError, YouTubeAdapter

UA = "TestAgent/1.0"


def _video_fmt(fid, height, *, url=None, available_at=0.0):
    f = {
        "format_id": fid, "height": height, "fps": 30, "vcodec": "av01.0.08M.08", "acodec": "none",
        "protocol": "https", "tbr": 2000 + height, "format_note": f"{height}p",
        "http_headers": {"User-Agent": UA},
    }
    if url is not None:
        f["url"] = url
    if available_at:
        f["available_at"] = available_at
    return f


def _audio_fmt(fid, lang, *, url, note, original=False, available_at=0.0):
    f = {
        "format_id": fid, "vcodec": "none", "acodec": "opus", "protocol": "https",
        "language": lang, "format_note": note, "language_preference": 10 if original else -1,
        "abr": 128, "http_headers": {"User-Agent": UA}, "url": url,
    }
    if available_at:
        f["available_at"] = available_at
    return f


def _muxed_fmt(fid="18", height=360, *, url="https://media/muxed", available_at=0.0):
    f = {
        "format_id": fid, "height": height, "fps": 30, "vcodec": "avc1", "acodec": "mp4a.40.2",
        "protocol": "https", "tbr": 500, "format_note": f"{height}p", "url": url,
        "http_headers": {"User-Agent": UA},
    }
    if available_at:
        f["available_at"] = available_at
    return f


def _vod_info(*, urls=True, wait_base=1001.0):
    u = (lambda name: f"https://media/{name}") if urls else (lambda _name: None)
    return {
        "id": "VID12345678", "title": "Vídeo de teste", "channel": "Canal", "channel_id": "UC123",
        "duration": 125.0, "is_live": False,
        "formats": [
            _video_fmt("399", 1080, url=u("v1080"), available_at=wait_base),
            _video_fmt("398", 720, url=u("v720"), available_at=wait_base + 9),
            _video_fmt("397", 480, url=u("v480"), available_at=wait_base + 20),
            _muxed_fmt(),
            _audio_fmt("251-1", "en", url=u("a-en"), note="English original (default)", original=True,
                       available_at=wait_base + 1),
            _audio_fmt("251-2", "pt", url=u("a-pt"), note="Portuguese", available_at=wait_base + 1),
        ],
    }


def _live_info(*, urls=True):
    u = (lambda name: f"https://media/{name}") if urls else (lambda _name: None)
    def hls(fid, height, name, wait=0.0):
        f = {
            "format_id": fid, "height": height, "fps": 30, "vcodec": "avc1", "acodec": "mp4a.40.2",
            "protocol": "m3u8_native", "tbr": 3000, "format_note": f"{height}p",
            "http_headers": {"User-Agent": UA},
        }
        if u(name):
            f["url"] = u(name)
        if wait:
            f["available_at"] = wait
        return f
    return {
        "id": "LIVE1234567", "title": "Live de teste", "channel": "Canal", "channel_id": "UC123",
        "is_live": True, "duration": None,
        "formats": [hls("96", 1080, "live1080", 1001.0), hls("95", 720, "live720", 1001.0)],
    }


class _FakeExtractor:
    """Substitui ``_fmt`` e registra cada chamada ao yt-dlp."""

    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, selector, video_id, cookies):
        self.calls.append((selector, video_id))
        if not self.results:
            raise AssertionError("extração inesperada")
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class ResolveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.yt = YouTubeAdapter()
        self.yt.account = None
        self.yt.client.clear_auth()
        self.req = StreamRequest(platform="youtube", kind="video", id="VID12345678", title="Vídeo")
        patcher = patch("liveview.platforms.youtube.time.time", return_value=1000.0)
        self.mock_time = patcher.start()
        self.addCleanup(patcher.stop)
        sleeper = patch("liveview.platforms.youtube.time.sleep")
        self.mock_sleep = sleeper.start()
        self.addCleanup(sleeper.stop)

    def test_vod_initial_resolves_with_a_single_extraction(self) -> None:
        fake = _FakeExtractor([_vod_info()])
        self.yt._fmt = fake
        plan = self.yt.resolve(self.req)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(plan.url, "https://media/v1080")
        self.assertEqual(plan.audio_url, "https://media/a-en")
        self.assertEqual(plan.user_agent, UA)
        self.assertFalse(plan.is_live)
        self.assertEqual([v.id for v in plan.variants[:2]], ["1080p", "720p"])
        self.assertEqual(plan.selected_variant, "")
        self.assertEqual(plan.selected_audio, "en")
        self.assertEqual(plan.extra["format_id"], "399")
        # espera só pelos formatos escolhidos (1080p em 1001 e áudio en em 1002),
        # ignorando 720p/480p que ficam disponíveis bem depois
        self.assertEqual(self.mock_sleep.call_count, 1)
        self.assertAlmostEqual(self.mock_sleep.call_args.args[0], 2.6, places=3)

    def test_quality_switch_reuses_extraction_and_selects_raw_urls(self) -> None:
        fake = _FakeExtractor([_vod_info()])
        self.yt._fmt = fake
        first = self.yt.resolve(self.req)
        self.assertEqual(len(fake.calls), 1)
        self.mock_sleep.reset_mock()
        plan = self.yt.resolve(self.req, variant_id="720p")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(plan.url, "https://media/v720")
        self.assertEqual(plan.audio_url, "https://media/a-en")
        self.assertEqual(plan.selected_variant, "720p")
        self.assertEqual(plan.extra["format_id"], "398")
        # a URL de 720p já estava disponível (available_at em 1010 > 1000 ainda espera)
        self.assertEqual(self.mock_sleep.call_count, 1)
        # depois do horário de disponibilidade não espera mais
        self.mock_sleep.reset_mock()
        self.mock_time.return_value = 1030.0
        self.yt._play_cache[next(iter(self.yt._play_cache))]["ts"] = time.monotonic()
        plan = self.yt.resolve(self.req, variant_id="480p", audio_id="pt")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(plan.url, "https://media/v480")
        self.assertEqual(plan.audio_url, "https://media/a-pt")
        self.assertEqual(plan.selected_audio, "pt")
        self.mock_sleep.assert_not_called()
        self.assertNotEqual(plan.url, first.url)

    def test_expired_or_nearly_expired_cache_forces_new_extraction(self) -> None:
        fake = _FakeExtractor([_vod_info(), _vod_info(), _vod_info()])
        self.yt._fmt = fake
        self.yt.resolve(self.req)
        key = next(iter(self.yt._play_cache))
        self.yt._play_cache[key]["expires_at"] = time.time() + 10.0  # expira em menos de 30 s
        self.yt.resolve(self.req, variant_id="720p")
        self.assertEqual(len(fake.calls), 2)
        # cache por idade também expira
        self.yt._play_cache[key]["expires_at"] = float("inf")
        self.yt._play_cache[key]["ts"] -= self.yt.PLAY_CACHE_TTL_S + 1.0
        self.yt.resolve(self.req, variant_id="720p")
        self.assertEqual(len(fake.calls), 3)

    def test_initial_load_never_uses_cache(self) -> None:
        fake = _FakeExtractor([_vod_info(), _vod_info()])
        self.yt._fmt = fake
        self.yt.resolve(self.req)
        self.yt.resolve(self.req)  # recarga/abertura inicial: sempre extração nova
        self.assertEqual(len(fake.calls), 2)

    def test_live_resolves_with_single_extraction_and_no_audio_track(self) -> None:
        fake = _FakeExtractor([_live_info()])
        self.yt._fmt = fake
        req = StreamRequest(platform="youtube", kind="video", id="LIVE1234567")
        plan = self.yt.resolve(req)
        self.assertEqual(len(fake.calls), 1)
        self.assertTrue(plan.is_live)
        self.assertEqual(plan.url, "https://media/live1080")
        self.assertEqual(plan.audio_url, "")
        self.assertEqual([v.id for v in plan.variants], ["1080p", "720p"])
        self.assertEqual([a.id for a in plan.audio_tracks], [])
        self.assertEqual(plan.selected_audio, "")
        # troca de qualidade da live também sai do cache
        plan2 = self.yt.resolve(req, variant_id="720p")
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(plan2.url, "https://media/live720")
        self.assertEqual(plan2.selected_variant, "720p")

    def test_live_offers_4k_and_auto_stays_on_hls(self) -> None:
        info = _live_info()
        for fid, height in (("315", 2160), ("308", 1440), ("303", 1080)):
            info["formats"].append({**_video_fmt(fid, height, url=f"https://media/{fid}"), "fps": 60,
                                    "format_note": f"{height}p60 (incomplete)"})
        fake = _FakeExtractor([info])
        self.yt._fmt = fake
        req = StreamRequest(platform="youtube", kind="live", id="LIVE1234567")
        self.assertEqual([v.id for v in self.yt.resolve(req).variants], ["1080p", "720p"])   # sem som não há como tocar
        info["formats"].append(_audio_fmt("140", None, url="https://media/140", note="medium"))
        self.yt._clear_play_cache()
        fake.results.append(info)
        plan = self.yt.resolve(req)
        self.assertEqual([v.id for v in plan.variants], ["2160p60", "1440p60", "1080p", "720p"])
        self.assertEqual((plan.url, plan.audio_url), ("https://media/live1080", ""))
        with patch("liveview.platforms.youtube.yt_live.open_live", return_value=("http://v", "http://a")) as opened:
            plan = self.yt.resolve(req, variant_id="2160p60")
        self.assertEqual((plan.url, plan.audio_url, plan.selected_variant), ("http://v", "http://a", "2160p60"))
        self.assertEqual([a["url"] for a in opened.call_args.args], ["https://media/315", "https://media/140"])

    def test_missing_url_falls_back_to_selector_extraction(self) -> None:
        info = _vod_info(urls=False)
        fb = {
            "id": "VID12345678", "title": "Vídeo de teste", "is_live": False,
            "requested_formats": [
                _video_fmt("399", 1080, url="https://fallback/v1080", available_at=1001.0),
                _audio_fmt("251-1", "en", url="https://fallback/a-en", note="original", original=True,
                           available_at=1001.0),
            ],
            "formats": [],
        }
        fake = _FakeExtractor([info, fb])
        self.yt._fmt = fake
        plan = self.yt.resolve(self.req)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(fake.calls[1][0], "bestvideo+bestaudio[language=en]/bestvideo+bestaudio/best")
        self.assertEqual(plan.url, "https://fallback/v1080")
        self.assertEqual(plan.audio_url, "https://fallback/a-en")

    def test_extraction_failure_is_not_cached(self) -> None:
        fake = _FakeExtractor([YouTubeAPIError("falhou")])
        self.yt._fmt = fake
        with self.assertRaises(YouTubeAPIError):
            self.yt.resolve(self.req)
        self.assertEqual(self.yt._play_cache, {})

    def test_cookie_refresh_retries_once_and_invalidates_cache(self) -> None:
        self.yt.client.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}
        fake = _FakeExtractor([YouTubeAPIError("bot"), _vod_info()])
        self.yt._fmt = fake

        def refresh() -> bool:
            self.yt.client.cookies = {"LOGIN_INFO": "x2", "SAPISID": "y2"}
            self.yt._clear_play_cache()
            return True

        self.yt._refresh_playback_cookies = refresh
        plan = self.yt.resolve(self.req)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(plan.url, "https://media/v1080")

    def test_switching_account_clears_cache(self) -> None:
        fake = _FakeExtractor([_vod_info()])
        self.yt._fmt = fake
        self.yt.resolve(self.req)
        self.assertTrue(self.yt._play_cache)
        with patch("liveview.platforms.youtube.config.clear_auth"):
            self.yt.logout()
        self.assertEqual(self.yt._play_cache, {})


if __name__ == "__main__":
    unittest.main()
