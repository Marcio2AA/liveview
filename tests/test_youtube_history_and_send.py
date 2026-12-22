import os
import time
import unittest
import urllib.parse

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.chat import ChatPanel
from liveview.images import ImageLoader
from liveview.platforms.base import PlaybackPlan, StreamRequest
from liveview.platforms.youtube import YouTubeChatAdapter, YouTubeClient
from liveview.workspace_youtube import YouTubeWorkspace

_APP = QApplication.instance() or QApplication([])

POLL_ID = "ChwKGkNNZl9fZXZBNVpnREZaMlJMUWtkUTVveUx3"


def _open_poll_action(question="Quem ganha?"):
    return {"showLiveChatActionPanelAction": {"panelToShow": {"liveChatActionPanelRenderer": {"contents": {"pollRenderer": {
        "choices": [
            {"text": {"runs": [{"text": "A"}]}, "selected": False, "voteRatio": 0.0, "votePercentage": {"simpleText": "0%"},
             "selectServiceEndpoint": {"sendLiveChatVoteEndpoint": {"params": "SERVER-A"}}},
            {"text": {"runs": [{"text": "B"}]}, "selected": False, "voteRatio": 0.0, "votePercentage": {"simpleText": "0%"},
             "selectServiceEndpoint": {"sendLiveChatVoteEndpoint": {"params": "SERVER-B"}}},
        ],
        "liveChatPollId": POLL_ID,
        "header": {"pollHeaderRenderer": {"pollQuestion": {"runs": [{"text": question}]},
                                          "metadataText": {"runs": [{"text": "@canal • há 1 min. • 0 votos"}]},
                                          "liveChatPollType": "LIVE_CHAT_POLL_TYPE_CREATOR"}},
    }}}}}}


class FakeResponse:
    def __init__(self, status=204, body=""):
        self.status_code = status
        self.text = body

    def json(self):
        return {}


class HistoryBeaconClient(YouTubeClient):
    """Cliente com `player` falso (playbackTracking) e POST do beacon capturado."""

    def __init__(self):
        super().__init__()
        self.cookies = {"LOGIN_INFO": "x", "SAPISID": "sid", "__Secure-1PAPISID": "p1"}
        self.posts = []

    def boot(self, force=False):
        return {"key": "k", "cv": "2.test", "visitor": "", "sts": 1, "ctx": {}}

    def playback_tracking(self, video_id):
        return {
            "videostatsPlaybackUrl": f"https://s.youtube.com/api/stats/playback?cl=1&docid={video_id}&len=200&el=detailpage&plid=PL1",
            "videostatsWatchtimeUrl": f"https://s.youtube.com/api/stats/watchtime?cl=1&docid={video_id}&len=200&el=detailpage&plid=PL1",
            "atrUrl": f"https://s.youtube.com/api/stats/atr?c=WEB&docid={video_id}&len=200&vm=CAMQ",
        }

    def _stats_post(self, url, params, **kw):
        # captura URL/params/headers sem tocar a rede
        self.posts.append({"url": url, "params": dict(params), "kw": kw})
        return True


class RecordSessionTests(unittest.TestCase):
    def test_beacon_start_watchtime_end(self) -> None:
        c = HistoryBeaconClient()
        s = c.record_playback_start("VID12345678", seconds=1.5)
        self.assertTrue(s)
        self.assertEqual(s["video_id"], "VID12345678")
        self.assertEqual(s["length"], "200")
        self.assertEqual(len(c.posts), 2)  # playback + atr
        pb, atr = c.posts
        self.assertTrue(pb["url"].startswith("https://www.youtube.com/api/stats/playback?"))
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(pb["url"]).query))
        self.assertEqual(q["docid"], "VID12345678")
        self.assertEqual(q["cpn"], s["cpn"])
        self.assertEqual(q["len"], "200")
        self.assertEqual(q["state"], "playing")
        self.assertIn("/api/stats/atr?", atr["url"])
        # watchtime: envia o progresso
        self.assertTrue(c.record_playback_watchtime(s, seconds=20.0))
        last = c.posts[-1]
        self.assertIn("/api/stats/watchtime?", last["url"])
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(last["url"]).query))
        self.assertEqual(q["st"], "0")       # início do trecho (último progresso enviado)
        self.assertEqual(q["et"], "20000")
        self.assertEqual(q["final"], "0")
        # sem progresso novo e ainda "playing": não reenvia
        n = len(c.posts)
        self.assertTrue(c.record_playback_watchtime(s, seconds=20.0))
        self.assertEqual(len(c.posts), n)
        # encerrar: final=1 + state=ended
        self.assertTrue(c.record_playback_end(s, seconds=35.0))
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(c.posts[-1]["url"]).query))
        self.assertEqual(q["final"], "1")
        self.assertEqual(q["state"], "ended")
        self.assertEqual(q["et"], "35000")

    def test_no_playback_when_logged_out(self) -> None:
        c = HistoryBeaconClient()
        c.cookies = {}
        self.assertEqual(c.record_playback_start("VID"), {})
        self.assertFalse(c.record_playback_watchtime({"tracking": {}, "video_id": "x"}, seconds=5))

    def test_stats_post_sets_auth_headers_and_cookies(self) -> None:
        c = YouTubeClient()
        c.cookies = {"LOGIN_INFO": "x", "SAPISID": "sid"}
        c.boot = lambda force=False: {"key": "k", "cv": "2.test", "visitor": "", "sts": 1, "ctx": {}}
        seen = {}

        class S:
            def post(s, url, data=None, headers=None, timeout=None, allow_redirects=None):
                seen.update(url=url, headers=dict(headers or {}), data=dict(data or {}))
                return FakeResponse(204)

        c.session = S()
        self.assertTrue(c._stats_post("https://www.youtube.com/api/stats/watchtime?docid=V", {"cpn": "abc"}))
        h = seen["headers"]
        self.assertIn("SAPISIDHASH ", h.get("Authorization", ""))
        self.assertIn("Cookie", h)
        self.assertEqual(h.get("X-Origin"), "https://www.youtube.com")
        self.assertEqual(h.get("X-Goog-AuthUser"), "0")
        self.assertNotIn("Authorization", seen["data"])
        self.assertNotIn("Cookie", seen["data"])


class WorkspaceHistoryTests(unittest.TestCase):
    def _ws(self):
        from liveview.platforms.youtube import YouTubeAdapter
        yt = YouTubeAdapter()
        yt.client = HistoryBeaconClient()
        yt.account = {"username": "eu"}
        yt._later_ids, yt._subscribed_cache = set(), {}
        class _Player:  # o workspace só lê mv/chat_hub por propriedade; não são usados aqui
            mv = None
            chat_hub = None
        ws = YouTubeWorkspace(yt, ImageLoader(), _Player())
        return ws

    def test_player_stream_marks_history_optimistic(self) -> None:
        ws = self._ws()
        req = StreamRequest(platform="youtube", kind="video", id="VID1", url="https://www.youtube.com/watch?v=VID1",
                            title="Vídeo novo", channel="Canal", channel_id="UCx")
        plan = PlaybackPlan(url="u", title="Vídeo novo", is_live=False)
        ws.on_player_stream(req, plan)
        self.assertTrue(ws._history_recent)
        self.assertEqual(ws._history_recent[0]["id"], "VID1")
        self.assertEqual(ws._history_recent[0]["title"], "Vídeo novo")
        self.assertTrue(ws._history_dirty)

    def test_on_history_keeps_local_items_server_has_not_returned(self) -> None:
        ws = self._ws()
        ws._history_recent = [{"id": "LOCAL1", "video_id": "LOCAL1", "title": "Assistido no app", "kind": "video"}]
        ws._history_gen = 0
        ws._on_history([{"video_id": "SRV1", "title": "Do site"}], 0)
        ids = [it["id"] for it in ws._history_items]
        self.assertEqual(ids[:2], ["LOCAL1", "SRV1"])
        self.assertEqual(ws._history_recent, [])  # o local continua até o servidor devolver


class FakeYouTubeClient(YouTubeClient):
    def __init__(self):
        super().__init__()
        self.pending_echo = None
        self.polls = [_open_poll_action()]
        self.poll_idx = 0
        self.fail_send = False
        self.sent = 0

    def next_info(self, video_id, auth=None):
        return {"channel_id": "UCx", "chat_available": True, "chat_continuation": "t0", "chat_replay": False}

    def poll_info(self, video_id, auth=None):
        return None

    send_delay = 0.0   # em produção o send_message pode levar segundos (attestation/anti-bot)

    def innertube(self, endpoint, body, **kw):
        if endpoint == "live_chat/send_message":
            self.sent += 1
            if self.send_delay:
                time.sleep(self.send_delay)
            if self.fail_send:
                return {"error": {"message": "You must be signed in", "status": "UNAUTHENTICATED"}}
            return {"actions": []}
        acts = []
        if self.poll_idx == 0:
            acts = list(self.polls)
        self.poll_idx += 1
        if self.pending_echo:
            acts = acts + [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": self.pending_echo}}}]
        return {"continuationContents": {"liveChatContinuation": {"actions": acts, "continuations": [
            {"invalidationContinuationData": {"continuation": f"t{self.poll_idx}", "timeoutMs": 10000}}]}}}


class ChatSendFlowTests(unittest.TestCase):
    def _new_panel(self):
        fc = FakeYouTubeClient()
        fc.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}
        a = YouTubeChatAdapter(fc)
        a.account = {"username": "eu", "name": "eu"}
        a.poll_wait_s = 0.15  # nos testes o poll não precisa esperar os timeoutMs reais (10 s)
        panel = ChatPanel(ImageLoader())
        panel.open(a, {"video_id": "PQY", "channel_id": "UCx", "username": "Canal"}, {"username": "eu"})
        # espera a enquete inicial chegar (o poll inicial devolve a enquete e já a entrega)
        self._wait(lambda: panel.poll_card.isVisible() and fc.poll_idx >= 2, 6.0)
        return fc, a, panel

    def _pump(self, seconds: float) -> None:
        """Roda o loop de eventos por ``seconds`` (o poll vive numa thread e precisa da UI viva)."""
        t0 = time.time()
        while time.time() - t0 < seconds:
            time.sleep(0.02)
            _APP.processEvents()

    def _wait(self, cond, timeout):
        t0 = time.time()
        while not cond() and time.time() - t0 < timeout:
            time.sleep(0.02)
            _APP.processEvents()

    def _wait_until(self, cond, timeout) -> bool:
        t0 = time.time()
        while not cond() and time.time() - t0 < timeout:
            time.sleep(0.02)
            _APP.processEvents()
        return bool(cond())

    def test_poll_card_appears_from_chat_and_vote_flow(self) -> None:
        fc, a, panel = self._new_panel()
        try:
            self.assertEqual(panel._poll["question"], "Quem ganha?")
            votes = []
            a.client.send_live_chat_vote = lambda pid, idx, params="": votes.append((pid, idx, params)) or {}   # API falsa
            panel.poll_card._choice_btns[1].click()
            self.assertEqual(panel._vote_pending, POLL_ID)
            self.assertTrue(panel.poll_card._choice_btns[1].isChecked())
            self._pump(0.5)   # cliente falso confirma na hora
            self.assertEqual(votes, [(POLL_ID, 1, "SERVER-B")])
            self.assertEqual(panel._vote_pending, "")
            self.assertTrue(panel.poll_card._choice_btns[1].isChecked())  # voto confirmado: fica marcado
            # falha de um voto reverte a escolha otimista e mostra o erro com "Tentar de novo"
            def boom(pid, idx, params=""):
                raise RuntimeError("O YouTube limitou os votos agora.")
            a.client.send_live_chat_vote = boom
            # parte de um estado limpo no adaptador (o voto anterior já terminou)
            self.assertTrue(self._wait_until(lambda: a._poll_vote_pending == "", 2.0))
            panel._vote_pending = ""
            for ch in panel._poll["choices"]:
                ch["server_selected"] = False
            panel.poll_card._choice_btns[0].click()
            self._pump(0.5)
            self.assertEqual(panel._vote_pending, "")
            self.assertFalse(any(b.isChecked() for b in panel.poll_card._choice_btns))
            self.assertEqual(panel.poll_card.status.text(), "O YouTube limitou os votos agora.")
            self.assertTrue(panel.poll_card.retry_btn.isVisibleTo(panel.poll_card))
        finally:
            a.stop()

    def test_echo_confirms_message_without_error_notice(self) -> None:
        fc, a, panel = self._new_panel()
        try:
            fc.send_delay = 0.8   # a resposta do envio demora; o eco chega antes e confirma
            panel.edit.setPlainText("Olá, tudo bem? 🎉")
            panel._on_submit()
            self.assertTrue(panel._sending)
            ref = panel._inflight_ref
            self.assertTrue(ref)
            fc.pending_echo = {"id": "ECHO1", "timestampUsec": str(int(time.time() * 1_000_000)),
                               "authorName": {"simpleText": "eu"}, "authorExternalChannelId": "UCme",
                               "message": {"runs": [{"text": "Olá, tudo bem? 🎉"}]}}
            self._pump(0.5)   # o poll acorda com o envio (wake) e traz o eco antes do send_message responder
            self.assertFalse(panel._sending)
            self._pump(0.6)   # a resposta atrasada do send_message chega: não pode virar erro
            self.assertIn("ECHO1", panel._msg_views)
            self.assertNotIn(ref, panel._pending)
            self.assertFalse(any("Não foi possível enviar" in v.toPlainText() for v in panel._notice_views))
            self.assertEqual(fc.sent, 1)   # não reenviou
        finally:
            a.stop()

    def test_refusal_marks_message_failed_without_duplicated_notice(self) -> None:
        fc, a, panel = self._new_panel()
        try:
            fc.fail_send = True
            panel.edit.setPlainText("vai falhar")
            panel._on_submit()
            ref = panel._inflight_ref
            self._pump(0.6)
            self.assertFalse(panel._sending)
            entry = panel._pending[ref]
            self.assertTrue(entry.get("failed"))
            self.assertIn("não enviada", entry["view"].toPlainText())
            self.assertFalse(any("Não foi possível enviar" in v.toPlainText() for v in panel._notice_views))
            # o texto volta para o compositor
            self.assertEqual(panel.edit.toPlainText().strip(), "vai falhar")
        finally:
            a.stop()


if __name__ == "__main__":
    unittest.main()
