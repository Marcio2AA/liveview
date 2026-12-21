"""Camada de portabilidade: detecção de SO, caminhos de configuração/cache e
localização de ferramentas empacotadas (Deno, libmpv).

Mantém o comportamento Linux/XDG existente e adiciona Windows 11 (APPDATA /
LOCALAPPDATA) e macOS (Library/Application Support e Library/Caches).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = sys.platform.startswith("win")
IS_MACOS = sys.platform == "darwin"
IS_LINUX = not IS_WINDOWS and not IS_MACOS

APP_ID = "liveview"


def platform_name() -> str:
    return "windows" if IS_WINDOWS else ("macos" if IS_MACOS else "linux")


# ---------------------------------------------------------------------------
# Configuração e cache
# ---------------------------------------------------------------------------

def _posix_home() -> Path:
    return Path(os.environ.get("HOME") or Path.home()).expanduser()


def user_home() -> Path:
    """Pasta pessoal do usuário no SO atual."""
    if IS_WINDOWS:
        base = os.environ.get("USERPROFILE") or os.environ.get("HOME")
        return Path(base).expanduser() if base else Path.home()
    return _posix_home()


def config_dir() -> Path:
    base = os.environ.get("LIVEVIEW_CONFIG_DIR")
    if base:
        path = Path(base).expanduser()
    elif IS_WINDOWS:
        root = Path(os.environ.get("APPDATA") or (user_home() / "AppData" / "Roaming"))
        path = root / "LiveView"
    elif IS_MACOS:
        path = user_home() / "Library" / "Application Support" / "LiveView"
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or str(user_home() / ".config")
        path = Path(xdg) / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    if not IS_WINDOWS:
        try:
            os.chmod(path, 0o700)
        except OSError:
            pass
    return path


def cache_dir() -> Path:
    base = os.environ.get("LIVEVIEW_CACHE_DIR")
    if base:
        path = Path(base).expanduser()
    elif IS_WINDOWS:
        root = Path(os.environ.get("LOCALAPPDATA") or (user_home() / "AppData" / "Local"))
        path = root / "LiveView" / "cache"
    elif IS_MACOS:
        path = user_home() / "Library" / "Caches" / "LiveView"
    else:
        xdg = os.environ.get("XDG_CACHE_HOME") or str(user_home() / ".cache")
        path = Path(xdg) / APP_ID
    path.mkdir(parents=True, exist_ok=True)
    return path


def legacy_config_dir() -> Path:
    """Pasta antiga do KickView (migração só faz sentido no Linux/XDG)."""
    if not IS_LINUX:
        return user_home() / ".config" / "kickview"
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(user_home() / ".config")
    return Path(xdg) / "kickview"


# ---------------------------------------------------------------------------
# Empacotamento: localizar bibliotecas e binários ao lado do executável
# ---------------------------------------------------------------------------

def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def bundle_dirs() -> list[Path]:
    """Diretórios onde o pacote pode ter colocado binários/dylibs."""
    out: list[Path] = []
    seen: set[str] = set()

    def add(p) -> None:
        if not p:
            return
        try:
            rp = Path(p).expanduser().resolve()
        except OSError:
            return
        key = str(rp)
        if key not in seen:
            seen.add(key)
            out.append(rp)

    env_dir = os.environ.get("LIVEVIEW_BUNDLE_DIR", "").strip()
    if env_dir:
        add(env_dir)

    # pasta do executável (PyInstaller onedir, AppImage, instalação normal)
    try:
        exe = Path(sys.executable).resolve()
    except OSError:
        exe = None
    if exe is not None:
        add(exe.parent)
        add(exe.parent / "_internal")
        add(exe.parent / "Resources")
        # macOS .app: Contents/MacOS/LiveView -> Contents/Frameworks
        if exe.parent.name == "MacOS":
            add(exe.parent.parent / "Frameworks")
            add(exe.parent.parent / "Resources")

    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            add(meipass)
            add(Path(meipass) / "_internal")
            if Path(meipass).name == "_internal":
                add(Path(meipass).parent)
                add(Path(meipass).parent / "Resources")

    # pasta do pacote Python (execução direta / AppImage)
    try:
        add(Path(__file__).resolve().parent)
        add(Path(__file__).resolve().parent.parent)
    except OSError:
        pass
    return out


def find_bundled_file(names: tuple[str, ...] | list[str]) -> str:
    """Procura um arquivo (binário/biblioteca) nos diretórios empacotados."""
    for base in bundle_dirs():
        for name in names:
            candidate = base / name
            try:
                if candidate.is_file():
                    return str(candidate)
            except OSError:
                continue
    return ""


def prepend_bundled_tools() -> None:
    """Adiciona à frente do PATH ferramentas empacotadas (ex.: Deno para o yt-dlp)."""
    names = ("deno.exe", "deno") if IS_WINDOWS else ("deno",)
    dirs: list[str] = []
    for base in bundle_dirs():
        for name in names:
            try:
                exe = base / name
                if exe.is_file():
                    d = str(base)
                    if d not in dirs:
                        dirs.append(d)
                    break
            except OSError:
                continue
    if not dirs:
        return
    cur = os.environ.get("PATH", "")
    parts = cur.split(os.pathsep) if cur else []
    new = [d for d in dirs if d not in parts] + parts
    os.environ["PATH"] = os.pathsep.join(new)


def subprocess_creationflags() -> int:
    """Evita janelas de console piscando no Windows ao rodar subprocessos."""
    if IS_WINDOWS:
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return 0


def no_window_kwargs() -> dict:
    flags = subprocess_creationflags()
    return {"creationflags": flags} if flags else {}


def python_platform_tag() -> str:
    return sys.platform
