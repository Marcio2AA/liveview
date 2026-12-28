"""Cliente do chat em tempo real do Kick (Centrifugo sobre WebSocket).

O Kick deixou o Pusher (out/2026) e passou a usar Centrifugo no host
`realtime.*.platform.kick.com`. O fluxo implementado (verificado ao vivo):

1. POST https://web.kick.com/api/v1/realtime/connection        -> URL do WebSocket
2. POST https://web.kick.com/api/v1/realtime/auth/connection   -> token JWT (convidado, ~45 min)
3. WS connect {"id":1,"connect":{"token":...}} (Origin: https://kick.com)
4. WS subscribe {"id":N,"subscribe":{"channel":"chatrooms.<id>.v2"}} etc.
5. Servidor manda {} como ping -> respondemos {}
6. Publicações chegam como {"push":{"channel":...,"pub":{"data":{"event":...,"data":"<json>"}}}}
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid

import requests
import websockets
from PySide6.QtCore import QObject, Signal

from . import relatorio
from .util import tls_context

UA = "Mozilla/5.0"
RT_CONNECTION_URL = "https://web.kick.com/api/v1/realtime/connection"
RT_AUTH_URL = "https://web.kick.com/api/v1/realtime/auth/connection"
WS_ORIGIN = "https://kick.com"

_HEADERS = {
    "User-Agent": UA,
    "Accept": "application/json",
    "Content-Type": "application/json",
    "Origin": "https://kick.com",
    "Referer": "https://kick.com/",
    "x-app-platform": "web",
}


class RealtimeError(RuntimeError):
    pass


def _fetch_token(client_id: str, session: requests.Session | None = None) -> str:
    own = session is None
    s = session or requests.Session()
    try:
        if own:
            s.headers.update({k: v for k, v in _HEADERS.items() if k != "Content-Type"})
        r = s.post(RT_AUTH_URL, json={"client_id": client_id}, timeout=15)
        r.raise_for_status()
        token = ((r.json() or {}).get("data") or {}).get("token") or ""
        if not isinstance(token, str) or not token:
            raise RealtimeError("Token do chat não recebido.")
        return token
    finally:
        if own:
            s.close()


def fetch_credentials(client_id: str) -> tuple[str, str]:
    """Obtém (url_websocket, token) para um novo cliente Centrifugo."""
    s = requests.Session()
    try:
        s.headers.update({k: v for k, v in _HEADERS.items() if k != "Content-Type"})
        r = s.post(
            RT_CONNECTION_URL,
            json={
                "client": {"id": client_id, "type": "web"},
                "capabilities": {"accepted_providers": [{"provider": "pusher"}, {"provider": "centrifugo"}]},
            },
            timeout=15,
        )
        r.raise_for_status()
        data = (r.json() or {}).get("data") or {}
        connections = data.get("connections") or []
        ws_url = ""
        for conn in connections:
            if isinstance(conn, dict) and conn.get("provider") == "centrifugo":
                ws_url = ((conn.get("credentials") or {}).get("url")) or ""
                break
        if not ws_url and connections:
            first = connections[0] if isinstance(connections[0], dict) else {}
            ws_url = ((first.get("credentials") or {}).get("url")) or ""
        if not ws_url:
            raise RealtimeError("O Kick não retornou uma URL de tempo real.")
        token = _fetch_token(client_id, s)
        return ws_url, token
    finally:
        s.close()


class ChatRealtime(QObject):
    """Sessão de tempo real para um chatroom. Roda em thread própria com asyncio."""

    connected = Signal()
    disconnected = Signal(str)          # motivo (para status)
    status = Signal(str)                # "connecting" | "connected" | "reconnecting:<n>"
    publication = Signal(str, str, object)  # feed, nome curto do evento, payload (dict)

    def __init__(self, chatroom_id: int, channel_id: int | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.chatroom_id = int(chatroom_id)
        self.channel_id = int(channel_id) if channel_id else None
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._main_task: asyncio.Task | None = None
        self._stop_flag = threading.Event()

    # -- API pública (thread da UI) ---------------------------------------
    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_flag = threading.Event()
        self._thread = threading.Thread(
            target=self._thread_main,
            name=f"kick-realtime-{self.chatroom_id}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_flag.set()
        loop, task = self._loop, self._main_task
        if loop is not None and task is not None:
            try:
                loop.call_soon_threadsafe(task.cancel)
            except RuntimeError:
                pass
        th = self._thread
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)
        self._thread = None
        self._loop = None
        self._main_task = None

    # -- thread do asyncio -------------------------------------------------
    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            if not self._stop_flag.is_set():
                task = loop.create_task(self._main())
                self._main_task = task
                try:
                    loop.run_until_complete(task)
                except asyncio.CancelledError:
                    pass
        except Exception:
            pass
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass
            try:
                loop.close()
            except Exception:
                pass
            self._loop = None
            self._main_task = None

    async def _main(self) -> None:
        backoff = 1.0
        falhas = 0
        while not self._stop_flag.is_set():
            try:
                self._emit_status("connecting")
                self._abriu = False
                await self._run_session()
                if self._stop_flag.is_set():
                    break
                self.disconnected.emit("Conexão com o chat encerrada.")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - qualquer falha leva a reconexão
                if self._stop_flag.is_set():
                    break
                falhas = 1 if self._abriu else falhas + 1
                relatorio.registra_conexao("Chat da Kick não conecta", exc, falhas)
                self.disconnected.emit(self._short_error(exc))
            if self._stop_flag.is_set():
                break
            if self._abriu:
                backoff = 1.0
            self._emit_status(f"reconnecting:{int(backoff)}")
            try:
                await asyncio.sleep(backoff)
            except asyncio.CancelledError:
                raise
            backoff = min(30.0, backoff * 2.0)

    async def _run_session(self) -> None:
        client_id = str(uuid.uuid4())
        ws_url, token = await asyncio.to_thread(fetch_credentials, client_id)
        if self._stop_flag.is_set():
            return
        async with websockets.connect(
            ws_url,
            ssl=tls_context() if ws_url.startswith("wss:") else None,
            origin=WS_ORIGIN,
            additional_headers={"User-Agent": UA},
            ping_interval=20,
            ping_timeout=20,
            open_timeout=15,
            close_timeout=3,
            max_size=2 ** 23,
        ) as ws:
            counter = 0

            def next_id() -> int:
                nonlocal counter
                counter += 1
                return counter

            connect_id = next_id()
            await ws.send(json.dumps({"id": connect_id, "connect": {"token": token, "name": "js"}}))

            # Espera a resposta do connect (tratando pings/pushes que cheguem antes)
            deadline = time.monotonic() + 15.0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RealtimeError("Tempo esgotado ao conectar no chat.")
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                msg = self._decode(raw)
                if msg is None:
                    continue
                if not msg:
                    await ws.send("{}")
                    continue
                if "id" in msg and msg.get("id") == connect_id:
                    err = msg.get("error")
                    if err:
                        detail = err.get("message") if isinstance(err, dict) else str(err)
                        raise RealtimeError(f"Chat recusou a conexão: {detail}")
                    break
                if "push" in msg:
                    self._handle_push(msg["push"])

            if self._stop_flag.is_set():
                return

            self._abriu = True
            self.connected.emit()
            self._emit_status("connected")

            feeds = [
                f"chatrooms.{self.chatroom_id}.v2",
                f"chatrooms.{self.chatroom_id}",
                f"chatroom_{self.chatroom_id}",
            ]
            if self.channel_id:
                feeds += [f"channel.{self.channel_id}", f"channel_{self.channel_id}"]
            for feed in feeds:
                await ws.send(json.dumps({"id": next_id(), "subscribe": {"channel": feed}}))

            last_refresh = time.monotonic()
            while not self._stop_flag.is_set():
                raw = None
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                except asyncio.TimeoutError:
                    raw = None
                if raw is not None:
                    msg = self._decode(raw)
                    if msg is not None:
                        if not msg:
                            await ws.send("{}")  # ping do Centrifugo
                        elif "push" in msg:
                            self._handle_push(msg["push"])
                        elif "id" in msg and msg.get("error"):
                            err = msg["error"]
                            detail = err.get("message") if isinstance(err, dict) else str(err)
                            self.disconnected.emit(f"Chat: {detail}")
                        # respostas de subscribe/refresh sem erro são ignoradas
                now = time.monotonic()
                if now - last_refresh >= 40 * 60:  # renova o token antes de expirar (~45 min)
                    last_refresh = now
                    try:
                        new_token = await asyncio.to_thread(_fetch_token, client_id)
                        await ws.send(json.dumps({"id": next_id(), "refresh": {"token": new_token}}))
                    except Exception:
                        pass

    # -- helpers -----------------------------------------------------------
    def _emit_status(self, text: str) -> None:
        try:
            self.status.emit(text)
        except RuntimeError:
            pass

    @staticmethod
    def _short_error(exc: Exception) -> str:
        if isinstance(exc, requests.HTTPError) and exc.response is not None:
            return f"HTTP {exc.response.status_code} ao conectar no chat."
        if isinstance(exc, websockets.InvalidStatus) and getattr(exc, "response", None) is not None:
            return f"WebSocket recusado (HTTP {exc.response.status_code})."
        txt = str(exc).strip() or exc.__class__.__name__
        return txt[:180]

    @staticmethod
    def _decode(raw):
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", "replace")
        if not isinstance(raw, str) or not raw.strip():
            return None
        try:
            data = json.loads(raw)
        except ValueError:
            return None
        if isinstance(data, dict):
            return data
        return None

    def _handle_push(self, push) -> None:
        if not isinstance(push, dict):
            return
        feed = push.get("channel") or ""
        pub = push.get("pub") if isinstance(push.get("pub"), dict) else {}
        data = pub.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                return
        if not isinstance(data, dict):
            return
        event_name = str(data.get("event") or "")
        payload = data.get("data")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except ValueError:
                payload = {"raw": payload}
        if payload is None:
            payload = {k: v for k, v in data.items() if k not in ("event", "data")}
        if not isinstance(payload, dict):
            payload = {"value": payload}
        short = event_name.rsplit("\\", 1)[-1] if event_name else ""
        try:
            self.publication.emit(str(feed), short, payload)
        except RuntimeError:
            pass
