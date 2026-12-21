#!/usr/bin/env python3
"""
avisos.py — Órdenes de voz del monitor (services/monitor.py).

    "avísame cuando termine"           → el programa más reciente de la terminal
    "avísame cuando termine flutter"   → uno concreto
    "qué avisos tienes"                → lo guardado y lo que está vigilando
    "apaga los avisos" / "activa los avisos"
"""

from __future__ import annotations

import re

from core.intent import IntentSpec
from core.matchers import any_of, contains_any, regex
from core.skill import Skill

_FIN = r"(?:termin|acab|finali[cz])\w*"
_RX_AVISAME = any_of(
    regex(rf"^av[ií]same\s+(?:cuando|en\s+cuanto)\s+(?:se\s+|ya\s+)?{_FIN}(?:\s+(?P<que>.+))?$"),
    regex(rf"^av[ií]same\s+(?:cuando|en\s+cuanto)\s+(?P<que>.+?)\s+(?:se\s+|ya\s+)?{_FIN}$"),
)
_RE_ARTICULO = re.compile(r"^(?:de\s+|el\s+|la\s+|los\s+|las\s+|mi\s+|ese\s+|esa\s+|este\s+|esta\s+)+")
# No nombran un programa: "el build", "de compilar" → el más reciente.
_GENERICOS = frozenset("""
    build comando proceso programa script tarea terminal compilar compilación
    compilacion instalar instalación instalacion eso esto ejecutarse correr
    pruebas tests test prueba
""".split())


def _vigilar(ctx, m):
    que = _RE_ARTICULO.sub("", (m.slot("que") or "").strip())
    if que.startswith("descarga"):
        ctx.say("De las descargas te aviso siempre que terminan." if ctx.monitor.activo
                else "Tengo los avisos apagados. Di: activa los avisos.")
        return
    if que in _GENERICOS:
        que = ""
    nombre = ctx.monitor.vigilar(que)
    if nombre:
        ctx.say(f"Va, te aviso cuando termine {nombre}.")
    elif que:
        ctx.say(f"No veo ningún programa llamado {que} en marcha.")
    else:
        ctx.say("No veo ningún comando en marcha en la terminal.")


def _estado(ctx, m):
    mon = ctx.monitor
    dijo = mon.entregar(forzar=True)
    vigilando = mon.vigilando()
    if vigilando:
        ctx.say(f"Estoy esperando a que termine {' y '.join(vigilando)}.")
    elif not dijo:
        ctx.say("No hay avisos nuevos." if mon.activo
                else "No hay avisos nuevos, y los tengo apagados.")


def _encender(ctx, m):
    ctx.monitor.activar(True)
    ctx.say("Avisos activados: descargas terminadas y disco casi lleno.")


def _apagar(ctx, m):
    ctx.monitor.activar(False)
    ctx.say("Avisos apagados. Los recordatorios y las alarmas siguen.")


def _olvidar(ctx, m):
    ctx.say("Va, ya no te aviso." if ctx.monitor.dejar_de_vigilar()
            else "No estaba esperando a ningún programa.")


class AvisosSkill(Skill):
    name = "avisos"
    category = "sistema"

    def intents(self, ctx):
        return [
            IntentSpec(
                name="avisos.vigilar", priority=20, matcher=_RX_AVISAME, handler=_vigilar,
                description="Avisa cuando termina un programa o un comando de la terminal",
                aliases=("avísame cuando termine",),
                examples=("avísame cuando termine el build", "avísame cuando termine flutter"),
            ),
            IntentSpec(
                name="avisos.olvidar", priority=21,
                matcher=contains_any(("ya no me avises", "no me avises cuando")),
                handler=_olvidar,
                description="Deja de esperar a que termine un programa",
                aliases=("ya no me avises",),
                examples=("ya no me avises",),
            ),
            IntentSpec(
                name="avisos.apagar", priority=22,
                matcher=contains_any(("apaga los avisos", "desactiva los avisos",
                                      "quita los avisos")),
                handler=_apagar,
                description="Apaga los avisos automáticos (descargas y disco)",
                aliases=("apaga los avisos", "desactiva los avisos"),
                examples=("apaga los avisos",),
            ),
            IntentSpec(
                name="avisos.encender", priority=23,
                matcher=contains_any(("activa los avisos", "enciende los avisos",
                                      "prende los avisos")),
                handler=_encender,
                description="Activa los avisos automáticos (descargas y disco)",
                aliases=("activa los avisos", "enciende los avisos"),
                examples=("activa los avisos",),
            ),
            IntentSpec(
                name="avisos.estado", priority=24,
                matcher=contains_any(("qué avisos", "que avisos", "hay avisos",
                                      "tienes avisos", "qué estás vigilando",
                                      "que estas vigilando")),
                handler=_estado,
                description="Dice los avisos guardados y lo que está vigilando",
                aliases=("qué avisos tienes", "hay avisos"),
                examples=("qué avisos tienes",),
            ),
        ]
