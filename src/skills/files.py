#!/usr/bin/env python3
"""
files.py — Crear archivos/carpetas, abrir carpetas y búsqueda (web o local).

Porta los parsers `_cmd_crear_archivo`, `_cmd_crear_carpeta`,
`_cmd_abrir_carpeta` y `_cmd_buscar` del antiguo Lia.py, delegando en
`mod_sistema` / `mod_sistema_extra` e `mod_internet`.
"""

from __future__ import annotations

import logging
import os
import re

from core.intent import IntentSpec
from core.matchers import contains_any, without
from core.skill import Skill

logger = logging.getLogger("lia.skill.files")

_ATAJOS_CARPETA = {
    "documentos": "documentos", "descargas": "descargas", "escritorio": "escritorio",
    "imágenes": "imágenes", "imagenes": "imágenes", "música": "música",
    "musica": "música", "videos": "videos",
}

_KEYWORDS_WEB = (
    "en internet", "en la web", "en google", "en línea", "en linea",
    "en el buscador", "online", "en la red", "por internet",
)

_ALIAS_CARPETA = (
    "documentos", "mis documentos", "descargas", "escritorio", "imágenes",
    "imagenes", "fotos", "videos", "música", "musica", "notas", "onedrive",
    "desktop", "downloads", "documents", "pictures", "home", "usuario",
)


# ── Crear archivo ────────────────────────────────────────────────────────────
def _crear_archivo(ctx, match):
    cmd_l = match.text
    for trigger in ("crea un archivo ", "crea archivo ", "nuevo archivo ", "crear archivo "):
        if trigger in cmd_l:
            resto = cmd_l.split(trigger, 1)[-1].strip()
            break
    else:
        resto = cmd_l

    carpeta = None
    if " en " in resto:
        partes = resto.rsplit(" en ", 1)
        resto, carpeta = partes[0].strip(), partes[1].strip()

    tokens = resto.split()
    tipo = tokens[0] if tokens else "txt"
    nombre = " ".join(tokens[1:]) if len(tokens) > 1 else "nuevo_archivo"

    if carpeta:
        ctx.sistema.crear_archivo(tipo=tipo, nombre=nombre, carpeta=carpeta)
    else:
        ctx.ask(
            f"¿En qué carpeta quieres crear el archivo {nombre}.{tipo}?",
            lambda r: ctx.sistema.crear_archivo(tipo=tipo, nombre=nombre, carpeta=r),
        )


# ── Crear carpeta ────────────────────────────────────────────────────────────
def _crear_carpeta(ctx, match):
    cmd_l = match.text
    for trigger in ("crea una carpeta ", "crea carpeta ", "nueva carpeta ", "crear carpeta "):
        if trigger in cmd_l:
            resto = cmd_l.split(trigger, 1)[-1].strip()
            break
    else:
        resto = cmd_l

    ruta_padre = None
    if " en " in resto:
        partes = resto.rsplit(" en ", 1)
        resto, ruta_padre = partes[0].strip(), partes[1].strip()

    nombre = resto
    if ruta_padre:
        ctx.sistema.crear_carpeta(nombre=nombre, ruta_padre=ruta_padre)
    else:
        ctx.ask(
            f"¿En qué carpeta quieres crear '{nombre}'?",
            lambda r: ctx.sistema.crear_carpeta(nombre=nombre, ruta_padre=r),
        )


# ── Abrir carpeta ────────────────────────────────────────────────────────────
def _abrir_carpeta(ctx, match):
    cmd_l = match.text
    for atajo, clave in _ATAJOS_CARPETA.items():
        if atajo in cmd_l:
            ctx.sistema.abrir_carpeta_conocida(clave)
            return
    for trigger in ("abre carpeta ", "abrir carpeta ", "abre la carpeta "):
        if trigger in cmd_l:
            nombre = cmd_l.split(trigger, 1)[-1].strip()
            ctx.sistema.abrir_carpeta_conocida(nombre)
            return
    ctx.say("¿Qué carpeta quieres que abra?")


# ── Buscar (web o carpeta) ─────────────────────────────────────────────────────
def _buscar(ctx, match):
    cmd_l = match.text
    resto = cmd_l
    for trigger in ("buscar información sobre ", "busca información sobre ",
                    "buscar información de ", "busca información de ",
                    "busca ", "buscar ", "encuentra "):
        if trigger in cmd_l:
            resto = cmd_l.split(trigger, 1)[-1].strip()
            break

    if not resto:
        ctx.say("¿Qué quieres que busque?")
        return

    # Caso 1: búsqueda web explícita
    for kw in _KEYWORDS_WEB:
        if resto.endswith(kw) or f" {kw} " in resto:
            consulta = resto
            for k in _KEYWORDS_WEB:
                consulta = consulta.replace(k, "").strip()
            consulta = consulta.strip(" ,.")
            if consulta:
                ctx.internet.buscar_google(consulta)
            else:
                ctx.say("¿Qué quieres buscar en internet?")
            return

    # Caso 2: "en la carpeta X"
    if "en la carpeta " in resto:
        partes = resto.split("en la carpeta ", 1)
        termino = partes[0].strip().strip(" ,.")
        nombre_carpeta = partes[1].strip()
        if termino:
            ctx.sistema.buscar_en_carpeta(termino, nombre_carpeta)
        else:
            ctx.say("¿Qué quieres buscar?")
        return

    # Caso 3: "en [carpeta conocida]"
    if " en " in resto:
        partes = resto.rsplit(" en ", 1)
        termino, destino = partes[0].strip(), partes[1].strip()
        if destino in _ALIAS_CARPETA or ctx.sistema.es_carpeta_conocida(destino):
            ctx.sistema.buscar_en_carpeta(termino, destino)
            return
        ctx.internet.buscar_google(resto)
        return

    # Caso 4: sin destino → Google
    ctx.internet.buscar_google(resto)


# ── Buscar / abrir archivos en la computadora ─────────────────────────────────
# "busca mi curp en mi computadora", "busca curp en el buscador de windows",
# "dónde está mi curp", "busca el archivo del reporte" → búsqueda de Windows.
_LUGAR_PC = (r"(?:(?:mi|la|el|esta|este)\s+)?(?:computadora|compu|pc|equipo|laptop|"
             r"m[aá]quina|ordenador|disco)"
             r"|mis\s+archivos|(?:el\s+)?buscador\s+de\s+windows|windows")
_RE_BUSCAR_PC = re.compile(
    r"^(?:busca|buscar|encuentra|localiza)\s+(?P<q>.+?)\s+(?:en|dentro\s+de)\s+"
    rf"(?:{_LUGAR_PC})$"
    r"|^(?:busca|buscar|encuentra|localiza)\s+(?:el|mi|los|mis)\s+"
    r"(?:archivos?|documentos?)\s+(?:de\s+(?:la\s+|el\s+|mi\s+)?|del\s+|llamad[oa]s?\s+)?(?P<q2>.+)$"
    r"|^d[oó]nde\s+(?:est[aá]n?|tengo|guard[eé]|qued[oó])\s+(?P<q3>.+)$"
)
# "abre el archivo X", "abre mi documento de X", "abre el pdf del reporte"
_RE_ABRIR_ARCHIVO = re.compile(
    r"^(?:abre|abrir)\s+(?:el|mi|la|los|mis|un|una)\s+"
    r"(?:archivo|documento|pdf|foto|imagen|excel|word|presentaci[oó]n)s?\s+"
    r"(?:de\s+(?:la\s+|el\s+|mi\s+)?|del\s+|llamad[oa]\s+|que\s+se\s+llama\s+)?(?P<q>.+)$"
)


def _match_buscar_pc(cmd: str):
    m = _RE_BUSCAR_PC.match(cmd)
    if not m:
        return None
    q = m.group("q") or m.group("q2") or m.group("q3") or ""
    return {"q": q.strip()} if q.strip() else None


def _match_abrir_archivo(cmd: str):
    m = _RE_ABRIR_ARCHIVO.match(cmd)
    return {"q": m.group("q").strip()} if m else None


def _carpetas_proyectos(ctx) -> list[str]:
    from services.proyectos import ProjectLocator
    return ProjectLocator(ctx.config).carpetas_raiz()


def buscar_en_pc(ctx, consulta: str) -> None:
    """Abre la búsqueda de Windows (Explorador) con `consulta`."""
    from services import launcher
    from services.file_search import limpiar_consulta
    termino = limpiar_consulta(consulta) or consulta
    if launcher.buscar_en_windows(termino):
        ctx.say(f"Buscando {termino} en tu computadora.")
        ctx.registrar_actividad(f"Buscó en la PC: {termino}")
    else:
        ctx.say("No pude abrir la búsqueda de Windows.")


def abrir_archivo_por_nombre(ctx, consulta: str, avisar_si_no: bool = True) -> bool:
    """
    Busca un archivo por nombre en tus carpetas y lo abre. Un resultado → lo
    abre; varios → te muestra la búsqueda de Windows; ninguno → False.
    """
    from services import launcher
    from services.file_search import buscar_archivos, limpiar_consulta, lugar_hablado
    termino = limpiar_consulta(consulta) or consulta
    encontrados = buscar_archivos(termino, excluir=_carpetas_proyectos(ctx))
    if len(encontrados) == 1:
        ruta = encontrados[0]
        if launcher.abrir_en_explorador(ruta):
            ctx.say(f"Abriendo {os.path.basename(ruta)}, de {lugar_hablado(ruta)}.")
            ctx.registrar_actividad(f"Abrió archivo: {ruta}")
            return True
    if len(encontrados) > 1:
        launcher.buscar_en_windows(termino)
        ctx.say(f"Encontré {len(encontrados)} archivos con {termino}. Te los muestro.")
        return True
    if avisar_si_no:
        ctx.say(f"No encontré ningún archivo con {termino}. Te abro la búsqueda de Windows.")
        launcher.buscar_en_windows(termino)
        return True
    return False


def _buscar_pc(ctx, m):
    buscar_en_pc(ctx, m.slot("q", ""))


def _abrir_archivo(ctx, m):
    abrir_archivo_por_nombre(ctx, m.slot("q", ""))


class FilesSkill(Skill):
    name = "files"
    category = "archivos"

    def intents(self, ctx):
        return [
            IntentSpec(
                name="files.crear_archivo", priority=220,
                matcher=contains_any(("crea archivo", "crea un archivo",
                                      "nuevo archivo", "crear archivo")),
                handler=_crear_archivo,
                description="Crea un archivo (python, txt, ...) en una carpeta",
                aliases=("crea archivo python hola en documentos",),
                examples=("crea archivo python hola en documentos",),
            ),
            IntentSpec(
                name="files.crear_carpeta", priority=230,
                matcher=contains_any(("crea carpeta", "crea una carpeta",
                                      "nueva carpeta", "crear carpeta")),
                handler=_crear_carpeta,
                description="Crea una carpeta nueva donde indiques",
                aliases=("crea carpeta proyectos en escritorio",),
                examples=("crea carpeta proyectos en escritorio",),
            ),
            IntentSpec(
                name="files.abrir_carpeta", priority=240,
                matcher=contains_any(("abre carpeta", "abrir carpeta", "abre la carpeta",
                                      "abre mis documentos", "abre documentos", "abre descargas",
                                      "abre el escritorio", "abre escritorio",
                                      "abre imágenes", "abre imagenes")),
                handler=_abrir_carpeta,
                description="Abre una carpeta conocida en el explorador",
                aliases=("abre documentos", "abre carpeta proyectos"),
                examples=("abre documentos", "abre carpeta proyectos"),
            ),
            # 236/245: antes de files.abrir_carpeta (240), files.buscar (250) y
            # apps.abrir (270). Anclados al texto completo → precedencia segura.
            IntentSpec(
                name="files.abrir_archivo", priority=236,
                matcher=_match_abrir_archivo,
                handler=_abrir_archivo,
                description="Busca un archivo por nombre en tus carpetas y lo abre",
                aliases=("abre el archivo del reporte",),
                examples=("abre el archivo del reporte", "abre mi documento de la curp"),
            ),
            IntentSpec(
                name="files.buscar_pc", priority=245,
                matcher=_match_buscar_pc,
                handler=_buscar_pc,
                description="Busca un archivo en tu computadora con el buscador de Windows",
                aliases=("busca mi curp en mi computadora",),
                examples=("busca mi curp en mi computadora", "dónde está mi curp",
                          "busca el archivo del reporte"),
            ),
            IntentSpec(
                name="files.buscar", priority=250,
                # "busca X en youtube" se cede a internet.youtube (420).
                matcher=without(
                    contains_any(("busca ", "buscar ", "encuentra ",
                                  "buscar información ", "busca información ")),
                    ("en youtube",)),
                handler=_buscar,
                description="Busca en Google o dentro de una carpeta local",
                aliases=("busca gatos en internet",),
                examples=("busca gatos en internet", "busca informe en documentos"),
            ),
        ]
