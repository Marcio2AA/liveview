"""Aba YouTube Music: fila, player, histórico e um som de cada vez. Sem rede, sem áudio e sem página."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from liveview.nova import musica as modulo
from liveview.nova.ponte import Ponte
from liveview.platforms.base import PlaybackPlan

_APP = QApplication.instance() or QApplication([])


class Player(QObject):
    """O contrato do mpv que o tocador usa."""
    fileLoaded, endOfFile, errorOccurred, processDied, positionChanged = Signal(), Signal(), Signal(str), Signal(), Signal(float, float)

    def __init__(self, _pai=None):
        super().__init__()
        self.has_media = self.eof = self.paused = self.vivo = False
        self.time_pos = self.duration = 0.0
        self.cargas, self.volumes, self.reinicios, self.args = [], [], 0, {}

    def start(self, _alvo, **k): self.vivo, self.args = True, k
    def is_running(self): return self.vivo
    def load(self, url, start=None, pause=False): self.cargas.append((url, start)); self.has_media = self.eof = False; self.paused = pause; self.time_pos = start or 0.0
    def set_pause(self, p): self.paused = p
    def set_volume(self, v): self.volumes.append(v)
    def set_mute(self, m): self.mudo = m
    def set_speed(self, v): self.vel = v
    def seek(self, s): self.time_pos = s
    def replay(self): self.eof, self.time_pos, self.paused, self.reinicios = False, 0.0, False, self.reinicios + 1
    def shutdown(self): self.vivo = self.has_media = False

    def abre(self, dur=200.0):
        self.has_media, self.duration = True, dur
        self.fileLoaded.emit()

    def anda(self, pos):
        self.time_pos = pos
        self.positionChanged.emit(pos, self.duration)

    def acaba(self):
        self.time_pos, self.eof = self.duration, True
        self.endOfFile.emit()


class Tarefas(list):
    """run_async de mentira: cada tarefa espera até o teste soltar, na ordem que ele quiser."""

    def __call__(self, fn, on_done=None, on_error=None, **_k):
        self.append((fn, on_done, on_error))

    def solta(self, n=0):
        fn, ok, erro = self.pop(n)
        try:
            r = fn()
        except Exception as exc:  # noqa: BLE001
            return erro and erro(str(exc), "")
        return ok and ok(r)

    def todas(self):
        while self:
            self.solta()


def vid(n) -> str:
    return f"video{n:06d}"


def faixa(n, **k) -> dict:
    return {"tipo": "faixa", "id": vid(n), "titulo": f"Música {n}", "artistas": [{"nome": "A", "ref": "UC1"}], "artista": "A", "capa": "", "dur": "3:20", "album": None, **k}


def resposta(*ns, atual=0, mais="", radio=None, lista="PL1", abas=None) -> dict:
    return {"faixas": [faixa(n) for n in ns], "atual": atual, "lista": lista, "mais": mais, "radio": radio, "abas": abas or {}, "gostei": ""}


class PonteFalsa(QObject):
    def __init__(self):
        super().__init__()
        self.musica_mudou, self.junto_mudou, self.agenda_estado, self._toca_na_atual = (mock.Mock() for _ in range(4))


class Base(unittest.TestCase):
    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.tarefas = Tarefas()
        self.config = {}
        for p in (mock.patch.dict(os.environ, {"LIVEVIEW_CONFIG_DIR": pasta.name}), mock.patch.object(modulo, "create_mpv_controller", Player), mock.patch.object(modulo, "run_async", self.tarefas),
                  mock.patch.object(modulo, "DEBOUNCE_S", 0),
                  mock.patch.object(modulo.config, "load_settings", lambda: dict(self.config)), mock.patch.object(modulo.config, "save_settings", self.config.update)):
            p.start()
            self.addCleanup(p.stop)
        self.saidas, self.avisos, self.respostas = [], [], []
        self.ponte = p = PonteFalsa()
        self.ad = mock.Mock(account=None)
        self.ad.resolve_audio.side_effect = lambda v, q: PlaybackPlan(url=f"https://a/{v}/{q}", is_live=False)
        self.m = modulo.Musica(p)
        p.adaptadores = {"youtube": self.ad}
        p.emite = lambda nome, d: self.saidas.append((nome, d))
        p.aviso = lambda texto, tom="info": self.avisos.append(texto)
        p._responde = lambda ident, r=None: self.respostas.append((ident, r))
        p._comecar_em = {}

        def busca(ident, _plat, fn, depois=None):
            def pronto(r):
                self.respostas.append((ident, r))
                if depois:
                    depois(r)
            self.tarefas(lambda: fn(self.ad), pronto, lambda m, _tb: self.respostas.append((ident, m)))
        p._busca = busca
        self.c = self.m._cliente = mock.Mock()
        self.t = self.m.t

    @property
    def p(self) -> Player:
        return self.t.player

    def ids(self):
        return [int(f["id"][5:]) for f in self.t.fila]

    def lista(self, *ns, **k):
        """Uma lista inteira tocando, com a primeira faixa aberta."""
        self.c.fila.return_value = resposta(*ns, **k)
        self.m.m_mus_tocar(1, None, {"lista": "PL1"})
        self.tarefas.solta()
        self.tarefas.solta()
        self.p.abre()


class TocadorTests(Base):
    def test_uma_musica_toca_antes_de_a_fila_chegar(self):
        self.c.fila.return_value = resposta(1, 2, 3, mais="m", abas={"letra": "L"})
        self.m.m_mus_tocar(1, faixa(1))
        self.assertTrue(self.t.tocando and self.t.carregando)
        self.tarefas.solta(0)                                  # o link do áudio
        self.assertEqual(self.p.cargas, [(f"https://a/{vid(1)}/alta", 0.0)])
        self.assertTrue(self.p.args["so_audio"])
        self.p.abre()
        self.tarefas.solta(0)                                  # a fila
        self.assertEqual((self.ids(), self.t.i, len(self.p.cargas)), ([1, 2, 3], 0, 1))
        self.assertEqual(self.c.fila.call_args.kwargs["lista"], "RDAMVM" + vid(1))

    def test_duas_listas_em_seguida_vale_a_ultima(self):
        self.t.continuar = False
        self.lista(1)
        self.c.fila.side_effect = lambda **k: resposta(*{"PLa": (5, 6), "PLb": (7, 8)}[k["lista"]])
        self.m.m_mus_tocar(1, None, {"lista": "PLa"})
        self.m.m_mus_tocar(1, None, {"lista": "PLb"})
        self.assertEqual(self.ids(), [1])                      # a atual segue tocando até a nova chegar
        self.tarefas.todas()
        self.assertEqual(self.ids(), [7, 8])

    def test_no_meio_de_um_album(self):
        self.c.fila.return_value = resposta(1, 2, 3, atual=2)
        self.m.m_mus_tocar(1, faixa(3), {"lista": "OLAK1"})
        self.t.poe([faixa(9)], True)                           # posta enquanto a fila carregava
        self.t.continuar = False
        self.tarefas.todas()
        self.assertEqual((self.ids(), self.t.i), ([1, 2, 3, 9], 2))

    def test_escolher_outra_descarta_o_que_estava_vindo(self):
        self.c.fila.side_effect = lambda **k: resposta(int(k["video"][5:]), 50)
        self.m.m_mus_tocar(1, faixa(1))
        self.m.m_mus_tocar(2, faixa(2))
        link1, fila1, link2, fila2 = self.tarefas
        self.tarefas[:] = [link2, fila2, link1, fila1]         # as da primeira chegam por último
        self.tarefas.todas()
        self.assertEqual([c[0] for c in self.p.cargas], [f"https://a/{vid(2)}/alta"])
        self.assertEqual(self.ad.resolve_audio.call_count, 1)          # a primeira nem chega a pedir o link
        self.assertEqual(self.ids(), [2, 50])

    def test_proxima_antes_de_a_fila_chegar(self):
        self.t.continuar = False
        self.c.fila.return_value = resposta(1, 2, 3, mais="m")
        self.m.m_mus_tocar(1, faixa(1))
        self.t.continuar = True
        self.m.m_mus_proxima(0)
        self.assertEqual(len(self.tarefas), 2)                 # espera a que já foi pedida
        self.tarefas.solta(1)
        self.assertEqual((self.t.i, self.t.atual["id"]), (1, vid(2)))

    def test_sem_a_fila_a_musica_toca_e_o_radio_assume(self):
        self.c.fila.side_effect = [RuntimeError("fora do ar"), resposta(1, 4, 5)]
        with mock.patch.object(modulo.relatorio, "registra_tela"):
            self.m.m_mus_tocar(1, faixa(1))
            self.tarefas.todas()
        self.assertEqual((self.ids(), self.t.i, len(self.p.cargas)), ([1, 4, 5], 0, 1))

    def test_passa_sozinha_e_prepara_a_proxima(self):
        self.t.continuar = False
        self.lista(1, 2, 3)
        self.p.anda(5)
        self.assertFalse(self.tarefas)
        self.p.anda(11)
        self.p.anda(12)
        self.assertEqual(len(self.tarefas), 1)                 # um pedido só
        self.tarefas.solta()
        self.p.acaba()
        self.assertEqual((self.t.i, len(self.p.cargas)), (1, 2))      # sem esperar nova busca do link

    def test_repetir(self):
        self.lista(1, 2)
        self.m.m_mus_repetir(0)
        self.m.m_mus_repetir(0)
        self.assertEqual(self.t.repetir, "uma")
        self.p.acaba()
        self.assertEqual((self.t.i, self.p.reinicios), (0, 1))
        self.m.m_mus_proxima(0)                                # a pessoa ainda pode avançar
        self.assertEqual(self.t.i, 1)
        self.tarefas.todas(); self.p.abre()
        self.t.repetir = "tudo"
        self.p.acaba()
        self.assertEqual(self.t.i, 0)

    def test_fim_da_fila_continua_com_o_radio(self):
        self.t.continuar = False
        self.lista(1)
        self.t.continuar = True
        self.c.fila.return_value = resposta(1, 7, 8, lista="RD")
        self.p.acaba()
        self.assertTrue(self.t.tocando and self.t.carregando)
        self.tarefas.solta()
        self.assertEqual((self.ids(), self.t.i), ([1, 7, 8], 1))       # sem repetir a que acabou
        self.assertEqual(self.c.fila.call_args.kwargs["lista"], "RDAMVM" + vid(1))

    def test_fim_da_fila_sem_continuar_para(self):
        self.t.continuar = False
        self.lista(1)
        self.p.acaba()
        self.assertFalse(self.t.tocando)
        self.m.m_mus_alterna(0)
        self.assertTrue(self.t.tocando)
        self.assertEqual(self.p.reinicios, 1)

    def test_playlist_longa_pede_a_pagina_seguinte(self):
        self.c.fila.return_value = resposta(1, 2, mais="pag2")
        self.m.m_mus_tocar(1, None, {"lista": "PL1"})
        self.tarefas.solta()
        self.c.fila.return_value = resposta(3, 4)
        self.tarefas.todas()
        self.assertEqual(self.c.fila.call_args_list[1].kwargs, {"ficha": "pag2"})
        self.assertEqual(self.ids()[:4], [1, 2, 3, 4])

    def test_aleatorio_vai_e_volta(self):
        self.t.continuar = False
        self.lista(*range(1, 21))
        self.t.vai(4)
        self.m.m_mus_aleatorio(0)
        self.assertEqual((self.t.i, self.ids()[0], sorted(self.ids())), (0, 5, list(range(1, 21))))
        self.assertNotEqual(self.ids()[1:], [n for n in range(1, 21) if n != 5])
        self.m.m_mus_aleatorio(0)
        self.assertEqual((self.t.i, self.ids()), (4, list(range(1, 21))))

    def test_mexer_na_fila(self):
        self.t.continuar = False
        self.lista(1, 2, 3, 4)
        u = {int(f["id"][5:]): f["uid"] for f in self.t.fila}
        self.m.m_mus_mover(0, u[4], 0)
        self.assertEqual((self.ids(), self.t.atual["id"]), ([4, 1, 2, 3], vid(1)))
        self.m.m_mus_tirar(0, u[4])
        self.assertEqual((self.ids(), self.t.i), ([1, 2, 3], 0))
        self.m.m_mus_por(9, faixa(8), True)
        self.m.m_mus_por(9, faixa(9), False)
        self.assertEqual(self.ids(), [1, 8, 2, 3, 9])
        self.m.m_mus_tirar(0, u[1])                            # a que está tocando: vai para a seguinte
        self.assertEqual((self.ids(), self.t.i, self.t.tocando), ([8, 2, 3, 9], 0, True))
        for f in list(self.t.fila):
            self.m.m_mus_tirar(0, f["uid"])
        self.assertEqual((self.t.fila, self.t.atual, self.t.tocando), ([], None, False))

    def test_por_um_album_inteiro_na_fila(self):
        self.t.continuar = False
        self.lista(1, 2)
        self.c.fila.return_value = resposta(5, 6)
        self.m.m_mus_por(9, {"tipo": "album", "toca": "OLAK"}, True)
        self.tarefas.todas()
        self.assertEqual(self.ids(), [1, 5, 6, 2])

    def test_erro_renova_o_link_e_depois_pula(self):
        self.t.continuar = False
        self.lista(1, 2)
        self.p.anda(50)
        self.tarefas.todas()                                   # a próxima, preparada
        self.p.errorOccurred.emit("403")
        self.tarefas.solta()
        self.assertEqual(self.p.cargas[-1], (f"https://a/{vid(1)}/alta", 50.0))     # do ponto em que estava
        self.p.errorOccurred.emit("403")
        self.assertEqual(self.t.i, 1)
        self.assertIn("não tocou", self.avisos[-1])

    def test_sem_saida_de_som_para_na_hora(self):
        self.t.continuar = False
        self.lista(1, 2, 3)
        self.p.errorOccurred.emit("Falha ao reproduzir o vídeo (audio output initialization failed).")
        self.assertEqual((self.t.i, self.t.tocando, len(self.tarefas), len(self.p.cargas)), (0, False, 0, 1))
        self.assertIn("nenhuma saída de som", self.avisos[-1])
        self.m.m_mus_alterna(0)                                # com o som de volta, tocar tenta de novo
        self.tarefas.todas()
        self.assertEqual((self.t.tocando, len(self.p.cargas)), (True, 2))

    def test_para_depois_de_tres_falhas(self):
        self.t.continuar = False
        self.ad.resolve_audio.side_effect = RuntimeError("indisponível")
        self.c.fila.return_value = resposta(*range(1, 9))
        self.m.m_mus_tocar(1, None, {"lista": "PL1"})
        self.tarefas.todas()
        self.assertEqual((self.t.i, self.t.tocando), (2, False))
        self.assertEqual(self.ad.resolve_audio.call_count, 3)

    def test_conexao_cai_no_meio(self):
        self.lista(1, 2)
        self.p.time_pos, self.p.eof = 60.0, True
        self.p.endOfFile.emit()
        self.tarefas.todas()
        self.assertEqual((self.t.i, self.p.cargas[-1][1]), (0, 60.0))

    def test_anterior(self):
        self.t.continuar = False
        self.lista(1, 2)
        self.t.vai(1); self.tarefas.todas(); self.p.abre()
        self.p.anda(30)
        self.m.m_mus_anterior(0)
        self.assertEqual((self.t.i, self.p.time_pos), (1, 0.0))
        self.m.m_mus_anterior(0)
        self.assertEqual(self.t.i, 0)

    def test_pausar_enquanto_carrega(self):
        self.c.fila.return_value = resposta(1)
        self.m.m_mus_tocar(1, faixa(1))
        self.m.m_mus_alterna(0)
        self.tarefas.todas()
        self.p.abre()
        self.assertTrue(self.p.paused)
        self.m.m_mus_alterna(0)
        self.assertFalse(self.p.paused)

    def test_qualidade_continua_do_ponto(self):
        self.lista(1)
        self.tarefas.clear()
        self.p.anda(42)
        self.m.m_mus_qualidade(0, "baixa")
        self.tarefas.todas()
        self.assertEqual(self.p.cargas[-1], (f"https://a/{vid(1)}/baixa", 42.0))

    def test_volume_e_guardado(self):
        self.m.m_mus_volume(0, 37.4)
        self.m.m_mus_mudo(0)
        self.m.encerrar()
        self.assertEqual(self.config["music_volume"], 37)

    def test_tocar_junto_e_guardado(self):
        self.assertFalse(self.t.junto)
        self.m.m_mus_junto(0, True)
        self.m.m_mus_junto(0, True)
        self.ponte.junto_mudou.assert_called_once()
        self.m._envia()
        self.assertTrue([d for n, d in self.saidas if n == "mus"][-1]["junto"])
        self.m.encerrar()
        self.assertTrue(self.config["music_with_live"])
        self.assertTrue(modulo.Musica(self.ponte).t.junto)

    def test_temporizador(self):
        self.t.continuar = False
        self.lista(1, 2)
        self.m.m_mus_timer(0, "fim")
        self.p.acaba()
        self.assertEqual((self.t.tocando, self.t.i), (False, 0))
        self.m.m_mus_alterna(0)
        self.m.m_mus_timer(0, 15)
        self.m._ate = 0.001
        self.m._envia_tempo()
        self.assertFalse(self.t.tocando)

    def test_id_invalido_nao_toca(self):
        self.assertRaises(ValueError, self.m.m_mus_tocar, 1, {"id": "../x", "titulo": "x"})
        self.assertRaises(ValueError, self.m.m_mus_tocar, 1, None, {})


class ContaTests(Base):
    def test_historico_so_com_conta(self):
        self.lista(1)
        self.assertFalse(self.c.record_playback_start.called)
        self.m.t.limpa()
        self.tarefas.clear()
        self.ad.account = {"username": "eu"}
        self.c.record_playback_start.return_value = {"u": 1}
        self.lista(2)
        self.tarefas.todas()
        self.c.record_playback_start.assert_called_once_with(vid(2))
        for s in range(1, 20):
            self.p.anda(float(s))
        self.p.anda(150.0)                                     # pular não conta como ouvido
        self.tarefas.todas()
        self.assertEqual(self.c.record_playback_watchtime.call_args.kwargs["seconds"], 15.0)
        self.m.m_mus_fechar(0)
        self.tarefas.todas()
        self.assertEqual(self.c.record_playback_end.call_args.kwargs["seconds"], 19.0)

    def test_gostei_marca_a_fila(self):
        self.lista(1, 2)
        self.tarefas.clear()
        self.m.m_mus_gostei(5, vid(1), "like")
        self.assertNotEqual(self.t.atual.get("gostei"), "LIKE")        # só depois de o servidor aceitar
        self.tarefas.todas()
        self.assertEqual(self.t.atual["gostei"], "LIKE")

    def test_gostei_vai_para_o_video_que_guarda_a_avaliacao(self):
        self.c.fila.return_value = {**resposta(1), "gostei": "LIKE", "curte": vid(9)}
        self.m.m_mus_tocar(1, faixa(1))
        self.tarefas.todas()
        self.assertEqual(self.m.t.atual["curte"], vid(9))
        self.m.m_mus_gostei(5, vid(1), "none", vid(9))
        self.tarefas.todas()
        self.c.avalia.assert_called_once_with("none", video=vid(9))
        self.assertEqual(self.m.t.atual["gostei"], "INDIFFERENT")

    def test_letra_usa_o_endereco_que_veio_com_a_fila(self):
        self.c.fila.return_value = resposta(1, abas={"letra": "MPLY"})
        self.m.m_mus_tocar(1, faixa(1))
        self.tarefas.todas()
        n = self.c.fila.call_count
        self.m.m_mus_letra(7, vid(1))
        self.tarefas.todas()
        self.c.letra.assert_called_once_with("MPLY")
        self.assertEqual(self.c.fila.call_count, n)

    def test_video_no_mesmo_ponto(self):
        self.lista(1)
        self.t.atual["video"] = True
        self.p.anda(61)
        self.ponte._toca_na_atual.return_value = 0
        self.m.m_mus_video(3)
        req = self.ponte._toca_na_atual.call_args.args[0]
        self.assertEqual((req.id, req.kind, self.ponte._comecar_em[req.key()], self.t.tocando), (vid(1), "video", 61.0, False))


class UmSomTests(unittest.TestCase):
    """As regras da Ponte: música e vídeo só tocam juntos com a opção ligada."""

    def monta(self, ao_vivo, mudo=False, junto=False):
        slot = mock.Mock(occupied=True, _started=True, status="playing", plan=mock.Mock(is_live=ao_vivo), player=mock.Mock(paused=False))
        mv = mock.Mock(_muted=mudo, _volume=80)
        mv.selected_slot.return_value = slot
        mv._toggle_mute.side_effect = lambda: setattr(mv, "_muted", not mv._muted)
        p = mock.Mock(mv=mv, _mudo_pela_musica=False, _tinha_som=False)
        p.musica.t.junto = junto
        for nome in ("_devolve_som", "musica_mudou"):
            setattr(p, nome, getattr(Ponte, nome).__get__(p))
        return p, mv, slot

    def test_live_fica_muda_e_volta(self):
        p, mv, slot = self.monta(True)
        Ponte.musica_mudou(p, True)
        self.assertTrue(mv._muted)
        slot.player.set_pause.assert_not_called()
        Ponte.musica_mudou(p, False)
        self.assertFalse(mv._muted)

    def test_live_que_ja_estava_muda_continua_muda(self):
        p, mv, _s = self.monta(True, mudo=True)
        Ponte.musica_mudou(p, True)
        Ponte.musica_mudou(p, False)
        self.assertTrue(mv._muted)

    def test_video_gravado_pausa(self):
        p, mv, slot = self.monta(False)
        Ponte.musica_mudou(p, True)
        slot.player.set_pause.assert_called_once_with(True)
        self.assertFalse(mv._muted)

    def test_video_que_volta_a_ter_som_pausa_a_musica(self):
        p, _mv, slot = self.monta(False)
        p.musica.tocando = True
        slot.player.paused = True
        Ponte._um_som_so(p, slot)
        p.musica.pausa.assert_not_called()
        slot.player.paused = False
        Ponte._um_som_so(p, slot)
        p.musica.pausa.assert_called_once()

    def test_junto_a_live_segue_com_som(self):
        p, mv, slot = self.monta(True, junto=True)
        p.musica.tocando = True
        p.musica_mudou(True)
        self.assertFalse(mv._muted)
        for mudo in (False, True, False):            # tirar e devolver o som da live não para a música
            mv._muted = mudo
            Ponte._um_som_so(p, slot)
        p.musica.pausa.assert_not_called()

    def test_junto_o_video_gravado_segue_com_som(self):
        p, mv, slot = self.monta(False, junto=True)
        p.musica.tocando = True
        p.musica_mudou(True)
        slot.player.set_pause.assert_not_called()
        for pausado in (True, False):                # pausar e voltar o vídeo não para a música
            slot.player.paused = pausado
            Ponte._um_som_so(p, slot)
        p.musica.pausa.assert_not_called()
        self.assertFalse(mv._muted)

    def test_desligar_a_opcao_com_um_video_gravado(self):
        for mudo in (False, True):                   # o vídeo com som pausa; o que já estava mudo segue
            with self.subTest(mudo=mudo):
                p, _mv, slot = self.monta(False, mudo=mudo)
                p.musica.tocando = True
                Ponte.junto_mudou(p)
                self.assertEqual(slot.player.set_pause.called, not mudo)
                p.musica.pausa.assert_not_called()

    def test_abrir_outra_transmissao(self):
        for junto, tipo, para in ((True, "live", False), (True, "video", False), (False, "live", True), (False, "video", True)):
            with self.subTest(junto=junto, tipo=tipo):
                p, mv, _s = self.monta(True, junto=junto)
                mv.selected = 0
                Ponte._carregando(p, 0, mock.Mock(kind=tipo))
                self.assertEqual(p.musica.pausa.called, para)

    def test_mudar_a_opcao_com_a_musica_tocando(self):
        p, mv, slot = self.monta(True)
        p.musica.tocando = True
        p.musica_mudou(True)
        p.musica.t.junto = True
        Ponte.junto_mudou(p)
        self.assertFalse(mv._muted)
        p.musica.t.junto = False
        Ponte.junto_mudou(p)
        self.assertTrue(mv._muted)
        Ponte._um_som_so(p, slot)
        p.musica.pausa.assert_not_called()
        p.musica_mudou(False)
        self.assertFalse(mv._muted)

    def test_ligar_a_opcao_respeita_a_live_que_a_pessoa_calou(self):
        p, mv, _s = self.monta(True, mudo=True)
        p.musica.tocando = True
        p.musica_mudou(True)
        p.musica.t.junto = True
        Ponte.junto_mudou(p)
        self.assertTrue(mv._muted)


if __name__ == "__main__":
    unittest.main()
