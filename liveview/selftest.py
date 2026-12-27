"""Autoteste do backend libmpv (`liveview --self-test MIDIA`).

Usado no CI dos pacotes Windows/macOS (e manualmente no Linux com libmpv):
carrega um vídeo local, renderiza quadros pelo render API por software e
confirma que há imagem (não preta) e que o tempo avança. Não precisa de janela
nem de servidor gráfico (roda com QT_QPA_PLATFORM=offscreen).
"""

from __future__ import annotations

import json
import os
import sys
import time


def run_selftest(media_path: str, out_path: str = "") -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    result: dict = {"ok": False, "media": media_path, "platform": sys.platform}

    def finish(code: int) -> int:
        if out_path:
            try:
                with open(out_path, "w", encoding="utf-8") as fh:
                    json.dump(result, fh, ensure_ascii=False, indent=2)
            except OSError:
                pass
        try:
            print("SELFTEST " + json.dumps(result, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass
        return code

    if not media_path or not os.path.isfile(media_path):
        result["error"] = f"mídia de teste não encontrada: {media_path!r}"
        return finish(2)

    try:
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"PySide6 indisponível: {exc}"
        return finish(3)

    from . import __version__

    result["version"] = __version__
    app = QApplication.instance() or QApplication(sys.argv[:1])

    # sem os certificados no pacote, o chat não conecta em sistemas como o macOS
    from .util import app_certificates
    if not os.path.isfile(app_certificates()):
        result["error"] = "os certificados do chat não estão no pacote"
        return finish(6)

    try:
        from .libmpv_backend import LibMpvController, find_libmpv, load_libmpv
        from .video import LibMpvVideoSurface

        result["libmpv"] = find_libmpv()
        load_libmpv()
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"libmpv: {exc}"
        return finish(4)

    surface = LibMpvVideoSurface()
    surface.resize(320, 180)
    ctrl = LibMpvController()
    state = {"loaded": False, "error": ""}
    ctrl.fileLoaded.connect(lambda: state.__setitem__("loaded", True))
    ctrl.errorOccurred.connect(lambda msg: state.__setitem__("error", msg))

    try:
        ctrl.start(surface, user_agent="Mozilla/5.0")
        ctrl.load(media_path)
    except Exception as exc:  # noqa: BLE001
        result["error"] = f"início: {exc}"
        try:
            ctrl.shutdown()
        except Exception:  # noqa: BLE001
            pass
        return finish(5)

    deadline = time.monotonic() + 25.0
    good_frames = 0
    last_pos = 0.0
    ok = False
    while time.monotonic() < deadline:
        app.processEvents()
        if state["error"]:
            result["error"] = state["error"]
            break
        if state["loaded"]:
            img = QImage(320, 180, QImage.Format_RGB32)
            img.fill(0xFF000000)
            painter = QPainter(img)
            rendered = False
            try:
                rendered = bool(ctrl.render_into(painter, 320, 180, 1.0))
            finally:
                painter.end()
            if rendered:
                nonblack = False
                for y in range(10, 180, 20):
                    for x in range(10, 320, 20):
                        if img.pixel(x, y) & 0x00FFFFFF:
                            nonblack = True
                            break
                    if nonblack:
                        break
                if nonblack:
                    good_frames += 1
                last_pos = max(last_pos, float(ctrl.time_pos or 0.0))
                if good_frames >= 2 and last_pos > 0.05:
                    ok = True
                    break
        time.sleep(0.02)

    result.update({
        "ok": bool(ok),
        "loaded": bool(state["loaded"]),
        "good_frames": int(good_frames),
        "render_count": int(ctrl.render_count),
        "time_pos": round(float(last_pos), 3),
    })
    try:
        ctrl.shutdown()
    except Exception:  # noqa: BLE001
        pass
    return finish(0 if ok else 1)


def run_chat_selftest(out_path: str = "", limite: float = 25.0) -> int:
    """Conecta de verdade nos chats, sem conta, e compara com a conexão sem os certificados do app."""
    import asyncio
    import ssl

    import websockets
    from PySide6.QtCore import QCoreApplication

    from .platforms.kick import KickAdapter
    from .platforms.twitch import TwitchAdapter, TwitchChatAdapter
    from .realtime import ChatRealtime

    app = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])
    inicio = time.monotonic()
    r: dict = {"ok": False, "platform": sys.platform, "twitch": {"mensagens": 0}, "kick": {"mensagens": 0}}

    async def sem_correcao() -> str:
        try:
            async with websockets.connect("wss://irc-ws.chat.twitch.tv:443", ssl=ssl.create_default_context(), open_timeout=10):
                return "conecta"
        except Exception as exc:  # noqa: BLE001
            return f"{type(exc).__name__}: {exc}"

    r["sem_a_correcao"] = asyncio.run(sem_correcao())

    def estado(nome):
        def anota(valor, *_a) -> None:
            r[nome]["estado"] = str(valor)
            if str(valor) == "connected":
                r[nome].setdefault("segundos", round(time.monotonic() - inicio, 1))
        return anota

    def conta(nome):
        return lambda *_a: r[nome].__setitem__("mensagens", r[nome]["mensagens"] + 1)

    canal = {"slug": "gaules", "login": "gaules", "username": "gaules", "id": ""}
    twitch = TwitchChatAdapter(TwitchAdapter().client)
    twitch.statusChanged.connect(estado("twitch"))
    twitch.messageReceived.connect(conta("twitch"))
    twitch.start(canal, None)
    sala, dono = 668, 668                     # sala usada quando a Kick recusa a consulta (comum no CI)
    try:
        info = KickAdapter().get_channel("xqc")
        sala, dono = int(info["chatroom_id"]), int(info["id"])
    except Exception as exc:  # noqa: BLE001
        r["kick"]["consulta"] = str(exc)
    kick = ChatRealtime(sala, dono)
    kick.status.connect(estado("kick"))
    kick.publication.connect(conta("kick"))
    kick.start()
    while time.monotonic() - inicio < limite:
        app.processEvents()
        time.sleep(0.02)
    twitch.stop()
    kick.stop()
    r["ok"] = all("segundos" in r[n] for n in ("twitch", "kick"))
    texto = json.dumps(r, ensure_ascii=False)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(texto)
    print("CHAT_SELFTEST " + texto, flush=True)
    return 0 if r["ok"] else 1


def run_update_selftest(kind: str = "", out_path: str = "") -> int:
    """Baixa e aplica a atualização mais recente sem abrir a janela.

    Usado nos testes de integração do live update no CI: aponta a API de
    releases para um servidor local (LIVEVIEW_GITHUB_API), prepara e dispara
    a troca de versão e retorna o resultado em JSON.
    """
    from . import __version__, updater

    result: dict = {"ok": False, "platform": sys.platform, "from_version": __version__}

    def finish(code: int) -> int:
        if out_path:
            try:
                with open(out_path, "w", encoding="utf-8") as fh:
                    json.dump(result, fh, ensure_ascii=False, indent=2)
            except OSError:
                pass
        try:
            print("UPDATE_SELFTEST " + json.dumps(result, ensure_ascii=False), flush=True)
        except Exception:  # noqa: BLE001
            pass
        return code

    try:
        release = updater.fetch_latest_release()
        result["latest_version"] = release.version
        if not updater.is_newer(release.version, __version__):
            result["error"] = f"sem versão nova (última: {release.version})"
            return finish(2)
        token = (kind or "").strip()
        plan = updater.prepare_update(
            release,
            kind=token or None,
            progress=lambda pct, msg: print(f"UPDATE {pct}% {msg}", flush=True),
        )
        result["kind"] = plan.kind
        result["prepared_version"] = plan.version
        result["artifact"] = plan.artifact
        plan.launch()
        result["ok"] = True
        return finish(0)
    except Exception as exc:  # noqa: BLE001
        result["error"] = str(exc)
        return finish(1)
