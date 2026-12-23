"""Leitura de cookies do Safari no macOS (formato ``Cookies.binarycookies``).

O Safari é o navegador padrão no macOS e guarda os cookies num formato binário
próprio (sem criptografia — os valores ficam em texto). Ler esses cookies cobre o
caso mais comum do Mac: o usuário faz login no Safari e o LiveView precisa "puxar"
a sessão de lá.

O arquivo costuma exigir **Acesso Total ao Disco** (a pasta Containers do Safari é
protegida). Quando o acesso é negado, ``PermissionError`` é propagado para o
chamador poder orientar o usuário.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from .platform_support import IS_MACOS, user_home

# Mac absolute time (segundos desde 2001-01-01) -> Unix epoch.
_MAC_EPOCH_OFFSET = 978_307_200


@dataclass
class SafariCookie:
    host: str
    name: str
    value: str
    path: str
    expires_us: int  # microssegundos desde 1970 (0 = sessão)
    created_us: int


def cookie_paths() -> list[Path]:
    """Locais conhecidos do ``Cookies.binarycookies`` do Safari."""
    if not IS_MACOS:
        return []
    h = user_home()
    return [
        h / "Library" / "Containers" / "com.apple.Safari" / "Data" / "Library" / "Cookies" / "Cookies.binarycookies",
        h / "Library" / "Cookies" / "Cookies.binarycookies",
    ]


def _read_cstring(buf: bytes, start: int) -> str:
    end = buf.find(b"\x00", start)
    if end < 0:
        end = len(buf)
    try:
        return buf[start:end].decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""


def _parse_page(page: bytes) -> list[SafariCookie]:
    out: list[SafariCookie] = []
    if len(page) < 8 or page[:4] != b"\x00\x00\x01\x00":
        return out
    (num_cookies,) = struct.unpack_from("<I", page, 4)
    offsets: list[int] = []
    pos = 8
    for _ in range(num_cookies):
        if pos + 4 > len(page):
            return out
        (off,) = struct.unpack_from("<I", page, pos)
        offsets.append(off)
        pos += 4
    for off in offsets:
        if off + 48 > len(page):
            continue
        try:
            (rec_size,) = struct.unpack_from("<I", page, off)
            url_off, name_off, path_off, value_off = struct.unpack_from("<IIII", page, off + 16)
            expiry_mac, creation_mac = struct.unpack_from("<dd", page, off + 40)
        except struct.error:
            continue
        rec = page[off:off + rec_size] if rec_size and off + rec_size <= len(page) else page[off:]
        host = _read_cstring(rec, url_off).lstrip(".")
        name = _read_cstring(rec, name_off)
        path = _read_cstring(rec, path_off) or "/"
        value = _read_cstring(rec, value_off)
        if not host or not name:
            continue
        exp_us = int((expiry_mac + _MAC_EPOCH_OFFSET) * 1_000_000) if expiry_mac > 0 else 0
        cre_us = int((creation_mac + _MAC_EPOCH_OFFSET) * 1_000_000) if creation_mac > 0 else 0
        out.append(SafariCookie(host=host, name=name, value=value, path=path,
                                expires_us=exp_us, created_us=cre_us))
    return out


def parse_binarycookies(data: bytes) -> list[SafariCookie]:
    """Decodifica o conteúdo de um ``Cookies.binarycookies`` em cookies."""
    if len(data) < 8 or data[:4] != b"cook":
        return []
    (num_pages,) = struct.unpack_from(">I", data, 4)
    page_sizes: list[int] = []
    pos = 8
    for _ in range(num_pages):
        if pos + 4 > len(data):
            return []
        (size,) = struct.unpack_from(">I", data, pos)
        page_sizes.append(size)
        pos += 4
    cookies: list[SafariCookie] = []
    for size in page_sizes:
        page = data[pos:pos + size]
        pos += size
        if len(page) < size:
            break
        cookies.extend(_parse_page(page))
    return cookies


def read_safari_cookies() -> list[SafariCookie]:
    """Lê os cookies do Safari. Propaga ``PermissionError`` se faltar acesso ao disco."""
    for path in cookie_paths():
        try:
            if not path.is_file():
                continue
            data = path.read_bytes()
        except PermissionError:
            raise
        except OSError:
            continue
        cookies = parse_binarycookies(data)
        if cookies:
            return cookies
    return []
