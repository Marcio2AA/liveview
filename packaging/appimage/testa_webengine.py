"""Confere, com o Python do AppDir, se o motor web empacotado abre uma página local.

Uso (feito pelo build.sh): QT_QPA_PLATFORM=offscreen python -P testa_webengine.py [index.html]
Sai com 0 só se a página carregar, o JavaScript rodar e o qwebchannel.js embutido existir.
"""

import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

MINIMA = """<!DOCTYPE html><meta charset="utf-8"><title>teste</title>
<script src="qrc:///qtwebchannel/qwebchannel.js"></script><p>LiveView"""

pagina = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
pasta = tempfile.TemporaryDirectory()
if pagina is None or not pagina.is_file():
    pagina = Path(pasta.name) / "index.html"
    pagina.write_text(MINIMA, encoding="utf-8")

QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
app = QApplication(sys.argv[:1])
perfil = QWebEngineProfile()          # sem nome: nada gravado em disco
visao = QWebEngineView()


class Pagina(QWebEnginePage):
    def javaScriptConsoleMessage(self, *_a) -> None:  # noqa: N802
        pass                          # sem a ponte do app a página reclama; aqui não importa


web = Pagina(perfil, visao)
visao.setPage(web)
canal = QWebChannel(web)
web.setWebChannel(canal)
resultado = {"carregou": False, "js": None}


def ao_carregar(ok: bool) -> None:
    resultado["carregou"] = bool(ok)
    if not ok:
        app.exit(1)
        return
    web.runJavaScript("typeof QWebChannel", ao_responder)


def ao_responder(valor) -> None:
    resultado["js"] = valor
    app.exit(0 if valor == "function" else 1)


web.loadFinished.connect(ao_carregar)
web.renderProcessTerminated.connect(lambda *a: (print("processo da página caiu:", *a), app.exit(1)))
QTimer.singleShot(40000, lambda: (print("tempo esgotado"), app.exit(1)))
visao.resize(900, 600)
visao.show()
visao.load(QUrl.fromLocalFile(str(pagina)))
codigo = app.exec()
print(f"WebEngine: {pagina.name} carregou={resultado['carregou']} QWebChannel={resultado['js']}")

import shiboken6  # noqa: E402

shiboken6.delete(web)                 # a página precisa morrer antes do perfil
sys.exit(codigo)
