#!/usr/bin/env python3
"""
launcher.py — Abrir cosas en Windows de forma fiable: VS Code, Explorador y
la búsqueda de Windows.

Antes cada módulo lanzaba VS Code a su manera y casi todos fallaban en
silencio: `subprocess.Popen(["code", ruta])` NO funciona en Windows porque
`code` es un `code.cmd` (FileNotFoundError, verificado) y el código caía al
Explorador sin avisar. Aquí se resuelve la ruta real de `Code.exe` una vez.
"""

from __future__ import annotations

import functools
import logging
import os
import shutil
import subprocess
import sys
import urllib.parse

logger = logging.getLogger("lia.launcher")

_DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
_SIN_VENTANA = 0x08000000            # CREATE_NO_WINDOW


@functools.lru_cache(maxsize=1)
def ruta_vscode() -> str | None:
    """Ruta a Code.exe (instalación de usuario o de sistema), o None."""
    cmd = shutil.which("code")
    if cmd:
        # ...\Microsoft VS Code\bin\code.cmd → ...\Microsoft VS Code\Code.exe
        exe = os.path.join(os.path.dirname(os.path.dirname(cmd)), "Code.exe")
        if os.path.isfile(exe):
            return exe
    candidatos = [
        (os.environ.get("LOCALAPPDATA"), "Programs"),   # instalación de usuario
        (os.environ.get("ProgramFiles"), ""),           # instalación de sistema
        (os.environ.get("ProgramFiles(x86)"), ""),
    ]
    for base, sub in candidatos:
        if base:
            exe = os.path.join(base, sub, "Microsoft VS Code", "Code.exe")
            if os.path.isfile(exe):
                return exe
    return None


def abrir_en_vscode(ruta: str) -> bool:
    """Abre `ruta` (carpeta o archivo) en VS Code. True si se lanzó."""
    exe = ruta_vscode()
    try:
        if exe:
            subprocess.Popen([exe, ruta], creationflags=_DETACHED if sys.platform == "win32" else 0,
                             close_fds=True)
            return True
        if shutil.which("code"):
            # Último recurso: el .cmd necesita cmd.exe. La ruta va como argumento
            # separado (sin shell=True) para que no se interprete.
            subprocess.Popen(["cmd", "/c", "code", ruta],
                             creationflags=_SIN_VENTANA if sys.platform == "win32" else 0)
            return True
    except Exception as ex:
        logger.error("No se pudo abrir VS Code en %s: %s", ruta, ex)
    return False


def abrir_en_explorador(ruta: str) -> bool:
    try:
        os.startfile(ruta)  # carpeta → Explorador; archivo → app predeterminada
        return True
    except Exception as ex:
        logger.error("No se pudo abrir %s: %s", ruta, ex)
        return False


def buscar_en_windows(termino: str, carpeta: str | None = None) -> bool:
    """
    Abre la búsqueda de Windows (ventana del Explorador con resultados) para
    `termino`, dentro de `carpeta` (por defecto, la carpeta del usuario).
    """
    carpeta = carpeta or os.path.expanduser("~")
    # Protocolo search-ms (documentado por Microsoft): abre el Explorador con
    # los resultados de `query` dentro de `location`, recursivo.
    uri = (f"search-ms:query={urllib.parse.quote(termino)}"
           f"&crumb=location:{urllib.parse.quote(carpeta)}")
    try:
        os.startfile(uri)
        return True
    except Exception as ex:
        logger.error("No se pudo abrir la búsqueda de Windows: %s", ex)
        return False
