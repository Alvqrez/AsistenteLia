#!/usr/bin/env python3
"""
controles.py — Controles de Windows por voz (services/sistema_win.py).

  "toma una captura"            → PNG de todas las pantallas en Imágenes/Screenshots
  "recorta la pantalla"         → herramienta de recorte de Windows
  "brillo al 60" / "sube el brillo" / "baja el brillo" / "brillo"
  "silencia la computadora" / "activa el sonido"
  "vacía la papelera"           → pide confirmación (borra para siempre)
  "batería" / "cuánta batería me queda"
  "modo no molestar" / "desactiva no molestar"
"""

from __future__ import annotations

import logging
import os

from core.intent import IntentSpec
from core.matchers import any_of, contains_any, equals_any, regex
from core.skill import Skill
from services import sistema_win as S

logger = logging.getLogger("lia.plugin.controles")

_AFIRMATIVO = ("sí", "si", "claro", "dale", "hazlo", "ok", "okay", "adelante", "vacía", "vacia")
_PASO_BRILLO = 20


# ── Captura ──────────────────────────────────────────────────────────────────
def _captura(ctx, m):
    ruta = S.captura()
    if ruta:
        ctx.say("Captura guardada en Imágenes, carpeta Screenshots.")
        ctx.registrar_actividad(f"Captura de pantalla: {os.path.basename(ruta)}")
        if hasattr(ctx, "contexto"):
            ctx.contexto.ultimo_archivo = ruta
    else:
        ctx.say("No pude tomar la captura.")


def _recorte(ctx, m):
    if S.recorte():
        ctx.say("Selecciona la parte que quieres recortar.")
    else:
        ctx.say("No pude abrir la herramienta de recorte.")


# ── Brillo ───────────────────────────────────────────────────────────────────
def _sin_brillo(ctx):
    ctx.say("Tu monitor no permite cambiar el brillo desde la computadora. "
            "Usa los botones del monitor.")


def _brillo_a(ctx, m):
    pct = int(m.slot("pct", "50"))
    if S.fijar_brillo(pct):
        ctx.say(f"Brillo al {max(0, min(100, pct))} por ciento.")
    else:
        _sin_brillo(ctx)


def _brillo_delta(delta: int):
    def _h(ctx, m):
        actual = S.brillo_actual()
        if actual is None:
            _sin_brillo(ctx)
            return
        nuevo = max(0, min(100, actual + delta))
        if S.fijar_brillo(nuevo):
            ctx.say(f"Brillo al {nuevo} por ciento.")
        else:
            _sin_brillo(ctx)
    return _h


def _brillo_info(ctx, m):
    actual = S.brillo_actual()
    if actual is None:
        _sin_brillo(ctx)
    else:
        ctx.say(f"El brillo está al {actual} por ciento.")


# ── Sonido del sistema ───────────────────────────────────────────────────────
def _silenciar(activar: bool):
    def _h(ctx, m):
        exacto = S.silenciar(activar)
        if not exacto:
            ctx.say("Listo.")  # sin pycaw solo se puede alternar
        elif activar:
            ctx.say("Sonido de la computadora silenciado.")
        else:
            nivel = S.volumen_actual()
            ctx.say(f"Sonido activado, al {nivel} por ciento." if nivel is not None
                    else "Sonido activado.")
    return _h


# ── Papelera ─────────────────────────────────────────────────────────────────
def _papelera(ctx, m):
    info = S.papelera_info()
    if info is not None and info[0] == 0:
        ctx.say("La papelera ya está vacía.")
        return
    detalle = ""
    if info is not None:
        n, tam = info
        mb = tam / 1_000_000
        peso = f"{mb / 1000:.1f} gigas" if mb >= 1000 else f"{mb:.0f} megas"
        detalle = f"Hay {n} elemento{'s' if n != 1 else ''}, {peso}. "

    def _confirmar(r):
        if any(w in r.lower() for w in _AFIRMATIVO):
            if S.vaciar_papelera():
                ctx.say("Papelera vaciada.")
                ctx.registrar_actividad("Vació la papelera")
            else:
                ctx.say("No pude vaciar la papelera.")
        else:
            ctx.say("Va, no la vacío.")

    # Riesgoso (borra para siempre) → confirmación, según la política del usuario.
    ctx.ask(f"{detalle}Se borrarán para siempre. ¿La vacío?", _confirmar)


# ── Batería ──────────────────────────────────────────────────────────────────
def _bateria(ctx, m):
    b = S.bateria()
    if b is None:
        ctx.say("Tu computadora no tiene batería; funciona conectada a la corriente.")
        return
    estado = "cargando" if b.power_plugged else "sin cargador"
    texto = f"Batería al {round(b.percent)} por ciento, {estado}."
    if not b.power_plugged and b.secsleft and b.secsleft > 0:
        h, mnt = divmod(int(b.secsleft) // 60, 60)
        texto += f" Te quedan unas {h} horas y {mnt} minutos." if h else f" Te quedan unos {mnt} minutos."
    ctx.say(texto)


# ── No molestar ──────────────────────────────────────────────────────────────
def _no_molestar(activar: bool):
    def _h(ctx, m):
        if S.no_molestar(activar):
            ctx.say("No molestar activado: Windows no mostrará notificaciones." if activar
                    else "No molestar desactivado: vuelven las notificaciones.")
        else:
            ctx.say("No pude cambiar el modo no molestar.")
    return _h


class ControlesSkill(Skill):
    name = "controles"
    category = "sistema"

    def intents(self, ctx):
        return [
            # 76-79: antes de control.silencio (80, contiene "mute"/"silencio")
            # y de control.habla (90), que capturarían "mutea"/"activa el sonido".
            IntentSpec(
                name="sistema.sonido_on", priority=76,
                matcher=contains_any(("activa el sonido", "regresa el sonido", "pon el sonido",
                                      "quita el silencio", "desmutea", "quita el mute",
                                      "activa el audio")),
                handler=_silenciar(False),
                description="Quita el silencio del sonido de la computadora",
                aliases=("activa el sonido",),
                examples=("activa el sonido", "desmutea"),
            ),
            IntentSpec(
                name="sistema.sonido_off", priority=77,
                matcher=contains_any(("silencia la computadora", "silencia la compu",
                                      "silencia el sonido", "silencia el volumen",
                                      "quita el sonido", "mutea", "silencia la pc",
                                      "silencia el audio", "quita el audio")),
                handler=_silenciar(True),
                description="Silencia el sonido de la computadora (no la voz de Lia)",
                aliases=("silencia la computadora", "quita el sonido"),
                examples=("silencia la computadora", "mutea"),
            ),
            # "desactiva" contiene "activa": el OFF va primero.
            IntentSpec(
                name="sistema.no_molestar_off", priority=78,
                matcher=contains_any(("desactiva no molestar", "desactiva el no molestar",
                                      "quita el no molestar", "quita no molestar",
                                      "desactiva el modo no molestar", "activa las notificaciones")),
                handler=_no_molestar(False),
                description="Desactiva 'No molestar' de Windows",
                aliases=("desactiva no molestar",),
                examples=("desactiva no molestar",),
            ),
            IntentSpec(
                name="sistema.no_molestar_on", priority=79,
                matcher=contains_any(("no molestar", "silencia las notificaciones",
                                      "quita las notificaciones", "sin notificaciones")),
                handler=_no_molestar(True),
                description="Activa 'No molestar' de Windows (sin notificaciones)",
                aliases=("modo no molestar",),
                examples=("modo no molestar", "silencia las notificaciones"),
            ),
            IntentSpec(
                name="sistema.captura", priority=480,
                matcher=contains_any(("captura de pantalla", "toma una captura", "haz una captura",
                                      "toma captura", "captura la pantalla", "screenshot",
                                      "pantallazo", "saca una captura")),
                handler=_captura,
                description="Guarda una captura de pantalla en Imágenes/Screenshots",
                aliases=("toma una captura",),
                examples=("toma una captura", "captura de pantalla"),
            ),
            IntentSpec(
                name="sistema.recorte", priority=479,
                matcher=contains_any(("recorta la pantalla", "recorte de pantalla",
                                      "captura de una parte", "recorta una parte")),
                handler=_recorte,
                description="Abre la herramienta de recorte de Windows",
                aliases=("recorta la pantalla",),
                examples=("recorta la pantalla",),
            ),
            # 255-257: antes de apps.abrir (270), cuyo trigger "pon " capturaba
            # "pon el brillo al 30".
            IntentSpec(
                name="sistema.brillo_a", priority=255,
                matcher=regex(r"\bbrillo\s+(?:al?\s+|en\s+)?(?P<pct>\d{1,3})\b"),
                handler=_brillo_a,
                description="Pone el brillo del monitor a un porcentaje",
                aliases=("brillo al 60",),
                examples=("brillo al 60", "pon el brillo al 30"),
            ),
            IntentSpec(
                name="sistema.brillo_subir", priority=256,
                matcher=contains_any(("sube el brillo", "más brillo", "mas brillo",
                                      "aumenta el brillo", "sube brillo")),
                handler=_brillo_delta(+_PASO_BRILLO),
                description="Sube el brillo del monitor",
                aliases=("sube el brillo",),
                examples=("sube el brillo",),
            ),
            IntentSpec(
                name="sistema.brillo_bajar", priority=257,
                matcher=contains_any(("baja el brillo", "menos brillo", "baja brillo",
                                      "reduce el brillo", "disminuye el brillo")),
                handler=_brillo_delta(-_PASO_BRILLO),
                description="Baja el brillo del monitor",
                aliases=("baja el brillo",),
                examples=("baja el brillo",),
            ),
            IntentSpec(
                name="sistema.brillo_info", priority=484,
                matcher=any_of(equals_any(("brillo", "el brillo")),
                               contains_any(("cuánto brillo", "cuanto brillo", "qué brillo",
                                             "que brillo"))),
                handler=_brillo_info,
                description="Dice el brillo actual del monitor",
                aliases=("qué brillo tengo",),
                examples=("qué brillo tengo",),
            ),
            IntentSpec(
                name="sistema.papelera", priority=485,
                matcher=contains_any(("vacía la papelera", "vacia la papelera", "vaciar papelera",
                                      "vaciar la papelera", "limpia la papelera",
                                      "borra la papelera", "vacía papelera", "vacia papelera")),
                handler=_papelera,
                description="Vacía la Papelera de reciclaje (pide confirmación)",
                aliases=("vacía la papelera",),
                examples=("vacía la papelera",),
            ),
            # 495: antes de system.disco (500), que tiene "cuánto me queda".
            IntentSpec(
                name="sistema.bateria", priority=495,
                matcher=contains_any(("batería", "bateria", "nivel de carga", "cuánta carga",
                                      "cuanta carga")),
                handler=_bateria,
                description="Dice el nivel de batería",
                aliases=("batería",),
                examples=("¿cuánta batería me queda?",),
            ),
        ]
