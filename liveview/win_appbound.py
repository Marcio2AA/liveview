"""Descriptografia de cookies "App-Bound Encryption" (prefixo ``v20``) do Chromium
no Windows (Chrome/Edge/Brave 127+).

Desde meados de 2024 esses navegadores protegem a chave de cookies com uma camada
extra ligada ao app: a chave fica em ``Local State`` → ``os_crypt.app_bound_encrypted_key``
e só pode ser desembrulhada pelo *Elevation Service* COM do próprio navegador
(que faz a parte protegida em nível de SYSTEM). Sem isso, qualquer cookie ``v20``
fica ilegível e o login "pelo navegador" falha para quem usa Chrome/Edge/Brave.

Este módulo chama esse serviço COM (``IElevator::DecryptData``) usando apenas
``ctypes`` — sem dependências novas — e devolve a chave AES de 32 bytes. Todo o
caminho é defensivo: qualquer erro resulta em ``None`` e o LiveView cai no
fallback (Firefox/colar cookie), nunca quebra.

Observação: só roda no Windows. Em outros SOs as funções retornam ``None``.
"""

from __future__ import annotations

import base64
import ctypes
import json
from ctypes import POINTER, byref, c_void_p, cast
from pathlib import Path

from .platform_support import IS_WINDOWS

# CLSID (classe) e IID (interface IElevator) do Elevation Service de cada navegador.
# Fonte: código do Chromium (elevation_service) e dos navegadores derivados.
_ELEVATORS: dict[str, tuple[str, str]] = {
    # keyring_app  -> (CLSID, IID)
    "chrome": (
        "{708860E0-F641-4611-8895-7D867DD3675B}",
        "{463ABECF-410D-407F-8AF5-0DF35A005CC8}",
    ),
    "chromium": (
        "{708860E0-F641-4611-8895-7D867DD3675B}",
        "{463ABECF-410D-407F-8AF5-0DF35A005CC8}",
    ),
    "microsoft-edge": (
        "{1FCBE96C-1697-43AF-9140-2897C7C69767}",
        "{C9C2B807-7731-4F34-81B7-44FF7779522B}",
    ),
    "brave": (
        "{576B31AF-6369-4B6B-8560-E4B203A97A8B}",
        "{F396861E-0C8E-4C71-8256-2FAE6D759CE9}",
    ),
}

# Constantes COM / RPC.
_CLSCTX_LOCAL_SERVER = 0x4
_RPC_C_AUTHN_DEFAULT = 0xFFFFFFFF
_RPC_C_AUTHZ_DEFAULT = 0xFFFFFFFF
_RPC_C_AUTHN_LEVEL_PKT_PRIVACY = 6
_RPC_C_IMP_LEVEL_IMPERSONATE = 3
_EOAC_DYNAMIC_CLOAKING = 0x40

_APPB_PREFIX = b"APPB"

# Cache da chave desembrulhada por raiz de perfil (evita COM repetido no polling).
_KEY_CACHE: dict[str, tuple[tuple, bytes | None]] = {}


def _guid_from_string(text: str):
    """Converte "{....}" em uma estrutura GUID via ole32.CLSIDFromString."""
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    guid = _GUID()
    hr = ctypes.windll.ole32.CLSIDFromString(wintypes.LPCWSTR(text), byref(guid))
    if hr < 0:
        raise OSError(f"CLSIDFromString falhou para {text}: 0x{hr & 0xFFFFFFFF:08X}")
    return guid


def _call_elevator_decrypt(clsid_str: str, iid_str: str, ciphertext: bytes) -> bytes | None:
    """Instancia o Elevation Service e chama IElevator::DecryptData(ciphertext)."""
    ole32 = ctypes.windll.ole32
    oleaut32 = ctypes.windll.oleaut32

    # CoInitializeEx(NULL, COINIT_APARTMENTTHREADED=2)
    ole32.CoInitializeEx(None, 2)
    pvoid = c_void_p()
    try:
        clsid = _guid_from_string(clsid_str)
        iid = _guid_from_string(iid_str)
        hr = ole32.CoCreateInstance(
            byref(clsid), None, _CLSCTX_LOCAL_SERVER, byref(iid), byref(pvoid)
        )
        if hr < 0 or not pvoid.value:
            return None

        # Sem o CoSetProxyBlanket com nível PKT_PRIVACY + IMPERSONATE o serviço
        # recusa a chamada (E_ACCESSDENIED).
        ole32.CoSetProxyBlanket(
            pvoid,
            _RPC_C_AUTHN_DEFAULT,
            _RPC_C_AUTHZ_DEFAULT,
            None,
            _RPC_C_AUTHN_LEVEL_PKT_PRIVACY,
            _RPC_C_IMP_LEVEL_IMPERSONATE,
            None,
            _EOAC_DYNAMIC_CLOAKING,
        )

        # BSTR binário para a entrada (preserva bytes nulos).
        oleaut32.SysAllocStringByteLen.restype = c_void_p
        bstr_in = oleaut32.SysAllocStringByteLen(ciphertext, len(ciphertext))
        if not bstr_in:
            return None
        bstr_out = c_void_p()
        last_error = ctypes.c_uint32(0)
        try:
            # vtable: IUnknown(0,1,2) + RunRecoveryCRXElevated(3) + EncryptData(4) + DecryptData(5)
            vtbl = cast(pvoid, POINTER(c_void_p))[0]
            fn_ptr = cast(vtbl, POINTER(c_void_p))[5]
            proto = ctypes.WINFUNCTYPE(
                ctypes.c_long,       # HRESULT
                c_void_p,            # this
                c_void_p,            # BSTR ciphertext
                POINTER(c_void_p),   # BSTR* plaintext
                POINTER(ctypes.c_uint32),  # DWORD* last_error
            )
            decrypt = proto(fn_ptr)
            hr = decrypt(pvoid, bstr_in, byref(bstr_out), byref(last_error))
            if hr < 0 or not bstr_out.value:
                return None
            length = oleaut32.SysStringByteLen(bstr_out)
            data = ctypes.string_at(bstr_out, int(length))
            return bytes(data) if data else None
        finally:
            oleaut32.SysFreeString(bstr_in)
            if bstr_out.value:
                oleaut32.SysFreeString(bstr_out)
    finally:
        if pvoid.value:
            # Release() é o índice 2 do vtable de IUnknown.
            try:
                vtbl = cast(pvoid, POINTER(c_void_p))[0]
                release = ctypes.WINFUNCTYPE(ctypes.c_ulong, c_void_p)(
                    cast(vtbl, POINTER(c_void_p))[2]
                )
                release(pvoid)
            except Exception:  # noqa: BLE001
                pass
        ole32.CoUninitialize()


def _read_app_bound_blob(root: Path) -> bytes | None:
    """Lê e valida o ``app_bound_encrypted_key`` do ``Local State`` (sem a marca APPB)."""
    ls = root / "Local State"
    try:
        data = json.loads(ls.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    enc = str((data.get("os_crypt") or {}).get("app_bound_encrypted_key") or "")
    if not enc:
        return None
    try:
        raw = base64.b64decode(enc)
    except Exception:  # noqa: BLE001
        return None
    if raw[:4] != _APPB_PREFIX:
        return None
    return raw[4:]


def app_bound_key(root: Path, keyring_app: str) -> bytes | None:
    """Chave AES de 32 bytes para decifrar cookies ``v20`` deste perfil, ou ``None``.

    ``root`` é a pasta "User Data" do navegador (contém ``Local State``);
    ``keyring_app`` identifica o navegador (chrome/edge/brave...).
    """
    if not IS_WINDOWS:
        return None
    try:
        key_path = str(root.resolve())
    except OSError:
        key_path = str(root)
    try:
        st = (root / "Local State").stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        stamp = (0, 0)
    cached = _KEY_CACHE.get(key_path)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    key: bytes | None = None
    try:
        blob = _read_app_bound_blob(root)
        if blob:
            clsid, iid = _ELEVATORS.get(keyring_app, _ELEVATORS["chrome"])
            decrypted = _call_elevator_decrypt(clsid, iid, blob)
            if decrypted:
                # O serviço devolve a chave possivelmente com um cabeçalho curto;
                # a chave AES-256-GCM são os últimos 32 bytes.
                if len(decrypted) >= 32:
                    key = decrypted[-32:]
    except Exception:  # noqa: BLE001
        key = None

    _KEY_CACHE[key_path] = (stamp, key)
    return key


def clear_cache() -> None:
    _KEY_CACHE.clear()
