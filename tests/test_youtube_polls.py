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


def _open_action(total_text="0 votos", choices=None, selected=None):
    """Ação showLiveChatActionPanelAction no formato real do YouTube (2026-12)."""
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
            "signinEndpoint": {},
        }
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


class VoteParamsTests(unittest.TestCase):
    def test_vote_params_roundtrip(self) -> None:
        enc = YouTubeClient._vote_params(POLL_ID, 1)
        inner = base64.b64decode(urllib.parse.unquote(base64.b64decode(enc).decode()))

        def read_varint(buf, i):
            shift = 0
            val = 0
            while True:
                b = buf[i]
                i += 1
                val |= (b & 0x7F) << shift
                if not b & 0x80:
                    return val, i
                shift += 7

        # mensagem externa: field 1 (bytes) -> {field 1 (bytes) = poll id, field 2 (varint) = índice}
        tag, i = read_varint(inner, 0)
        self.assertEqual(tag, (1 << 3) | 2)
        ln, i = read_varint(inner, i)
        body = inner[i:i + ln]
        tag, j = read_varint(body, 0)
        self.assertEqual(tag, (1 << 3) | 2)
        ln2, j = read_varint(body, j)
        self.assertEqual(body[j:j + ln2].decode(), POLL_ID)
        tag, j = read_varint(body, j + ln2)
        self.assertEqual(tag, (2 << 3) | 0)
        idx, _ = read_varint(body, j)
        self.assertEqual(idx, 1)
        # determinístico e diferente por índice
        self.assertNotEqual(enc, YouTubeClient._vote_params(POLL_ID, 0))


class SendValidationTests(unittest.TestCase):
    def test_refusal_is_structural_not_json_text(self) -> None:
        c = YouTubeClient()
        # resposta válida com acentos/emoji (escapados no JSON) NÃO pode virar recusa
        ok = {"actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {"id": "m1", "message": {"runs": [{"text": "olá 🎉"}]}}}}}]}
        self.assertEqual(c._live_chat_refusal(ok), "")
        self.assertIn("verificação", c._live_chat_refusal({"actions": [{"dimChatItemAction": {}}]}))
        self.assertIn("verificação", c._live_chat_refusal({"actions": [{"runAttestationCommand": {}}]}))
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
        a.client.send_live_chat_vote = lambda pid, idx: calls.append((pid, idx)) or {}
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
        self.assertEqual(calls, [(POLL_ID, 1)])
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
