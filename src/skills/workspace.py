#!/usr/bin/env python3
"""
workspace.py — Contexto de trabajo: proyecto activo, ejecutar, abrir/cerrar lo
último, abortar. Delega en `mod_contexto` (ContextoConversacional).
"""

from __future__ import annotations

import re

from core.intent import IntentSpec
from core.matchers import any_of, contains_any, equals_any, without
from core.skill import Skill


def _ejecutar(ctx, m): ctx.contexto.ejecutar_ultimo()
def _que_hago(ctx, m): ctx.contexto.que_estoy_haciendo()
def _abrir_ultimo(ctx, m): ctx.contexto.abrir_ultimo()
def _cerrar_ultimo(ctx, m): ctx.contexto.cerrar_ultimo()
def _abortar(ctx, m): ctx.contexto.abortar()


# "abre proyecto X", "abre el/mi proyecto (de) X", "abre X proyecto"…,
# opcionalmente "… en vs code / en el editor / con visual studio code".
_RE_EDITOR = (r"(?:vs\s*code|vscode|visual(?:\s+studio)?(?:\s+code)?|code|el\s+editor|"
              r"el\s+visual)")
_RE_ABRIR_PROYECTO = re.compile(
    r"^(?:abre|abrir)\s+(?:el\s+|mi\s+|un\s+)?proyecto\s+(?:de\s+|del\s+|llamado\s+)?"
    r"(?P<nombre>.+?)"
    rf"(?:\s+(?:en|con)\s+(?:el\s+)?(?P<editor>{_RE_EDITOR}))?$"
)
_RE_SOLO_EDITOR = re.compile(rf"^(?:en|con)\s+(?:el\s+)?{_RE_EDITOR}$")


def _match_abrir_proyecto(cmd: str):
    m = _RE_ABRIR_PROYECTO.match(cmd)
    if not m or _RE_SOLO_EDITOR.match(m.group("nombre")):
        return None  # "abre el proyecto en vs code" (sin nombre) → proyecto activo
    return {"nombre": m.group("nombre").strip(), "editor": m.group("editor") or ""}


def _abrir_proyecto(ctx, m):
    nombre = m.slot("nombre", "").strip()
    en_vscode = bool(m.slot("editor"))
    if nombre:
        ctx.contexto.abrir_proyecto(nombre, en_vscode=en_vscode)
    else:
        ctx.ask("¿Cuál proyecto quieres abrir?",
                lambda r: ctx.contexto.abrir_proyecto(r, en_vscode=en_vscode))


def _listar_carpetas_proyectos(ctx, m):
    nombres = ctx.contexto.nombres_proyectos()
    if not nombres:
        ctx.say("No encontré tu carpeta de proyectos. Configúrala con proyectos_dir.")
        return
    ctx.say(f"Tienes {len(nombres)} proyectos: " + ", ".join(nombres) + ".")


class WorkspaceSkill(Skill):
    name = "workspace"
    category = "contexto"

    def intents(self, ctx):
        return [
            # "macro"/"alias" excluidos: "ejecuta macro X" debe llegar a
            # macros.ejecutar (390), no quedar capturado aquí por la subcadena
            # "ejecuta". Sin esta guarda la ejecución de macros era inalcanzable.
            IntentSpec(name="ws.ejecutar", priority=130,
                       matcher=without(
                           contains_any(("ejecuta", "ejecutar el proyecto",
                                         "corre el proyecto", "inicia el proyecto")),
                           ("macro", "alias")),
                       handler=_ejecutar,
                       description="Ejecuta el proyecto activo",
                       aliases=("ejecuta", "corre el proyecto"),
                       examples=("ejecuta", "corre el proyecto")),
            IntentSpec(name="ws.que_hago", priority=140,
                       matcher=contains_any(("qué estoy haciendo", "que estoy haciendo",
                                             "en qué proyecto estoy", "en que proyecto estoy",
                                             "qué tengo abierto", "que tengo abierto")),
                       handler=_que_hago,
                       description="Dice en qué proyecto estás trabajando",
                       aliases=("qué estoy haciendo",),
                       examples=("qué estoy haciendo",)),
            IntentSpec(name="ws.abrir_ultimo", priority=150,
                       matcher=contains_any(("abre lo último", "abre lo ultimo",
                                             "abre lo de antes", "vuelve a abrir")),
                       handler=_abrir_ultimo,
                       description="Reabre lo último que cerraste",
                       aliases=("abre lo último",),
                       examples=("abre lo último",)),
            IntentSpec(name="ws.cerrar_ultimo", priority=160,
                       matcher=any_of(
                           contains_any(("cierra lo último", "cierra lo ultimo", "cierra eso")),
                           equals_any(("ciérralo", "cierralo", "ciérrala", "cierrala",
                                       "ciérralos", "cierralos", "ciérralas", "cierralas"))),
                       handler=_cerrar_ultimo,
                       description="Cierra lo último que abriste",
                       aliases=("cierra lo último",),
                       examples=("cierra lo último",)),
            IntentSpec(name="ws.abortar", priority=170,
                       matcher=contains_any(("abortar", "aborta todo",
                                             "cierra todo lo que abriste")),
                       handler=_abortar,
                       description="Cierra todo lo que Lia abrió en esta sesión",
                       aliases=("abortar",),
                       examples=("abortar",)),
            # "alias"/"macro" excluidos: "crea alias X para abre el proyecto Y"
            # contiene "abre el proyecto", pero debe llegar a aliases.crear (360),
            # no abrir un proyecto literal. Misma idea para definiciones de macro.
            IntentSpec(name="ws.abrir_proyecto", priority=210,
                       matcher=without(_match_abrir_proyecto, ("alias", "macro")),
                       handler=_abrir_proyecto,
                       description="Abre un proyecto de tu carpeta de proyectos "
                                   "(añade 'en vs code' para abrirlo en el editor)",
                       aliases=("abre proyecto vexa", "abre el proyecto nodo en vs code"),
                       examples=("abre proyecto sistema rca",
                                 "abre el proyecto vexa en vs code")),
            IntentSpec(name="ws.listar_proyectos", priority=211,
                       matcher=contains_any(("qué proyectos tengo", "que proyectos tengo",
                                             "cuáles son mis proyectos", "cuales son mis proyectos",
                                             "mis carpetas de proyectos")),
                       handler=_listar_carpetas_proyectos,
                       description="Dice los proyectos de tu carpeta de proyectos",
                       aliases=("qué proyectos tengo",),
                       examples=("qué proyectos tengo",)),
        ]
