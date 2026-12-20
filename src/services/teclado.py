#!/usr/bin/env python3
"""
teclado.py — Escribir y mandar atajos a la ventana activa (Windows, SendInput).

El texto se envía como Unicode, carácter por carácter: no depende de la
distribución del teclado y no pisa el portapapeles del usuario.

Los saltos de línea van como Mayús+Intro: en chats (WhatsApp, Discord, ChatGPT)
Intro a secas ENVIARÍA el mensaje a medio dictar.
"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes

logger = logging.getLogger("lia.teclado")

VK_RETROCESO, VK_INTRO, VK_MAYUS, VK_CTRL, VK_INSERT = 0x08, 0x0D, 0x10, 0x11, 0x2D
VK_V = 0x56

_ENTRADA_TECLADO = 1
_EXTENDIDA, _SOLTAR, _UNICODE = 0x0001, 0x0002, 0x0004
_LOTE = 40            # eventos por envío; con lotes enormes algunas apps pierden letras
_PAUSA_LOTE_S = 0.005


class _Tecla(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _Raton(ctypes.Structure):  # solo para que la unión tenga el tamaño correcto
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class _Union(ctypes.Union):
    _fields_ = [("ki", _Tecla), ("mi", _Raton)]


class _Entrada(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _Union)]


# Instancia propia: los argtypes no afectan a ctypes.windll (compartido).
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Entrada), ctypes.c_int)
_user32.SendInput.restype = wintypes.UINT
_user32.GetForegroundWindow.restype = wintypes.HWND
_user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)


def _vk(codigo: int, soltar: bool = False) -> _Entrada:
    banderas = (_SOLTAR if soltar else 0) | (_EXTENDIDA if codigo == VK_INSERT else 0)
    return _Entrada(_ENTRADA_TECLADO, _Union(ki=_Tecla(codigo, 0, banderas, 0, 0)))


def _enviar(eventos: list) -> bool:
    for i in range(0, len(eventos), _LOTE):
        lote = eventos[i:i + _LOTE]
        arreglo = (_Entrada * len(lote))(*lote)
        if _user32.SendInput(len(lote), arreglo, ctypes.sizeof(_Entrada)) != len(lote):
            logger.warning("Windows rechazó la escritura (error %d).", ctypes.get_last_error())
            return False
        time.sleep(_PAUSA_LOTE_S)
    return True


def _eventos_texto(texto: str) -> list:
    eventos = []
    for c in texto:
        if c == "\n":
            eventos += [_vk(VK_MAYUS), _vk(VK_INTRO), _vk(VK_INTRO, True), _vk(VK_MAYUS, True)]
            continue
        datos = c.encode("utf-16-le")
        for j in range(0, len(datos), 2):  # los emojis ocupan dos unidades
            unidad = int.from_bytes(datos[j:j + 2], "little")
            for banderas in (_UNICODE, _UNICODE | _SOLTAR):
                eventos.append(_Entrada(_ENTRADA_TECLADO,
                                        _Union(ki=_Tecla(0, unidad, banderas, 0, 0))))
    return eventos


def escribir(texto: str) -> bool:
    """Escribe `texto` donde esté el cursor. False si Windows lo rechazó."""
    return _enviar(_eventos_texto(texto))


def borrar(n: int) -> bool:
    """Retrocede `n` caracteres."""
    return _enviar([_vk(VK_RETROCESO), _vk(VK_RETROCESO, True)] * max(0, n))


def copiar_seleccion() -> bool:
    # Ctrl+Insert y no Ctrl+C: en una terminal Ctrl+C interrumpe el programa.
    return _enviar([_vk(VK_CTRL), _vk(VK_INSERT), _vk(VK_INSERT, True), _vk(VK_CTRL, True)])


def pegar() -> bool:
    return _enviar([_vk(VK_CTRL), _vk(VK_V), _vk(VK_V, True), _vk(VK_CTRL, True)])


def ventana_activa() -> tuple[int, str]:
    """(identificador, título) de la ventana que recibiría el texto; (0, "") si ninguna."""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return 0, ""
    titulo = ctypes.create_unicode_buffer(512)
    _user32.GetWindowTextW(hwnd, titulo, 512)
    return int(hwnd), titulo.value
