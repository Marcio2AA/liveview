"""Funções utilitárias de formatação e manipulação de texto."""

from __future__ import annotations

import re
import ssl
import unicodedata
from datetime import datetime, timezone
from functools import lru_cache


def app_certificates() -> str:
    """Certificados que vão dentro do app (os mesmos do `requests`); vazio se não houver."""
    try:
        import certifi
        return certifi.where()
    except Exception:  # noqa: BLE001
        return ""


@lru_cache(maxsize=1)
def tls_context() -> ssl.SSLContext:
    """TLS para os WebSockets do chat.

    No macOS o Python embutido no app não encontra os certificados do sistema: as páginas
    abrem (o `requests` leva os dele), mas o chat ficava "conectando" para sempre.
    """
    ctx = ssl.create_default_context()
    arquivo = app_certificates()
    if arquivo:
        try:
            ctx.load_verify_locations(arquivo)
        except (OSError, ssl.SSLError):
            pass
    return ctx


def format_count(n) -> str:
    """1234 -> '1,2 mil'; 2048292 -> '2 mi' (estilo pt-BR)."""
    try:
        n = int(n or 0)
    except (TypeError, ValueError):
        return "0"
    if n < 0:
        return "0"
    if n < 1000:
        return str(n)
    if n < 999_950:                       # daqui para cima arredondaria para "1000 mil"
        v = n / 1000.0
        txt = f"{v:.1f}".rstrip("0").rstrip(".")
        return txt.replace(".", ",") + " mil"
    v = n / 1_000_000.0
    if v >= 100:
        txt = f"{v:.0f}"
    else:
        txt = f"{v:.1f}".rstrip("0").rstrip(".")
    return txt.replace(".", ",") + " mi"


def format_duration(seconds) -> str:
    """Segundos -> 'h:mm:ss' ou 'm:ss'. Aceita None/negativo."""
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    if total < 0:
        total = 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def format_duration_ms(ms) -> str:
    try:
        return format_duration(int(float(ms or 0)) / 1000.0)
    except (TypeError, ValueError):
        return "0:00"


def parse_datetime(value) -> datetime | None:
    """Interpreta timestamps ISO / 'YYYY-MM-DD HH:MM:SS' (assumidos UTC)."""
    if not value or not isinstance(value, str):
        return None
    txt = value.strip()
    if not txt:
        return None
    try:
        if txt.endswith("Z"):
            txt = txt[:-1] + "+00:00"
        dt = datetime.fromisoformat(txt)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(txt, fmt)
                break
            except ValueError:
                dt = None
        if dt is None:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def format_datetime_pt(value, fmt: str = "%d/%m/%Y %H:%M") -> str:
    dt = parse_datetime(value)
    if dt is None:
        return str(value or "")
    return dt.astimezone().strftime(fmt)


def format_clock(value, fmt: str = "%H:%M") -> str:
    dt = parse_datetime(value)
    if dt is None:
        return ""
    return dt.astimezone().strftime(fmt)


def local_iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_spaces(text: str) -> str:
    """Colapsa espaços/tabs/quebras de linha em um único espaço (chat é uma linha)."""
    return re.sub(r"\s+", " ", text or "").strip()


_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def safe_color(value, fallback: str = "#c9d1d9") -> str:
    if isinstance(value, str) and _HEX_COLOR_RE.match(value.strip()):
        return value.strip()
    return fallback


def ellipsis(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def is_wide_char(ch: str) -> bool:
    return unicodedata.east_asian_width(ch) in ("W", "F")
