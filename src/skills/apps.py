#!/usr/bin/env python3
"""
apps.py — Abrir aplicaciones / sitios web y cerrar todo.

Delega en `mod_sistema` (SystemTools). El mapa de URLs (`WEB_MAP`) sigue siendo
la única fuente de verdad en `mod_sistema`, evitando la duplicación que existía
cuando Lia.py mantenía su propia copia.
"""

from __future__ import annotations

import logging
import re
import webbrowser

from core.intent import IntentSpec
from core.matchers import after_trigger, any_of, contains_any, equals_any, without
from core.respuestas import es_afirmativo
from core.skill import Skill

logger = logging.getLogger("lia.skill.apps")

_SUFIJOS_NAVEGADOR = (
    " en google", " en internet", " en el navegador", " en chrome",
    " en firefox", " en edge", " en opera", " en el explorador",
    " en brave", " en el browser",
)

# Extrae el nombre real de app de frases naturales como:
# "la pestaña de edge", "la app de spotify", "el navegador edge", "el discord"
_RE_NOISE_PREFIX = re.compile(
    r'^(?:(?:la|el|las|los|un|una)\s+)'
    r'(?:pestaña|ventana|pantalla|app|aplicaci[oó]n|aplicacion|programa|navegador|proceso)\s+'
    r'(?:\w+\s+)*'   # palabras extra: "inicio", "principal", etc.
    r'(?:de\s+)?'    # "de" opcional
    r'(.+)$',
    re.IGNORECASE,
)
# "pon X" / "ponme X". "pon el modo avión" no es una canción.
_RE_PON_CANCION = re.compile(r"^pon(?:me)?\s+(?!(?:el\s+)?modo\b)(?P<query>.+)$")
_RE_ARTICLE = re.compile(r'^(?:el|la|los|las|un|una)\s+(.+)$', re.IGNORECASE)


def _limpiar_nombre_app(texto: str) -> str:
    """
    Extrae el nombre real de la app desde frases naturales:
      "la pestaña de edge"       → "edge"
      "la pestaña inicio de edge"→ "edge"
      "el navegador edge"        → "edge"
      "la app de spotify"        → "spotify"
      "el discord"               → "discord"
      "spotify"                  → "spotify"  (sin cambio)
    """
    texto = texto.strip()
    if not texto:
        return texto
    m = _RE_NOISE_PREFIX.match(texto)
    if m:
        return m.group(1).strip()
    m = _RE_ARTICLE.match(texto)
    if m:
        return m.group(1).strip()
    return texto


def _abrir(ctx, match):
    app = _limpiar_nombre_app(match.slot("resto", ""))

    abrir_en_web = False
    for sufijo in _SUFIJOS_NAVEGADOR:
        if app.endswith(sufijo):
            app = app[: -len(sufijo)].strip()
            abrir_en_web = True
            break

    if not app:
        ctx.ask("¿Qué quieres que abra?",
                lambda r: ctx.sistema.open_application(r))
        return

    web_map = ctx.sistema.WEB_MAP
    if app in web_map:
        webbrowser.open(web_map[app])
        ctx.say(f"Abriendo {app}.")
        ctx.registrar_actividad(f"Abrió web {app}")
        return

    if abrir_en_web:
        nombre_url = app.replace(" ", "")
        webbrowser.open(f"https://www.{nombre_url}.com")
        ctx.say(f"Abriendo {app} en el navegador.")
        ctx.registrar_actividad(f"Abrió web {app}")
        return

    cancion = _RE_PON_CANCION.match(match.text)
    if cancion:
        # "pon 505 de arctic monkeys": si no es una app, es una canción.
        ctx.sistema.open_application(
            app, al_no_encontrar=lambda _: _cancion_en_spotify(ctx, cancion["query"]))
        return

    ctx.sistema.open_application(app, al_no_encontrar=lambda n: _proyecto_o_archivo(ctx, n))


def _cancion_en_spotify(ctx, texto: str) -> bool:
    from plugins.musica.spotify import poner_en_spotify
    poner_en_spotify(ctx, texto)
    return True


def _proyecto_o_archivo(ctx, nombre: str) -> bool:
    """
    "abre vexa" / "abre mi curp": no es una app ni una web → ¿es uno de tus
    proyectos? ¿un archivo? Solo se llega aquí si todo lo demás falló.
    """
    from services.proyectos import ProjectLocator
    if ProjectLocator(ctx.config).resolver(nombre).ruta:
        ctx.contexto.abrir_proyecto(nombre)
        return True
    from skills.files import abrir_archivo_por_nombre, buscar_en_pc
    if abrir_archivo_por_nombre(ctx, nombre, avisar_si_no=False):
        return True
    if nombre.strip().lower().startswith(("mi ", "mis ")):
        # "abre mi curp": casi seguro es un archivo personal, no una app.
        from services.file_search import limpiar_consulta
        termino = limpiar_consulta(nombre)

        def _resp(r: str) -> None:
            if es_afirmativo(r, extra=("busca", "buscalo", "buscala")):
                buscar_en_pc(ctx, termino)
            else:
                ctx.say("Va, no lo busco.")

        ctx.ask(f"No encontré {termino} en tus carpetas. ¿Lo busco en toda tu computadora?", _resp)
        return True
    return False


def _nombres_conocidos() -> frozenset:
    from mod_sistema import SystemTools
    nombres = set(SystemTools.APP_MAP) | set(SystemTools.WEB_MAP)
    return frozenset(n for n in nombres if len(n) >= 3)  # "x" sola abriría Twitter


_NOMBRES_APP = None


def _match_nombre_app(cmd: str):
    global _NOMBRES_APP
    if _NOMBRES_APP is None:
        _NOMBRES_APP = _nombres_conocidos()
    texto = cmd.strip()
    return {"resto": texto} if texto in _NOMBRES_APP else None


def _abrir_por_nombre(ctx, match):
    _abrir(ctx, match)


def _cerrar_app(ctx, match):
    nombre = _limpiar_nombre_app(match.slot("resto", ""))
    if not nombre:
        ctx.ask("¿Qué quieres que cierre?",
                lambda r: ctx.sistema.cerrar_app(r))
        return
    ctx.sistema.cerrar_app(nombre)


def _cerrar_todo(ctx, match):
    # Sin confirmación (decisión del usuario, 2026-11): solo cierra una lista
    # fija de apps de usuario (mod_sistema.cerrar_todo), nunca a Lia ni a
    # Windows. La confirmación queda para lo que apaga la PC o borra datos.
    ctx.sistema.cerrar_todo()


class AppsSkill(Skill):
    name = "apps"
    category = "aplicaciones"

    def intents(self, ctx):
        return [
            IntentSpec(
                name="apps.abrir", priority=270,
                # " en youtube" se cede a internet.youtube (420): "pon lofi en
                # youtube" es una búsqueda, no abrir una app llamada "lofi…".
                matcher=any_of(
                    without(
                        after_trigger(("abre ", "abrir ", "lanza ", "lanzar ",
                                       "inicia ", "arranca ", "arrancar ",
                                       "pon ", "ponme ")),
                        (" en youtube",)),
                    # "abre" a secas (3 veces en el log de no reconocidos) →
                    # el handler pregunta qué abrir.
                    equals_any(("abre", "abrir", "ábreme", "abreme", "lanza"))),
                handler=_abrir,
                description="Abre una aplicación o sitio web",
                aliases=("abre spotify",),
                examples=("abre spotify", "abre youtube", "abre chrome",
                          "lanza discord", "inicia teams",
                          "abre amazon en internet"),
            ),
            # "cierra/mata/termina X" — excluye "todo" para no chocar con apps.cerrar_todo
            IntentSpec(
                name="apps.cerrar_app", priority=275,
                matcher=without(
                    after_trigger(("cierra ", "cerrar ", "mata ", "termina ",
                                   "terminar ", "kill "), slot="resto"),
                    ("todo", "eso"),
                ),
                handler=_cerrar_app,
                description="Cierra una aplicación por su nombre",
                aliases=("cierra spotify",),
                examples=("cierra spotify", "cierra chrome", "cerrar discord",
                          "cierra el vscode", "mata edge",
                          "cierra la pestaña de edge"),
            ),
            IntentSpec(
                name="apps.cerrar_todo", priority=280,
                matcher=contains_any(("cierra todo", "cerrar todo", "ciérralo todo")),
                handler=_cerrar_todo,
                description="Cierra navegadores y apps abiertas (Spotify, Discord, VS Code…)",
                aliases=("cierra todo",),
                examples=("cierra todo",),
            ),
            # "Lia, spotify" / "Lia, whatsapp": el nombre de una app o web
            # conocida, sola, se interpreta como "abre X". Prioridad 990: solo
            # atrapa lo que ningún otro comando reconoció.
            IntentSpec(
                name="apps.abrir_por_nombre", priority=990,
                matcher=_match_nombre_app,
                handler=_abrir_por_nombre,
                description="Decir solo el nombre de una app la abre",
                aliases=("spotify",),
                examples=("spotify", "whatsapp", "discord"),
            ),
        ]
