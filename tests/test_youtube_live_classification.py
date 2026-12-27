"""YouTube: VOD de live encerrada e vídeo normal não podem ser tratados como live.

O avatar de um canal que está ao vivo agora ganha ``liveBadgeText``; isso não torna
live um VOD de live encerrada nem um vídeo normal do mesmo canal. Antes, o parser
usava esse selo do avatar e o item virava ``kind="live"``: o app abria o chat/replay
e, quando o replay terminava (~20 s) ou o check de live rodava (45 s), fechava o player.
"""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.multiview import MultiViewWidget
from liveview.platforms.base import PlaybackPlan, StreamRequest
from liveview.platforms.youtube import (
    YouTubeAdapter,
    YouTubeChatAdapter,
    parse_lockup,
)
from liveview.playerpage import PlayerController
from liveview.workspace_youtube import _yt_item

_APP = QApplication.instance() or QApplication([])


def _lockup(
    vid: str,
    *,
    title: str = "Vídeo",
    badge_text: str | None = "21:14",
    badge_style: str = "THUMBNAIL_OVERLAY_BADGE_STYLE_DEFAULT",
    avatar_live_badge: str | None = "AO VIVO",
    avatar_click_video: str | None = None,
) -> dict:
    """Monta um ``lockupViewModel`` mínimo, no formato dos feeds atuais do YouTube."""
    overlays = []
    if badge_text is not None:
        overlays.append({
            "thumbnailBottomOverlayViewModel": {
                "badges": [{"thumbnailBadgeViewModel": {"text": badge_text, "badgeStyle": badge_style}}]
            }
        })
    image: dict = {
        "decoratedAvatarViewModel": {
            "a11yLabel": "Acessar o canal",
            "avatar": {"avatarViewModel": {"image": {}}},
        }
    }
    if avatar_live_badge is not None:
        av = image["decoratedAvatarViewModel"]
        av["liveData"] = {"liveBadgeText": avatar_live_badge}
        av["rendererContext"] = {
            "commandContext": {
                "onTap": {
                    "innertubeCommand": {
                        "watchEndpoint": {"videoId": avatar_click_video or vid}
                    }
                }
            }
        }
    return {
        "contentId": vid,
        "contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
        "metadata": {
            "lockupMetadataViewModel": {
                "title": {"content": title},
                "metadata": {"contentMetadataViewModel": {
                    "metadataRows": [{"metadataParts": [{"text": {"content": "Canal"}}]}]
                }},
                "image": image,
            }
        },
        "contentImage": {"thumbnailViewModel": {"image": {"sources": []}, "overlays": overlays}},
    }


class LockupClassificationTests(unittest.TestCase):
    def test_vod_de_live_encerrada_com_canal_ao_vivo_nao_e_live(self) -> None:
        lv = _lockup("TrKdR2FPN18", title="AO VIVO: BRASÍLIA X BAURU | NBB",
                     badge_text="2:15:30", avatar_click_video="cUXLMQvHbTw")
        item = parse_lockup(lv)
        self.assertIsNotNone(item)
        self.assertFalse(item["live"])
        self.assertEqual(item["duration_text"], "2:15:30")

    def test_video_normal_de_canal_ao_vivo_nao_e_live(self) -> None:
        lv = _lockup("lgGSItdmzxc", title="Esse é o Black Ops 6 em 2026...",
                     badge_text="21:14", avatar_click_video="7zCShAHC3mk")
        item = parse_lockup(lv)
        self.assertFalse(item["live"])
        self.assertEqual(item["duration_text"], "21:14")

    def test_avatar_e_sempre_o_endereco_da_foto(self):
        """Sem duração na miniatura, o bloco do selo do canal ia parar no lugar da foto."""
        foto = "https://yt3.ggpht.com/foto=s68"
        for badge in (None, "21:14"):
            lv = _lockup("b-B7zE2Y1no", badge_text=badge)
            md = lv["metadata"]["lockupMetadataViewModel"]
            view = md["image"]["decoratedAvatarViewModel"]["avatar"]["avatarViewModel"]
            view["image"]["sources"] = [{"url": foto, "width": 68, "height": 68}]
            self.assertEqual(parse_lockup(lv)["avatar"], foto)

    def test_sem_duracao_mas_avatar_aponta_para_outra_live_nao_e_live(self) -> None:
        lv = _lockup("b-B7zE2Y1no", title="Entrevista", badge_text=None,
                     avatar_click_video="cUXLMQvHbTw")
        item = parse_lockup(lv)
        self.assertFalse(item["live"])

    def test_live_verdadeira_continua_live_pelo_selo_da_miniatura(self) -> None:
        lv = _lockup("7zCShAHC3mk", title="Live agora", badge_text="AO VIVO",
                     badge_style="THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE")
        item = parse_lockup(lv)
        self.assertTrue(item["live"])
        self.assertEqual(item["duration_text"], "")

    def test_avatar_com_mesmo_video_serve_de_fallback_para_live(self) -> None:
        lv = _lockup("7zCShAHC3mk", title="Live agora", badge_text=None,
                     avatar_click_video="7zCShAHC3mk")
        self.assertTrue(parse_lockup(lv)["live"])

    def test_avatar_apontando_para_outro_video_nao_marca_live(self) -> None:
        lv = _lockup("lgGSItdmzxc", title="Vídeo normal", badge_text=None,
                     avatar_click_video="7zCShAHC3mk")
        self.assertFalse(parse_lockup(lv)["live"])

    def test_upcoming_nao_e_live(self) -> None:
        lv = _lockup("UPCOMING001", title="Estreia", badge_text="EM BREVE",
                     badge_style="THUMBNAIL_OVERLAY_BADGE_STYLE_UPCOMING",
                     avatar_click_video="cUXLMQvHbTw")
        self.assertFalse(parse_lockup(lv)["live"])

    def test_request_do_vod_vira_video_com_comentarios(self) -> None:
        lv = _lockup("TrKdR2FPN18", title="AO VIVO: BRASÍLIA X BAURU | NBB",
                     badge_text="2:15:30", avatar_click_video="cUXLMQvHbTw")
        item = _yt_item(parse_lockup(lv))
        self.assertEqual(item["kind"], "video")
        self.assertFalse(item["live"])
        yt = object.__new__(YouTubeAdapter)
        req = yt.request_from_item(item)
        self.assertEqual(req.kind, "video")
        self.assertFalse(req.live)


class _Signal:
    def __init__(self) -> None:
        self.emitted: list = []

    def emit(self, *args) -> None:
        self.emitted.append(args)


class _FakeSlot:
    def __init__(self) -> None:
        self.generation = 1
        self.occupied = True
        self.variant_id = None
        self.audio_id = None
        self.plan = None
        self.applied = []

    def apply_plan(self, plan, *, initial: bool, start_pos: float = 0.0) -> None:
        self.plan = plan
        self.applied.append((plan, initial, start_pos))


class _FakeMultiView:
    def __init__(self, slot: _FakeSlot) -> None:
        self.slots = [slot]
        self.streamStarted = _Signal()
        self.streamReloaded = _Signal()

    def _apply_audio_routing(self) -> None:
        pass

    def _sync_quality_combo(self, _slot) -> None:
        pass

    def _sync_audio_combo(self, _slot) -> None:
        pass

    def _sync_controls(self) -> None:
        pass

    def _refresh_focus(self) -> None:
        pass


class PlanReconciliationTests(unittest.TestCase):
    def _apply(self, kind: str, live: bool, plan_is_live: bool, platform: str = "youtube") -> StreamRequest:
        slot = _FakeSlot()
        mv = _FakeMultiView(slot)
        req = StreamRequest(platform=platform, kind=kind, id="VID12345678", url="u",
                            title="", live=live, channel="Canal")
        plan = PlaybackPlan(url="https://cdn/video", title="Título real", is_live=plan_is_live)
        MultiViewWidget._on_plan(mv, 0, 1, req, plan, initial=True, start_pos=0.0,
                                 audio_id=None)
        self.assertEqual(len(mv.streamStarted.emitted), 1)
        return req

    def test_live_da_lista_que_ja_encerrou_vira_video(self) -> None:
        req = self._apply("live", True, False)
        self.assertEqual(req.kind, "video")
        self.assertFalse(req.live)

    def test_video_da_lista_que_entrou_ao_vivo_vira_live(self) -> None:
        req = self._apply("video", False, True)
        self.assertEqual(req.kind, "live")
        self.assertTrue(req.live)

    def test_vod_de_live_encerrada_vira_video(self) -> None:
        req = self._apply("live", True, False)
        self.assertEqual(req.kind, "video")

    def test_outras_plataformas_mantem_o_kind(self) -> None:
        req = self._apply("live", True, False, platform="twitch")
        self.assertEqual(req.kind, "live")
        self.assertFalse(req.live)


class _FakeMVEnd:
    def __init__(self, slot) -> None:
        self.slots = [slot]
        self.ended = []

    def end_live_slot(self, idx: int, reason: str = "") -> None:
        self.ended.append((idx, reason))


class _FakeChatHub:
    def __init__(self) -> None:
        self.closed = []

    def close_chat(self, idx: int) -> None:
        self.closed.append(idx)


class _FakeController:
    def __init__(self, slot) -> None:
        self.mv = _FakeMVEnd(slot)
        self.chat_hub = _FakeChatHub()
        self.synced = 0

    def _sync_chat_visibility(self) -> None:
        self.synced += 1


class ChatEndedGuardTests(unittest.TestCase):
    def _call(self, *, plan: PlaybackPlan, kind: str):
        slot = SimpleNamespace(occupied=True, plan=plan,
                               request=StreamRequest(platform="youtube", kind=kind, id="VID12345678",
                                                     url="u", live=(kind == "live")))
        ctrl = _FakeController(slot)
        PlayerController._on_chat_ended(ctrl, 0, "A live terminou.")
        return ctrl

    def test_fim_do_chat_de_vod_nao_fecha_o_player(self) -> None:
        ctrl = self._call(plan=PlaybackPlan(url="u", is_live=False), kind="video")
        self.assertEqual(ctrl.mv.ended, [])
        self.assertEqual(ctrl.chat_hub.closed, [0])

    def test_replay_em_plano_nao_live_nao_fecha_o_player(self) -> None:
        ctrl = self._call(plan=PlaybackPlan(url="u", is_live=False), kind="live")
        self.assertEqual(ctrl.mv.ended, [])
        self.assertEqual(ctrl.chat_hub.closed, [0])

    def test_fim_do_chat_de_live_verdadeira_fecha_a_tela(self) -> None:
        ctrl = self._call(plan=PlaybackPlan(url="u", is_live=True), kind="live")
        self.assertEqual(ctrl.mv.ended, [(0, "A live terminou.")])
        self.assertEqual(ctrl.chat_hub.closed, [])


class ReplayChatTests(unittest.TestCase):
    def _adapter(self, *, replay: bool):
        a = YouTubeChatAdapter(client=None)
        a._gen = 1
        a._live_ended = False
        a._replay = replay
        ended, statuses, notices = [], [], []
        a.chatEnded.connect(ended.append)
        a.statusChanged.connect(lambda key, detail="": statuses.append((key, detail)))
        a.noticeReceived.connect(lambda text, kind="": notices.append((text, kind)))
        a._finish_live(1, "A live terminou.")
        return ended, statuses, notices

    def test_fim_do_replay_encerra_so_o_chat_sem_chat_ended(self) -> None:
        ended, statuses, notices = self._adapter(replay=True)
        self.assertEqual(ended, [])
        self.assertIn(("offline", "fim do replay"), statuses)
        self.assertTrue(notices)

    def test_fim_de_live_verdadeira_ainda_emite_chat_ended(self) -> None:
        ended, statuses, _notices = self._adapter(replay=False)
        self.assertEqual(ended, ["A live terminou."])
        self.assertIn(("offline", "encerrado"), statuses)


if __name__ == "__main__":
    unittest.main()
