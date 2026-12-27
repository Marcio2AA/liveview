"""Impede o protetor de tela e o descanso do monitor enquanto algo está tocando.

No macOS e no Windows o vídeo é desenhado pelo app (libmpv), e nesse modo o mpv não avisa o sistema de
que há reprodução. No Linux o mpv externo tem a própria janela e já faz isso.
"""

from __future__ import annotations

import ctypes

from .platform_support import IS_MACOS, IS_WINDOWS

_assertion = 0          # macOS: identificador do pedido em vigor
_active = False


def _macos(on: bool) -> bool:
    global _assertion
    iokit = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    if not on:
        iokit.IOPMAssertionRelease.argtypes = [ctypes.c_uint32]
        iokit.IOPMAssertionRelease(_assertion)
        _assertion = 0
        return True
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    iokit.IOPMAssertionCreateWithName.argtypes = [
        ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    utf8, level_on, ident = 0x08000100, 255, ctypes.c_uint32()
    kind = cf.CFStringCreateWithCString(None, b"PreventUserIdleDisplaySleep", utf8)
    name = cf.CFStringCreateWithCString(None, b"LiveView: reproduzindo", utf8)
    try:
        ok = iokit.IOPMAssertionCreateWithName(kind, level_on, name, ctypes.byref(ident)) == 0
    finally:
        cf.CFRelease(kind)
        cf.CFRelease(name)
    _assertion = ident.value if ok else 0
    return ok


def _windows(on: bool) -> bool:
    continuous, system, display = 0x80000000, 0x1, 0x2
    call = ctypes.windll.kernel32.SetThreadExecutionState
    call.argtypes, call.restype = [ctypes.c_uint32], ctypes.c_uint32
    return bool(call(continuous | (system | display if on else 0)))


def set_active(on: bool) -> None:
    """Liga ou desliga o pedido ao sistema. Chamar sempre da thread da interface."""
    global _active
    if on == _active or not (IS_MACOS or IS_WINDOWS):
        return
    try:
        ok = _macos(on) if IS_MACOS else _windows(on)
    except (OSError, AttributeError):
        return
    if ok:
        _active = on
