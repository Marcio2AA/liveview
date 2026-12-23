"""Regressão: decodificar imagens no pool não pode travar a interface (deadlock GIL × mutex do Qt).

O Qt segura um mutex global enquanto o QImageReader sonda o formato. Se o dispositivo lido for
um QBuffer criado em Python, cada método virtual dele pede o GIL; com a thread da interface
segurando o GIL e esperando o mesmo mutex (layout do chat), o aplicativo congelava para sempre.
O cenário roda em outro processo porque um deadlock não pode ser interrompido por dentro.
"""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_SCENARIO = r"""
import sys, threading, time
sys.setswitchinterval(1e-5)
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QTextDocument
from PySide6.QtWidgets import QApplication
from liveview.images import decode_animation_bytes, decode_first_frame

app = QApplication([])
img = QImage(8, 8, QImage.Format_ARGB32)
img.fill(Qt.red)
buf = QBuffer()
buf.open(QIODevice.WriteOnly)
assert img.save(buf, "PNG")
png = bytes(buf.data())
buf.close()

stop = threading.Event()
errors = []
done = [0]

def worker():
    try:
        while not stop.is_set():
            decoded, count, animated = decode_first_frame(png)
            assert decoded.width() == 8 and not animated
            assert decode_animation_bytes(png) is None
            done[0] += 1
    except Exception as exc:
        errors.append(exc)

threads = [threading.Thread(target=worker, daemon=True) for _ in range(4)]
for t in threads:
    t.start()
html = "".join(f'<img src="ausente-{i}" height="28"> ' for i in range(20))
end = time.monotonic() + 4
width = 100
while time.monotonic() < end:
    doc = QTextDocument()
    doc.documentLayout()  # ativa o layout: imagem ausente vira o ícone padrão, lido pelo Qt
    doc.setHtml(html)
    width = 300 if width == 100 else 100
    doc.setTextWidth(width)
stop.set()
for t in threads:
    t.join()
assert not errors, errors
assert done[0] > 0
print("OK", done[0])
"""


class ImageDeadlockTests(unittest.TestCase):
    def test_decode_does_not_deadlock_with_text_layout(self) -> None:
        path = os.pathsep.join(p for p in (str(ROOT), os.environ.get("PYTHONPATH", "")) if p)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=path)
        try:
            res = subprocess.run([sys.executable, "-X", "faulthandler", "-c", _SCENARIO], env=env,
                                 cwd=ROOT, capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            self.fail("a interface travou: deadlock entre o GIL e o mutex de imagens do Qt")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
