#!/usr/bin/env python3
"""
router.py — IntentRouter (sustituye el `if/elif` de 620 líneas).

Las skills registran `IntentSpec`s. El router los evalúa **en orden de
prioridad ascendente** y despacha el primero que coincide. Esto reproduce con
exactitud la semántica del antiguo parser (donde el orden importaba y había
guardas para resolver colisiones) pero ahora es modular y extensible (OCP):
agregar una intención no requiere tocar este archivo.

Flujo de `handle_text`:
    1. Las intenciones `global_override=True` (kill switches como "aborta") se
       evalúan primero, sin importar el estado de la conversación.
    2. Si hay una acción pendiente (Lia esperaba un dato), la respuesta la completa.
    3. Se busca la intención de mayor prioridad que coincida y se despacha.
    4. Si nada coincide y hay un `IntentResolver` (IA) configurado, se delega.
    5. Si todo falla, fallback de "no entendí".

El resolutor por IA (Fase 6) es opcional e inyectable; hoy queda en None.
"""

from __future__ import annotations

import logging
from typing import Optional, Protocol

from core.compound import CompoundPlanner, esperar_ventana
from core.event_bus import Event
from core.intent import IntentMatch, IntentSpec
from core.normalizer import normalize

logger = logging.getLogger("lia.router")


class IntentResolver(Protocol):
    """Contrato para un resolutor de intenciones por IA (Fase 6, futuro)."""

    def resolve(self, text: str, specs: list[IntentSpec]) -> Optional[IntentMatch]:
        ...


class IntentRouter:
    def __init__(self, ctx, ai_resolver: Optional[IntentResolver] = None) -> None:
        self.ctx = ctx
        self._specs: list[IntentSpec] = []
        self._sorted = True
        self.ai_resolver = ai_resolver
        # Callback opcional de fallback cuando nada coincide (lo pone el kernel).
        self.on_unhandled = None
        self._compuestos = CompoundPlanner(
            match=self.match,
            normalize=lambda t: normalize(t, self.ctx.config),
        )
        # Sube con cada kill switch ("aborta"): un comando compuesto en curso
        # en otro hilo lo ve y no ejecuta sus pasos restantes.
        self._cortes = 0

    # ── Registro ───────────────────────────────────────────────────────────
    def register(self, spec: IntentSpec) -> None:
        self._specs.append(spec)
        self._sorted = False

    def register_many(self, specs) -> None:
        for s in specs:
            self.register(s)

    @property
    def specs(self) -> list[IntentSpec]:
        if not self._sorted:
            self._specs.sort(key=lambda s: s.priority)
            self._sorted = True
        return self._specs

    @property
    def _global_specs(self) -> list[IntentSpec]:
        return [s for s in self.specs if s.global_override]

    def es_global(self, raw: str) -> bool:
        """True si `raw` es un kill switch ("aborta"): el kernel lo atiende al
        instante, sin esperar a que termine el comando en curso."""
        globales = self._global_specs
        return bool(globales and raw and raw.strip()
                    and self.match(normalize(raw, self.ctx.config), specs=globales) is not None)

    def reconoce(self, raw: str) -> bool:
        """True si alguna intención atendería `raw` (no ejecuta nada)."""
        return self.match(normalize(raw, self.ctx.config)) is not None

    # ── Matching ─────────────────────────────────────────────────────────────
    def match(self, cmd_lower: str, specs: Optional[list[IntentSpec]] = None) -> Optional[IntentMatch]:
        """Devuelve la primera intención (por prioridad) que coincide, o None."""
        for spec in (specs if specs is not None else self.specs):
            try:
                slots = spec.matcher(cmd_lower)
            except Exception as ex:
                logger.warning("Matcher de '%s' falló: %s", spec.name, ex)
                continue
            if slots is not None:
                return IntentMatch(spec=spec, text=cmd_lower, slots=slots)
        return None

    def _dispatch(self, ctx, match: IntentMatch) -> None:
        """Ejecuta el handler de una intención ya resuelta y publica los eventos."""
        cmd_l = match.text
        ctx.bus.publish(Event.INTENT, {"name": match.name, "text": cmd_l})
        try:
            match.spec.handler(ctx, match)
        except Exception as ex:
            logger.error("Handler de '%s' falló: %s", match.name, ex, exc_info=True)
            ctx.bus.publish(Event.COMMAND_FAILED,
                            {"name": match.name, "text": cmd_l, "error": str(ex)})
            ctx.say(ctx.persona.error_generico("completar esa acción"))
        else:
            ctx.bus.publish(Event.COMMAND_EXECUTED,
                            {"name": match.name, "text": cmd_l,
                             "skill": match.spec.skill,
                             "category": match.spec.category})

    # ── Comandos compuestos ───────────────────────────────────────────────
    def _plan_compuesto(self, cmd_l: str):
        """Lista de Pasos si `cmd_l` es una doble instrucción; si no, None."""
        return self._compuestos.plan(cmd_l)

    def _ejecutar_compuesto(self, ctx, pasos, original: str = "") -> None:
        logger.info("Comando compuesto: %s", " | ".join(p.texto for p in pasos))
        cortes = self._cortes
        for i, paso in enumerate(pasos):
            if self._cortes != cortes:
                logger.info("Compuesto cancelado por 'aborta' antes de '%s'.", paso.texto)
                break
            if paso.match is None:
                self._avisar_no_entendido(ctx, paso.texto)
                continue
            paso.match.original = original
            self._dispatch(ctx, paso.match)
            ultimo = i == len(pasos) - 1
            if ultimo:
                break
            if ctx.has_pending():
                # El paso hizo una pregunta: la respuesta del usuario manda.
                logger.info("Compuesto detenido: '%s' dejó una pregunta pendiente.",
                            paso.texto)
                break
            if paso.esperar_app:
                esperar_ventana(ctx, paso.esperar_app,
                                cancelado=lambda: self._cortes != cortes)

    @staticmethod
    def _avisar_no_entendido(ctx, texto: str) -> None:
        """La app se abrió, pero el resto de la frase no es un comando."""
        try:
            ctx.service("unrecognized").record(texto)  # "qué no entendiste"
        except Exception as ex:
            logger.debug("No se pudo registrar '%s': %s", texto, ex)
        ctx.say(f"Lo otro no lo sé hacer: {texto}.")

    # ── Despacho ───────────────────────────────────────────────────────────
    def handle_text(self, raw: str) -> bool:
        """
        Procesa un comando ya limpio (sin palabra de activación).
        Devuelve True si algo lo atendió.
        """
        if not raw or not raw.strip():
            return False

        ctx = self.ctx

        # Normalización: correcciones fonéticas STT + aliases del usuario.
        # Se aplica antes de TODO el ruteo para que kill-switches, pending y
        # matchers reciban siempre texto limpio y canónico.
        cmd_l = normalize(raw, ctx.config)

        # 1) Kill switches globales (p.ej. "aborta"): se evalúan SIEMPRE primero,
        # incluso con una acción pendiente, porque el usuario debe poder
        # interrumpir a Lia sin importar en qué estado de la conversación esté.
        if self._global_specs:
            global_match = self.match(cmd_l, specs=self._global_specs)
            if global_match is not None:
                self._cortes += 1
                self._dispatch(ctx, global_match)
                return True

        # 2) Acción pendiente: la respuesta del usuario la completa.
        # Se pasa el texto normalizado (no raw) para que correcciones fonéticas
        # también apliquen en respuestas de seguimiento.
        if ctx.has_pending():
            # El dictado (literal) sí necesita la frase exacta.
            ctx.resolve_pending(raw if ctx.pendiente_literal() else cmd_l)
            return True

        # 3a) Comandos compuestos: "abre spotify y reproduce X", "abre google
        # y busca Y". Ver core/compound.py (corte solo ante un verbo de orden,
        # contexto de app, espera a la ventana). Si no aplica, sigue 3b.
        pasos = self._plan_compuesto(cmd_l)
        if pasos:
            self._ejecutar_compuesto(ctx, pasos, raw)
            return True

        # 3b) Intención determinista única.
        match = self.match(cmd_l)
        if match is not None:
            match.original = raw
            self._dispatch(ctx, match)
            return True

        # 4) Resolutor por IA (futuro; hoy None).
        if self.ai_resolver is not None:
            try:
                ai_match = self.ai_resolver.resolve(cmd_l, self.specs)
            except Exception as ex:
                logger.warning("Resolutor IA falló: %s", ex)
                ai_match = None
            if ai_match is not None:
                ai_match.spec.handler(ctx, ai_match)
                return True

        # 5) Fallback: no entendí.
        if self.on_unhandled is not None:
            self.on_unhandled(cmd_l)
        return False
