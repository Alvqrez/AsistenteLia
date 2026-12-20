#!/usr/bin/env python3
"""
system_info.py — Modos (estudio/código/juego), info del sistema y acciones de
energía. Delega en `mod_sistema` (SystemTools).

Endurecimiento de seguridad (Fase 13): las acciones destructivas o de alto
impacto disparadas por voz (apagar la PC) ahora piden confirmación explícita,
porque un falso positivo del reconocedor no debería apagar el equipo.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from core.intent import IntentSpec
from core.matchers import any_of, contains_any, contains_word_any, regex, without
from core.respuestas import es_confirmacion
from core.skill import Skill
from hablado import frase_hora
from mod_recordatorios import _ajustar_a_futuro, _parsear_hora

logger = logging.getLogger("lia.skill.system")

_SINONIMOS_VSCODE = (
    "necesito programar", "quiero programar", "a programar", "vscode", "vs code",
    "visual studio", "código", "editor", "modo código", "modo programacion",
    "a codear", "codear", "abre el editor", "entorno de desarrollo",
    "ayúdame a programar", "quiero codear", "vamos a programar", "modo dev",
    "programemos",
)
_SINONIMOS_ESTUDIO = (
    "modo estudio", "a estudiar", "necesito estudiar", "quiero estudiar",
    "tiempo de estudiar", "hora de estudiar", "a trabajar", "modo trabajo",
    "chatgpt y whatsapp", "voy a estudiar", "voy a trabajar", "hora de trabajar",
    "modo concentración", "modo concentracion",
)
_SINONIMOS_JUEGO = (
    "modo juego", "a jugar", "quiero jugar", "hora de jugar", "gaming",
    "videojuegos", "necesito discord", "abre discord", "vamos a jugar",
    "quiero relajarme jugando", "hora de gaming",
)
_SINONIMOS_SISTEMA = (
    "sistema", "cpu", "ram", "recursos", "cómo está la pc", "como esta la pc",
    "uso del sistema", "rendimiento", "cómo anda la pc", "como anda la pc",
    "cómo está el equipo", "como esta el equipo", "cómo estoy de memoria",
    "como estoy de memoria",
)
_SINONIMOS_DISCO = (
    "disco", "espacio", "espacio libre", "cuánto disco", "cuanto disco",
    "cuánto espacio", "cuanto espacio", "espacio en disco", "cuánto me queda",
    "cuanto me queda",
)
_PC = r"(?:(?:la|el|mi|esta)\s+)?(?:pc|computadora|computador|compu|ordenador|equipo)\b"
_APAGADO_S = 60  # sin hora: margen para arrepentirse ("cancela apagado")
_UNIDAD_S = {"segundo": 1, "minuto": 60, "hora": 3600}
_RE_EN_CUANTO = re.compile(
    r"\b(?:en|dentro de)\s+(\d+)\s+(segundo|minuto|hora)s?(\s+y\s+media)?\b")
_RE_DICE_CUANDO = re.compile(
    r"\b(?:en|dentro de)\s+\S+\s+(?:segundo|minuto|hora)|\ba\s+las?\s+\S"
    r"|\b(?:mañana|cuando|después|despues|al rato|más tarde|mas tarde)\b")


def _cuando(texto: str) -> tuple[int, str] | None:
    """
    (segundos, "en 30 minutos" / "a las 11 de la noche") según lo que se pidió.
    None si dijo un momento que no se entiende: mejor preguntar que apagar ya.
    """
    m = _RE_EN_CUANTO.search(texto)
    if m:
        n, unidad = int(m.group(1)), m.group(2)
        media = bool(m.group(3)) and unidad == "hora"
        segundos = n * _UNIDAD_S[unidad] + (1800 if media else 0)
        return (max(1, segundos),
                f"en {n} {unidad}{'s' if n != 1 else ''}{' y media' if media else ''}")
    hora = _parsear_hora(texto, default=None)
    if hora and "mañana" not in texto.replace("de la mañana", ""):
        ahora = datetime.now()
        fecha, hora = _ajustar_a_futuro(ahora.date(), hora, texto)
        h, mins = (int(x) for x in hora.split(":"))
        momento = datetime(fecha.year, fecha.month, fecha.day, h, mins)
        return (max(1, int((momento - ahora).total_seconds())),
                f"a {frase_hora(momento, omitir_en_punto=True)}")
    if _RE_DICE_CUANDO.search(texto):
        return None
    return _APAGADO_S, f"en {_APAGADO_S} segundos"


def _modo_codigo(ctx, match):
    ctx.sistema.modo_programacion()


def _modo_estudio(ctx, match):
    ctx.sistema.modo_estudio()


def _modo_juego(ctx, match):
    ctx.sistema.modo_juego()


def _info_sistema(ctx, match):
    ctx.sistema.obtener_info_sistema()


def _disco(ctx, match):
    ctx.sistema.obtener_uso_disco()


def _procesos(ctx, match):
    ctx.sistema.obtener_procesos_pesados()


def _bloquear(ctx, match):
    ctx.sistema.bloquear_pc()


def _apagar_o_reiniciar(reiniciar: bool):
    verbo = "reiniciar" if reiniciar else "apagar"
    extra = ("reinicia", "reiniciala", "reinicie") if reiniciar else ("apaga", "apagala", "apague")

    def _handler(ctx, match):
        cuando = _cuando(match.text)
        if cuando is None:
            ctx.say(f"No entendí cuándo quieres {verbo} la PC. Dime, por ejemplo: "
                    "en 30 minutos, o a las 11 de la noche.")
            return
        segundos, frase = cuando

        def _confirm(r):
            if es_confirmacion(r, extra=extra):
                ctx.sistema.apagar_pc(segundos=segundos, reiniciar=reiniciar, cuando=frase)
            else:
                ctx.say(f"No voy a {verbo} la PC.")

        detalle = "" if segundos == _APAGADO_S else f" {frase}"
        ctx.ask(f"¿Seguro que quieres {verbo} la PC{detalle}? Di sí para confirmar.",
                _confirm, caduca_s=30)
    return _handler


def _cancelar_apagado(ctx, match):
    ctx.sistema.cancelar_apagado()


class SystemSkill(Skill):
    name = "system"
    category = "sistema"

    def intents(self, ctx):
        return [
            # contains_word_any: con subcadenas, "tarea estudiar X" contiene
            # "a estudiar" y activaba el modo estudio. Límite de palabra lo evita.
            IntentSpec(name="system.modo_codigo", priority=180,
                       matcher=without(contains_word_any(_SINONIMOS_VSCODE), ("abre", "cierra", "cerrar", "proyecto")),
                       handler=_modo_codigo,
                       description="Modo programación: VS Code, GitHub y Spotify",
                       aliases=("a programar", "modo código"),
                       examples=("a programar", "modo código", "quiero codear")),
            # "macro"/"alias": "crea macro modo trabajo" o "borra macro modo
            # trabajo" contienen "modo trabajo"; sin excluirlos, gestionar una
            # macro así nombrada activaba el modo estudio en su lugar.
            IntentSpec(name="system.modo_estudio", priority=185,
                       matcher=without(contains_word_any(_SINONIMOS_ESTUDIO),
                                       ("abre", "tarea", "pendiente", "anota", "macro", "alias")),
                       handler=_modo_estudio,
                       description="Modo estudio: ChatGPT y WhatsApp",
                       aliases=("a estudiar", "modo estudio"),
                       examples=("a estudiar", "modo estudio", "voy a trabajar")),
            IntentSpec(name="system.modo_juego", priority=190,
                       matcher=without(contains_word_any(_SINONIMOS_JUEGO), ("abre",)),
                       handler=_modo_juego,
                       description="Modo juego: Discord y optimización",
                       aliases=("a jugar", "modo juego"),
                       examples=("a jugar", "gaming", "modo juego")),
            IntentSpec(name="system.info", priority=490,
                       # contains_word_any: 'ram'/'cpu' deben ser palabras, no
                       # subcadenas (evita capturar 'rama', 'ramas', etc.).
                       matcher=contains_word_any(_SINONIMOS_SISTEMA), handler=_info_sistema,
                       description="Estado del sistema: CPU, RAM y recursos",
                       aliases=("sistema", "cómo está la pc"),
                       examples=("sistema", "cómo está la pc", "cpu")),
            IntentSpec(name="system.disco", priority=500,
                       # Límite de palabra: con subcadenas, "discord" contenía
                       # "disco" y "Lia, discord" mostraba el espacio en disco.
                       matcher=contains_word_any(_SINONIMOS_DISCO), handler=_disco,
                       description="Espacio libre en disco",
                       aliases=("disco", "cuánto espacio libre"),
                       examples=("disco", "cuánto espacio libre")),
            IntentSpec(name="system.procesos", priority=510,
                       matcher=contains_any(("procesos pesados", "qué proceso usa más",
                                             "que proceso usa mas", "procesos que más consumen",
                                             "qué está consumiendo", "que esta consumiendo")),
                       handler=_procesos,
                       description="Lista los procesos que más consumen",
                       aliases=("procesos pesados",),
                       examples=("procesos pesados",)),
            IntentSpec(name="system.bloquear", priority=520,
                       matcher=without(contains_any(("bloquea", "bloquear")),
                                       ("desbloquea", "desbloquear")),
                       handler=_bloquear,
                       description="Bloquea la sesión de Windows",
                       aliases=("bloquea la pc",),
                       examples=("bloquea", "bloquea la pc")),
            IntentSpec(name="system.apagar", priority=530,
                       matcher=any_of(
                           contains_any(("apaga la pc", "apaga el pc", "apaga la computadora")),
                           regex(rf"^(?:apaga|apagar|apagues|apague)\s+{_PC}")),
                       handler=_apagar_o_reiniciar(False),
                       description="Apaga la PC en 60 segundos, o cuando digas (pide confirmación)",
                       aliases=("apaga la pc",),
                       examples=("apaga la pc", "apaga la pc en 30 minutos",
                                 "apaga la pc a las 11 de la noche")),
            # 265: antes de apps.abrir (270), cuyo trigger "inicia " está dentro
            # de "reinicia " y buscaba una app llamada "la pc".
            IntentSpec(name="system.reiniciar", priority=265,
                       matcher=regex(rf"^(?:reinicia|reiniciar|reinicies|reinicie)\s+(?:{_PC}|windows\b)"),
                       handler=_apagar_o_reiniciar(True),
                       description="Reinicia la PC en 60 segundos, o cuando digas (pide confirmación)",
                       aliases=("reinicia la pc",),
                       examples=("reinicia la pc", "reinicia la pc en 10 minutos")),
            IntentSpec(name="system.cancelar_apagado", priority=540,
                       matcher=regex(r"\bcancelar?\s+(?:el\s+)?(?:apagado|reinicio)\b"
                                     rf"|^(?:ya\s+)?no\s+(?:apagues|reinicies)\s+{_PC}"),
                       handler=_cancelar_apagado,
                       description="Cancela un apagado o reinicio programado",
                       aliases=("cancela apagado",),
                       examples=("cancela apagado",)),
        ]
