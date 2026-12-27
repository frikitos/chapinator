"""Keeps the Chap bot's token encrypted for the current Windows user (DPAPI).

The settings file only ever holds the encrypted blob; another Windows account or
another PC cannot decrypt it. Off Windows (development only) it is merely encoded.
"""
from __future__ import annotations

import base64
import os

_PREFIX_DPAPI = "dpapi:"
_PREFIX_PLAIN = "plain:"
_ENTROPY = b"ISupposeChapinator-bot-token"


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b: bytes) -> Blob:
        buf = ctypes.create_string_buffer(b, len(b))
        return Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    src, ent, out = blob(data), blob(_ENTROPY), Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out))  # UI_FORBIDDEN
    if not ok:
        raise OSError(f"DPAPI {'protect' if protect else 'unprotect'} failed ({ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)


def protect(secret: str) -> str:
    if not secret:
        return ""
    raw = secret.encode("utf-8")
    if os.name == "nt":
        return _PREFIX_DPAPI + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return _PREFIX_PLAIN + base64.b64encode(raw).decode("ascii")


def unprotect(stored: str) -> str:
    """Decrypt; returns "" if empty or unreadable (e.g. settings copied from another PC)."""
    if not stored:
        return ""
    try:
        if stored.startswith(_PREFIX_DPAPI) and os.name == "nt":
            return _dpapi(base64.b64decode(stored[len(_PREFIX_DPAPI):]), False).decode("utf-8")
        if stored.startswith(_PREFIX_PLAIN):
            return base64.b64decode(stored[len(_PREFIX_PLAIN):]).decode("utf-8")
    except (OSError, ValueError, UnicodeDecodeError):
        return ""
    return ""
