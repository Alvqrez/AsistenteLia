#!/usr/bin/env python3
"""
_sandbox.py — Aísla los smoke tests de los datos reales del usuario.

IMPORTARLO ANTES que cualquier módulo de src/ (paths.py lee LIA_DATA_DIR al
importarse):

    import _sandbox  # noqa: F401  (debe ir primero)

Crea una carpeta temporal y apunta ahí:
  • LIA_DATA_DIR  → config, historial, recordatorios, macros, comandos.txt…
  • notas_dir / pendientes_path (en el lia_config.json del sandbox) → así
    "anota comprar pan" no termina en ~/Documents/Notas/Pendientes.md.
La carpeta se borra al terminar el proceso.
"""

import atexit
import json
import os
import shutil
import sys
import tempfile

SANDBOX_DIR = tempfile.mkdtemp(prefix="lia_test_")
DATA_DIR = os.path.join(SANDBOX_DIR, "data")
NOTAS_DIR = os.path.join(SANDBOX_DIR, "Notas")
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(NOTAS_DIR, exist_ok=True)

os.environ["LIA_DATA_DIR"] = DATA_DIR

with open(os.path.join(DATA_DIR, "lia_config.json"), "w", encoding="utf-8") as f:
    json.dump({
        "notas_dir": NOTAS_DIR,
        "pendientes_path": os.path.join(NOTAS_DIR, "Pendientes.md"),
        "monitor_activo": False,  # no mirar la carpeta Descargas real
    }, f, ensure_ascii=False, indent=2)

if "paths" in sys.modules:  # pragma: no cover - uso incorrecto
    raise RuntimeError("_sandbox debe importarse antes que cualquier módulo de src/")

atexit.register(shutil.rmtree, SANDBOX_DIR, ignore_errors=True)
