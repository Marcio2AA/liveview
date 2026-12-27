"""Ponto de entrada do LiveView (Linux, Windows 11 e macOS)."""

from __future__ import annotations

import argparse
import os
import signal
import sys

from . import platform_support as ps

# No Linux o player embutido (mpv --wid) precisa de uma janela X11. Em sessões
# Wayland, usamos o XWayland (xcb). A variável precisa ser definida ANTES do
# QApplication. No Windows e no macOS não mexemos na plataforma do Qt.
if ps.IS_LINUX and not os.environ.get("QT_QPA_PLATFORM"):
    if os.environ.get("DISPLAY"):
        os.environ["QT_QPA_PLATFORM"] = "xcb"
    elif os.environ.get("WAYLAND_DISPLAY"):
        # último recurso: tenta Wayland (o vídeo embutido pode não funcionar)
        os.environ["QT_QPA_PLATFORM"] = "wayland"


def _build_app_icon():
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap, QPolygonF

    pix = QPixmap(128, 128)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ff7a1a"))
    p.drawRoundedRect(QRectF(8, 8, 112, 112), 28, 28)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#ffffff"))
    tri = QPolygonF([QPointF(52, 42), QPointF(92, 64), QPointF(52, 86)])
    p.drawPolygon(tri)
    p.end()
    return QIcon(pix)


def _web_sandbox_blocked() -> bool:
    """O sistema impede o sandbox do motor web? (Ubuntu 23.10+ com AppArmor, por exemplo.)

    Nesse caso o QtWebEngine encerra o processo inteiro ao abrir a página, sem chance de tratar o erro.
    """
    if not ps.IS_LINUX or os.environ.get("QTWEBENGINE_DISABLE_SANDBOX") == "1":
        return False

    def read(path: str) -> str:
        try:
            with open(path, encoding="utf-8") as fh:
                return fh.read().strip(" \n\0")
        except OSError:
            return ""

    if read("/proc/sys/kernel/unprivileged_userns_clone") == "0" or read("/proc/sys/user/max_user_namespaces") == "0":
        return True
    # com a restrição ligada, só programas com perfil próprio no AppArmor podem criar o sandbox
    return (read("/proc/sys/kernel/apparmor_restrict_unprivileged_userns") == "1"
            and read("/proc/self/attr/current") in ("", "unconfined"))


def _load_new_interface():
    """Classe da janela nova, ou None (abre a atual) se o QtWebEngine não estiver instalado.

    O QtWebEngine precisa ser importado antes de o QApplication existir.
    """
    if _web_sandbox_blocked():
        print("A interface nova não abre aqui: o sistema bloqueia o sandbox do motor web. Abrindo a interface atual.",
              file=sys.stderr)
        return None
    try:
        from .nova.janela import Janela
    except ImportError as exc:
        print(f"A interface nova precisa do QtWebEngine ({exc}). Abrindo a interface atual.", file=sys.stderr)
        return None
    return Janela


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="liveview",
        description="LiveView — assista e participe de lives, vídeos e chats da Kick, Twitch e YouTube.",
    )
    parser.add_argument(
        "channel", nargs="?", default="",
        help="Canal/vídeo para abrir ao iniciar (ex.: xqc, twitch:alanzoka, youtube:dQw4w9WgXcQ ou uma URL)",
    )
    parser.add_argument("--channel", "-c", dest="channel_opt", default="", help="Canal/vídeo para abrir ao iniciar")
    parser.add_argument(
        "--nova-interface", action="store_true",
        help="Abre a interface nova, ainda em construção (a atual continua sendo a padrão)",
    )
    parser.add_argument("--version", action="store_true", help="Mostra a versão e sai")
    parser.add_argument(
        "--self-test", nargs="?", const="", default=None, metavar="MIDIA",
        help="Teste automático do backend libmpv com um vídeo local e sai (usado no CI)",
    )
    parser.add_argument(
        "--self-test-out", default=os.environ.get("LIVEVIEW_SELFTEST_OUT", ""),
        help="Arquivo para gravar o resultado JSON do --self-test",
    )
    parser.add_argument(
        "--self-test-update", nargs="?", const="", default=None, metavar="TIPO",
        help="Baixa e aplica a atualização mais recente sem abrir a janela e sai (usado no CI)",
    )
    parser.add_argument(
        "--self-test-update-out", default=os.environ.get("LIVEVIEW_UPDATE_SELFTEST_OUT", ""),
        help="Arquivo para gravar o resultado JSON do --self-test-update",
    )
    parser.add_argument(
        "--self-test-chat", action="store_true",
        help="Conecta nos chats da Twitch e da Kick sem conta, mostra o resultado e sai (usado no CI)",
    )
    args = parser.parse_args(argv)
    if args.version:
        from . import __version__

        print(f"LiveView {__version__}")
        return 0
    if args.self_test is not None and args.nova_interface:
        from .nova.autoteste import roda

        return roda(args.self_test, args.self_test_out)
    if args.self_test is not None:
        from .selftest import run_selftest

        return run_selftest(args.self_test, args.self_test_out)
    if args.self_test_chat:
        from .selftest import run_chat_selftest

        return run_chat_selftest(args.self_test_out)
    if args.self_test_update is not None:
        from .selftest import run_update_selftest

        return run_update_selftest(args.self_test_update, args.self_test_update_out)

    if ps.IS_LINUX and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print(
            "LiveView precisa de uma sessão gráfica (X11/XWayland). DISPLAY não está definido.",
            file=sys.stderr,
        )
        return 2

    # ferramentas empacotadas (Deno para o yt-dlp etc.) entram na frente do PATH
    try:
        ps.prepend_bundled_tools()
    except Exception:  # noqa: BLE001
        pass

    # Marcador opcional usado nos testes de integração do live update no CI:
    # quando o novo executável é relançado, grava um JSON com versão/PID/caminho.
    probe = os.environ.get("LIVEVIEW_STARTUP_PROBE", "").strip()
    if probe:
        try:
            import json
            from pathlib import Path

            from . import __version__

            Path(probe).write_text(
                json.dumps({"version": __version__, "pid": os.getpid(), "exe": sys.executable}),
                encoding="utf-8",
            )
        except Exception:  # noqa: BLE001
            pass

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtWidgets import QApplication

    nova = _load_new_interface() if args.nova_interface else None
    try:
        QApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
        if nova is not None:
            # a janela nativa do vídeo não pode transformar a página em janela nativa também
            QApplication.setAttribute(Qt.AA_DontCreateNativeWidgetSiblings, True)
    except Exception:  # noqa: BLE001
        pass
    app = QApplication(sys.argv[:1])
    app.setApplicationName("LiveView")
    app.setOrganizationName("LiveView")
    if ps.IS_LINUX:
        app.setDesktopFileName("liveview")
    elif ps.IS_WINDOWS:
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LiveView")
        except Exception:  # noqa: BLE001
            pass
    try:
        app.setWindowIcon(_build_app_icon())
    except Exception:  # noqa: BLE001
        pass

    from . import relatorio
    relatorio.instala()

    if nova is None:
        from .mainwindow import MainWindow
    else:
        MainWindow = nova

    # Permite Ctrl+C no terminal encerrando o app de forma limpa.
    try:
        signal.signal(signal.SIGINT, lambda *_: app.quit())
    except Exception:  # noqa: BLE001
        pass
    keepalive = QTimer()
    keepalive.start(400)
    keepalive.timeout.connect(lambda: None)

    startup_channel = (args.channel_opt or args.channel or "").strip().lstrip("@/")
    window = MainWindow(startup_channel=startup_channel)
    app.aboutToQuit.connect(window.shutdown)
    window.show()
    relatorio.sino.novo.connect(window.avisa_problema)
    if relatorio.queda_nova:
        QTimer.singleShot(4000, window.avisa_problema)
    code = int(app.exec())
    if nova is not None:
        window.libera_pagina()
    return code
