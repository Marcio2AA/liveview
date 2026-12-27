"""Execução de tarefas em segundo plano com retorno para a thread da interface."""

from __future__ import annotations

import traceback
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from . import relatorio

_keepalive: set["_TaskSignals"] = set()


class _TaskSignals(QObject):
    done = Signal(object)
    failed = Signal(str, str)  # mensagem amigável, traceback


class _Task(QRunnable):
    def __init__(self, fn: Callable, signals: _TaskSignals) -> None:
        super().__init__()
        self.fn = fn
        self.signals = signals
        self.setAutoDelete(True)

    def run(self) -> None:  # thread do pool
        try:
            result = self.fn()
        except Exception as exc:  # noqa: BLE001
            relatorio.registra_tarefa(exc)
            try:
                self.signals.failed.emit(str(exc), traceback.format_exc())
            except RuntimeError:
                pass
        else:
            try:
                self.signals.done.emit(result)
            except RuntimeError:
                pass


def run_async(fn: Callable, on_done: Callable | None = None,
              on_error: Callable[[str, str], None] | None = None,
              pool: QThreadPool | None = None, priority: int = 0) -> None:
    """Roda `fn()` em uma thread do QThreadPool e chama on_done(resultado) / on_error(msg, tb) na UI.

    `priority` segue QThreadPool.start (maior valor = executado antes)."""
    signals = _TaskSignals()
    task = _Task(fn, signals)
    _keepalive.add(signals)

    def cleanup() -> None:
        _keepalive.discard(signals)

    if on_done is not None:
        def handle_done(result) -> None:
            cleanup()
            try:
                on_done(result)
            except RuntimeError:
                # widget de destino já foi destruído
                pass
        signals.done.connect(handle_done)
    else:
        signals.done.connect(lambda _res: cleanup())

    if on_error is not None:
        def handle_error(msg: str, tb: str) -> None:
            cleanup()
            try:
                on_error(msg, tb)
            except RuntimeError:
                pass
        signals.failed.connect(handle_error)
    else:
        signals.failed.connect(lambda _m, _tb: cleanup())

    target = pool or QThreadPool.globalInstance()
    if priority:
        target.start(task, int(priority))
    else:
        target.start(task)
