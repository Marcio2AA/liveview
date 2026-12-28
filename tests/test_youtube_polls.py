import base64
import json
import os
import unittest
import urllib.parse

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from liveview.polls import (
    POLL_TYPE_VIDEO,
    is_poll_action,
    merge_poll,
    parse_poll_renderer,
    poll_from_action,
    poll_subtitle,
)
from liveview.poll_widget import PollCard
from liveview.platforms.youtube import YouTubeChatAdapter, YouTubeClient

_APP = QApplication.instance() or QApplication([])

POLL_ID = "ChwKGkNNZl9fZXZBNVpnREZaMlJMUWtkUTVveUx3"


def _vote_endpoint(idx: int) -> dict:
    """selectServiceEndpoint como o YouTube manda para conta logada (params gerado no servidor)."""
    return {
        "clickTrackingParams": "CHAQiK0H",
        "commandMetadata": {"webCommandMetadata": {"sendPost": True,
                                                   "apiUrl": "/youtubei/v1/live_chat/send_live_chat_vote"}},
        "sendLiveChatVoteEndpoint": {"params": f"SERVER-PARAMS-{idx}"},
    }


def _open_action(total_text="0 votos", choices=None, selected=None, vote_endpoints=True):
    """Ação showLiveChatActionPanelAction no formato real do YouTube (2026-12).

    Com ``vote_endpoints=True`` imita a conta logada (cada opção traz
    ``selectServiceEndpoint.sendLiveChatVoteEndpoint.params``); sem, imita o anônimo
    (só ``signinEndpoint``, sem params de voto).
    """
    choices = choices or [
        ("Cristiano Ronaldo ", {"emoji": {"emojiId": "1f534", "shortcuts": [":red_circle:"],
                                         "image": {"thumbnails": [{"url": "https://fonts.gstatic.com/red.png"}]}}}),
        ("Lionel Messi ", {"emoji": {"emojiId": "1f535", "shortcuts": [":blue_circle:"],
                                     "image": {"thumbnails": [{"url": "https://fonts.gstatic.com/blue.png"}]}}}),
    ]
    sel = set(selected or [])
    chs = []
    for i, (txt, emoji) in enumerate(choices):
        ch = {
            "text": {"runs": [{"text": txt}, emoji]},
            "selected": i in sel,
        }
        if vote_endpoints:
            ch["selectServiceEndpoint"] = _vote_endpoint(i)
        else:
            ch["signinEndpoint"] = {}
        if total_text:
            ch["voteRatio"] = 0.25 if i == 0 else 0.75
            ch["votePercentage"] = {"simpleText": f"{int(ch['voteRatio'] * 100)}%"}
        chs.append(ch)
    return {
        "showLiveChatActionPanelAction": {
            "panelToShow": {
                "liveChatActionPanelRenderer": {
                    "contents": {
                        "pollRenderer": {
                            "choices": chs,
                            "liveChatPollId": POLL_ID,
                            "header": {
                                "pollHeaderRenderer": {
                                    "pollQuestion": {"runs": [{"text": "Quem ganha o jogo?"}]},
                                    "metadataText": {"runs": [{"text": f"@ChaosArcadeLab • há 40 min. • {total_text}"}]},
                                    "liveChatPollType": "LIVE_CHAT_POLL_TYPE_CREATOR",
                                    "thumbnail": {"thumbnails": [{"url": "https://yt4.ggpht.com/x=s64"}]},
                                }
                            },
                        }
                    },
                    "id": POLL_ID,
                    "targetId": "live-chat-action-panel",
                }
            }
        }
    }


def _update_action(percent=(10, 90), total_text="10 votos", selected=None):
    sel = set(selected or [])
    chs = []
    for i, p in enumerate(percent):
        chs.append({
            "text": {"runs": [{"text": "Cristiano Ronaldo " if i == 0 else "Lionel Messi "}]},
            "selected": i in sel,
            "voteRatio": p / 100.0,
            "votePercentage": {"simpleText": f"{p}%"},
            "signinEndpoint": {},
        })
    # no formato real do update, o header vem sem a pergunta (só metadataText)
    return {
        "updateLiveChatPollAction": {
            "pollToUpdate": {
                "pollRenderer": {
                    "choices": chs,
                    "liveChatPollId": POLL_ID,
                    "header": {"pollHeaderRenderer": {
                        "metadataText": {"runs": [{"text": f"@ChaosArcadeLab • há 40 min. • {total_text}"}]},
                        "liveChatPollType": "LIVE_CHAT_POLL_TYPE_CREATOR",
                    }},
                }
            }
        }
    }


class PollParsingTests(unittest.TestCase):
    def test_open_action_model(self) -> None:
        kind, model = poll_from_action(_open_action(total_text="0 votos"))
        self.assertEqual(kind, "open")
        self.assertEqual(model["id"], POLL_ID)
        self.assertEqual(model["question"], "Quem ganha o jogo?")
        self.assertEqual(model["author"], "@ChaosArcadeLab")
        self.assertEqual(model["poll_type"], "LIVE_CHAT_POLL_TYPE_CREATOR")
        self.assertEqual(model["source"], "live")
        self.assertEqual([c["index"] for c in model["choices"]], [0, 1])
        self.assertEqual(model["choices"][0]["percent"], 25)
        self.assertEqual(model["choices"][1]["percent"], 75)
        # o emoji vira imagem (emoji:/// URL) no HTML da opção
        self.assertIn("red.png", model["choices"][0]["html"])
        self.assertIn("<img", model["choices"][0]["html"])
        self.assertEqual(model["total_votes"], 0)
        self.assertFalse(model["closed"])

    def test_update_merge_keeps_question_and_applies_votes(self) -> None:
        _, opened = poll_from_action(_open_action())
        kind, upd = poll_from_action(_update_action(percent=(10, 90), total_text="10 votos", selected=[1]))
        self.assertEqual(kind, "update")
        self.assertEqual(upd["question"], "")  # update real não traz a pergunta
        merged = merge_poll(opened, upd)
        self.assertEqual(merged["id"], POLL_ID)
        self.assertEqual(merged["question"], "Quem ganha o jogo?")
        self.assertEqual([c["percent"] for c in merged["choices"]], [10, 90])
        self.assertTrue(merged["choices"][1]["selected"])
        self.assertEqual(merged["total_votes"], 10)
        self.assertEqual(merged["votes_text"], "10 votos")
        self.assertEqual(merged["choices"][0]["text"].strip(), "Cristiano Ronaldo")

    def test_accented_texts_and_plain_emoji(self) -> None:
        act = _open_action(choices=[("Ação", {"emoji": {"emojiId": "✅"}}), ("Coração ❤", {"emoji": {"emojiId": ""}})])
        _, model = poll_from_action(act)
        self.assertEqual(model["question"], "Quem ganha o jogo?")
        self.assertEqual([c["text"] for c in model["choices"]], ["Ação✅", "Coração ❤"])
        self.assertIn("Ação", model["choices"][0]["html"])

    def test_video_poll_renderer(self) -> None:
        pr = {
            "choices": [
                {"text": {"simpleText": "Sim"}, "voteRatio": 0.6, "votePercentage": {"simpleText": "60%"}},
                {"text": {"simpleText": "Não"}, "voteRatio": 0.4, "votePercentage": {"simpleText": "40%"}},
            ],
            "liveChatPollId": "VID1",
            "header": {"pollHeaderRenderer": {"pollQuestion": {"simpleText": "Gostou?"},
                                              "metadataText": {"simpleText": "5 votos"}}},
        }
        model = parse_poll_renderer(pr)
        self.assertEqual(model["question"], "Gostou?")
        self.assertEqual(model["total_votes"], 5)
        self.assertEqual(model["choices"][0]["percent"], 60)
        model["poll_type"] = POLL_TYPE_VIDEO
        self.assertTrue(poll_subtitle(model))  # contagem sozinha não vira "subtítulo"
        self.assertEqual(poll_subtitle({"meta_text": "@fulano • há 3 min. • 12 votos"}), "@fulano • há 3 min.")

    def test_non_poll_actions(self) -> None:
        self.assertFalse(is_poll_action({"removeChatItemAction": {"targetItemId": "x"}}))
        self.assertIsNone(poll_from_action({"showLiveChatActionPanelAction": {"panelToShow": {"liveChatActionPanelRenderer": {"contents": {"someOtherPanel": {}}}}}}))
        # enquete com menos de 2 opções é inválida
        bad = _open_action()
        bad["showLiveChatActionPanelAction"]["panelToShow"]["liveChatActionPanelRenderer"]["contents"]["pollRenderer"]["choices"] = \
            bad["showLiveChatActionPanelAction"]["panelToShow"]["liveChatActionPanelRenderer"]["contents"]["pollRenderer"]["choices"][:1]
        self.assertIsNone(poll_from_action(bad))


def _proto_fields(buf: bytes) -> list[tuple[int, int, object]]:
    """Leitor mínimo de protobuf (só o necessário para conferir os campos)."""
    out: list[tuple[int, int, object]] = []
    i = 0
    while i < len(buf):
        key = 0
        shift = 0
        while True:
            b = buf[i]
            i += 1
            key |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                break
        fn, wt = key >> 3, key & 7
        if wt == 0:
            val = 0
            shift = 0
            while True:
                b = buf[i]
                i += 1
                val |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            out.append((fn, wt, val))
        elif wt == 2:
            ln = 0
            shift = 0
            while True:
                b = buf[i]
                i += 1
                ln |= (b & 0x7F) << shift
                shift += 7
                if not b & 0x80:
                    break
            out.append((fn, wt, buf[i:i + ln]))
            i += ln
        else:
            raise ValueError(f"wire type {wt} não suportado")
    return out


class VoteParamsTests(unittest.TestCase):
    def test_choice_keeps_server_vote_params(self) -> None:
        """Conta logada: cada opção traz selectServiceEndpoint…params, que precisa sobreviver ao merge."""
        _, model = poll_from_action(_open_action(vote_endpoints=True))
        self.assertEqual([c["vote_params"] for c in model["choices"]], ["SERVER-PARAMS-0", "SERVER-PARAMS-1"])
        # atualização de votos real não repete o endpoint: o params original é preservado
        kind, upd = poll_from_action(_update_action(percent=(30, 70), total_text="10 votos", selected=[1]))
        self.assertEqual(kind, "update")
        self.assertEqual(upd["choices"][0].get("vote_params"), "")
        merged = merge_poll(model, upd)
        self.assertEqual([c["vote_params"] for c in merged["choices"]], ["SERVER-PARAMS-0", "SERVER-PARAMS-1"])
        self.assertEqual([c["percent"] for c in merged["choices"]], [30, 70])

    def test_anonymous_poll_has_no_vote_params(self) -> None:
        _, model = poll_from_action(_open_action(vote_endpoints=False))
        self.assertEqual([c["vote_params"] for c in model["choices"]], ["", ""])

    def test_fallback_vote_params_structure(self) -> None:
        """Fallback sem params do servidor segue a estrutura real (sem o token opaco do campo 9)."""
        enc = YouTubeClient._vote_params(POLL_ID, 1, channel_id="UCcanal", video_id="vid12345678")
        raw = base64.b64decode(urllib.parse.unquote(base64.b64decode(enc).decode()))
        fields = _proto_fields(raw)
        top = {fn: val for fn, _wt, val in fields}
        self.assertEqual(sorted(top.keys()), [1, 2, 4, 5, 6, 7, 8])
        # field 1 = {field 5: {field 1: channel_id, field 2: video_id}}
        f1 = _proto_fields(top[1])
        self.assertEqual(f1[0][0], 5)
        ids = {fn: val for fn, _wt, val in _proto_fields(f1[0][2])}
        self.assertEqual(ids[1].decode(), "UCcanal")
        self.assertEqual(ids[2].decode(), "vid12345678")
        # field 2 = bytes de base64decode(liveChatPollId)
        self.assertEqual(top[2], base64.b64decode(POLL_ID + "=" * (-len(POLL_ID) % 4)))
        # field 4 = {field 1: índice} (índice 0 = mensagem vazia)
        self.assertEqual(top[4], b"\x08\x01")
        self.assertEqual(_proto_fields(top[5])[0][2].decode(), "UCcanal")
        self.assertEqual((top[6], top[7], top[8]), (1, 4, 0))
        enc0 = YouTubeClient._vote_params(POLL_ID, 0, channel_id="UCcanal", video_id="vid12345678")
        top0 = {fn: val for fn, _wt, val in _proto_fields(base64.b64decode(urllib.parse.unquote(base64.b64decode(enc0).decode())))}
        self.assertEqual(top0[4], b"")
        # com token (campo 9) o params muda
        enc_tok = YouTubeClient._vote_params(POLL_ID, 1, channel_id="UCcanal", video_id="vid12345678", token="TOKEN")
        top_tok = {fn: val for fn, _wt, val in _proto_fields(base64.b64decode(urllib.parse.unquote(base64.b64decode(enc_tok).decode())))}
        self.assertEqual(top_tok[9], b"TOKEN")


class SendVoteTests(unittest.TestCase):
    def _client(self):
        c = YouTubeClient()
        c.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}
        return c

    def test_send_vote_uses_server_params(self) -> None:
        c = self._client()
        seen = {}

        def fake_innertube(ep, body, **kw):
            seen.update(ep=ep, body=body, kw=kw)
            return {"actions": []}

        c.innertube = fake_innertube
        c.send_live_chat_vote(POLL_ID, 1, "SERVER-PARAMS-1")
        self.assertEqual(seen["ep"], "live_chat/send_live_chat_vote")
        self.assertEqual(seen["body"], {"params": "SERVER-PARAMS-1"})   # não usa o fallback local
        self.assertTrue(seen["kw"].get("auth"))

    def test_send_vote_falls_back_when_no_params(self) -> None:
        c = self._client()
        seen = {}
        c.innertube = lambda ep, body, **kw: seen.update(body=body) or {}
        c.send_live_chat_vote(POLL_ID, 1)
        self.assertEqual(seen["body"]["params"], YouTubeClient._vote_params(POLL_ID, 1))

    def test_send_vote_http_400_is_friendly(self) -> None:
        from liveview.platforms.youtube import YouTubeAPIError
        c = self._client()

        def boom(ep, body, **kw):
            raise YouTubeAPIError("O YouTube recusou a requisição (HTTP 400).", status=400)

        c.innertube = boom
        with self.assertRaises(YouTubeAPIError) as ctx:
            c.send_live_chat_vote(POLL_ID, 1, "SERVER-PARAMS-1")
        self.assertEqual(ctx.exception.status, 400)
        self.assertIn("encerrada", str(ctx.exception))
        self.assertFalse(ctx.exception.auth_error)   # 400 não derruba a sessão


class SendValidationTests(unittest.TestCase):
    def test_refusal_is_structural_not_json_text(self) -> None:
        c = YouTubeClient()
        # resposta válida com acentos/emoji (escapados no JSON) NÃO pode virar recusa
        ok = {"actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {"id": "m1", "message": {"runs": [{"text": "olá 🎉"}]}}}}}]}
        self.assertEqual(c._live_chat_refusal(ok), "")
        for acao in ("dimChatItemAction", "runAttestationCommand"):      # conferência do YouTube não é recusa
            self.assertEqual(c._live_chat_refusal({"actions": [{acao: {}}]}), "")
            self.assertTrue(c._live_chat_em_verificacao({"actions": [{acao: {}}]}))
        self.assertFalse(c._live_chat_em_verificacao(ok))
        self.assertIn("login", c._live_chat_refusal({"error": {"message": "Must be signed in", "status": "UNAUTHENTICATED"}}))
        self.assertIn("limitou", c._live_chat_refusal({"error": {"message": "Too many requests", "status": "RESOURCE_EXHAUSTED"}}))
        self.assertEqual(c._live_chat_refusal({"actions": []}), "")

    def test_send_timeout_returns_refusal_instead_of_dropping_session(self) -> None:
        c = YouTubeClient()
        c.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}

        def boom(*_a, **_k):
            raise type("E", (), {"status": 401, "__str__": lambda self: "401"})()

        from liveview.platforms import youtube as yt
        orig = c.innertube
        c.innertube = boom  # type: ignore[assignment]
        try:
            try:
                res = c.send_live_chat_message("vid", "cid", "oi", "msg-id")
            except Exception as exc:  # YouTubeAPIError aceito só se não for 401
                self.assertNotEqual(getattr(exc, "status", None), 401, "401 no envio não pode derrubar a sessão")
                res = None
            if res is not None:
                self.assertTrue(res["refused"])
                self.assertIn("não aceitou", res["refused"])
        finally:
            c.innertube = orig


class AdapterStateTests(unittest.TestCase):
    def _adapter(self):
        c = YouTubeClient()
        c.cookies = {"LOGIN_INFO": "x", "SAPISID": "y"}
        a = YouTubeChatAdapter(c)
        a.account = {"username": "eu", "name": "eu"}
        a._video_id, a._channel_id, a._gen = "vid", "cid", 3
        return a

    def test_poll_open_and_update_emit_state(self) -> None:
        a = self._adapter()
        got = []
        a.pollUpdated.connect(lambda m: got.append(m))
        ops = []
        a._process_actions(3, [_open_action()], ops)
        a._apply_ui_ops(ops, [])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["event"], "open")
        self.assertEqual(got[0]["question"], "Quem ganha o jogo?")
        self.assertFalse(got[0]["choices"][0]["selected"])
        ops = []
        a._process_actions(3, [_update_action(percent=(30, 70), total_text="3 votos", selected=[0])], ops)
        a._apply_ui_ops(ops, [])
        self.assertEqual(got[-1]["event"], "update")
        self.assertEqual([c["percent"] for c in got[-1]["choices"]], [30, 70])
        self.assertTrue(got[-1]["choices"][0]["selected"])
        self.assertEqual(got[-1]["total_votes"], 3)
        self.assertEqual(got[-1]["question"], "Quem ganha o jogo?")

    def test_poll_close_by_other_panel_or_close_action(self) -> None:
        a = self._adapter()
        got = []
        a.pollUpdated.connect(lambda m: got.append(m))
        ops = []
        a._process_actions(3, [_open_action()], ops)
        a._process_actions(3, [{"closeLiveChatActionPanelAction": {"targetPanelId": "live-chat-action-panel"}}], ops)
        a._apply_ui_ops(ops, [])
        self.assertEqual(got[-1]["event"], "close")
        self.assertTrue(got[-1]["closed"])

    def test_vote_requires_login_and_sends_pending_state(self) -> None:
        a = self._adapter()
        got, fin = [], []
        a.pollUpdated.connect(lambda m: got.append(m))
        a.voteFinished.connect(lambda pid, idx, ok, err: fin.append((pid, idx, ok, err)))
        ops = []
        a._process_actions(3, [_open_action()], ops)
        a._apply_ui_ops(ops, [])
        # voto otimista
        calls = []
        a.client.send_live_chat_vote = lambda pid, idx, params="": calls.append((pid, idx, params)) or {}
        import liveview.platforms.youtube as ytmod
        orig_ra = ytmod.run_async

        def fake_run(fn, on_done=None, on_error=None, pool=None):
            try:
                res = fn()
            except Exception as exc:  # noqa: BLE001
                if on_error:
                    on_error(str(exc), "")
                return
            if on_done:
                on_done(res)
        ytmod.run_async = fake_run
        try:
            a.vote(POLL_ID, 1)
        finally:
            ytmod.run_async = orig_ra
        self.assertEqual(calls, [(POLL_ID, 1, "SERVER-PARAMS-1")])   # usa o params do servidor
        self.assertEqual(fin[-1][2], True)   # voto confirmado pelo cliente
        # o estado otimista ("registrando…") foi emitido antes da confirmação
        pending_states = [m for m in got if m.get("vote_pending")]
        self.assertEqual(len(pending_states), 1)
        self.assertTrue(pending_states[0]["choices"][1]["selected"])
        # sem login → recusa com mensagem acionável
        a.account = None
        a.client.cookies = {}
        a.vote(POLL_ID, 0)
        self.assertEqual(fin[-1][2], False)
        self.assertIn("Entre na sua conta", fin[-1][3])

    def test_vote_without_server_params_reloads_and_asks_again(self) -> None:
        """Enquete recebida sem params (ex.: antes do login): não manda voto que daria 400."""
        a = self._adapter()
        got, fin = [], []
        a.pollUpdated.connect(lambda m: got.append(m))
        a.voteFinished.connect(lambda pid, idx, ok, err: fin.append((pid, idx, ok, err)))
        ops = []
        a._process_actions(3, [_open_action(vote_endpoints=False)], ops)
        a._apply_ui_ops(ops, [])
        called = []
        a.client.send_live_chat_vote = lambda pid, idx, params="": called.append((pid, idx))
        a.vote(POLL_ID, 1)
        self.assertEqual(called, [])                 # não chamou a API
        self.assertFalse(fin[-1][2])
        self.assertIn("atualizada", fin[-1][3])
        self.assertTrue(a._poll_reload.is_set())     # pede recarga da enquete

    def test_framework_poll_states_apply_percentages(self) -> None:
        a = self._adapter()
        got = []
        a.pollUpdated.connect(lambda m: got.append(m))
        ops = []
        a._process_actions(3, [_open_action()], ops)
        a._apply_ui_ops(ops, [])
        # itens de liveChatPollStateEntity (sem empacotar de novo: a chave já foi desembrulhada)
        ent = {
            "pollChoiceStates": [
                {"key": 1, "value": {"voteRatio": 0.8, "votePercentage": {"runs": [{"text": "80%"}]}}},
                {"key": 0, "value": {"voteRatio": 0.2, "votePercentage": {"runs": [{"text": "20%"}]}}},
            ],
            "metadataText": {"runs": [{"text": "@ChaosArcadeLab • há 41 min. • 5 votos"}]},
        }
        a._apply_ui_ops([], [ent])
        self.assertEqual([c["percent"] for c in got[-1]["choices"]], [20, 80])
        self.assertEqual(got[-1]["total_votes"], 5)


class PollCardTests(unittest.TestCase):
    def _model(self, **kw):
        _, m = poll_from_action(_open_action())
        m = dict(m, logged_in=True, total_votes=10)
        m["choices"] = [dict(c, percent=p, ratio=p / 100) for c, p in zip(m["choices"], (40, 60))]
        m.update(kw)
        return m

    def test_states_login_voted_error_closed(self) -> None:
        card = PollCard()
        card.show()
        card.set_logged_in(True)
        card.set_poll(self._model())
        self.assertEqual(card.kicker.text(), "ENQUETE")
        self.assertEqual(card.status.text(), "Escolha uma opção para votar")
        self.assertTrue(all(b.isEnabled() for b in card._choice_btns))
        self.assertEqual(card._choice_btns[0].pct.text(), "40%")

        # aguardando voto: opções desabilitadas, escolha marcada
        m = self._model(vote_pending=True)
        m["choices"][1]["selected"] = True
        card.set_poll(m)
        self.assertEqual(card.status.text(), "Registrando seu voto…")
        self.assertFalse(any(b.isEnabled() for b in card._choice_btns))
        self.assertTrue(card._choice_btns[1].isChecked())

        # votado
        m["vote_pending"] = False
        card.set_poll(m)
        self.assertEqual(card.status.text(), "Você votou — o resultado atualiza sozinho.")

        # erro + retry (o "Tentar de novo" aponta para a opção escolhida)
        m_err = self._model()
        m_err["choices"][0]["selected"] = True   # escolha anterior: clicar na 1 dispara voto
        card.set_poll(m_err)
        card._on_click(1)
        card.set_error("O YouTube limitou os votos agora.")
        self.assertEqual(card.status.text(), "O YouTube limitou os votos agora.")
        self.assertTrue(card.retry_btn.isVisibleTo(card))

        # deslogado: CTA + dica (um novo estado sem erro limpa o aviso)
        card.set_logged_in(False)
        m2 = self._model(logged_in=False)
        card.set_poll(m2, clear_error=True)
        self.assertIn("Entre na sua conta", card.status.text())
        self.assertFalse(any(b.isEnabled() for b in card._choice_btns))

        # encerrada: resultado final, sem ação
        card.set_logged_in(True)
        m3 = self._model(closed=True, logged_in=True)
        card.set_poll(m3)
        self.assertEqual(card.kicker.text(), "RESULTADO")
        self.assertIn("encerrada", card.status.text())
        self.assertFalse(any(b.isEnabled() for b in card._choice_btns))

    def test_click_emits_vote_only_when_allowed(self) -> None:
        card = PollCard()
        clicks, hidden = [], []
        card.voteRequested.connect(lambda pid, idx: clicks.append((pid, idx)))
        card.dismissed.connect(hidden.append)
        card.set_logged_in(True)
        card.set_poll(self._model())
        card._choice_btns[1].click()
        self.assertEqual(clicks, [(POLL_ID, 1)])
        card._on_hide()
        self.assertEqual(hidden, [POLL_ID])
        self.assertFalse(card.isVisible())


if __name__ == "__main__":
    unittest.main()
