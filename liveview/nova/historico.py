"""Registra no histórico da conta do YouTube o que é assistido (como faz a interface atual)."""

from __future__ import annotations

import time

from ..workers import run_async

ESPERA_SERVIDOR_S = 120      # depois disso vale só o que o YouTube devolve


def _item(req) -> dict:
    return {
        "platform": "youtube", "kind": "video", "id": str(req.id), "title": req.title or "", "channel": req.channel or "",
        "channel_slug": req.channel_slug or req.channel_id or "", "channel_ref": req.channel_slug or req.channel_id or "",
        "channel_id": req.channel_id or "", "avatar": req.avatar or "", "thumbnail": req.thumbnail or "", "live": False,
        "duration_text": str((req.extra or {}).get("duration_text") or ""), "short": (req.extra or {}).get("duration_text") == "Shorts",
    }


class HistoricoYouTube:
    def __init__(self, ad, mudou=lambda _ms: None) -> None:
        self.ad = ad
        self._mudou = mudou                      # pede para a página reler o histórico daqui a tantos ms
        self._recentes: list[tuple[float, dict]] = []
        self._sessoes: dict[str, dict] = {}

    @staticmethod
    def _video(req) -> str:
        conta = req is not None and req.platform == "youtube" and req.kind == "video" and not req.live
        return str(req.id or "") if conta else ""

    def comecou(self, req) -> None:
        vid = self._video(req)
        if vid and self.ad.account and vid not in self._sessoes:      # trocar a qualidade não conta outra vez
            self._sessoes[vid] = {}
            self._recentes = [(t, i) for t, i in self._recentes if i["id"] != vid]
            self._recentes.insert(0, (time.monotonic(), _item(req)))
            run_async(lambda: self.ad.client.record_playback_start(vid), on_done=lambda s: self._abriu(vid, s),
                      on_error=lambda *_a: self._sessoes.pop(vid, None))

    def _abriu(self, vid: str, sessao) -> None:
        if vid in self._sessoes and sessao:
            self._sessoes[vid] = sessao
            self._mudou(8000)
        else:
            self._sessoes.pop(vid, None)

    def andou(self, req, segundos: float) -> None:
        sessao = self._sessoes.get(self._video(req))
        if sessao and self.ad.account:
            self._manda(self.ad.client.record_playback_watchtime, sessao, segundos)

    def acabou(self, req, segundos: float) -> None:
        sessao = self._sessoes.pop(self._video(req), None)
        if sessao and self.ad.account:
            self._manda(self.ad.client.record_playback_end, sessao, segundos)
            self._mudou(4000)

    def junta(self, itens: list[dict]) -> list[dict]:
        """O YouTube demora a listar o que acabou de ser visto: enquanto isso, o app mostra no topo."""
        do_servidor = {i["id"] for i in itens}
        agora = time.monotonic()
        self._recentes = [(t, i) for t, i in self._recentes if i["id"] not in do_servidor and agora - t < ESPERA_SERVIDOR_S]
        return [dict(i) for _t, i in self._recentes] + itens

    def limpa(self) -> None:
        self._recentes = []

    @staticmethod
    def _manda(fn, sessao: dict, segundos: float) -> None:
        run_async(lambda: fn(sessao, seconds=float(segundos or 0)), on_done=lambda _r: None, on_error=lambda *_a: None)
