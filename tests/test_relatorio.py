"""Relatório de bugs: anota a falha sem dados da pessoa e envia ao servidor do projeto."""
import os
import ssl
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QPushButton

from liveview import config, relatorio


class RelatorioTests(unittest.TestCase):
    def setUp(self):
        QApplication.instance() or QApplication([])
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pasta = Path(tmp.name)
        contas = {"kick": {"username": "fulano_da_silva", "session_token": "123|segredoDaConta", "browser": "firefox"}}
        for p in (mock.patch.object(config, "cache_dir", lambda: self.pasta), mock.patch.object(config, "load_all_auth", lambda: contas),
                  mock.patch.object(relatorio, "_falhas", None)):
            p.start()
            self.addCleanup(p.stop)
        self.toques = []
        toca = lambda: self.toques.append(1)
        relatorio.sino.novo.connect(toca)
        self.addCleanup(lambda: relatorio.sino.novo.disconnect(toca))

    def test_tira_o_que_identifica_a_pessoa(self):
        casa = str(Path.home())
        t = relatorio.limpa(f"{casa}/app.py C:\\Users\\Joana\\x /home/joana/y a@b.com Bearer abcdef123456 oauth:zzzzzz9999 "
                            "https://x.com/v?sig=abc123&t=1 access_token=qwerty 'SAPISID': 'valor' fulano_da_silva 123|segredoDaConta "
                            "0123456789abcdef0123456789abcdef01234567 firefox KeyError: 'title'")
        for ruim in (casa, "Joana", "joana", "a@b.com", "abcdef123456", "zzzzzz9999", "abc123", "qwerty", "valor", "fulano_da_silva",
                     "segredoDaConta", "0123456789abcdef"):
            self.assertNotIn(ruim, t)
        for bom in ("app.py", "https://x.com/v", "firefox", "KeyError: 'title'"):
            self.assertIn(bom, t)

    def test_repetida_conta_vezes_e_avisa_uma_vez(self):
        for _ in range(3):
            relatorio.registra("Interface", ValueError("x"))
        self.assertEqual([(f["erro"], f["vezes"]) for f in relatorio.falhas()], [("ValueError: x", 3)])
        self.assertEqual(len(self.toques), 1)
        with mock.patch.object(relatorio, "_falhas", None):
            self.assertEqual(len(relatorio.falhas()), 1)            # ficou em disco para a próxima abertura
        relatorio.apaga()
        self.assertIn("Nenhuma.", relatorio.texto())

    def test_guarda_so_as_ultimas(self):
        for i in range(relatorio.GUARDADAS + 5):
            relatorio.registra("x", f"erro {i}")
        self.assertEqual(len(relatorio.falhas()), relatorio.GUARDADAS)
        self.assertEqual(relatorio.falhas()[-1]["erro"], f"erro {relatorio.GUARDADAS + 4}")

    def test_certificado_vira_registro_na_terceira_falha_e_internet_fora_nao(self):
        for n in (1, 2, 3, 4):
            relatorio.registra_conexao("Chat", ssl.SSLCertVerificationError("certificate verify failed"), n)
            relatorio.registra_conexao("Chat", socket.gaierror("sem internet"), n)
        self.assertEqual(len(relatorio.falhas()), 1)
        self.assertIn("certificate", relatorio.falhas()[0]["erro"])

    def test_erro_solto_em_thread_e_na_interface_sao_anotados(self):
        antes = sys.excepthook, threading.excepthook
        try:
            (self.pasta / "queda.log").write_text("Fatal Python error: Segmentation fault\n", encoding="utf-8")
            with mock.patch.object(relatorio.faulthandler, "enable"), mock.patch.object(relatorio, "queda_nova", False), \
                    mock.patch.object(sys, "stderr", None):
                relatorio.instala()
                self.assertTrue(relatorio.queda_nova)
                t = threading.Thread(target=lambda: {}["falta"])
                t.start()
                t.join()
        finally:
            sys.excepthook, threading.excepthook = antes
            relatorio._arquivo_queda.close()
        self.assertEqual([f["origem"] for f in relatorio.falhas()], ["O app fechou sozinho", "Interface"])

    def test_erro_mostrado_na_tela_ja_vai_no_relatorio(self):
        self.assertTrue(relatorio.registra_tela("Consulta (Kick)", "HTTP 500", "rastro"))
        self.assertIn("O app anotou este erro: `HTTP 500` (Consulta (Kick)).", relatorio.texto())
        self.assertEqual(self.toques, [])                       # a pessoa já está vendo o erro
        relatorio.registra_tarefa(KeyError("title"))
        self.assertTrue(relatorio.registra_tela("Consulta (Kick)", "'title'"))
        self.assertEqual(len(relatorio.falhas()), 2)            # a mesma falha não entra duas vezes
        for esperado in ("Entre na sua conta Kick para ver os canais seguidos.", "Falha de rede ao falar com a Twitch", ""):
            self.assertFalse(relatorio.registra_tela("x", esperado))
        self.assertEqual(len(relatorio.falhas()), 2)

    def _botao(self, d, *nomes):
        return next(b for b in d.findChildren(QPushButton) if b.text() in nomes)

    def _espera(self, pronto):
        fim = time.monotonic() + 5
        while not pronto() and time.monotonic() < fim:
            QApplication.processEvents()
            time.sleep(.01)
        self.assertTrue(pronto())

    def test_janela_abre_e_nada_e_enviado_sozinho(self):
        with mock.patch("requests.post") as posta:
            d = relatorio.abre(None, "nova")
            QApplication.processEvents()
            posta.assert_not_called()
            d.reject()

    def test_falha_guarda_e_nova_tentativa_envia(self):
        relatorio.registra("Player", "quebrou")
        with mock.patch.object(relatorio, "SERVIDOR", "https://x.test/"), mock.patch("requests.post") as posta:
            posta.side_effect = requests.ConnectionError("sem rede")
            d = relatorio.abre(None, "nova")
            d.findChild(QPlainTextEdit).appendPlainText("fiz tal coisa")
            d.findChild(QLineEdit).setText("eu@x.com")
            self._botao(d, "Enviar").click()
            self._espera(lambda: any(b.text() == "Tentar de novo" for b in d.findChildren(QPushButton)))
            d.reject()
            self.assertEqual(len(relatorio.falhas()), 1)
            posta.side_effect, posta.return_value = None, SimpleNamespace(status_code=201)
            d = relatorio.abre(None, "nova")                       # o que não foi enviado volta
            self.assertIn("fiz tal coisa", d.findChild(QPlainTextEdit).toPlainText())
            self.assertEqual(d.findChild(QPlainTextEdit).toPlainText().count("### Sistema"), 1)      # sem repetir
            self._botao(d, "Enviar").click()
            self._espera(lambda: any(b.text() == "Enviado" for b in d.findChildren(QPushButton)))
            d.reject()
        self.assertEqual(posta.call_args.args[0], "https://x.test/relatorio")
        enviado = posta.call_args.kwargs["json"]
        self.assertEqual((enviado["contato"], enviado["titulo"]), ("eu@x.com", "Player: quebrou"))
        self.assertIn("fiz tal coisa", enviado["texto"])
        self.assertEqual((relatorio.falhas(), relatorio._le_rascunho()), ([], ("", "", "")))

    def test_apagar_registro_leva_tambem_o_que_nao_foi_enviado(self):
        relatorio.registra("Player", "falha antiga")
        base = relatorio.texto("nova")
        relatorio._guarda_rascunho(base + "escrito por mim\n", "", base)
        relatorio.registra("Player", "falha nova")
        d = relatorio.abre(None, "nova")
        campo = d.findChild(QPlainTextEdit)
        for t in ("falha antiga", "falha nova", "escrito por mim"):
            self.assertIn(t, campo.toPlainText())
        self._botao(d, "Apagar registro").click()
        self.assertNotIn("falha", campo.toPlainText().replace("Falhas", ""))
        self.assertIn("escrito por mim", campo.toPlainText())
        self.assertEqual(relatorio._le_rascunho(), ("", "", ""))
        d.reject()

    def test_recusa_do_servidor_aparece_e_sem_endereco_avisa(self):
        with mock.patch.object(relatorio, "SERVIDOR", ""), self.assertRaisesRegex(RuntimeError, "configurado"):
            relatorio.envia("texto")
        recusa = SimpleNamespace(status_code=429, json=lambda: {"erro": "Muitos relatórios hoje."})
        with mock.patch.object(relatorio, "SERVIDOR", "https://x.test"), mock.patch("requests.post", return_value=recusa), \
                self.assertRaisesRegex(RuntimeError, "Muitos relatórios"):
            relatorio.envia("texto")


if __name__ == "__main__":
    unittest.main()
