"""Configuração local do app: sessões por plataforma (0600) e preferências simples.

`auth.json` guarda um dicionário por plataforma:
    {"kick": {...}, "twitch": {...}, "youtube": {...}}
Cada entrada é definida pelo módulo da plataforma. Arquivos antigos (formato
"flat" do KickView em ~/.config/kickview) são migrados automaticamente.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import platform_support as ps

APP_NAME = "LiveView"
APP_ID = "liveview"
PLATFORMS = ("kick", "twitch", "youtube")
_trava = threading.RLock()       # ler, mudar e gravar as contas é uma operação só


def config_dir() -> Path:
    return ps.config_dir()


def cache_dir() -> Path:
    return ps.cache_dir()


def _legacy_dir() -> Path:
    return ps.legacy_config_dir()


def _auth_path() -> Path:
    return config_dir() / "auth.json"


def _settings_path() -> Path:
    return config_dir() / "settings.json"


def _read_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _write_private(path: Path, data: Any) -> None:
    """Grava JSON com permissão 0600 usando escrita atômica."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, nome = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)     # já nasce 0600
    tmp = Path(nome)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Migração do formato antigo (KickView / ~/.config/kickview)
# ---------------------------------------------------------------------------

def _migrate_legacy_auth() -> dict:
    """Lê o auth.json antigo (formato flat do Kick) e devolve no formato novo."""
    old = _read_json(_legacy_dir() / "auth.json", {})
    if not isinstance(old, dict):
        return {}
    token = old.get("session_token")
    if isinstance(token, str) and token.strip():
        return {
            "kick": {
                "session_token": token.strip(),
                "xsrf_token": (old.get("xsrf_token") or "").strip() if isinstance(old.get("xsrf_token"), str) else "",
                "username": old.get("username") or "",
            }
        }
    return {}


def _migrate_legacy_settings() -> dict:
    old = _read_json(_legacy_dir() / "settings.json", {})
    return old if isinstance(old, dict) else {}


def _guarda_ilegivel(path: Path) -> bool:
    """Um arquivo de contas estragado vira cópia, para a próxima gravação não apagar tudo."""
    try:
        with path.open("r", encoding="utf-8") as fh:
            if isinstance(json.load(fh), dict):
                return False
    except OSError:
        return False
    except ValueError:
        pass
    try:
        os.replace(path, path.with_name(path.name + ".corrompido"))
    except OSError:
        return False
    return True


def _read_auth_doc() -> dict:
    path = _auth_path()
    if _guarda_ilegivel(path):
        return {}
    data = _read_json(path, None)
    if data is None:
        # primeira execução com o nome novo: tenta migrar do formato/pasta antigos
        migrated = _migrate_legacy_auth()
        if migrated:
            try:
                _write_private(path, migrated)
            except OSError:
                pass
        return migrated
    if not isinstance(data, dict):
        return {}
    # formato antigo gravado direto no auth.json novo (flat): converte para {"kick": ...}
    if "session_token" in data and not any(isinstance(data.get(k), dict) for k in PLATFORMS):
        token = data.get("session_token")
        if isinstance(token, str) and token.strip():
            return {
                "kick": {
                    "session_token": token.strip(),
                    "xsrf_token": (data.get("xsrf_token") or "").strip() if isinstance(data.get("xsrf_token"), str) else "",
                    "username": data.get("username") or "",
                }
            }
        return {}
    return data


def load_all_auth() -> dict:
    """Retorna {plataforma: dados_da_sessão} (apenas entradas não vazias)."""
    with _trava:
        doc = _read_auth_doc()
    return {k: v for k, v in doc.items() if isinstance(v, dict) and v}


def load_auth(platform: str) -> dict:
    """Retorna os dados de sessão de uma plataforma (ou {})."""
    with _trava:
        data = _read_auth_doc().get(platform)
    return dict(data) if isinstance(data, dict) else {}


def save_auth(platform: str, data: dict) -> None:
    """Salva (substitui) a sessão de uma plataforma, preservando as demais."""
    with _trava:
        doc = _read_auth_doc()
        doc[platform] = dict(data or {})
        _write_private(_auth_path(), doc)


def clear_auth(platform: str | None = None) -> None:
    """Remove a sessão de uma plataforma (ou todas, se platform=None)."""
    with _trava:
        _clear_auth(platform)


def _clear_auth(platform: str | None) -> None:
    if platform is None:
        try:
            _auth_path().unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
        return
    doc = _read_auth_doc()
    if platform in doc:
        doc.pop(platform, None)
        if doc:
            _write_private(_auth_path(), doc)
        else:
            try:
                _auth_path().unlink()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Preferências
# ---------------------------------------------------------------------------

def load_settings() -> dict:
    data = _read_json(_settings_path(), None)
    if data is None:
        # migra settings do KickView antigo, se existirem
        legacy = _migrate_legacy_settings()
        return legacy if legacy else {}
    return data if isinstance(data, dict) else {}


def save_settings(settings: dict) -> None:
    try:
        _write_private(_settings_path(), settings)
    except OSError:
        pass
