"""Velocidade por mídia, volta para a qualidade Automática e mensagem fixada da Kick no histórico."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

_APP = QApplication.instance() or QApplication([])

from liveview import multiview, video
from liveview.multiview import MultiViewWidget
from liveview.platforms.base import PlaybackPlan, StreamRequest, Variant
from liveview.platforms.kick import KickChatAdapter

VARIANTS = [Variant(id="q0", label="1080p"), Variant(id="q1", label="480p")]


def plan(variant: str = "", *, live: bool = False) -> PlaybackPlan:
    return PlaybackPlan(url="https://exemplo.invalid/v.m3u8", is_live=live, variants=VARIANTS, selected_variant=variant)


class SpeedAndQualityTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.resolves: list = []
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": tmp.name}),
                  mock.patch.object(video, "_x11_load", lambda: False),
                  mock.patch.object(multiview, "run_async", lambda work, **k: self.resolves.append((work, k)))):
            p.start()
            self.addCleanup(p.stop)
        self.mv = MultiViewWidget(None)
        self.addCleanup(lambda: _APP.sendPostedEvents(None, QEvent.DeferredDelete))
        self.addCleanup(self.mv.shutdown)
        self.mv.adapter = mock.Mock()
        self.slot = self.mv.slots[0]
        self.slot.player = mock.Mock(time_pos=0.0, duration=0.0, volume=100, paused=False, eof=False)
        self.slot._started = True

    def finish_resolve(self, result: PlaybackPlan) -> None:
        self.resolves.pop()[1]["on_done"](result)

    def open(self, kind: str, ident: str, result: PlaybackPlan) -> None:
        self.mv.load_stream(StreamRequest(platform="kick", kind=kind, id=ident, title=ident), slot=0)
        self.finish_resolve(result)

    def choose_quality(self, variant_id: str | None, result: PlaybackPlan) -> None:
        self.mv._on_quality_changed(self.mv.quality_combo.findData(variant_id) if variant_id else 0)
        self.mv.adapter.resolve.reset_mock()
        self.resolves[-1][0]()
        self.assertEqual(self.mv.adapter.resolve.call_args.kwargs["variant_id"], variant_id)
        self.finish_resolve(result)

    def set_speed(self, rate: float) -> None:
        self.mv._on_speed_changed(self.mv.speed_combo.findData(rate))
        self.assertEqual(self.slot.speed, rate)

    def test_live_depois_de_video_acelerado_abre_em_1x(self) -> None:
        self.open("vod", "a", plan())
        self.set_speed(2.0)
        self.open("live", "b", plan(live=True))
        self.assertEqual(self.slot.player.set_speed.call_args.args, (1.0,))
        self.assertEqual(self.mv.speed_combo.currentData(), 1.0)

    def test_tela_fechada_nao_guarda_a_velocidade(self) -> None:
        self.open("vod", "a", plan())
        self.set_speed(2.0)
        self.mv.close_slot(0)
        self.open("vod", "b", plan())
        self.assertEqual(self.slot.player.set_speed.call_args.args, (1.0,))

    def test_trocar_a_qualidade_mantem_a_velocidade(self) -> None:
        self.open("vod", "a", plan())
        self.set_speed(2.0)
        self.choose_quality("q1", plan("q1"))
        self.assertEqual(self.slot.player.set_speed.call_args.args, (2.0,))

    def test_voltar_para_automatica_desmarca_a_qualidade_antiga(self) -> None:
        self.open("live", "a", plan(live=True))
        self.choose_quality("q1", plan("q1", live=True))
        self.assertEqual(self.mv.quality_combo.currentData(), "q1")
        self.choose_quality(None, plan(live=True))
        self.assertIsNone(self.slot.variant_id)
        self.assertEqual(self.mv.quality_combo.currentIndex(), 0)

    def test_recarregar_mantem_a_qualidade_escolhida(self) -> None:
        self.open("live", "a", plan(live=True))
        self.choose_quality("q1", plan("q1", live=True))
        self.mv.reload_slot(0, variant_id=None, audio_id=None)
        self.resolves[-1][0]()
        self.assertEqual(self.mv.adapter.resolve.call_args.kwargs["variant_id"], "q1")
        self.finish_resolve(plan("q1", live=True))
        self.assertEqual(self.slot.variant_id, "q1")


class KickPinnedHistoryTests(unittest.TestCase):
    MESSAGE = {"id": "m1", "content": "leiam as regras", "sender": {"username": "mod"}}

    def pinned_from_history(self, pinned) -> list:
        adapter = KickChatAdapter(mock.Mock())
        got: list = []
        adapter.pinnedChanged.connect(got.append)
        adapter._channel = {"id": 1}
        adapter._on_history({"messages": [], "pinned": pinned}, adapter._gen, initial=True)
        return got

    def test_mensagem_embrulhada(self) -> None:
        got = self.pinned_from_history({"message": dict(self.MESSAGE), "duration": 1200})
        self.assertEqual(got, [{**self.MESSAGE, "platform": "kick"}])

    def test_mensagem_direta(self) -> None:
        self.assertEqual(self.pinned_from_history(dict(self.MESSAGE)), [{**self.MESSAGE, "platform": "kick"}])

    def test_sem_mensagem_fixada(self) -> None:
        self.assertEqual(self.pinned_from_history(None), [None])


if __name__ == "__main__":
    unittest.main()
