#!/usr/bin/env python3
"""
proyecto.py — Acceso rápido al proyecto ACTIVO (mod_contexto).

"abre mi proyecto" / "abre el proyecto actual"  → Explorador en su carpeta.
"abre mi proyecto en vs code"                   → VS Code.
"abre la carpeta del proyecto"                  → Explorador.

Prioridad 205: antes de ws.abrir_proyecto (210), que interpretaría
"abre el proyecto actual" como un proyecto literalmente llamado "actual".
El matcher está ANCLADO al texto completo: antes era una subcadena y
"abre mi proyecto vexa" abría el proyecto activo en vez de Vexa.
"""

from __future__ import annotations

import logging
import os

from core.intent import IntentSpec
from core.matchers import contains_any, regex
from core.skill import Skill
from services import launcher

logger = logging.getLogger("lia.plugin.proyecto")

_RE_PROYECTO_ACTUAL = (
    r"^(?:abre|abrir)\s+(?:el|mi)\s+proyecto(?:\s+actual)?"
    r"(?:\s+(?:en|con)\s+(?:el\s+)?(?P<editor>vs\s*code|vscode|visual(?:\s+studio)?(?:\s+code)?"
    r"|code|el\s+editor|el\s+visual))?$"
)


def _ruta_activa(ctx):
    activo = getattr(ctx.contexto, "proyecto_activo", None)
    if activo and activo.get("ruta") and os.path.isdir(activo["ruta"]):
        return activo
    return None


def _abrir_proyecto_actual(ctx, m):
    en_vscode = bool(m.slot("editor"))
    activo = _ruta_activa(ctx)
    if activo is None:
        ctx.ask("No hay proyecto activo. ¿Cuál quieres abrir?",
                lambda r: ctx.contexto.abrir_proyecto(r, en_vscode=en_vscode))
        return
    if en_vscode and launcher.abrir_en_vscode(activo["ruta"]):
        ctx.say(f"Abriendo {activo['nombre']} en VS Code.")
    elif launcher.abrir_en_explorador(activo["ruta"]):
        ctx.say(f"Abriendo la carpeta de {activo['nombre']}.")
    else:
        ctx.say("No pude abrir el proyecto.")
        return
    ctx.registrar_actividad(f"Abrió proyecto actual: {activo['nombre']}")


def _abrir_carpeta_proyecto(ctx, m):
    activo = _ruta_activa(ctx)
    if activo is None:
        ctx.ask("No hay proyecto activo. ¿Cuál proyecto busco?",
                lambda r: ctx.contexto.abrir_proyecto(r))
        return
    launcher.abrir_en_explorador(activo["ruta"])
    ctx.say(f"Abriendo la carpeta de {activo['nombre']}.")
    ctx.registrar_actividad(f"Abrió carpeta del proyecto {activo['nombre']}")


class ProyectoActualSkill(Skill):
    name = "proyecto_actual"
    category = "desarrollo"

    def intents(self, ctx):
        return [
            IntentSpec(
                name="dev.proyecto_actual", priority=205,
                matcher=regex(_RE_PROYECTO_ACTUAL),
                handler=_abrir_proyecto_actual,
                description="Abre el proyecto activo (añade 'en vs code' para el editor)",
                aliases=("abre mi proyecto actual",),
                examples=("abre mi proyecto actual", "abre mi proyecto en vs code"),
            ),
            IntentSpec(
                name="dev.carpeta_proyecto", priority=206,
                matcher=contains_any(("abre la carpeta del proyecto",
                                      "carpeta del proyecto",
                                      "abre el directorio del proyecto")),
                handler=_abrir_carpeta_proyecto,
                description="Abre la carpeta del proyecto activo en el explorador",
                aliases=("abre la carpeta del proyecto",),
                examples=("abre la carpeta del proyecto",),
            ),
        ]
