"""Anúncio dentro do vídeo: trechos do SponsorBlock, sem contar ao servidor qual é o vídeo."""

import hashlib
import json
import unittest
from unittest import mock

import requests

from liveview import patrocinio
from liveview.platforms.base import PlaybackPlan, StreamRequest
from tests.test_nova_interface import ContasTests

VID = "VID12345678"


def seg(ini, fim, medida=0):
    return {"segment": [ini, fim], "category": "sponsor", "actionType": "skip", "videoDuration": medida}


def resposta(dados, codigo=200):
    r = requests.Response()
    r.status_code, r._content = codigo, json.dumps(dados).encode()
    return r


class BuscaTests(unittest.TestCase):
    def test_pede_so_o_comeco_do_codigo_e_escolhe_o_video(self):
        dados = [{"videoID": "outro", "segments": [seg(1, 9)]}, {"videoID": VID, "segments": [seg(10, 20)]}]
        with mock.patch.object(patrocinio.requests, "get", return_value=resposta(dados)) as get:
            self.assertEqual(patrocinio.busca(VID), [seg(10, 20)])
        self.assertTrue(get.call_args.args[0].endswith("/" + hashlib.sha256(VID.encode()).hexdigest()[:5]))
        self.assertNotIn(VID, str(get.call_args))

    def test_sem_marcacao(self):
        for r in (resposta("Not Found", 404), resposta([]), resposta([{"videoID": "outro", "segments": [seg(1, 9)]}]), resposta({"x": 1})):
            with mock.patch.object(patrocinio.requests, "get", return_value=r):
                self.assertEqual(patrocinio.busca(VID), [])

    def test_servidor_com_erro(self):
        with mock.patch.object(patrocinio.requests, "get", return_value=resposta("", 503)), self.assertRaises(requests.HTTPError):
            patrocinio.busca(VID)


class TrechosTests(unittest.TestCase):
    def test_ordena_junta_e_limita(self):
        self.assertEqual(patrocinio.trechos([seg(90, 200), seg(10, 20), seg(15, 30), seg(50, 51)], 100), [[10, 30], [90, 100]])

    def test_descarta_marcacao_de_outra_versao_do_video(self):
        self.assertEqual(patrocinio.trechos([seg(10, 20, 300)], 100), [])
        self.assertEqual(patrocinio.trechos([seg(10, 20, 101)], 100), [[10, 20]])

    def test_dado_estragado(self):
        self.assertEqual(patrocinio.trechos([{}, {"segment": [1]}, {"segment": ["a", "b"]}, {"segment": None}], 100), [])


class PonteTests(ContasTests):
    """Usa a mesma ponte sem janela dos testes de contas."""

    def abre(self, live=False, plataforma="youtube"):
        s = self.ponte.mv.slots[0]
        s.request = StreamRequest(platform=plataforma, kind="live" if live else "video", id=VID)
        s.plan, s.occupied = PlaybackPlan(url="https://x/v", is_live=live, duration=100), True
        self.tarefas.clear()
        self.ponte._busca_anuncios(0)
        return s

    def test_busca_uma_vez_e_manda_para_a_pagina(self):
        s = self.abre()
        self.assertEqual(self.ponte._trechos_de_anuncio(s), [])
        self.tarefas[0][1]["on_done"]([seg(10, 20)])
        self.assertEqual(self.ponte._trechos_de_anuncio(s), [[10, 20]])
        self.ponte._busca_anuncios(0)
        self.assertEqual(len(self.tarefas), 1)

    def test_live_e_outras_plataformas_nao_consultam(self):
        for caso in ({"live": True}, {"plataforma": "twitch"}):
            self.abre(**caso)
            self.assertEqual(self.tarefas, [])

    def test_desligar_para_de_consultar_e_esconde(self):
        s = self.abre()
        self.tarefas[0][1]["on_done"]([seg(10, 20)])
        self.ponte.m_marca_anuncio(0, False)
        self.assertEqual(self.ponte._trechos_de_anuncio(s), [])
        self.ponte._anuncios.clear()
        self.tarefas.clear()
        self.ponte._busca_anuncios(0)
        self.assertEqual(self.tarefas, [])
        self.ponte.m_marca_anuncio(0, True)                  # religar já busca o do vídeo aberto
        self.assertEqual(len(self.tarefas), 1)

    def test_falha_nao_guarda_nada(self):
        self.abre()
        self.tarefas[0][1]["on_error"]("sem internet", "")
        self.assertEqual(self.ponte._anuncios, {})


# a classe de base já roda no próprio arquivo
for nome in [n for n in dir(ContasTests) if n.startswith("test_")]:
    setattr(PonteTests, nome, None)
del ContasTests

if __name__ == "__main__":
    unittest.main()
