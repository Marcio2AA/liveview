"""Anúncio dentro do vídeo do YouTube: onde começa e onde termina, para a pessoa poder pular.

Os trechos vêm do SponsorBlock (https://sponsor.ajay.app/), marcados por voluntários, com licença
CC BY-NC-SA 4.0. O servidor não fica sabendo qual é o vídeo: recebe só os 5 primeiros caracteres de
um código dele, devolve todos os vídeos com esse começo e a escolha é feita aqui.
"""

from __future__ import annotations

import hashlib

import requests

from . import __version__

SERVIDOR = "https://sponsor.ajay.app/api/skipSegments/"


def busca(video_id: str) -> list[dict]:
    """Trechos marcados deste vídeo (bloqueante). Levanta erro se o servidor não responder."""
    codigo = hashlib.sha256(video_id.encode()).hexdigest()[:5]
    r = requests.get(SERVIDOR + codigo, params={"category": "sponsor", "actionType": "skip"}, timeout=8,
                     headers={"User-Agent": f"LiveView/{__version__}"})
    if r.status_code == 404:              # nenhum vídeo com esse começo de código
        return []
    r.raise_for_status()
    dados = r.json()
    for v in dados if isinstance(dados, list) else []:
        if isinstance(v, dict) and v.get("videoID") == video_id:
            return [s for s in v.get("segments") or [] if isinstance(s, dict)]
    return []


def trechos(segmentos: list[dict], duracao: float) -> list[list[float]]:
    """[[início, fim], …] em ordem e sem sobreposição; descarta o que não vale para este vídeo."""
    bons = []
    for s in segmentos:
        try:
            ini, fim = (float(x) for x in s["segment"])
            medida = float(s.get("videoDuration") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if duracao and medida and abs(medida - duracao) > 3:      # o vídeo foi editado depois da marcação
            continue
        ini, fim = max(0.0, ini), min(fim, duracao) if duracao else fim
        if fim - ini >= 2:
            bons.append([round(ini, 2), round(fim, 2)])
    juntos: list[list[float]] = []
    for ini, fim in sorted(bons):
        if juntos and ini <= juntos[-1][1] + 1:
            juntos[-1][1] = max(juntos[-1][1], fim)
        else:
            juntos.append([ini, fim])
    return juntos
