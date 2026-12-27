"""Registra no histórico da conta do YouTube o que é assistido (como faz a interface atual)."""

from __future__ import annotations

from ..workers import run_async


class HistoricoYouTube:
    def __init__(self, ad) -> None:
        self.ad = ad
        self._sessoes: dict[str, dict] = {}

    @staticmethod
    def _video(req) -> str:
        conta = req is not None and req.platform == "youtube" and req.kind == "video" and not req.live
        return str(req.id or "") if conta else ""

    def comecou(self, req) -> None:
        vid = self._video(req)
        if vid and self.ad.account and vid not in self._sessoes:      # trocar a qualidade não conta outra vez
            self._sessoes[vid] = {}
            run_async(lambda: self.ad.client.record_playback_start(vid), on_done=lambda s: self._abriu(vid, s),
                      on_error=lambda *_a: self._sessoes.pop(vid, None))

    def _abriu(self, vid: str, sessao) -> None:
        if vid in self._sessoes and sessao:
            self._sessoes[vid] = sessao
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

    @staticmethod
    def _manda(fn, sessao: dict, segundos: float) -> None:
        run_async(lambda: fn(sessao, seconds=float(segundos or 0)), on_done=lambda _r: None, on_error=lambda *_a: None)
