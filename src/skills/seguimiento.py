#!/usr/bin/env python3
"""
seguimiento.py — Seguimiento de conversación: órdenes que dependen de la
anterior, sin repetir todo.

  tras "sube el volumen"      → "más" / "un poco más" / "menos"
  tras "abre spotify"         → "y discord" / "también whatsapp" / "discord también"
  tras "cierra chrome"        → "y discord" (cierra Discord, no lo abre)
  tras "abre proyecto vexa"   → "y nodo" (abre el proyecto Nodo)
  "y <orden>"                 → "y sube el volumen" se entiende sin el "y"
  "ciérralo" / "ciérrala"     → cierra lo último que se abrió (ws.cerrar_ultimo)

Los matchers dependen de la ÚLTIMA orden ejecutada (se escucha
Event.COMMAND_EXECUTED): sin contexto no coinciden y la frase sigue su camino
normal. Por eso estos intents no declaran aliases (serían "muertos" para el
validador, que no tiene contexto).
"""

from __future__ import annotations

import re
import time

from core.compound import VERBOS_ORDEN
from core.event_bus import Event
from core.intent import IntentSpec
from core.skill import Skill

# Pasado este tiempo, "más" o "y X" ya no se atan a la orden anterior.
_CONTEXTO_MAX_S = 120.0

# Ajustes que "más"/"menos" repiten o invierten.
_AJUSTES = {
    "musica.subir_volumen": ("sube el volumen", "baja el volumen"),
    "musica.bajar_volumen": ("baja el volumen", "sube el volumen"),
    "sistema.brillo_subir": ("sube el brillo", "baja el brillo"),
    "sistema.brillo_bajar": ("baja el brillo", "sube el brillo"),
    "musica.siguiente": ("siguiente canción", "canción anterior"),
    "musica.anterior": ("canción anterior", "siguiente canción"),
}
_RE_MAS = re.compile(r"^(?:un\s+poco\s+|otro\s+poco\s+|todavía\s+|todavia\s+|aún\s+|aun\s+)?"
                     r"(?:más|mas)(?:\s+(?:todavía|todavia|fuerte|alto))?$|^otro\s+poco$|^más\s+más$")
_RE_MENOS = re.compile(r"^(?:un\s+poco\s+)?menos$|^(?:no\s+tanto|ya\s+no\s+tanto|te\s+pasaste)$")

# Plantilla por intención anterior para "y X" / "también X".
_PLANTILLA = {
    "apps.abrir": "abre {x}",
    "apps.abrir_por_nombre": "abre {x}",
    "apps.cerrar_app": "cierra {x}",
    "ws.abrir_proyecto": "abre proyecto {x}",
}
_RE_TAMBIEN = re.compile(r"^(?:y\s+(?:también\s+|tambien\s+)?(?P<a>.+?)(?:\s+también|\s+tambien)?"
                         r"|(?:también|tambien)\s+(?P<b>.+)"
                         r"|(?P<c>.+?)\s+(?:también|tambien))$")


class SeguimientoSkill(Skill):
    name = "seguimiento"
    category = "contexto"

    def on_load(self, ctx) -> None:
        self._ctx = ctx
        self._ultimo: dict | None = None
        ctx.bus.subscribe(Event.COMMAND_EXECUTED, self._on_executed)

    def _on_executed(self, payload) -> None:
        if payload and not str(payload.get("name", "")).startswith("seguimiento."):
            self._ultimo = dict(payload, _ts=time.monotonic())

    def _ultimo_reciente(self) -> str:
        """Nombre de la última orden si fue hace poco; si no, '' (sin contexto)."""
        if not self._ultimo or time.monotonic() - self._ultimo["_ts"] > _CONTEXTO_MAX_S:
            return ""
        return self._ultimo.get("name", "")

    def _reenviar(self, texto: str) -> None:
        kernel = getattr(self._ctx, "kernel", None)
        if kernel is not None:
            kernel.handle_text(texto)

    # ── "más" / "menos" ────────────────────────────────────────────────────
    def _match_ajuste(self, cmd: str):
        ajuste = _AJUSTES.get(self._ultimo_reciente())
        if not ajuste:
            return None
        if _RE_MAS.match(cmd):
            return {"orden": ajuste[0]}
        if _RE_MENOS.match(cmd):
            return {"orden": ajuste[1]}
        return None

    # ── "y X" / "también X" ────────────────────────────────────────────────
    def _match_tambien(self, cmd: str):
        m = _RE_TAMBIEN.match(cmd)
        if not m:
            return None
        x = (m.group("a") or m.group("b") or m.group("c") or "").strip()
        if not x:
            return None
        if x.split()[0] in VERBOS_ORDEN:
            return {"orden": x}  # "y sube el volumen" → la orden tal cual
        plantilla = _PLANTILLA.get(self._ultimo_reciente())
        return {"orden": plantilla.format(x=x)} if plantilla else None

    def intents(self, ctx):
        reenviar = lambda c, m: self._reenviar(m.slot("orden"))  # noqa: E731
        return [
            # Prioridad muy alta pero segura: solo coinciden con contexto previo
            # y con frases ancladas al texto completo.
            IntentSpec(
                name="seguimiento.ajuste", priority=18,
                matcher=self._match_ajuste, handler=reenviar,
                description="'más' / 'menos' repite o invierte el último ajuste (volumen, brillo, canción)",
                examples=("más", "un poco más", "menos"),
            ),
            IntentSpec(
                name="seguimiento.tambien", priority=19,
                matcher=self._match_tambien, handler=reenviar,
                description="'y X' / 'también X' aplica la última orden a otra cosa",
                examples=("y discord", "también whatsapp", "y sube el volumen"),
            ),
        ]
