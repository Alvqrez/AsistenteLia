#!/usr/bin/env python3
"""
portapapeles.py — Leer y escribir el portapapeles de Windows (API nativa).

Respeta la marca con la que los gestores de contraseñas señalan contenido
privado (la misma que hace que Win+V no lo guarde): ese texto no se devuelve,
así Lia nunca lee una contraseña en voz alta.
"""

from __future__ import annotations

import ctypes
import logging
import time
from contextlib import contextmanager
from ctypes import wintypes

logger = logging.getLogger("lia.portapapeles")

_CF_UNICODETEXT, _CF_HDROP, _CF_DIB = 13, 15, 8
_GMEM_MOVEABLE = 0x0002

# Instancias propias: los argtypes no afectan a ctypes.windll (compartido).
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_user32.OpenClipboard.argtypes = (wintypes.HWND,)
_user32.GetClipboardData.argtypes = (wintypes.UINT,)
_user32.GetClipboardData.restype = wintypes.HANDLE
_user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
_user32.SetClipboardData.restype = wintypes.HANDLE
_user32.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,)
_user32.RegisterClipboardFormatW.restype = wintypes.UINT
_kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
_kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
_kernel32.GlobalLock.argtypes = _kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
_kernel32.GlobalLock.restype = ctypes.c_void_p
_kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
_shell32.DragQueryFileW.argtypes = (wintypes.HANDLE, wintypes.UINT, wintypes.LPWSTR, wintypes.UINT)

_CF_PRIVADO = _user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")


@contextmanager
def _abierto():
    """Abre el portapapeles; si otra app lo está usando, reintenta ~0.5 s."""
    for _ in range(25):
        if _user32.OpenClipboard(None):
            break
        time.sleep(0.02)
    else:
        raise OSError("el portapapeles está ocupado por otra aplicación")
    try:
        yield
    finally:
        _user32.CloseClipboard()


def secuencia() -> int:
    """Número que Windows incrementa cada vez que cambia el portapapeles."""
    return int(_user32.GetClipboardSequenceNumber())


def leer() -> tuple[str, str]:
    """
    (tipo, texto). tipo: "texto" | "privado" | "archivos" | "imagen" | "vacio".
    En "archivos", el texto es la cantidad. Lanza OSError si está ocupado.
    """
    with _abierto():
        if _user32.IsClipboardFormatAvailable(_CF_PRIVADO):
            return "privado", ""
        if _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
            asa = _user32.GetClipboardData(_CF_UNICODETEXT)
            puntero = _kernel32.GlobalLock(asa) if asa else None
            if puntero:
                try:
                    texto = ctypes.wstring_at(puntero)
                finally:
                    _kernel32.GlobalUnlock(asa)
                return ("texto", texto) if texto.strip() else ("vacio", "")
        if _user32.IsClipboardFormatAvailable(_CF_HDROP):
            asa = _user32.GetClipboardData(_CF_HDROP)
            return "archivos", str(_shell32.DragQueryFileW(asa, 0xFFFFFFFF, None, 0))
        if _user32.IsClipboardFormatAvailable(_CF_DIB):
            return "imagen", ""
    return "vacio", ""


def _poner(formato: int, datos: bytes) -> None:
    asa = _kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(datos))
    if not asa:
        raise OSError("sin memoria para el portapapeles")
    ctypes.memmove(_kernel32.GlobalLock(asa), datos, len(datos))
    _kernel32.GlobalUnlock(asa)
    if not _user32.SetClipboardData(formato, asa):  # si acepta, Windows es el dueño
        _kernel32.GlobalFree(asa)
        raise OSError("Windows rechazó el contenido del portapapeles")


def copiar(texto: str, privado: bool = False) -> None:
    """Copia `texto`. privado=True: fuera del historial (Win+V) y Lia no lo lee."""
    with _abierto():
        _user32.EmptyClipboard()
        _poner(_CF_UNICODETEXT, texto.encode("utf-16-le") + b"\0\0")
        if privado:
            _poner(_CF_PRIVADO, b"\0")
