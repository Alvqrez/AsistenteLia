#!/usr/bin/env python3
"""
internet.py — Clima, rutina de inicio, búsquedas web (Wikipedia/YouTube/Maps),
traducción, IP, conexión y noticias. Delega en `mod_internet`.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
import webbrowser

from core.intent import IntentSpec
from core.matchers import any_of, contains_any, contains_word_any, equals_any, regex, without
from core.skill import Skill

logger = logging.getLogger("lia.skill.internet")

# Rutina mañanera: SOLO a pedido explícito. Los saludos ("buenos días",
# "hola") ya NO la disparan: los atiende control.saludo con un saludo simple.
_SINONIMOS_RUTINA = (
    "rutina", "empecemos el día", "empecemos el dia", "comencemos el día",
    "comencemos el dia", "arranquemos el día", "arranquemos el dia",
    "empezar el día", "empezar el dia", "qué hay de nuevo", "que hay de nuevo",
    "cómo va todo", "como va todo",
)
# Frases que MENCIONAN la rutina pero piden otra cosa ("anota revisar la
# rutina de ejercicio", "crea macro rutina", "recuérdame la rutina...").
_RUTINA_EXCLUYE = (
    "anota", "agrega", "añade", "pendiente", "recuerda", "recuérda",
    "recordatorio", "tarea", "nota ", "idea", "meta ", "macro", "alias",
)
_SINONIMOS_CLIMA = (
    "clima", "cómo está el clima", "como esta el clima",
    "qué temperatura hace", "que temperatura hace", "va a llover", "llueve hoy",
    "hace frío", "hace calor", "cómo está el tiempo", "como esta el tiempo",
    "clima de hoy", "qué clima hay", "que clima hay",
)
# "tiempo" a secas capturaba "cuánto tiempo lleva prendida la pc".
_RX_TIEMPO = (r"^(?:el\s+)?tiempo$|\bqu[eé]\s+tiempo\s+(?:hace|har[aá]|va\s+a\s+hacer)\b"
              r"|\b(?:qu[eé]\s+tal|c[oó]mo)\b.*\bel\s+tiempo\b"
              r"|\b(?:el\s+tiempo|tiempo\s+de)\s+(?:hoy|ma[nñ]ana|ahora|en|para)\b")


def _rutina(ctx, m): ctx.internet.rutina_inicio()
def _clima(ctx, m): ctx.internet.decir_clima()
def _ip(ctx, m): ctx.internet.obtener_ip_publica()
def _conexion(ctx, m): ctx.internet.verificar_conexion()
def _noticias(ctx, m): ctx.internet.abrir_noticias()


def _wikipedia(ctx, m):
    consulta = m.text.replace("busca en wikipedia", "").replace("wikipedia", "").strip()
    if consulta:
        ctx.internet.buscar_wikipedia(consulta)
    else:
        ctx.say("¿Qué quieres buscar en Wikipedia?")


_RE_YT_VERBO = re.compile(r"^(?:busca(?:r|me)?|búscame|pon(?:me)?|reproduce|mira|ver|abre|encuentra)\s+")
_RE_YT_APP = re.compile(r"\s*\b(?:en\s+)?(?:el\s+)?youtube\b\s*")


def _consulta_youtube(texto: str) -> str:
    """'pon lofi en youtube' / 'busca en youtube lofi' / 'youtube lofi' → 'lofi'."""
    consulta = _RE_YT_APP.sub(" ", texto).strip()
    consulta = _RE_YT_VERBO.sub("", consulta).strip()
    return consulta.strip(" ,.")


def _youtube(ctx, m):
    consulta = _consulta_youtube(m.text)
    if consulta:
        ctx.internet.buscar_youtube(consulta)
    else:
        # "Lia, youtube" / "abre youtube" → abrir YouTube, no interrogar.
        ctx.sistema.open_url("https://www.youtube.com", "YouTube")


def _traduce(ctx, m):
    consulta = (m.text.replace("traduce", "").replace("traducir", "")
                .replace("cómo se dice", "").strip())
    if consulta:
        webbrowser.open(f"https://translate.google.com/?text={urllib.parse.quote(consulta)}")
        ctx.say(f"Buscando traducción de '{consulta}'.")
    else:
        ctx.internet.abrir_traductor()


def _maps(ctx, m):
    lugar = (m.text.replace("abre maps", "").replace("google maps", "")
             .replace("maps", "").strip())
    ctx.internet.abrir_maps(lugar if lugar else None)


class InternetSkill(Skill):
    name = "internet"
    category = "internet"

    def intents(self, ctx):
        return [
            IntentSpec(name="internet.rutina", priority=70,
                       matcher=without(
                           any_of(contains_word_any(_SINONIMOS_RUTINA),
                                  equals_any(("inicio", "empecemos", "comencemos",
                                              "arrancamos"))),
                           _RUTINA_EXCLUYE),
                       handler=_rutina,
                       description="Rutina mañanera: hora, fecha, clima, pendientes y Calendar",
                       aliases=("rutina mañanera", "rutina de la mañana"),
                       examples=("rutina mañanera", "rutina de la mañana",
                                 "empecemos el día")),
            IntentSpec(name="internet.maps", priority=268,
                       matcher=contains_any(("maps ", "abre maps", "google maps")),
                       handler=_maps,
                       description="Abre Google Maps, opcionalmente en un lugar",
                       aliases=("abre maps", "maps madrid"),
                       examples=("maps madrid", "abre maps")),
            IntentSpec(name="internet.clima", priority=400,
                       matcher=any_of(contains_any(_SINONIMOS_CLIMA), regex(_RX_TIEMPO)),
                       handler=_clima,
                       description="Dice el clima actual de tu ciudad",
                       aliases=("clima", "va a llover"),
                       examples=("clima", "va a llover")),
            IntentSpec(name="internet.wikipedia", priority=410,
                       matcher=contains_any(("wikipedia", "busca en wikipedia")),
                       handler=_wikipedia,
                       description="Busca un tema en Wikipedia",
                       aliases=("wikipedia einstein",),
                       examples=("wikipedia einstein",)),
            IntentSpec(name="internet.youtube", priority=420,
                       matcher=contains_any(("youtube", "busca en youtube")),
                       handler=_youtube,
                       description="Busca un video en YouTube",
                       aliases=("youtube lofi",),
                       examples=("youtube lofi",)),
            IntentSpec(name="internet.traduce", priority=430,
                       matcher=contains_any(("traduce ", "traducir ", "cómo se dice")),
                       handler=_traduce,
                       description="Traduce un texto en Google Translate",
                       aliases=("traduce hola al inglés",),
                       examples=("traduce hola al inglés",)),
            IntentSpec(name="internet.ip", priority=450,
                       matcher=contains_any(("mi ip", "ip pública", "ip publica")),
                       handler=_ip,
                       description="Dice tu dirección IP pública",
                       aliases=("mi ip",),
                       examples=("mi ip",)),
            IntentSpec(name="internet.conexion", priority=460,
                       matcher=contains_any(("hay internet", "tengo conexión", "tengo conexion",
                                             "hay conexión", "hay conexion", "checa internet")),
                       handler=_conexion,
                       description="Verifica si hay conexión a internet",
                       aliases=("hay internet",),
                       examples=("hay internet",)),
            IntentSpec(name="internet.noticias", priority=470,
                       matcher=contains_any(("noticias",)), handler=_noticias,
                       description="Abre las noticias del día",
                       aliases=("noticias",),
                       examples=("noticias",)),
        ]
