#!/usr/bin/env python3
"""
paths.py — Única fuente de verdad para las rutas de Lia.

Antes, 13 módulos calculaban `<raíz>/data` cada uno por su cuenta (DRY roto,
y con criterios distintos en modo empaquetado). Ahora todos importan de aquí.

Variable de entorno LIA_DATA_DIR: si está definida, Lia usa esa carpeta para
TODOS sus datos (config, historial, recordatorios, macros…). Los smoke tests
la apuntan a una carpeta temporal para no tocar los datos reales del usuario
(ver scripts/_sandbox.py).
"""

import os
import sys

SRC_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = sys._MEIPASS if getattr(sys, "frozen", False) else os.path.dirname(SRC_DIR)
DATA_DIR = os.environ.get("LIA_DATA_DIR") or os.path.join(ROOT_DIR, "data")
ASSETS_DIR = os.path.join(ROOT_DIR, "assets")

os.makedirs(DATA_DIR, exist_ok=True)


def data_path(*partes: str) -> str:
    """Ruta dentro de la carpeta de datos: data_path('lia_macros.json')."""
    return os.path.join(DATA_DIR, *partes)
