"""PiP na tela de verdade: ela precisa ser opaca e sair do lugar quando a pessoa arrasta.

Uso (macOS, na raiz do projeto): python3 packaging/macos/teste_tela.py VIDEO PASTA_DE_SAIDA
Fotografa a tela com dois fundos (magenta e verde): se a imagem da PiP mudar com o fundo, ela está
transparente. Depois arrasta com eventos de mouse do sistema. Repete com a pintura antiga, só para
registrar se a causa do defeito era mesmo aquela.
"""

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["LIVEVIEW_VIDEO_BACKEND"] = "libmpv"
os.environ["LIVEVIEW_CONFIG_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from liveview.libmpv_backend import LibMpvController
from liveview.pip import PipWindow
from liveview.video import LibMpvVideoSurface

APERTA, SOLTA, MOVE, ARRASTA = 1, 2, 5, 6


class Ponto(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


def rato(tipo: int, x: float, y: float) -> None:
    cg = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cg.CGEventCreateMouseEvent.restype = ctypes.c_void_p
    cg.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, Ponto, ctypes.c_uint32]
    cg.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
    cg.CGEventPost(0, cg.CGEventCreateMouseEvent(None, tipo, Ponto(x, y), 0))


def fotografa(arquivo: str) -> None:
    subprocess.run(["screencapture", "-x", arquivo], check=True, timeout=30)


def pintura_antiga(self, _evento) -> None:
    p = QPainter(self)
    if not (self._player and self._player.paint_current(p, self.rect())):
        p.fillRect(self.rect(), QColor("#000000"))
    p.end()


def main(midia: str, saida: Path) -> int:
    saida.mkdir(parents=True, exist_ok=True)
    app = QApplication(sys.argv[:1])
    r: dict = {"sistema": sys.platform, "tela": app.primaryScreen().size().toTuple()}

    def espera(segundos: float, pronto=lambda: False) -> bool:
        fim = time.monotonic() + segundos
        while time.monotonic() < fim:
            app.processEvents()
            if pronto():
                return True
            time.sleep(0.01)
        return bool(pronto())

    fundo = QWidget()
    fundo.setGeometry(app.primaryScreen().availableGeometry().adjusted(40, 40, -40, -40))
    fundo.show()

    def testa(nome: str) -> dict:
        pip, video, player = PipWindow(), LibMpvVideoSurface(), LibMpvController()
        carregou, voltou = [], []
        player.fileLoaded.connect(lambda: carregou.append(1))
        pip.returnRequested.connect(lambda: voltou.append(1))
        player.start(video, user_agent="Mozilla/5.0")
        pip.attach(video, video)
        player.load(midia)
        pip.open_near(fundo)
        d: dict = {"video": espera(20, lambda: carregou and player.render_count > 3)}
        player.set_pause(True)
        espera(1)
        fotos = []
        for cor in ("#ff00ff", "#00ff00"):
            fundo.setStyleSheet(f"background: {cor};")
            pip.raise_()
            espera(1.5)
            arquivo = saida / f"{nome}-{cor[1:]}.png"
            fotografa(str(arquivo))
            fotos.append(QImage(str(arquivo)))
        escala = fotos[0].width() / app.primaryScreen().size().width()

        def diferenca(x: float, y: float) -> int:
            a, b = (f.pixelColor(int(x * escala), int(y * escala)) for f in fotos)
            return max(abs(a.red() - b.red()), abs(a.green() - b.green()), abs(a.blue() - b.blue()))

        g = pip.geometry()
        # o fundo precisa ter mudado na foto; sem isso ela não prova nada
        d["foto_vale"] = diferenca(g.x() - 30, g.center().y()) > 150
        d["mudou_com_o_fundo"] = max(diferenca(g.x() + g.width() * i / 10, g.y() + g.height() * j / 10)
                                     for i in range(1, 10) for j in range(1, 8))
        d["opaca"] = d["foto_vale"] and d["mudou_com_o_fundo"] <= 12

        antes, c = pip.pos(), g.center()
        rato(MOVE, c.x(), c.y())
        espera(0.3)
        rato(APERTA, c.x(), c.y())
        espera(0.2)
        for i in range(1, 16):
            rato(ARRASTA, c.x() - 12 * i, c.y() - 8 * i)
            espera(0.03)
        rato(SOLTA, c.x() - 180, c.y() - 120)
        espera(0.5)
        andou = pip.pos() - antes
        d["andou"] = [andou.x(), andou.y()]
        d["arrasta"] = (andou - QPoint(-180, -120)).manhattanLength() <= 12
        fotografa(str(saida / f"{nome}-arrastada.png"))
        rato(MOVE, pip.geometry().center().x() + 5, pip.geometry().center().y())
        espera(0.5)
        b = pip.return_btn.mapToGlobal(pip.return_btn.rect().center())
        for tipo in (MOVE, APERTA, SOLTA):
            rato(tipo, b.x(), b.y())
            espera(0.2)
        d["botao_voltar"] = bool(voltou)
        player.shutdown()
        pip.detach()
        video.hide()
        pip.finish()
        espera(0.3)
        return d

    r["corrigida"] = testa("corrigida")
    nova, LibMpvVideoSurface.paintEvent = LibMpvVideoSurface.paintEvent, pintura_antiga
    r["pintura_antiga"] = testa("antiga")
    LibMpvVideoSurface.paintEvent = nova
    c = r["corrigida"]
    r["ok"] = all(c[k] for k in ("video", "opaca", "arrasta", "botao_voltar"))
    texto = json.dumps(r, ensure_ascii=False, indent=2)
    (saida / "pip.json").write_text(texto, encoding="utf-8")
    print("PIP " + texto, flush=True)
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], Path(sys.argv[2])))
