#!/usr/bin/env python3
"""
habitos.py — "Lo de siempre": usa lo que Lia aprendió de tus hábitos
(services/habitos.py).

  "lo de siempre" / "abre lo de siempre"  → abre lo que sueles abrir a esta hora
  "qué hago normalmente a esta hora"      → te lo dice sin abrir nada

Oferta proactiva: cuando abres una app que es parte de un hábito, a los pocos
segundos Lia pregunta "¿Abro también X, como siempre?". Una vez al día, y nunca
a mitad de un comando compuesto (si llega otro comando antes, se cancela).
"""

from __future__ import annotations

import datetime as dt
import logging
import threading

from core.event_bus import Event
from core.intent import IntentSpec
from core.matchers import contains_any
from core.skill import Skill

logger = logging.getLogger("lia.skill.habitos")

_ESPERA_OFERTA_S = 3.0
_AFIRMATIVO = ("sí", "si", "claro", "dale", "ok", "okay", "ábrelos", "abrelos", "ábrelo",
               "abrelo", "por favor", "va")


def _lista_hablada(nombres: list[str]) -> str:
    return nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1]


def _ejecutar(ctx, comandos: list[str]) -> None:
    kernel = getattr(ctx, "kernel", None)
    for c in comandos:
        if kernel is not None:
            kernel.handle_text(c)


def _lo_de_siempre(ctx, m):
    hab = ctx.service("habitos")
    sugeridos = hab.sugerencias() if hab else []
    if not sugeridos:
        ctx.say("Todavía no tengo un hábito claro para esta hora. "
                "Cuando abras lo mismo varios días, lo aprenderé.")
        return
    ctx.say(f"Abriendo lo de siempre: {_lista_hablada([hab.nombre(c) for c in sugeridos])}.")
    _ejecutar(ctx, sugeridos)


def _que_hago(ctx, m):
    hab = ctx.service("habitos")
    sugeridos = hab.sugerencias() if hab else []
    if not sugeridos:
        ctx.say("A esta hora no tienes un hábito marcado, o ya abriste lo de siempre hoy.")
        return
    ctx.say(f"A esta hora sueles abrir {_lista_hablada([hab.nombre(c) for c in sugeridos])}.")


class HabitosSkill(Skill):
    name = "habitos"
    category = "contexto"

    def on_load(self, ctx) -> None:
        self._ctx = ctx
        self._timer: threading.Timer | None = None
        self._ofrecido_hoy: set[tuple[str, str]] = set()  # (fecha, comando)
        ctx.bus.subscribe(Event.COMMAND_EXECUTED, self._on_executed)

    # ── Oferta proactiva ──────────────────────────────────────────────────
    def _on_executed(self, payload) -> None:
        if self._timer is not None:  # llegó otro comando: no interrumpir la cadena
            self._timer.cancel()
            self._timer = None
        if (payload or {}).get("name") in ("apps.abrir", "apps.abrir_por_nombre"):
            self._timer = threading.Timer(_ESPERA_OFERTA_S, self._ofrecer)
            self._timer.daemon = True
            self._timer.start()

    def _ofrecer(self) -> None:
        self._timer = None
        ctx = self._ctx
        hab = ctx.service("habitos")
        if hab is None or ctx.has_pending():
            return
        hoy = dt.date.today().isoformat()
        sugeridos = [c for c in hab.sugerencias() if (hoy, c) not in self._ofrecido_hoy]
        if not sugeridos:
            return
        for c in sugeridos:
            self._ofrecido_hoy.add((hoy, c))

        def _resp(r: str) -> None:
            if any(w in r.lower() for w in _AFIRMATIVO):
                _ejecutar(ctx, sugeridos)
            else:
                ctx.say("Va.")

        nombres = _lista_hablada([hab.nombre(c) for c in sugeridos])
        ctx.ask(f"¿Abro también {nombres}, como siempre?", _resp)

    def intents(self, ctx):
        return [
            IntentSpec(
                name="habitos.lo_de_siempre", priority=145,
                matcher=contains_any(("lo de siempre", "lo de todos los días",
                                      "lo de todos los dias", "lo de cada día")),
                handler=_lo_de_siempre,
                description="Abre lo que sueles abrir a esta hora (aprendido de tus hábitos)",
                aliases=("lo de siempre",),
                examples=("lo de siempre", "abre lo de siempre"),
            ),
            IntentSpec(
                name="habitos.que_hago", priority=146,
                matcher=contains_any(("qué hago normalmente", "que hago normalmente",
                                      "qué suelo abrir", "que suelo abrir",
                                      "qué abro normalmente", "que abro normalmente")),
                handler=_que_hago,
                description="Dice qué sueles abrir a esta hora",
                aliases=("qué suelo abrir",),
                examples=("qué hago normalmente a esta hora",),
            ),
        ]
