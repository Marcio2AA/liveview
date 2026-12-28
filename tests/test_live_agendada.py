"""Live ou estreia agendada: lê o horário dela, espera na tela e abre sozinha, sem virar erro."""

import os
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from liveview import relatorio  # noqa: E402
from liveview.multiview import ESPERA_FALHAS, MultiViewWidget, contador, proxima_consulta, texto_da_espera  # noqa: E402
from liveview.platforms.base import AindaNaoComecou, PlaybackPlan, StreamRequest  # noqa: E402
from liveview.platforms.youtube import YouTubeAdapter, _inicio_do_texto  # noqa: E402

DIA = 86400


def yt_falso(msg, info=None):
    """YoutubeDL que se comporta como o real: erro sem formatos, metadados com ignore_no_formats_error."""
    class Falso:
        abertas = []

        def __init__(self, opts):
            self.opts = opts
            Falso.abertas.append(opts)

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def extract_info(self, _url, download=False):
            if self.opts.get("ignore_no_formats_error") and info is not None:
                return info
            raise RuntimeError(f"ERROR: [youtube] VID12345678: {msg}")
    return Falso


class LeituraDoHorario(unittest.TestCase):
    def resolve(self, msg, info=None):
        yt = YouTubeAdapter()
        yt.account = None
        yt.client.clear_auth()
        falso = yt_falso(msg, info)
        with patch("yt_dlp.YoutubeDL", falso), self.assertRaises(AindaNaoComecou) as r:
            yt.resolve(StreamRequest(platform="youtube", kind="video", id="VID12345678"))
        return r.exception, falso.abertas

    def test_usa_o_horario_exato_de_cada_uma(self):
        for falta in (600, 3 * 3600, 188 * DIA):
            inicio = int(time.time()) + falta
            e, abertas = self.resolve("This live event will begin in 7 minutes.",
                                      {"release_timestamp": inicio, "title": "Final", "channel": "Canal"})
            self.assertEqual((e.inicio, e.estreia, e.titulo, e.canal), (inicio, False, "Final", "Canal"))
            self.assertEqual(len(abertas), 2)          # não tenta os outros clientes à toa

    def test_estreia(self):
        e, _ = self.resolve("Premieres in 2 days", {"release_timestamp": 1900000000})
        self.assertTrue(e.estreia)
        self.assertEqual(str(e), "Esta estreia ainda não começou.")

    def test_sem_data_le_o_tempo_da_mensagem(self):
        e, _ = self.resolve("This live event will begin in 5 hours.")
        self.assertAlmostEqual(e.inicio, time.time() + 5 * 3600, delta=5)

    def test_sem_nenhum_horario(self):
        for msg in ("This live event will begin in a few moments.", "Premiere will begin shortly"):
            self.assertIsNone(self.resolve(msg)[0].inicio)

    def test_unidades(self):
        for texto, seg in (("in 45 seconds", 45), ("in 1 minute", 60), ("in an hour", 3600), ("in 3 days", 3 * DIA)):
            self.assertAlmostEqual(_inicio_do_texto(texto), time.time() + seg, delta=2)


class Contagem(unittest.TestCase):
    def test_texto(self):
        agora = time.mktime((2026, 12, 28, 9, 0, 0, 0, 0, -1))
        for falta, relogio, texto in ((42, "00:42", "Começa hoje às 09:00."), (600, "10:00", "Começa hoje às 09:10."),
                                      (2 * 3600 + 305, "2:05:05", "Começa hoje às 11:05."), (DIA, "1 dia 00:00:00", "Começa em 29/12 às 09:00."),
                                      (3 * DIA + 3600, "3 dias 01:00:00", "Começa em 31/12 às 10:00.")):
            self.assertEqual((contador(agora + falta, agora), texto_da_espera(agora + falta, agora)), (relogio, texto))
        for sem in (agora, agora - 60, None):
            self.assertEqual(contador(sem, agora), "")
        self.assertIn("05/01/2027", texto_da_espera(agora + 8 * DIA, agora))
        self.assertIn("a qualquer momento", texto_da_espera(agora - 60, agora))
        self.assertEqual("Deve começar a qualquer momento.", texto_da_espera(None, agora))

    def test_intervalo_entre_consultas(self):
        for falta, espera in ((188 * DIA, 1800), (600, 300), (20, 30), (-10, 30), (-600, 120), (-DIA, 300)):
            self.assertEqual(proxima_consulta(1000.0 + falta, 1000.0), espera)
        self.assertEqual(proxima_consulta(None, 1000.0), 60)


class EsperaNaTela(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.respostas, self.erros, self.abertas = [], [], []
        teste = self

        class Adaptador:
            def resolve(self, *_a, **_k):
                r = teste.respostas.pop(0)
                if isinstance(r, Exception):
                    raise r
                return r

        def na_hora(fn, on_done=None, on_error=None, **_k):
            try:
                r = fn()
            except Exception as exc:  # noqa: BLE001
                on_error(str(exc), "")
            else:
                on_done(r)

        p = patch("liveview.multiview.run_async", na_hora)
        p.start()
        self.addCleanup(p.stop)
        self.mv = MultiViewWidget(Adaptador())
        self.addCleanup(self.mv.shutdown)
        self.mv.streamError.connect(lambda _i, m: self.erros.append(m))
        self.mv.streamStarted.connect(lambda i, _r, _p: self.abertas.append(i))
        self.s = self.mv.slots[0]
        self.s.apply_plan = lambda plan, **_k: (setattr(self.s, "espera", None), self.s.set_status("loading"))

    def abre(self, falta, kind="video"):
        self.respostas.append(AindaNaoComecou(time.time() + falta, titulo="Final", canal="Canal"))
        self.mv.load_stream(StreamRequest(platform="youtube", kind=kind, id="VID12345678"))

    def vence(self):
        self.s.consulta_em = 0
        self.mv._anda_espera()

    def test_espera_sem_erro_e_abre_sozinha(self):
        for kind in ("video", "live"):
            with self.subTest(kind=kind):
                self.abertas.clear()
                self.abre(600, kind)
                self.assertEqual((self.s.status, self.s.last_error, self.erros), ("waiting", "", []))
                self.assertIn(self.s.ph_contador.text(), ("10:00", "09:59"))
                self.assertEqual(self.s.request.title, "Final")
                self.assertTrue(self.mv._relogio_espera.isActive())
                self.mv._anda_espera()                       # ainda não é hora: não consulta
                self.assertEqual(self.abertas, [])
                self.respostas.append(PlaybackPlan(url="https://media/live", is_live=True))
                self.vence()
                self.assertEqual(self.abertas, [0])
                self.s._show_placeholder("Carregando…")
                self.assertTrue(self.s.ph_contador.isHidden())       # o relógio não sobra em outros avisos
                self.assertEqual(self.s.request.kind, "live")
                self.mv._anda_espera()
                self.assertFalse(self.mv._relogio_espera.isActive())
                self.mv.close_slot(0)

    def test_horario_adiado_atualiza_a_contagem(self):
        self.abre(600)
        self.respostas.append(AindaNaoComecou(time.time() + 2 * 3600))
        self.vence()
        self.assertIn(self.s.ph_contador.text(), ("2:00:00", "1:59:59"))

    def test_atraso_nao_esquece_o_horario(self):
        self.abre(-120)
        marcado = self.s.espera.inicio
        self.respostas.append(AindaNaoComecou(None))         # "will begin in a few moments", sem data
        self.vence()
        self.assertEqual(self.s.espera.inicio, marcado)
        self.assertIn("Já passou do horário marcado", self.s.ph_sub.text())

    def test_queda_da_internet_nao_encerra_a_espera(self):
        self.abre(600)
        self.respostas += [RuntimeError("sem internet")] * (ESPERA_FALHAS + 1)
        for _ in range(ESPERA_FALHAS):
            self.vence()
            self.assertEqual((self.s.status, self.erros), ("waiting", []))
        self.vence()
        self.assertEqual((self.s.status, self.erros), ("error", ["sem internet"]))

    def test_fechar_a_tela_cancela(self):
        self.abre(600)
        self.mv.close_slot(0)
        self.vence()                                         # sem respostas: consultar daria erro
        self.assertFalse(self.mv._relogio_espera.isActive())
        self.assertIsNone(self.s.espera)


class SemRelatoFalso(unittest.TestCase):
    def test_agendada_nao_e_bug(self):
        for estreia in (False, True):
            self.assertTrue(relatorio.ESPERADO.search(str(AindaNaoComecou(estreia=estreia))))


if __name__ == "__main__":
    unittest.main()
