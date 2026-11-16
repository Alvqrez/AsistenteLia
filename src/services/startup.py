#!/usr/bin/env python3
"""
startup.py — Inicio automático de Lia con Windows (activar / desactivar / estado).

Una sola implementación compartida por:
  • el menú del icono de la bandeja ("Iniciar con Windows", casilla),
  • el comando de voz ("inicia con windows" / "no inicies con windows"),
  • scripts/inicio_windows.py (y los .bat de doble clic).

Mecanismo: un launcher VBS en la carpeta Startup del usuario que ejecuta
`pythonw.exe src/main.py` con el directorio de trabajo del proyecto y sin
ventana. No requiere permisos de administrador ni archivos intermedios (el
antiguo `_lia_startup_wrapper.py`, con rutas fijas, ya no hace falta).
"""

from __future__ import annotations

import logging
import os
import sys

from paths import ROOT_DIR, SRC_DIR

logger = logging.getLogger("lia.startup")

_VBS_NOMBRE = "Lia.vbs"
# WScript lee los .vbs en la codificación ANSI del sistema, no en UTF-8: con
# UTF-8 una ruta con acentos ("Proyectos/Año") rompería el launcher.
_VBS_ENCODING = "mbcs" if sys.platform == "win32" else "utf-8"
_MAIN = os.path.join(SRC_DIR, "main.py")


def _carpeta_startup() -> str:
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs", "Startup")


def ruta_launcher() -> str:
    return os.path.join(_carpeta_startup(), _VBS_NOMBRE)


def _pythonw() -> str:
    """pythonw.exe junto al intérprete actual (sin consola); si no, python.exe."""
    exe = sys.executable
    carpeta, nombre = os.path.split(exe)
    if nombre.lower() == "pythonw.exe":
        return exe
    candidato = os.path.join(carpeta, "pythonw.exe")
    return candidato if os.path.isfile(candidato) else exe


def _contenido_vbs() -> str:
    # En VBS las comillas dentro de una cadena se escapan duplicándolas.
    return (
        "' Launcher silencioso de Lia (generado por src/services/startup.py)\n"
        'Set oShell = CreateObject("WScript.Shell")\n'
        f'oShell.CurrentDirectory = "{ROOT_DIR}"\n'
        f'oShell.Run """{_pythonw()}"" ""{_MAIN}""", 0, False\n'
    )


def esta_activo() -> bool:
    return os.path.isfile(ruta_launcher())


def activar() -> bool:
    """Crea (o regenera) el launcher. Devuelve True si quedó activo."""
    try:
        os.makedirs(_carpeta_startup(), exist_ok=True)
        with open(ruta_launcher(), "w", encoding=_VBS_ENCODING) as f:
            f.write(_contenido_vbs())
        logger.info("Inicio con Windows activado: %s", ruta_launcher())
        return True
    except Exception as ex:
        logger.error("No se pudo activar el inicio con Windows: %s", ex)
        return False


def desactivar() -> bool:
    """Elimina el launcher. Devuelve True si ya no está activo."""
    try:
        if esta_activo():
            os.remove(ruta_launcher())
            logger.info("Inicio con Windows desactivado.")
        return True
    except Exception as ex:
        logger.error("No se pudo desactivar el inicio con Windows: %s", ex)
        return False


def alternar() -> bool:
    """Cambia el estado. Devuelve el estado NUEVO (True = activo)."""
    if esta_activo():
        desactivar()
    else:
        activar()
    return esta_activo()


def migrar_si_hace_falta() -> None:
    """
    Si el launcher existe pero es de una versión anterior (apuntaba a
    `_lia_startup_wrapper.py`) o a otra ruta del proyecto, se regenera. Así el
    inicio automático sigue funcionando tras actualizar o mover la carpeta.
    """
    if not esta_activo():
        return
    try:
        with open(ruta_launcher(), "r", encoding=_VBS_ENCODING, errors="replace") as f:
            actual = f.read()
        if actual != _contenido_vbs():
            activar()
            logger.info("Launcher de inicio actualizado al formato nuevo.")
    except Exception as ex:
        logger.debug("No se pudo revisar el launcher de inicio: %s", ex)
