"""A página da interface nova abre no motor web e desenha os cartões (sem vídeo e sem rede)."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


def tem_webengine() -> bool:
    try:
        return importlib.util.find_spec("PySide6.QtWebEngineWidgets") is not None
    except ImportError:
        return False


@unittest.skipUnless(tem_webengine(), "QtWebEngine não instalado")
class PaginaTests(unittest.TestCase):
    def test_abre_e_desenha(self):
        # processo à parte: o QtWebEngine precisa ser importado antes do QApplication dos outros testes
        p = subprocess.run([sys.executable, "-m", "liveview", "--self-test"], cwd=RAIZ,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-1500:])


class OrdemTests(unittest.TestCase):
    def test_a_ponte_so_liga_com_todos_os_arquivos_carregados(self):
        """O canal pode responder antes de o musica.js chegar; a página abriria vazia."""
        app = (RAIZ / "liveview" / "nova" / "pagina" / "app.js").read_text(encoding="utf-8")
        self.assertEqual(app.count("new QWebChannel("), 1)
        self.assertIn('addEventListener("DOMContentLoaded", () => new QWebChannel(', app)


if __name__ == "__main__":
    unittest.main()
