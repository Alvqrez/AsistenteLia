#!/usr/bin/env python3
"""
inicio_windows.py — Activa / desactiva que Lia arranque sola con Windows.

Uso:
    python scripts/inicio_windows.py activar
    python scripts/inicio_windows.py desactivar
    python scripts/inicio_windows.py            (muestra el estado)

También puedes:
  • decirle a Lia "inicia con windows" / "no inicies con windows",
  • o usar la casilla "Iniciar con Windows" del icono de la bandeja,
  • o hacer doble clic en lia_agregar_inicio.bat / lia_quitar_inicio.bat.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from services import startup  # noqa: E402


def main() -> int:
    accion = (sys.argv[1] if len(sys.argv) > 1 else "estado").lower()
    if accion == "activar":
        ok = startup.activar()
    elif accion == "desactivar":
        ok = startup.desactivar()
    elif accion == "estado":
        ok = True
    else:
        print(__doc__)
        return 2

    if not ok:
        print("No se pudo cambiar el inicio automático (revisa permisos de la carpeta Startup).")
        return 1
    estado = "ACTIVADO" if startup.esta_activo() else "DESACTIVADO"
    print(f"Inicio automático de Lia: {estado}")
    if startup.esta_activo():
        print(f"  Launcher: {startup.ruta_launcher()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
