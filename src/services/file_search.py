#!/usr/bin/env python3
"""
file_search.py — Búsqueda rápida de archivos por nombre en tus carpetas.

Para "abre mi curp" / "abre el archivo del reporte": recorre Escritorio,
Documentos, Descargas, Imágenes y OneDrive con un PRESUPUESTO de tiempo (no
congela a Lia aunque haya miles de archivos) y saltando carpetas pesadas que
nunca contienen tus documentos (node_modules, .git, venv, AppData…).

La comparación ignora mayúsculas, acentos y separadores: "curp" encuentra
"CURP_Leonardo.pdf"; "acta de nacimiento" encuentra "Acta-Nacimiento.pdf".
"""

from __future__ import annotations

import os
import re
import time
import unicodedata

_OMITIR = {"node_modules", ".git", ".svn", "venv", ".venv", "env", "__pycache__",
           "appdata", ".gradle", ".idea", ".vscode", "build", "dist", "target",
           ".dart_tool", ".next", ".cache", "site-packages", "$recycle.bin"}
_VACIAS = {"de", "del", "la", "el", "los", "las", "mi", "mis", "un", "una"}
# "mi curp", "el archivo de la curp", "el pdf del reporte" → "curp", "reporte"
_RE_PREFIJO = re.compile(
    r"^(?:(?:mi|mis|el|la|los|las|un|una)\s+)?"
    r"(?:(?:archivos?|documentos?|pdfs?|fotos?|im[aá]gen(?:es)?|excel|word|presentaci[oó]n)\s+"
    r"(?:de\s+(?:la\s+|el\s+|mi\s+)?|del\s+|llamad[oa]s?\s+|que\s+se\s+llama\s+)?)?"
)


def limpiar_consulta(texto: str) -> str:
    return _RE_PREFIJO.sub("", texto.strip()).strip(" ,.")


def _clave(texto: str) -> list[str]:
    texto = "".join(c for c in unicodedata.normalize("NFD", texto.lower())
                    if unicodedata.category(c) != "Mn")
    return [w for w in re.split(r"[^a-z0-9]+", texto) if w and w not in _VACIAS]


def carpetas_usuario() -> list[str]:
    home = os.path.expanduser("~")
    rutas = [os.path.join(home, d) for d in ("Desktop", "Documents", "Downloads", "Pictures")]
    onedrive = os.environ.get("OneDrive")
    if onedrive:
        rutas.append(onedrive)
    return [r for r in rutas if os.path.isdir(r)]


# Lo que la gente suele querer "abrir": documentos, no código fuente.
_EXT_DOCUMENTO = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt",
                  ".txt", ".md", ".rtf", ".csv", ".jpg", ".jpeg", ".png", ".gif",
                  ".heic", ".webp", ".mp3", ".mp4", ".mov", ".zip", ".rar"}


def _orden(ruta: str) -> tuple:
    ext = os.path.splitext(ruta)[1].lower()
    return (ext not in _EXT_DOCUMENTO, len(os.path.basename(ruta)))


def buscar_archivos(consulta: str, raices: list[str] | None = None,
                    excluir: list[str] | None = None,
                    limite: int = 25, presupuesto_s: float = 2.5) -> list[str]:
    """
    Rutas de archivos cuyo nombre contiene TODAS las palabras de la consulta,
    documentos primero. `excluir`: carpetas que no se recorren (p.ej. la de
    proyectos: su código ensucia los resultados y se abre con "abre proyecto").
    """
    palabras = _clave(limpiar_consulta(consulta))
    if not palabras:
        return []
    excluidas = {os.path.normcase(os.path.abspath(e)) for e in (excluir or [])}
    fin = time.monotonic() + presupuesto_s
    encontrados: list[str] = []
    vistos: set[str] = set()
    for raiz in raices or carpetas_usuario():
        for actual, dirs, archivos in os.walk(raiz):
            dirs[:] = [d for d in dirs
                       if d.lower() not in _OMITIR and not d.startswith(".")
                       and os.path.normcase(os.path.join(actual, d)) not in excluidas]
            for nombre in archivos:
                clave = " ".join(_clave(os.path.splitext(nombre)[0]))
                if all(p in clave for p in palabras):
                    ruta = os.path.join(actual, nombre)
                    if ruta.lower() not in vistos:
                        vistos.add(ruta.lower())
                        encontrados.append(ruta)
            if len(encontrados) >= limite or time.monotonic() > fin:
                return sorted(encontrados, key=_orden)[:limite]
    return sorted(encontrados, key=_orden)


def lugar_hablado(ruta: str) -> str:
    """'C:/Users/x/Downloads/a.pdf' → 'Descargas'."""
    nombres = {"desktop": "el Escritorio", "documents": "Documentos",
               "downloads": "Descargas", "pictures": "Imágenes"}
    partes = os.path.normpath(ruta).split(os.sep)
    for p in partes:
        if p.lower() in nombres:
            return nombres[p.lower()]
    return os.path.basename(os.path.dirname(ruta))
