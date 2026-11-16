#!/usr/bin/env python3
"""
proyectos.py — Localiza tus proyectos por el nombre que DICES.

La carpeta de proyectos sale de la config ("proyectos_dir", por defecto
~/Documents/Proyectos). Cada subcarpeta es un proyecto.

El reconocimiento de voz nunca escribe el nombre exacto de la carpeta, así que
se compara una forma CANÓNICA (sin acentos, sin espacios/_/-/., sin palabras
vacías, "plus/más" fuera):

    "sistema rca"          → Sistema_RCA
    "asistente"            → AsistenteLia   (Lia quita "lia" como palabra de activación)
    "tech week prep"       → TechWeekPrep
    "sii plus" / "sii más" → SII+
    "tareas de graficación"→ tareas-graficacion
    "sistema"              → ambiguo: SistemaAutobuses o Sistema_RCA → se pregunta
"""

from __future__ import annotations

import difflib
import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Optional

_PROYECTOS_DIR_DEFAULT = os.path.join(os.path.expanduser("~"), "Documents", "Proyectos")
_VACIAS = {"de", "del", "la", "el", "los", "las", "y", "mi", "mis", "un", "una",
           "plus", "mas", "proyecto"}
_UMBRAL = 0.75        # puntuación mínima para considerar un candidato
_MARGEN_EMPATE = 0.08  # si el 2º está a menos de esto del 1º → ambiguo


def _sin_acentos(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texto)
                   if unicodedata.category(c) != "Mn")


def _palabras(texto: str) -> list[str]:
    # Separa camelCase ("TechWeekPrep" → "Tech Week Prep") y símbolos.
    texto = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", texto)
    texto = _sin_acentos(texto).lower()
    return [w for w in re.split(r"[^a-z0-9]+", texto) if w]


def canonico(texto: str) -> str:
    return "".join(w for w in _palabras(texto) if w not in _VACIAS)


def nombre_hablado(carpeta: str) -> str:
    """'Sistema_RCA' → 'Sistema RCA', 'AsistenteLia' → 'Asistente Lia'."""
    texto = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", carpeta)
    texto = re.sub(r"[_\-.]+", " ", texto).replace("+", " plus")
    return re.sub(r"\s+", " ", texto).strip()


@dataclass
class Resultado:
    ruta: Optional[str] = None                       # proyecto elegido (si es único)
    candidatos: list[str] = field(default_factory=list)  # rutas, mejor primero
    ambiguo: bool = False

    @property
    def nombre(self) -> str:
        return nombre_hablado(os.path.basename(self.ruta)) if self.ruta else ""


class ProjectLocator:
    def __init__(self, config=None):
        self._config = config

    def carpetas_raiz(self) -> list[str]:
        raices = []
        if self._config is not None:
            extra = self._config.get("proyectos_dirs") or []
            principal = self._config.get("proyectos_dir")
            raices = ([principal] if principal else []) + list(extra)
        raices = raices or [_PROYECTOS_DIR_DEFAULT]
        return [os.path.expandvars(os.path.expanduser(r)) for r in raices
                if r and os.path.isdir(os.path.expandvars(os.path.expanduser(r)))]

    def listar(self) -> list[str]:
        """Rutas de todos los proyectos (subcarpetas no ocultas de cada raíz)."""
        rutas = []
        for raiz in self.carpetas_raiz():
            try:
                for e in os.scandir(raiz):
                    if e.is_dir() and not e.name.startswith((".", "_")):
                        rutas.append(e.path)
            except OSError:
                continue
        return sorted(rutas, key=lambda r: os.path.basename(r).lower())

    @staticmethod
    def puntuar(dicho: str, carpeta: str) -> float:
        """0..1: qué tanto se parece lo dicho al nombre de la carpeta."""
        a, b = canonico(dicho), canonico(carpeta)
        if not a or not b:
            return 0.0
        if a == b:
            return 1.0
        if b.startswith(a) or a.startswith(b):
            return 0.9
        if a in b:
            return 0.8
        return difflib.SequenceMatcher(None, a, b).ratio()

    def resolver(self, nombre: str) -> Resultado:
        puntuados = sorted(
            ((self.puntuar(nombre, os.path.basename(r)), r) for r in self.listar()),
            reverse=True)
        buenos = [(p, r) for p, r in puntuados if p >= _UMBRAL]
        if not buenos:
            # Sugerencias para "¿quizá X?": los 2 más parecidos aunque no pasen el umbral.
            return Resultado(candidatos=[r for p, r in puntuados[:2] if p >= 0.45])
        mejor_p, mejor_r = buenos[0]
        empatados = [r for p, r in buenos if mejor_p - p < _MARGEN_EMPATE]
        if mejor_p < 1.0 and len(empatados) > 1:
            return Resultado(candidatos=empatados, ambiguo=True)
        return Resultado(ruta=mejor_r, candidatos=[r for _, r in buenos])
