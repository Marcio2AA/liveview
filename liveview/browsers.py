"""Leitura de cookies dos navegadores reais do usuário (Linux, Windows e macOS).

O Kick e outras plataformas bloqueiam navegadores embutidos de apps no login
("muitas tentativas, tente mais tarde" / desafios anti-bot). O caminho
confiável é o usuário entrar pelo navegador de verdade (Firefox/Zen/LibreWolf,
Chromium/Chrome/Brave/Edge, GNOME Web...) e o LiveView ler os cookies direto do
banco de cookies desse navegador — sempre numa cópia temporária do SQLite, sem
alterar nem travar o navegador.

Este módulo é genérico: `find_cookie_hits(domínios, nomes)` devolve os cookies
encontrados em todos os perfis conhecidos. Funções específicas de plataforma
(ex.: `find_kick_sessions`) são construídas em cima disso.
"""

from __future__ import annotations

import base64
import configparser
import ctypes
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

from .platform_support import IS_LINUX, IS_MACOS, IS_WINDOWS, user_home

# Epoch do Chromium (1601-01-01) em microssegundos até 1970-01-01.
_CHROME_EPOCH_OFFSET_US = 11644473600 * 1_000_000


# Dicas de acesso acumuladas durante as varreduras: permitem ao diálogo de login
# explicar *por que* nenhuma sessão foi encontrada e guiar ao caminho que funciona.
#   "windows-appbound": cookies v20 (Chrome/Edge/Brave) sem chave decifrável
#   "macos-keychain":   Keychain não liberou a chave do Chromium no macOS
#   "safari-locked":    Safari presente mas sem Acesso Total ao Disco
_ACCESS_HINTS: set[str] = set()


def _note_access_hint(tag: str) -> None:
    _ACCESS_HINTS.add(tag)


# Bancos com cookies do site pedido que não puderam ser lidos ou decifrados.
_UNREADABLE_DBS: set[str] = set()


def is_unreadable(browser: str, profile: str) -> bool:
    """O navegador tem cookies do site, mas o sistema não deixou lê-los?"""
    return any((p.browser, p.profile) == (browser, profile) and p.db_path in _UNREADABLE_DBS for p in all_profiles())


def retry_access() -> None:
    """Esquece as falhas de leitura (ex.: pedido do Keychain recusado) para tentar de novo."""
    for cache in (_MAC_SECRET_CACHE, _SECRETS_CACHE, _KWALLET_SECRET_CACHE):
        cache.clear()
    _UNREADABLE_DBS.clear()
    clear_cache()


def access_hints() -> set[str]:
    """Dicas de acesso encontradas nas varreduras desta sessão (para mensagens)."""
    return set(_ACCESS_HINTS)


@dataclass
class CookieHit:
    """Um cookie encontrado em um navegador real."""

    host: str
    name: str
    value: str
    path: str
    browser: str
    profile: str
    last_used: int = 0   # microssegundos desde 1970
    expires: int = 0     # microssegundos desde 1970 (0 = cookie de sessão)


@dataclass
class SessionCandidate:
    """Sessão do Kick encontrada em um navegador (compatibilidade)."""

    token: str
    xsrf: str
    browser: str
    profile: str
    last_used: int = 0


@dataclass
class BrowserProfileInfo:
    browser: str
    profile: str
    engine: str  # "firefox" | "chromium"
    db_path: str


# ---------------------------------------------------------------------------
# Descoberta de perfis
# ---------------------------------------------------------------------------

def _home() -> Path:
    return user_home()


def _firefox_roots_linux() -> list[tuple[Path, str]]:
    h = _home()
    return [
        (h / ".mozilla" / "firefox", "Firefox"),
        (h / ".config" / "mozilla" / "firefox", "Firefox"),
        (h / "snap" / "firefox" / "common" / ".mozilla" / "firefox", "Firefox (Snap)"),
        (h / ".var" / "app" / "org.mozilla.firefox" / ".mozilla" / "firefox", "Firefox (Flatpak)"),
        (h / ".zen", "Zen Browser"),
        (h / ".var" / "app" / "app.zen_browser.zen" / ".zen", "Zen Browser (Flatpak)"),
        (h / ".config" / "zen", "Zen Browser"),
        (h / "snap" / "zen-browser" / "common" / ".zen", "Zen Browser (Snap)"),
        (h / ".librewolf", "LibreWolf"),
        (h / ".config" / "librewolf", "LibreWolf"),
        (h / ".var" / "app" / "io.gitlab.librewolf-community" / ".librewolf", "LibreWolf (Flatpak)"),
        (h / ".waterfox", "Waterfox"),
        (h / ".config" / "waterfox", "Waterfox"),
        (h / ".floorp", "Floorp"),
        (h / ".config" / "floorp", "Floorp"),
        # Navegador GNOME Web (WebKitGTK) usa o mesmo esquema moz_cookies
        (h / ".local" / "share" / "epiphany", "GNOME Web"),
        (h / ".var" / "app" / "org.gnome.Epiphany" / "data" / "epiphany", "GNOME Web (Flatpak)"),
    ]


def _firefox_roots_windows() -> list[tuple[Path, str]]:
    h = _home()
    appdata = Path(os.environ.get("APPDATA") or (h / "AppData" / "Roaming"))
    local = Path(os.environ.get("LOCALAPPDATA") or (h / "AppData" / "Local"))
    return [
        (appdata / "Mozilla" / "Firefox", "Firefox"),
        (local / "Mozilla" / "Firefox", "Firefox"),
        (appdata / "LibreWolf", "LibreWolf"),
        (local / "LibreWolf", "LibreWolf"),
        (appdata / "Waterfox", "Waterfox"),
        (local / "Waterfox", "Waterfox"),
        (appdata / "zen", "Zen Browser"),
        (appdata / "Zen Browser", "Zen Browser"),
        (appdata / "Floorp", "Floorp"),
    ]


def _firefox_roots_macos() -> list[tuple[Path, str]]:
    h = _home()
    support = h / "Library" / "Application Support"
    return [
        (support / "Firefox", "Firefox"),
        (support / "zen", "Zen Browser"),
        (support / "LibreWolf", "LibreWolf"),
        (support / "Waterfox", "Waterfox"),
        (support / "Floorp", "Floorp"),
    ]


def _firefox_roots() -> list[tuple[Path, str]]:
    if IS_WINDOWS:
        return _firefox_roots_windows() + _cached_discovery("firefox", _discover_firefox_roots_windows)
    if IS_MACOS:
        return _firefox_roots_macos() + _cached_discovery("firefox", _discover_firefox_roots_macos)
    return _firefox_roots_linux() + _cached_discovery("firefox", _discover_firefox_roots_linux)


def _chromium_roots_linux() -> list[tuple[Path, str, str]]:
    """(diretório base, nome de exibição, nome do app no chaveiro)."""
    h = _home()
    return [
        (h / ".config" / "google-chrome", "Google Chrome", "chrome"),
        (h / ".config" / "chromium", "Chromium", "chromium"),
        (h / ".config" / "BraveSoftware" / "Brave-Browser", "Brave", "brave"),
        (h / ".config" / "microsoft-edge", "Microsoft Edge", "microsoft-edge"),
        (h / ".config" / "vivaldi", "Vivaldi", "vivaldi"),
        (h / ".config" / "opera", "Opera", "opera"),
        (h / ".var" / "app" / "com.google.Chrome" / "config" / "google-chrome", "Google Chrome (Flatpak)", "chrome"),
        (h / ".var" / "app" / "org.chromium.Chromium" / "config" / "chromium", "Chromium (Flatpak)", "chromium"),
        (h / ".var" / "app" / "com.brave.Browser" / "config" / "BraveSoftware" / "Brave-Browser", "Brave (Flatpak)", "brave"),
        (h / ".var" / "app" / "com.microsoft.Edge" / "config" / "microsoft-edge", "Microsoft Edge (Flatpak)", "microsoft-edge"),
        (h / "snap" / "chromium" / "common" / "chromium", "Chromium (Snap)", "chromium"),
    ]


# Identidade de um navegador Chromium a partir do nome da pasta / id Flatpak.
# (nome exibido, app do chaveiro). Serve para navegadores fora da lista fixa.
_CHROMIUM_IDENTITY = (
    ("brave", "Brave", "brave"),
    ("edge", "Microsoft Edge", "microsoft-edge"),
    ("vivaldi", "Vivaldi", "vivaldi"),
    ("opera", "Opera", "opera"),
    ("yandex", "Yandex Browser", "yandex"),
    ("ungoogled", "ungoogled-chromium", "chromium"),
    ("chromium", "Chromium", "chromium"),
    ("chrome", "Google Chrome", "chrome"),
)


def _chromium_identity(dir_name: str, flatpak_id: str = "") -> tuple[str, str]:
    low = f"{dir_name} {flatpak_id}".lower()
    for needle, name, app in _CHROMIUM_IDENTITY:
        if needle in low:
            suffix = " (Flatpak)" if flatpak_id else ""
            return name + suffix, app
    nice = (flatpak_id.split(".")[-1] or dir_name).replace("_", " ").replace("-", " ").strip().title()
    return (nice or "Navegador") + (" (Flatpak)" if flatpak_id else ""), "chromium"


def _has_chromium_cookies(root: Path) -> bool:
    """True se a pasta parece um navegador Chromium (tem banco de cookies), e não
    um app Electron qualquer (que também guarda um 'Local State')."""
    for rel in ("Default/Cookies", "Default/Network/Cookies"):
        try:
            if (root / rel).is_file():
                return True
        except OSError:
            pass
    for pat in ("Profile */Cookies", "Profile */Network/Cookies"):
        try:
            if next(iter(root.glob(pat)), None) is not None:
                return True
        except OSError:
            pass
    return False


def _has_firefox_cookies(root: Path) -> bool:
    """True se a pasta parece a raiz de um navegador Gecko (tem cookies.sqlite em
    si mesma ou num perfil logo abaixo)."""
    for depth_glob in ("cookies.sqlite", "*/cookies.sqlite", "*/*/cookies.sqlite"):
        try:
            if next(iter(root.glob(depth_glob)), None) is not None:
                return True
        except OSError:
            pass
    return False


def _chromium_root_at(d: Path, id_hint: str = "") -> tuple[Path, str, str] | None:
    """Se `d` (ou `d/User Data`) for a raiz de um navegador Chromium, devolve
    (raiz, nome de exibição, app do chaveiro); senão None."""
    for root in (d, d / "User Data"):
        try:
            if root.is_dir() and _has_chromium_cookies(root):
                name, app = _chromium_identity(d.name, id_hint)
                return (root, name, app)
        except OSError:
            continue
    return None


def _chromium_roots_under(parent: Path, id_hint: str = "") -> list[tuple[Path, str, str]]:
    """Descobre navegadores Chromium cujos dados ficam em subpastas de `parent`
    (ex.: ~/.config no Linux, Application Support no macOS, %LOCALAPPDATA% no
    Windows, o config de um Flatpak). Olha a subpasta direta e, quando ela não é
    uma raiz, um nível abaixo — assim pega tanto `~/.config/dia` quanto
    estruturas com fabricante (`Google/Chrome`, `BraveSoftware/Brave-Browser`)."""
    out: list[tuple[Path, str, str]] = []
    try:
        subdirs = [d for d in parent.iterdir() if d.is_dir()]
    except OSError:
        return out
    for sub in subdirs:
        found = _chromium_root_at(sub, id_hint)
        if found is not None:
            out.append(found)
            continue
        # fabricante/vendor: tenta um nível abaixo (Google/Chrome, Vendor/Produto)
        try:
            grandchildren = [g for g in sub.iterdir() if g.is_dir()]
        except OSError:
            grandchildren = []
        for g in grandchildren:
            found = _chromium_root_at(g, id_hint)
            if found is not None:
                out.append(found)
    return out


def _firefox_roots_under(parent: Path, id_hint: str = "") -> list[tuple[Path, str]]:
    """Descobre navegadores Gecko (Firefox/Zen/LibreWolf...) cujos dados ficam em
    subpastas de `parent`, mesmo fora da lista fixa."""
    out: list[tuple[Path, str]] = []
    try:
        subdirs = [d for d in parent.iterdir() if d.is_dir()]
    except OSError:
        return out
    for sub in subdirs:
        try:
            # o Thunderbird guarda cookies no mesmo formato, mas não é navegador
            if "thunderbird" not in sub.name.lower() and _has_firefox_cookies(sub):
                out.append((sub, _firefox_identity(sub.name, id_hint)))
        except OSError:
            continue
    return out


# Cache curto da descoberta (varrer Application Support/.config toda hora é caro).
_DISCOVERY_CACHE: dict[str, tuple[float, list]] = {}
_DISCOVERY_TTL = 20.0


def _cached_discovery(tag: str, fn):
    """Memoiza a descoberta por ~20 s (chave inclui o HOME, para não vazar entre
    testes que trocam o diretório do usuário)."""
    key = f"{tag}|{_home()}"
    now = time.monotonic()
    hit = _DISCOVERY_CACHE.get(key)
    if hit is not None and (now - hit[0]) < _DISCOVERY_TTL:
        return list(hit[1])
    try:
        val = list(fn())
    except Exception:  # noqa: BLE001
        val = []
    _DISCOVERY_CACHE[key] = (now, val)
    return list(val)


def _discover_chromium_roots_linux() -> list[tuple[Path, str, str]]:
    """Acha navegadores Chromium fora da lista fixa: nativos (~/.config,
    ~/.local/share) e instalados como Flatpak/Snap (ungoogled-chromium, Dia,
    Chrome Dev/Beta/for Testing, Vivaldi/Opera em Flatpak...)."""
    h = _home()
    out: list[tuple[Path, str, str]] = []
    # Nativo
    for native in (h / ".config", h / ".local" / "share"):
        out.extend(_chromium_roots_under(native))
    # Flatpak
    var = h / ".var" / "app"
    try:
        app_dirs = list(var.iterdir())
    except OSError:
        app_dirs = []
    for app_dir in app_dirs:
        cfg = app_dir / "config"
        try:
            if cfg.is_dir():
                out.extend(_chromium_roots_under(cfg, app_dir.name))
        except OSError:
            continue
    # Snap
    snap = h / "snap"
    try:
        snap_dirs = list(snap.iterdir())
    except OSError:
        snap_dirs = []
    for app_dir in snap_dirs:
        for leaf in ("common", "common/.config", "current/.config"):
            cfg = app_dir / leaf
            try:
                if cfg.is_dir():
                    out.extend(_chromium_roots_under(cfg, app_dir.name))
            except OSError:
                continue
    return out


# Identidade de um navegador Gecko a partir do nome da pasta / id Flatpak.
_FIREFOX_IDENTITY = (
    ("zen", "Zen Browser"),
    ("librewolf", "LibreWolf"),
    ("waterfox", "Waterfox"),
    ("floorp", "Floorp"),
    ("mullvad", "Mullvad Browser"),
    ("tor browser", "Tor Browser"),
    ("torbrowser", "Tor Browser"),
    ("epiphany", "GNOME Web"),
    ("firefox", "Firefox"),
    ("mozilla", "Firefox"),
)


def _firefox_identity(dir_name: str, id_hint: str = "") -> str:
    low = f"{dir_name} {id_hint}".lower()
    for needle, name in _FIREFOX_IDENTITY:
        if needle in low:
            return name + (" (Flatpak)" if id_hint else "")
    nice = (id_hint.split(".")[-1] or dir_name).lstrip(".").replace("_", " ").replace("-", " ").strip().title()
    return (nice or "Navegador (Gecko)") + (" (Flatpak)" if id_hint else "")


def _discover_firefox_roots_linux() -> list[tuple[Path, str]]:
    """Acha navegadores Gecko fora da lista fixa: nativos (pastas ocultas em ~,
    ~/.config, ~/.local/share) e instalados como Flatpak."""
    h = _home()
    out: list[tuple[Path, str]] = []
    # Nativo: pastas ocultas direto no HOME (.zen, .librewolf...) e padrões em
    # ~/.config e ~/.local/share.
    # No HOME só as ocultas: uma cópia de perfil em ~/Backup não é um navegador instalado.
    out.extend(r for r in _firefox_roots_under(h) if r[0].name.startswith("."))
    for native in (h / ".config", h / ".local" / "share"):
        out.extend(_firefox_roots_under(native))
    # Flatpak: procura o root de perfis dentro do config de cada app.
    var = h / ".var" / "app"
    hints = ((".mozilla/firefox", "Firefox"), (".zen", "Zen Browser"),
             (".librewolf", "LibreWolf"), (".waterfox", "Waterfox"), (".floorp", "Floorp"))
    try:
        app_dirs = list(var.iterdir())
    except OSError:
        app_dirs = []
    for app_dir in app_dirs:
        for rel, base_name in hints:
            root = app_dir / rel
            try:
                if root.is_dir():
                    out.append((root, f"{base_name} (Flatpak)"))
            except OSError:
                continue
    return out


def _discover_firefox_roots_windows() -> list[tuple[Path, str]]:
    h = _home()
    out: list[tuple[Path, str]] = []
    local = Path(os.environ.get("LOCALAPPDATA") or (h / "AppData" / "Local"))
    appdata = Path(os.environ.get("APPDATA") or (h / "AppData" / "Roaming"))
    for base in (appdata, local):
        out.extend(_firefox_roots_under(base))
    return out


def _discover_firefox_roots_macos() -> list[tuple[Path, str]]:
    return _firefox_roots_under(_home() / "Library" / "Application Support")


def _chromium_roots_windows() -> list[tuple[Path, str, str]]:
    h = _home()
    local = Path(os.environ.get("LOCALAPPDATA") or (h / "AppData" / "Local"))
    appdata = Path(os.environ.get("APPDATA") or (h / "AppData" / "Roaming"))
    return [
        (local / "Google" / "Chrome" / "User Data", "Google Chrome", "chrome"),
        (local / "Chromium" / "User Data", "Chromium", "chromium"),
        (local / "BraveSoftware" / "Brave-Browser" / "User Data", "Brave", "brave"),
        (local / "Microsoft" / "Edge" / "User Data", "Microsoft Edge", "microsoft-edge"),
        (local / "Vivaldi" / "User Data", "Vivaldi", "vivaldi"),
        (appdata / "Opera Software" / "Opera Stable", "Opera", "opera"),
        (local / "Yandex" / "YandexBrowser" / "User Data", "Yandex Browser", "yandex"),
    ]


def _chromium_roots_macos() -> list[tuple[Path, str, str]]:
    h = _home()
    support = h / "Library" / "Application Support"
    return [
        (support / "Google" / "Chrome", "Google Chrome", "chrome"),
        (support / "Chromium", "Chromium", "chromium"),
        (support / "BraveSoftware" / "Brave-Browser", "Brave", "brave"),
        (support / "Microsoft Edge", "Microsoft Edge", "microsoft-edge"),
        (support / "Vivaldi", "Vivaldi", "vivaldi"),
        (support / "com.operasoftware.Opera", "Opera", "opera"),
        (support / "Yandex" / "YandexBrowser", "Yandex Browser", "yandex"),
    ]


def _discover_chromium_roots_windows() -> list[tuple[Path, str, str]]:
    """Acha navegadores Chromium fora da lista fixa em %LOCALAPPDATA%/%APPDATA%
    (ex.: Dia, Arc, Chrome Beta/Dev...)."""
    h = _home()
    local = Path(os.environ.get("LOCALAPPDATA") or (h / "AppData" / "Local"))
    appdata = Path(os.environ.get("APPDATA") or (h / "AppData" / "Roaming"))
    out: list[tuple[Path, str, str]] = []
    for base in (local, appdata):
        out.extend(_chromium_roots_under(base))
    # Aplicativos da Microsoft Store/MSIX (ex.: Arc) têm o AppData dentro do próprio pacote.
    try:
        packages = list((local / "Packages").iterdir())
    except OSError:
        packages = []
    for package in packages:
        for leaf in ("Local", "Roaming"):
            out.extend(_chromium_roots_under(package / "LocalCache" / leaf))
    return out


def _discover_chromium_roots_macos() -> list[tuple[Path, str, str]]:
    """Acha navegadores Chromium fora da lista fixa em ~/Library/Application
    Support (ex.: Dia, Arc, SigmaOS...)."""
    return _chromium_roots_under(_home() / "Library" / "Application Support")


def _chromium_roots() -> list[tuple[Path, str, str]]:
    if IS_WINDOWS:
        return _chromium_roots_windows() + _cached_discovery("chromium", _discover_chromium_roots_windows)
    if IS_MACOS:
        return _chromium_roots_macos() + _cached_discovery("chromium", _discover_chromium_roots_macos)
    return _chromium_roots_linux() + _cached_discovery("chromium", _discover_chromium_roots_linux)


def _profile_names(root: Path) -> dict[str, str]:
    """Mapa caminho absoluto do perfil -> nome legível (via profiles.ini)."""
    names: dict[str, str] = {}
    for ini in (root / "profiles.ini", root.parent / "profiles.ini"):
        if not ini.is_file():
            continue
        try:
            cp = configparser.ConfigParser(interpolation=None)
            cp.read(ini, encoding="utf-8")
            for section in cp.sections():
                if not section.startswith("Profile"):
                    continue
                name = (cp.get(section, "Name", fallback="") or "").strip()
                rel = (cp.get(section, "Path", fallback="") or "").strip()
                if not name or not rel:
                    continue
                rel = rel.replace("\\", "/")
                if cp.get(section, "IsRelative", fallback="1") == "1":
                    path = (root / rel).resolve()
                else:
                    path = Path(rel).expanduser().resolve()
                names[str(path)] = name
        except Exception:  # noqa: BLE001
            continue
    return names


def _firefox_dbs() -> list[tuple[Path, str, str]]:
    """Lista (caminho do cookies.sqlite, navegador, perfil) encontrados."""
    found: list[tuple[Path, str, str]] = []
    seen: set[str] = set()
    for root, browser in _firefox_roots():
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        names = _profile_names(root)
        candidates: list[Path] = []
        for depth_glob in ("cookies.sqlite", "*/cookies.sqlite", "*/*/cookies.sqlite"):
            try:
                candidates.extend(root.glob(depth_glob))
            except OSError:
                pass
        for db in candidates:
            key = str(db.resolve())
            if key in seen or not db.is_file():
                continue
            seen.add(key)
            profile = names.get(str(db.parent.resolve())) or db.parent.name
            found.append((db, browser, profile))
    return found


def _chromium_dbs() -> list[tuple[Path, str, str, str, Path]]:
    """Lista (Cookies, navegador, perfil, app keyring, raiz) encontrados."""
    found: list[tuple[Path, str, str, str, Path]] = []
    seen: set[str] = set()
    for root, browser, keyring_app in _chromium_roots():
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        patterns = (
            "Default/Cookies", "Default/Network/Cookies",
            "Profile */Cookies", "Profile */Network/Cookies",
            "Cookies", "Network/Cookies",
        )
        for pattern in patterns:
            try:
                paths = list(root.glob(pattern))
            except OSError:
                paths = []
            for db in paths:
                key = str(db.resolve())
                if key in seen or not db.is_file():
                    continue
                seen.add(key)
                if db.parent.name == "Network":
                    profile = db.parent.parent.name
                elif db.parent == root:
                    profile = "Default"
                else:
                    profile = db.parent.name
                found.append((db, browser, profile, keyring_app, root))
    return found


def all_profiles() -> list[BrowserProfileInfo]:
    """Todos os perfis de navegador conhecidos (com banco de cookies existente)."""
    result: list[BrowserProfileInfo] = []
    for db, browser, profile in _firefox_dbs():
        result.append(BrowserProfileInfo(browser=browser, profile=profile, engine="firefox", db_path=str(db)))
    for db, browser, profile, _app, _root in _chromium_dbs():
        result.append(BrowserProfileInfo(browser=browser, profile=profile, engine="chromium", db_path=str(db)))
    if IS_MACOS:
        from . import safari_cookies
        for p in safari_cookies.cookie_paths():
            try:
                if p.is_file():
                    result.append(BrowserProfileInfo(browser="Safari", profile="Safari",
                                                     engine="safari", db_path=str(p)))
                    break
            except OSError:
                continue
    return result


# ---------------------------------------------------------------------------
# Leitura do SQLite (sempre em cópia temporária: não bloqueia o navegador)
# ---------------------------------------------------------------------------

class _TempCopy:
    def __init__(self, db_path: Path) -> None:
        self._src = db_path
        self._dir: str | None = None
        self.path: Path | None = None

    def __enter__(self) -> Path:
        self._dir = tempfile.mkdtemp(prefix="liveview-cookie-")
        dst = Path(self._dir) / self._src.name
        shutil.copy2(self._src, dst)
        for suffix in ("-wal", "-shm", "-journal"):
            side = Path(str(self._src) + suffix)
            if side.is_file():
                try:
                    shutil.copy2(side, Path(str(dst) + suffix))
                except OSError:
                    pass
        self.path = dst
        return dst

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        if self._dir:
            shutil.rmtree(self._dir, ignore_errors=True)


def _clean_value(raw) -> str:
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""
    value = unquote(str(raw or "")).strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    return value.strip()


def _now_us() -> int:
    return int(time.time() * 1_000_000)


def _host_clause(column: str, domains: tuple[str, ...]) -> tuple[str, list[str]]:
    parts: list[str] = []
    params: list[str] = []
    for dom in domains:
        d = dom.strip().lower().lstrip(".")
        if not d:
            continue
        parts.append(f"({column} = ? OR {column} LIKE ?)")
        params.extend([d, f"%.{d}"])
    if not parts:
        parts.append("1 = 0")
    return "(" + " OR ".join(parts) + ")", params


def _name_clause(column: str, names: set[str] | None) -> tuple[str, list[str]]:
    if not names:
        return "", []
    low = sorted(n.lower() for n in names if n)
    if not low:
        return "", []
    return f" AND lower({column}) IN ({','.join('?' for _ in low)})", low


# -- Firefox / GNOME Web (moz_cookies) --------------------------------------

def _normalize_moz_expiry(expiry: int) -> int:
    """O esquema Firefox já usou segundos, depois ms e agora microssegundos
    para `expiry`; normaliza tudo para microssegundos desde 1970."""
    if expiry <= 0:
        return 0
    if expiry < 100_000_000_000:  # segundos (até ano 5138)
        return expiry * 1_000_000
    if expiry < 100_000_000_000_000:  # milissegundos
        return expiry * 1_000
    return expiry


def _normalize_access_us(value: int) -> int:
    """`lastAccessed` também varia entre segundos, ms e µs conforme a versão."""
    if value <= 0:
        return 0
    if value < 100_000_000_000:
        return value * 1_000_000
    if value < 100_000_000_000_000:
        return value * 1_000
    return value


def _rows_from_moz(db_path: Path, domains: tuple[str, ...], names: set[str] | None) -> list[CookieHit]:
    hits: list[CookieHit] = []
    host_sql, host_params = _host_clause("host", domains)
    name_sql, name_params = _name_clause("name", names)
    query = (
        "SELECT host, name, value, expiry, lastAccessed, path FROM moz_cookies "
        f"WHERE {host_sql}{name_sql}"
    )
    try:
        with _TempCopy(db_path) as tmp:
            con = sqlite3.connect(str(tmp))
            try:
                cols = {row[1] for row in con.execute("PRAGMA table_info(moz_cookies)")}
                if "path" not in cols:
                    query = query.replace(", path", ", '/'")
                now = _now_us()
                for host, name, value, expiry, last_access, path in con.execute(query, host_params + name_params):
                    val = str(value or "")
                    if not val:
                        continue
                    exp_us = _normalize_moz_expiry(int(expiry or 0))
                    if exp_us > 0 and exp_us < now:
                        continue
                    hits.append(CookieHit(
                        host=str(host), name=str(name), value=val, path=str(path or "/"),
                        browser="", profile="", last_used=_normalize_access_us(int(last_access or 0)),
                        expires=exp_us,
                    ))
            finally:
                con.close()
    except (sqlite3.Error, OSError):
        return []
    return hits


# -- Chromium (Chrome/Chromium/Brave/Edge...) --------------------------------

_SECRETS_CACHE: dict[str, list[str]] = {}

# Nome do produto no "<Produto> Safe Storage"/"<Produto> Keys" do Chromium.
_SAFE_STORAGE_NAMES = {
    "chrome": "Chrome", "chromium": "Chromium", "brave": "Brave",
    "microsoft-edge": "Microsoft Edge", "vivaldi": "Vivaldi",
    "opera": "Opera", "yandex": "Yandex",
}

_KWALLET_SECRET_CACHE: dict[str, list[str]] = {}
_KWALLET_NAME: list[str] | None = None


def _kwallet_wallet_name() -> str:
    """Carteira local do usuário (quase sempre 'kdewallet'); perguntada ao kwalletd via D-Bus."""
    global _KWALLET_NAME
    if _KWALLET_NAME is not None:
        return _KWALLET_NAME[0] if _KWALLET_NAME else "kdewallet"
    name = ""
    qdbus = next((q for q in ("qdbus6", "qdbus-qt6", "qdbus") if shutil.which(q)), "")
    if qdbus:
        for svc in ("org.kde.kwalletd6", "org.kde.kwalletd5"):
            obj = "/modules/" + svc.rsplit(".", 1)[-1]
            try:
                proc = subprocess.run([qdbus, svc, obj, "org.kde.KWallet.networkWallet"],
                                      capture_output=True, text=True, timeout=3.0)
                out = (proc.stdout or "").strip()
                if proc.returncode == 0 and out:
                    name = out
                    break
            except Exception:  # noqa: BLE001
                continue
    _KWALLET_NAME = [name] if name else []
    return name or "kdewallet"


def _kwallet_products(app_keyring: str) -> list[str]:
    """Nomes de produto a tentar no KWallet: o do navegador primeiro, depois os
    comuns (um navegador Chromium desconhecido pode guardar sob 'Chromium')."""
    names: list[str] = []
    primary = _SAFE_STORAGE_NAMES.get(app_keyring)
    if primary:
        names.append(primary)
    for n in ("Chromium", "Chrome", "Brave", "Microsoft Edge", "Vivaldi", "Opera"):
        if n not in names:
            names.append(n)
    return names


def _kwallet_secret_candidates(app_keyring: str) -> list[str]:
    """Chaves de 'Safe Storage' guardadas no KWallet (KDE). Vazio fora do KDE ou
    sem a ferramenta kwallet-query. A carteira pode pedir desbloqueio uma vez."""
    if not IS_LINUX or not shutil.which("kwallet-query"):
        return []
    cached = _KWALLET_SECRET_CACHE.get(app_keyring)
    if cached is not None:
        return cached
    wallet = _kwallet_wallet_name()
    out: list[str] = []
    seen: set[str] = set()
    for product in _kwallet_products(app_keyring):
        folder = f"{product} Keys"
        entry = f"{product} Safe Storage"
        try:
            proc = subprocess.run(["kwallet-query", "-f", folder, "-r", entry, wallet],
                                  capture_output=True, text=True, timeout=8.0)
        except Exception:  # noqa: BLE001
            continue
        if proc.returncode != 0:
            continue
        secret = (proc.stdout or "").rstrip("\n")
        if secret and secret not in seen:
            seen.add(secret)
            out.append(secret)
    _KWALLET_SECRET_CACHE[app_keyring] = out
    return out



def _keyring_secret_candidates(app_keyring: str) -> list[str]:
    """Senhas candidatas para o OSCrypt do Chromium no Linux (chaveiro + fallback)."""
    cached = _SECRETS_CACHE.get(app_keyring)
    if cached is not None:
        return cached
    candidates: list[str] = []
    seen: set[str] = set()
    for label in (app_keyring, "chrome", "chromium", "brave"):
        if not label or label in seen:
            continue
        seen.add(label)
        try:
            proc = subprocess.run(
                ["secret-tool", "lookup", "application", label],
                capture_output=True, text=True, timeout=2.0,
            )
            secret = (proc.stdout or "").strip()
            if proc.returncode == 0 and secret:
                candidates.append(secret)
        except Exception:  # noqa: BLE001
            pass
    for secret in _kwallet_secret_candidates(app_keyring):  # KDE/KWallet
        if secret not in candidates:
            candidates.append(secret)
    candidates.append("peanuts")  # fallback histórico do Chromium no Linux
    _SECRETS_CACHE[app_keyring] = candidates
    return candidates


# -- Windows: DPAPI + AES-GCM (Local State) ----------------------------------

_WIN_KEY_CACHE: dict[str, tuple[tuple, bytes | None]] = {}


def _dpapi_unprotect(data: bytes) -> bytes:
    """Desprotege dados com CryptUnprotectData (DPAPI do usuário atual)."""
    if not IS_WINDOWS or not data:
        return b""

    class _DataBlob(ctypes.Structure):
        _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.c_void_p)]

    try:
        crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _DataBlob(len(data), ctypes.cast(buf, ctypes.c_void_p))
        blob_out = _DataBlob()
        crypt32.CryptUnprotectData.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob),
        ]
        crypt32.CryptUnprotectData.restype = ctypes.c_int
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0x1, ctypes.byref(blob_out),
        )
        if not ok or not blob_out.pbData:
            return b""
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(ctypes.c_void_p(blob_out.pbData))
    except Exception:  # noqa: BLE001
        return b""


def _win_local_state(root: Path) -> dict:
    ls = root / "Local State"
    try:
        st = ls.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    key = str(root.resolve())
    cached = _WIN_KEY_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        return {"__key__": cached[1]}
    try:
        data = json.loads(ls.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    key_bytes: bytes | None = None
    try:
        enc = str((data.get("os_crypt") or {}).get("encrypted_key") or "")
        if enc:
            raw = base64.b64decode(enc)
            if raw[:5] == b"DPAPI":
                raw = raw[5:]
            dec = _dpapi_unprotect(raw)
            if dec:
                key_bytes = dec
    except Exception:  # noqa: BLE001
        key_bytes = None
    _WIN_KEY_CACHE[key] = (stamp, key_bytes)
    out = dict(data)
    out["__key__"] = key_bytes
    return out


def _decrypt_chromium_windows(blob: bytes, host_key: str, db_version: int, root: Path,
                              keyring_app: str = "chrome") -> str:
    if not blob:
        return ""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except Exception:  # noqa: BLE001
        AESGCM = None  # type: ignore[assignment]
    prefix = blob[:3]
    if prefix in (b"v10", b"v11"):
        if AESGCM is None:
            return ""
        key = _win_local_state(root).get("__key__")
        if not key:
            return ""
        try:
            nonce = blob[3:15]
            ciphertext = blob[15:]
            plain = AESGCM(key).decrypt(nonce, ciphertext, None)
            if db_version >= 24 and len(plain) >= 32 and plain[:32] == hashlib.sha256(host_key.encode("utf-8")).digest():
                plain = plain[32:]
            return plain.decode("utf-8")
        except Exception:  # noqa: BLE001
            return ""
    if prefix == b"v20":
        # Criptografia vinculada ao app (Chrome/Edge/Brave 127+): a chave fica no
        # Local State protegida pelo Elevation Service do navegador. Pedimos a
        # chave a esse serviço (via COM) e deciframos o valor com AES-256-GCM.
        if AESGCM is None:
            _note_access_hint("windows-appbound")
            return ""
        from . import win_appbound
        key = win_appbound.app_bound_key(root, keyring_app)
        if not key:
            _note_access_hint("windows-appbound")
            return ""
        try:
            nonce = blob[3:15]
            ciphertext = blob[15:]
            plain = AESGCM(key).decrypt(nonce, ciphertext, None)
            # No formato v20 o valor real vem após um prefixo de 32 bytes.
            if len(plain) >= 32:
                plain = plain[32:]
            return plain.decode("utf-8")
        except Exception:  # noqa: BLE001
            _note_access_hint("windows-appbound")
            return ""
    # formato antigo (pré-v80): blob DPAPI puro
    plain = _dpapi_unprotect(blob)
    if plain:
        try:
            return plain.decode("utf-8")
        except UnicodeDecodeError:
            pass
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError:
        return ""


# -- macOS: Keychain + AES-CBC (PBKDF2 1003 iterações) -----------------------

_MAC_SECRET_CACHE: dict[str, str] = {}
_MAC_SERVICES = {
    "chrome": "Chrome Safe Storage",
    "chromium": "Chromium Safe Storage",
    "brave": "Brave Safe Storage",
    "microsoft-edge": "Microsoft Edge Safe Storage",
    "vivaldi": "Vivaldi Safe Storage",
    "opera": "Opera Safe Storage",
    "yandex": "Yandex Safe Storage",
}


def _login_keychains() -> list[str]:
    """Caminhos do *login keychain* do usuário (onde o Chrome guarda a chave).

    No macOS recente, `security find-generic-password` sem keychain explícito
    procura no *data-protection keychain* e NÃO encontra a "Chrome Safe Storage",
    que fica no login keychain legado — então o login do Chrome falhava. Apontar
    o keychain explicitamente resolve.
    """
    base = user_home() / "Library" / "Keychains"
    out: list[str] = []
    for name in ("login.keychain-db", "login.keychain"):
        p = base / name
        try:
            if p.exists():
                out.append(str(p))
        except OSError:
            continue
    return out


def _macos_safe_storage_services(app_keyring: str, product_names: tuple[str, ...]) -> list[str]:
    """Nomes de "<Produto> Safe Storage" a tentar no Keychain, em ordem: o do
    navegador conhecido primeiro, depois nomes derivados da pasta (ex.: "Dia" ->
    "Dia Safe Storage") e, por fim, fallbacks comuns. Assim um Chromium fora da
    lista (Dia, Arc...) também é decifrado, sem uma entrada fixa por navegador."""
    services: list[str] = []

    def add(name: str) -> None:
        name = (name or "").strip()
        if not name:
            return
        service = name if name.endswith("Safe Storage") else f"{name} Safe Storage"
        if service not in services:
            services.append(service)

    known = _MAC_SERVICES.get(app_keyring)
    if known and app_keyring != "chromium":
        add(known)
    # "chromium" também é o valor de um navegador desconhecido: aí o nome da pasta vem primeiro,
    # para não pedir ao usuário a chave de outro navegador.
    for p in product_names:
        add(p)
    add("Chromium")
    return services


def _macos_keychain_secret(app_keyring: str, product_names: tuple[str, ...] = ()) -> str:
    cache_key = app_keyring + "|" + ",".join(product_names)
    cached = _MAC_SECRET_CACHE.get(cache_key)
    if cached is not None:
        return cached
    login = _login_keychains()
    # Cada chamada ao `security` pode abrir o diálogo de senha do Keychain, mas só
    # quando o item EXISTE; procurar um serviço inexistente volta sem prompt. Por
    # isso tentar vários nomes de produto é seguro: só o navegador real aparece.
    # Tentamos primeiro a busca padrão (quase sempre acha, com um prompt só) e
    # PARAMOS no primeiro sucesso. O timeout é generoso porque o diálogo bloqueia
    # até o usuário responder (clicar em "Sempre Permitir" dispensa as próximas).
    secret = ""
    seen: set[tuple] = set()
    for service in _macos_safe_storage_services(app_keyring, product_names):
        account = service.replace(" Safe Storage", "").strip()  # ex.: "Chrome", "Dia"
        attempts: list[list[str]] = [["-s", service]]
        attempts += [["-s", service, kc] for kc in login]
        attempts.append(["-a", account, "-s", service])
        attempts += [["-a", account, "-s", service, kc] for kc in login]
        for extra in attempts:
            cmd = ["security", "find-generic-password", "-w", *extra]
            key = tuple(cmd)
            if key in seen:
                continue
            seen.add(key)
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30.0)
                out = (proc.stdout or "").strip()
                if proc.returncode == 0 and out:
                    secret = out
                    break
            except Exception:  # noqa: BLE001
                continue
        if secret:
            break
    _MAC_SECRET_CACHE[cache_key] = secret
    return secret


def _decrypt_chromium_macos(blob: bytes, host_key: str, app_keyring: str, db_version: int,
                            product_names: tuple[str, ...] = ()) -> str:
    if not blob:
        return ""
    if blob[:3] not in (b"v10", b"v11"):
        try:
            return blob.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except Exception:  # noqa: BLE001
        return ""
    payload = blob[3:]
    iv = b" " * 16
    host_hash = hashlib.sha256(host_key.encode("utf-8")).digest()
    candidates: list[str] = []
    secret = _macos_keychain_secret(app_keyring, product_names)
    if secret:
        candidates.append(secret)
    candidates.append("peanuts")  # fallback histórico do Chromium
    for cand in candidates:
        try:
            key = hashlib.pbkdf2_hmac("sha1", cand.encode("utf-8"), b"saltysalt", 1003, 16)
            cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
            dec = cipher.decryptor()
            data = dec.update(payload) + dec.finalize()
            if not data:
                continue
            pad = data[-1]
            if pad < 1 or pad > 16 or data[-pad:] != bytes([pad]) * pad:
                continue
            text = data[:-pad]
            if db_version >= 24 and len(text) >= 32 and text[:32] == host_hash:
                text = text[32:]
            decoded = text.decode("utf-8")
            if decoded:
                return decoded
        except Exception:  # noqa: BLE001
            continue
    return ""


def _decrypt_chromium(blob: bytes, host_key: str, secrets: list[str], db_version: int) -> str:
    """Decifra o valor OSCrypt (v10/v11) de um cookie do Chromium no Linux."""
    if not blob:
        return ""
    if blob[:3] not in (b"v10", b"v11"):
        try:
            return blob.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            return ""
    payload = blob[3:]
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except Exception:  # noqa: BLE001
        return ""
    iv = b" " * 16
    host_hash = hashlib.sha256(host_key.encode("utf-8")).digest()
    for secret in secrets:
        try:
            key = hashlib.pbkdf2_hmac("sha1", secret.encode("utf-8"), b"saltysalt", 1, 16)
            cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
            dec = cipher.decryptor()
            data = dec.update(payload) + dec.finalize()
            if not data:
                continue
            pad = data[-1]
            if pad < 1 or pad > 16 or data[-pad:] != bytes([pad]) * pad:
                continue
            text = data[:-pad]
            if db_version >= 24 and len(text) >= 32 and text[:32] == host_hash:
                text = text[32:]
            decoded = text.decode("utf-8")
            if decoded:
                return decoded
        except Exception:  # noqa: BLE001
            continue
    return ""


def _rows_from_chromium(db_path: Path, app_keyring: str, root: Path, domains: tuple[str, ...],
                        names: set[str] | None) -> list[CookieHit]:
    hits: list[CookieHit] = []
    unread = 0
    host_sql, host_params = _host_clause("host_key", domains)
    name_sql, name_params = _name_clause("name", names)
    query = (
        "SELECT host_key, name, value, encrypted_value, expires_utc, last_access_utc, path FROM cookies "
        f"WHERE {host_sql}{name_sql}"
    )
    try:
        with _TempCopy(db_path) as tmp:
            con = sqlite3.connect(str(tmp))
            try:
                db_version = 0
                try:
                    row = con.execute("SELECT value FROM meta WHERE key = 'version'").fetchone()
                    if row:
                        db_version = int(row[0])
                except sqlite3.Error:
                    db_version = 0
                cols = {r[1] for r in con.execute("PRAGMA table_info(cookies)")}
                if "path" not in cols:
                    query = query.replace(", path", ", '/'")
                raw = con.execute(query, host_params + name_params).fetchall()
                secrets: list[str] | None = None
                # Pistas de nome do "<Produto> Safe Storage" no macOS, tiradas da
                # pasta do navegador (ex.: Application Support/Dia -> "Dia").
                mac_products = tuple(dict.fromkeys(
                    n for n in (root.name, root.parent.name) if n and n not in ("Application Support", "User Data")
                )) if IS_MACOS else ()
                now = _now_us()
                for host_key, name, value, enc_value, expires_utc, last_access_utc, path in raw:
                    val = str(value or "")
                    if not val and enc_value:
                        enc_bytes = bytes(enc_value)
                        if IS_WINDOWS:
                            val = _decrypt_chromium_windows(enc_bytes, str(host_key), db_version, root, app_keyring)
                        elif IS_MACOS:
                            val = _decrypt_chromium_macos(enc_bytes, str(host_key), app_keyring, db_version, mac_products)
                            if not val:
                                _note_access_hint("macos-keychain")
                        else:
                            if secrets is None:
                                secrets = _keyring_secret_candidates(app_keyring)
                            val = _decrypt_chromium(enc_bytes, str(host_key), secrets, db_version)
                    if not val:
                        unread += bool(enc_value)
                        continue
                    exp_us = (int(expires_utc or 0) - _CHROME_EPOCH_OFFSET_US) if expires_utc else 0
                    if exp_us > 0 and exp_us < now:
                        continue
                    last_us = max(0, int(last_access_utc or 0) - _CHROME_EPOCH_OFFSET_US)
                    hits.append(CookieHit(
                        host=str(host_key), name=str(name), value=val, path=str(path or "/"),
                        browser="", profile="", last_used=last_us, expires=exp_us,
                    ))
            finally:
                con.close()
    except (sqlite3.Error, OSError):
        _UNREADABLE_DBS.add(str(db_path))
        return []
    if unread and not hits:
        _UNREADABLE_DBS.add(str(db_path))
    else:
        _UNREADABLE_DBS.discard(str(db_path))
    return hits


# ---------------------------------------------------------------------------
# Varredura com cache curto (polling do login a cada ~1,5 s)
# ---------------------------------------------------------------------------

_SCAN_CACHE: dict[tuple, tuple[tuple, list[CookieHit]]] = {}


def _file_stamp(db_path: Path) -> tuple:
    stamp = []
    for suffix in ("", "-wal", "-shm", "-journal"):
        p = Path(str(db_path) + suffix)
        try:
            st = p.stat()
            stamp.append((st.st_mtime_ns, st.st_size))
        except OSError:
            stamp.append(None)
    return tuple(stamp)


def _scan_profile(db_path: Path, engine: str, app_keyring: str, browser: str, profile: str,
                  domains: tuple[str, ...], names: set[str] | None,
                  root: Path | None = None) -> list[CookieHit]:
    key = (str(db_path), tuple(d.lower() for d in domains), tuple(sorted(n.lower() for n in names)) if names else None)
    stamp = _file_stamp(db_path)
    cached = _SCAN_CACHE.get(key)
    if cached is not None and cached[0] == stamp:
        hits = cached[1]
    else:
        if engine == "firefox":
            hits = _rows_from_moz(db_path, domains, names)
        else:
            hits = _rows_from_chromium(db_path, app_keyring, root or db_path.parent, domains, names)
        _SCAN_CACHE[key] = (stamp, hits)
    result: list[CookieHit] = []
    for h in hits:
        result.append(CookieHit(
            host=h.host, name=h.name, value=h.value, path=h.path, browser=browser,
            profile=profile, last_used=h.last_used, expires=h.expires,
        ))
    return result


def _safari_hits(domains: tuple[str, ...], names: set[str] | None) -> list[CookieHit]:
    """Cookies do Safari (macOS) que casam com domínios/nomes pedidos."""
    if not IS_MACOS:
        return []
    from . import safari_cookies
    try:
        cookies = safari_cookies.read_safari_cookies()
    except PermissionError:
        _note_access_hint("safari-locked")
        return []
    except Exception:  # noqa: BLE001
        return []
    doms = tuple(d.strip().lower().lstrip(".") for d in domains if d and d.strip())
    wanted = {n.lower() for n in names} if names else None
    now = _now_us()
    out: list[CookieHit] = []
    for c in cookies:
        host = (c.host or "").lower()
        if not any(host == d or host.endswith("." + d) for d in doms):
            continue
        if wanted is not None and c.name.lower() not in wanted:
            continue
        if not c.value:
            continue
        if c.expires_us and c.expires_us < now:
            continue
        out.append(CookieHit(
            host=c.host, name=c.name, value=c.value, path=c.path or "/",
            browser="Safari", profile="Safari", last_used=c.created_us, expires=c.expires_us,
        ))
    return out


def find_cookie_hits(domains: tuple[str, ...] | list[str], names: set[str] | None = None) -> list[CookieHit]:
    """Cookies (não expirados) dos domínios informados em todos os navegadores,
    ordenados do usado mais recentemente para o mais antigo."""
    doms = tuple(domains)
    hits: list[CookieHit] = []
    for db, browser, profile in _firefox_dbs():
        hits.extend(_scan_profile(db, "firefox", "", browser, profile, doms, names))
    for db, browser, profile, app, root in _chromium_dbs():
        hits.extend(_scan_profile(db, "chromium", app, browser, profile, doms, names, root=root))
    hits.extend(_safari_hits(doms, names))
    hits.sort(key=lambda h: h.last_used, reverse=True)
    return hits


def clear_cache() -> None:
    """Descarta o cache de varredura e de descoberta (útil em testes)."""
    _SCAN_CACHE.clear()
    _DISCOVERY_CACHE.clear()


def monitored_summary() -> list[tuple[str, int]]:
    """Lista (navegador, quantidade de perfis conhecidos) detectados."""
    counts: dict[str, int] = {}
    for info in all_profiles():
        counts[info.browser] = counts.get(info.browser, 0) + 1
    return sorted(counts.items(), key=lambda t: t[0].lower())


# ---------------------------------------------------------------------------
# Sessões do Kick (compatibilidade com o login do Kick)
# ---------------------------------------------------------------------------

def find_kick_sessions() -> list[SessionCandidate]:
    """Retorna as sessões do kick.com encontradas nos navegadores, mais recentes primeiro."""
    hits = find_cookie_hits(("kick.com",), {"session_token", "xsrf-token"})
    grouped: dict[tuple[str, str], dict[str, CookieHit]] = {}
    for h in hits:
        key = (h.browser, h.profile)
        bucket = grouped.setdefault(key, {})
        prev = bucket.get(h.name.lower())
        if prev is None or h.last_used > prev.last_used:
            bucket[h.name.lower()] = h
    candidates: list[SessionCandidate] = []
    for (_browser, _profile), bucket in grouped.items():
        tok = bucket.get("session_token")
        if not tok or len(_clean_value(tok.value)) < 8:
            continue
        tok_val = _clean_value(tok.value)
        xsrf = bucket.get("xsrf-token")
        candidates.append(SessionCandidate(
            token=tok_val,
            xsrf=_clean_value(xsrf.value) if xsrf else "",
            browser=tok.browser,
            profile=tok.profile,
            last_used=tok.last_used,
        ))
    best: dict[str, SessionCandidate] = {}
    for cand in candidates:
        prev = best.get(cand.token)
        if prev is None or cand.last_used > prev.last_used:
            best[cand.token] = cand
    result = list(best.values())
    result.sort(key=lambda c: c.last_used, reverse=True)
    return result
