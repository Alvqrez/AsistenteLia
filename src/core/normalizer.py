#!/usr/bin/env python3
"""
normalizer.py — Pipeline de normalización de texto pre-router.

Transforma el texto de entrada ANTES de que el IntentRouter lo evalúe.
Dos etapas:
  1. Correcciones fonéticas para errores STT comunes en español/es-MX.
  2. Aliases personales del usuario (exactos, desde lia_config.json).

No toca matchers ni handlers: solo normaliza el texto de entrada.
"""

from __future__ import annotations

import re
import logging

logger = logging.getLogger("lia.normalizer")

# ── Reglas fonéticas ──────────────────────────────────────────────────────────
# (regex compilado, reemplazo). Orden importa: específicos/largos primero.
# Todos operan sobre texto ya en minúsculas.
_PHONETIC_RULES: list[tuple[re.Pattern, str]] = [
    # Spotify
    (re.compile(r"\bespotifai\b"),        "spotify"),
    (re.compile(r"\bspotifay\b"),         "spotify"),
    (re.compile(r"\bspotifai\b"),         "spotify"),
    (re.compile(r"\bspotifi\b"),          "spotify"),
    # VS Code (visual primero para no cortar "visual studio")
    (re.compile(r"\bvisual\s+co\b"),      "vs code"),
    (re.compile(r"\bvs\s+co\b"),          "vs code"),
    (re.compile(r"\bviscode\b"),          "vs code"),
    # YouTube
    (re.compile(r"\byou\s+tube\b"),       "youtube"),
    (re.compile(r"\byutub\b"),            "youtube"),
    (re.compile(r"\byutu\b"),             "youtube"),
    # WhatsApp (incluye variante mexicana "guasap")
    (re.compile(r"\bwats\s+app\b"),       "whatsapp"),
    (re.compile(r"\bwatsap\b"),           "whatsapp"),
    (re.compile(r"\bguasapp\b"),          "whatsapp"),
    (re.compile(r"\bguasap\b"),           "whatsapp"),
    # Microsoft Edge (variantes STT en español)
    (re.compile(r"\bedch\b"),             "edge"),
    (re.compile(r"\bedye\b"),             "edge"),
    (re.compile(r"\bedyé\b"),             "edge"),
    (re.compile(r"\bedyj\b"),             "edge"),
    # Microsoft Teams
    (re.compile(r"\btims\b"),             "teams"),
    (re.compile(r"\btim\b"),              "teams"),
    # ChatGPT
    (re.compile(r"\bchat\s+gpt\b"),       "chatgpt"),
    (re.compile(r"\bchatget\b"),          "chatgpt"),
    (re.compile(r"\bchat\s+get\b"),       "chatgpt"),
    # GitHub
    (re.compile(r"\bgit\s+hub\b"),        "github"),
    (re.compile(r"\bgitjub\b"),           "github"),
    # Flutter
    (re.compile(r"\bflu\s+ter\b"),        "flutter"),
    (re.compile(r"\bfluter\b"),           "flutter"),
    # Discord
    (re.compile(r"\bdiscort\b"),          "discord"),
    # Chrome
    (re.compile(r"\bcromo\b"),            "chrome"),
    # Notion
    (re.compile(r"\bnoshon\b"),           "notion"),
    # Claude
    (re.compile(r"\bclaut\b"),            "claude"),
    (re.compile(r"\bclod\b"),             "claude"),
    # PowerShell
    (re.compile(r"\bpower\s+shell\b"),    "powershell"),
    # Android Studio
    (re.compile(r"\bandroid\s+estudio\b"), "android studio"),
    # Git (sin hub — al final para no interferir con github)
    (re.compile(r"\bgiht\b"),             "git"),
    (re.compile(r"\bguit\b"),             "git"),
]

# ── Prefijos de cortesía ──────────────────────────────────────────────────────
# Se eliminan del inicio del texto. El orden importa: los más largos primero.
# Algunos tienen reemplazo no vacío para redirigir a un verbo conocido.
_POLITENESS_RULES: list[tuple[re.Pattern, str]] = [
    # Muletillas de arranque ("oye, abre spotify", "a ver, pon música").
    (re.compile(r"^(?:oye|ey|eh|em|mmm*|a\s+ver|bueno|okay|ok)\s*,?\s+"), ""),
    (re.compile(r"^(?:hazme|me\s+haces|me\s+har[ií]as|har[ií]as)\s+(?:el|un)\s+favor\s+de\s+"), ""),
    (re.compile(r"^ay[uú]dame\s+a\s+"),        ""),
    (re.compile(r"^me\s+gustar[ií]a\s+que\s+"), ""),
    (re.compile(r"^me\s+gustar[ií]a\s+"),      ""),
    (re.compile(r"^quisiera\s+que\s+"),        ""),
    (re.compile(r"^quisiera\s+"),              ""),
    (re.compile(r"^porfa(?:vor|s|is)?\s*,?\s*"), ""),
    (re.compile(r"^me\s+podr[ií]as\s+"),      ""),
    (re.compile(r"^me\s+puedes\s+"),           ""),
    (re.compile(r"^me\s+dar[ií]as\s+"),        ""),
    (re.compile(r"^me\s+das\s+"),              ""),
    (re.compile(r"^podr[ií]as\s+"),            ""),
    (re.compile(r"^puedes\s+"),                ""),
    (re.compile(r"^necesito\s+que\s+"),        ""),
    (re.compile(r"^necesito\s+"),              ""),
    (re.compile(r"^quiero\s+que\s+"),          ""),
    (re.compile(r"^quiero\s+"),                ""),
    (re.compile(r"^dame\s+"),                  ""),
    (re.compile(r"^dime\s+"),                  ""),
    (re.compile(r"^por\s+favor\s*,?\s*"),      ""),
]

# ── Atajos de una palabra ─────────────────────────────────────────────────────
# Solo si el texto COMPLETO es exactamente la clave (seguro: no toca frases).
# Se basan en órdenes reales que Lia no entendía ("hora" ×2 en el log) y en la
# forma natural de pedir cosas en voz: "Lia, tareas", "Lia, agenda".
_ATAJOS: dict[str, str] = {
    "hora": "qué hora es", "la hora": "qué hora es",
    "fecha": "qué fecha es hoy", "la fecha": "qué fecha es hoy", "qué día es hoy": "qué fecha es hoy",
    "temperatura": "clima", "la temperatura": "clima",
    "tareas": "pendientes", "mis tareas": "pendientes",
    "notas": "mis notas",
    "recordatorios": "mis recordatorios",
    "música": "reproduce música", "musica": "reproduce música",
    "agenda": "agenda mi día", "mi agenda": "agenda mi día", "mi día": "agenda mi día",
    "ip": "mi ip", "internet": "hay internet", "conexión": "hay internet", "conexion": "hay internet",
    "proyectos": "qué proyectos tengo",
    "metas": "mis metas", "hábitos": "mis hábitos", "habitos": "mis hábitos",
    "exámenes": "próximos exámenes", "examenes": "próximos exámenes",
    "ideas": "mis ideas", "objetivos": "mis objetivos", "prioridad": "cuál es mi prioridad",
    "enfoque": "modo enfoque",
    "traductor": "abre traductor",
    "calendario": "abre calendar", "mi calendario": "abre calendar",
    "correo": "abre gmail", "mi correo": "abre gmail",
    "adiós": "adiós lia", "adios": "adiós lia",
}

# Cortesía al FINAL ("abre spotify por favor" buscaba la app "spotify por
# favor"). "gracias" NO se quita: "muchas gracias" es un comando en sí.
_POLITENESS_END_RX = re.compile(r"\s*,?\s+(?:por\s+favor|porfa(?:vor|s|is)?|please)$")

# ── Normalización de verbo inicial ────────────────────────────────────────────
# Mapea subjuntivo e infinitivo al imperativo cuando aparecen al INICIO del texto.
# Solo formas que NO son ya triggers (para no crear trabajo redundante).
_VERB_START_RULES: list[tuple[re.Pattern, str]] = [
    # subjuntivo 2ª persona (tú)
    (re.compile(r"^abras\s+"),       "abre "),
    (re.compile(r"^cierres\s+"),     "cierra "),
    (re.compile(r"^pauses\s+"),      "pausa "),
    (re.compile(r"^actives\s+"),     "activa "),
    (re.compile(r"^subas\s+"),       "sube "),
    (re.compile(r"^bajes\s+"),       "baja "),
    (re.compile(r"^busques\s+"),     "busca "),
    (re.compile(r"^lances\s+"),      "lanza "),
    (re.compile(r"^inicies\s+"),     "inicia "),
    (re.compile(r"^hagas\s+"),       "haz "),
    # subjuntivo / Usted (3ª persona)
    (re.compile(r"^abra\s+"),        "abre "),
    (re.compile(r"^cierre\s+"),      "cierra "),
    (re.compile(r"^pause\s+"),       "pausa "),
    (re.compile(r"^active\s+"),      "activa "),
    (re.compile(r"^suba\s+"),        "sube "),
    (re.compile(r"^baje\s+"),        "baja "),
    (re.compile(r"^busque\s+"),      "busca "),
    # infinitivos
    (re.compile(r"^abrir\s+"),       "abre "),
    (re.compile(r"^cerrar\s+"),      "cierra "),
    (re.compile(r"^pausar\s+"),      "pausa "),
    (re.compile(r"^activar\s+"),     "activa "),
    (re.compile(r"^buscar\s+"),      "busca "),
    (re.compile(r"^lanzar\s+"),      "lanza "),
    (re.compile(r"^iniciar\s+"),     "inicia "),
    (re.compile(r"^hacer\s+"),       "haz "),
    (re.compile(r"^poner\s+"),       "pon "),
    (re.compile(r"^reproducir\s+"),  "reproduce "),
    (re.compile(r"^subir\s+"),       "sube "),
    (re.compile(r"^bajar\s+"),       "baja "),
    # "quiero escuchar X" (tras quitar "quiero") / "escuchar X" → "pon X"
    (re.compile(r"^(?:escuchar|o[ií]r)\s+"), "pon "),
    (re.compile(r"^(?:escribir|escribas|escriba|escr[ií]beme)(?=\s|$)"), "escribe"),
    (re.compile(r"^(?:teclear|tecl[eé]ame)(?=\s|$)"), "teclea"),
    # enclíticos ("ábreme spotify", "búscame recetas", "ciérrame chrome")
    (re.compile(r"^[aá]breme\s+"),   "abre "),
    (re.compile(r"^b[uú]scame\s+"),  "busca "),
    (re.compile(r"^ci[eé]rrame\s+"), "cierra "),
    (re.compile(r"^reprod[uú]ceme\s+"), "reproduce "),
]

# ── Números dichos con palabras → dígitos ─────────────────────────────────────
# Google STT suele transcribir los números pequeños con letras ("en cinco
# minutos", "volumen al cincuenta") y TODOS los matchers numéricos esperan
# dígitos. Solo se convierte en CONTEXTO NUMÉRICO (antes de una unidad o tras un
# disparador como "a las" / "volumen al"), para no tocar búsquedas ni títulos
# ("busca los tres cerditos" se queda igual). Única ambigüedad aceptada:
# "N de <mes>" se trata como fecha ("cinco de mayo" → "5 de mayo").
_UNIDADES = {"cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3,
             "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9}
_ESPECIALES = {
    "diez": 10, "once": 11, "doce": 12, "trece": 13, "catorce": 14, "quince": 15,
    "dieciséis": 16, "dieciseis": 16, "diecisiete": 17, "dieciocho": 18,
    "diecinueve": 19, "veinte": 20, "veintiuno": 21, "veintiún": 21, "veintiun": 21,
    "veintiuna": 21, "veintidós": 22, "veintidos": 22, "veintitrés": 23,
    "veintitres": 23, "veinticuatro": 24, "veinticinco": 25, "veintiséis": 26,
    "veintiseis": 26, "veintisiete": 27, "veintiocho": 28, "veintinueve": 29,
    "cien": 100,
}
_DECENAS = {"treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60,
            "setenta": 70, "ochenta": 80, "noventa": 90}


def _alt(palabras) -> str:
    return "|".join(sorted(map(re.escape, palabras), key=len, reverse=True))


_NUM = (rf"(?:(?:{_alt(_DECENAS)})(?:\s+y\s+(?:{_alt(_UNIDADES)}))?"
        rf"|{_alt(_ESPECIALES)}|{_alt(_UNIDADES)})")
_MESES = ("enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|"
          "setiembre|octubre|noviembre|diciembre")
# Contexto DESPUÉS del número: unidades de tiempo/porcentaje o fecha "N de <mes>".
_NUM_DESPUES = (r"(?=\s+(?:minutos?|horas?|segundos?|d[ií]as?|semanas?|mes(?:es)?|"
                rf"a[nñ]os?|por\s*ciento|%|caracteres|de\s+(?:{_MESES})\b))")
# Contexto ANTES del número: hora, volumen, temporizadores.
_NUM_ANTES = (r"(?:(?<=\ba las )|(?<=\ba la )|(?<=\bvolumen al )|(?<=\bvolumen a )"
              r"|(?<=\bbrillo al )|(?<=\bbrillo a )|(?<=\bbrillo en )"
              r"|(?<=\bvolumen )|(?<=\bpomodoro de )|(?<=\bpomodoro )"
              r"|(?<=\benfoque de )|(?<=\btemporizador de )|(?<=\btimer de ))")
_RE_NUM_DESPUES = re.compile(rf"\b{_NUM}\b{_NUM_DESPUES}")
_RE_NUM_ANTES = re.compile(rf"{_NUM_ANTES}{_NUM}\b")
# Fracciones de hora habladas.
_FRACCIONES = [
    (re.compile(r"\b(?:una|1)\s+hora\s+y\s+media\b"), "90 minutos"),
    (re.compile(r"\bmedia\s+hora\b"),                 "30 minutos"),
    (re.compile(r"\bun\s+cuarto\s+de\s+hora\b"),      "15 minutos"),
    (re.compile(r"\b(?:una|1)\s+hora\b"),             "60 minutos"),
]
# ── Horas habladas → "a las H:MM [am|pm]" ────────────────────────────────────
# (después de convertir el número de la hora). Lo que entiende el parser de
# recordatorios/alarmas es "a las 9:30 pm"; Google y la gente dicen la hora de
# muchas formas:
#   "a las 5 y media" / "y cuarto" / "y diez" / "y cuarenta y cinco"
#   "a las 6 menos cuarto" → 5:45   "a las 9 en punto" → 9
#   "9:30 p.m." / "p. m." / "a.m." → "9:30 pm"   "9.30" → "9:30"
#   "al mediodía" → 12 pm   "a la medianoche" → 12 am   "de la madrugada" → am
_RE_HORA_MIN = re.compile(
    rf"\b(a las? )(\d{{1,2}}) (y|menos) (cuarto|media|\d{{1,2}}|{_NUM})\b(?:\s+minutos?\b)?")
_RE_HORA_PUNTO = re.compile(r"\b(a las? \d{1,2})\.(\d{2})\b")
_RE_EN_PUNTO = re.compile(r"\b(a las? \d{1,2}(?::\d{2})?) en punto\b")
_RE_AM_PM = re.compile(r"(\d)\s*([ap])\.?\s?m\b\.?")
_RE_MADRUGADA = re.compile(r"(\d) de la madrugada\b")
_RE_MEDIODIA = re.compile(r"\b(?:al|a|a las)\s+medio\s?d[ií]a\b")
_RE_MEDIANOCHE = re.compile(r"\b(?:a\s+la\s+|a\s+)?media\s?noche\b")
# "a las 7 y una a las 8" son dos horas, no 7:01.
_MINUTO_NO = {"un", "uno", "una", "cero"}


def _valor(expr: str) -> int:
    partes = expr.split()
    if partes[0] in _DECENAS:
        return _DECENAS[partes[0]] + (_UNIDADES[partes[-1]] if len(partes) > 1 else 0)
    if partes[0] in _ESPECIALES:
        return _ESPECIALES[partes[0]]
    return _UNIDADES[partes[0]]


def _apply_numbers(text: str) -> str:
    original = text
    for rx, rep in _FRACCIONES:
        text = rx.sub(rep, text)
    text = _RE_NUM_DESPUES.sub(lambda m: str(_valor(m.group(0))), text)
    text = _RE_NUM_ANTES.sub(lambda m: str(_valor(m.group(0))), text)
    text = _apply_horas(text)
    if text != original:
        logger.debug("Números: '%s' → '%s'", original, text)
    return text


def _hora_y_minutos(m: re.Match) -> str:
    prefijo, hora, signo, x = m.group(1), int(m.group(2)), m.group(3), m.group(4)
    if x in _MINUTO_NO:
        return m.group(0)
    minutos = {"cuarto": 15, "media": 30}.get(x)
    if minutos is None:
        minutos = int(x) if x.isdigit() else _valor(x)
    if not 0 < minutos < 60 or hora > 24:
        return m.group(0)
    if signo == "menos":
        hora, minutos = (hora - 1) or 12, 60 - minutos
    return f"{prefijo}{hora}:{minutos:02d}"


def _apply_horas(text: str) -> str:
    text = _RE_AM_PM.sub(lambda m: f"{m.group(1)} {m.group(2)}m", text)
    text = _RE_MADRUGADA.sub(r"\1 am", text)
    text = _RE_MEDIODIA.sub("a las 12 pm", text)
    text = _RE_MEDIANOCHE.sub("a las 12 am", text)
    text = _RE_HORA_PUNTO.sub(r"\1:\2", text)
    text = _RE_HORA_MIN.sub(_hora_y_minutos, text)
    return _RE_EN_PUNTO.sub(r"\1", text)


def _apply_phonetic(text: str) -> str:
    for pattern, replacement in _PHONETIC_RULES:
        new_text = pattern.sub(replacement, text)
        if new_text != text:
            logger.debug("STT fix: '%s' → '%s'", text, new_text)
            text = new_text
    return text


def _apply_politeness(text: str) -> str:
    for _ in range(4):  # máximo 4 prefijos apilados: "por favor podrías..."
        changed = False
        for pattern, replacement in _POLITENESS_RULES:
            new_text = pattern.sub(replacement, text)
            if new_text != text:
                logger.debug("Cortesía eliminada: '%s' → '%s'", text, new_text)
                text = new_text.strip()
                changed = True
                break
        if not changed:
            break
    return text


def _apply_verb_start(text: str) -> str:
    for pattern, replacement in _VERB_START_RULES:
        new_text = pattern.sub(replacement, text)
        if new_text != text:
            logger.debug("Verbo normalizado: '%s' → '%s'", text, new_text)
            return new_text
    return text


def _apply_user_aliases(text: str, config) -> str:
    """
    Sustituye un alias personal si el texto completo coincide exactamente
    con alguna clave en config["aliases_usuario"].
    """
    aliases: dict = config.get("aliases_usuario", {}) or {}
    if not aliases:
        return text
    canonical = text.strip()
    if canonical in aliases:
        expanded = aliases[canonical]
        logger.debug("Alias usuario: '%s' → '%s'", canonical, expanded)
        return expanded
    return text


def normalize(raw: str, config=None) -> str:
    """
    Normaliza texto antes del ruteo:
      1. Minúsculas + strip.
      2. Aliases personales del usuario (primero: tienen prioridad sobre fonética).
      3. Correcciones fonéticas STT.

    Los aliases van antes de la fonética para que el usuario pueda registrar
    sus propias abreviaciones sin que el corrector las transforme primero.
    Ejemplo: alias 'fluter' no se toca antes de buscarlo en el diccionario,
    aunque exista una regla fonética que lo convertiría en 'flutter'.
    """
    if not raw:
        return raw
    text = raw.lower().strip().lstrip("¿¡").rstrip("?!.,")
    if config is not None:
        text = _apply_user_aliases(text, config)
    text = _apply_phonetic(text)
    text = _apply_politeness(text)
    text = _POLITENESS_END_RX.sub("", text)
    text = _apply_verb_start(text)
    text = _apply_numbers(text)
    text = _ATAJOS.get(text, text)
    return text
