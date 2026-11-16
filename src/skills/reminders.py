#!/usr/bin/env python3
"""
reminders.py — Recordatorios por duración (minutos/horas) y por fecha.

  • "recuerda X en N minutos"  → PersistentScheduler (servicio nuevo). Antes
    vivía en un hilo en memoria y se perdía al reiniciar; ahora persiste.
  • "recuerda X mañana / el 15 de julio" → `mod_recordatorios` (ya persistía).
"""

from __future__ import annotations

import logging
import re

from core.intent import IntentSpec
from core.matchers import contains_any, regex
from core.normalizer import normalize
from core.skill import Skill

logger = logging.getLogger("lia.skill.reminders")

_MAX_REM_MINS = 1440  # 24 horas

# Duración relativa en CUALQUIER posición de la frase:
#   "recuérdame llamar a ana en 5 minutos"
#   "recuérdame en 5 minutos llamar a ana"
#   "recuérdame dentro de 2 horas sacar la ropa"
# (El normalizador ya convirtió "cinco"/"media hora" a dígitos.)
_RE_DURACION = re.compile(
    r"\b(?:en|dentro\s+de)\s+(?P<n>\d+(?:[.,]\d+)?)\s*"
    r"(?P<u>minutos?|mins?|horas?|hrs?|segundos?)\b"
)
_FACTOR_MIN = {"min": 1.0, "hor": 60.0, "hr": 60.0, "seg": 1 / 60}

# Fecha y hora absolutas para mod_recordatorios.
_RE_FECHA = re.compile(
    r"\b(?:pasado\s+ma[nñ]ana|ma[nñ]ana|hoy"
    r"|(?:el\s+)?(?:pr[oó]ximo\s+)?(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
    r"|(?:el\s+)?\d{1,2}\s+de\s+(?:enero|febrero|marzo|abril|mayo|junio|julio|agosto"
    r"|septiembre|setiembre|octubre|noviembre|diciembre)(?:\s+de\s+\d{4})?"
    r"|(?:el\s+)?\d{1,2}[/\-]\d{1,2}(?:[/\-]\d{2,4})?"
    r"|en\s+\d+\s+d[ií]as?)\b"
)
_RE_HORA = re.compile(
    r"\ba\s+las?\s+\d{1,2}(?::\d{2})?"
    r"(?:\s*(?:am|pm|de\s+la\s+ma[nñ]ana|de\s+la\s+tarde|de\s+la\s+noche))?\b"
)
# Recurrencia: "todos los días", "cada lunes y jueves", "entre semana"…
_DIAS_IDX = {"lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2, "jueves": 3,
             "viernes": 4, "sábado": 5, "sabado": 5, "domingo": 6}
_DIA = r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bados?|domingos?)"
_RE_RECURRENCIA = re.compile(
    r"\b(?P<todos>todos\s+los\s+d[ií]as|cada\s+d[ií]a|diario|diariamente|a\s+diario)\b"
    r"|\b(?P<laborables>entre\s+semana|de\s+lunes\s+a\s+viernes)\b"
    r"|\b(?P<finde>(?:los\s+|cada\s+)?fines?\s+de\s+semana)\b"
    rf"|\b(?:todos\s+los|cada)\s+(?P<dias>{_DIA}(?:(?:\s*,\s*|\s+y\s+){_DIA})*)\b"
    r"|\b(?P<semana>cada\s+semana|semanalmente)\b"
)


def _extraer_recurrencia(texto: str):
    """→ (días [0..6] o None, texto sin la expresión de recurrencia)."""
    import datetime as _dt
    m = _RE_RECURRENCIA.search(texto)
    if not m:
        return None, texto
    if m.group("todos"):
        dias = list(range(7))
    elif m.group("laborables"):
        dias = list(range(5))
    elif m.group("finde"):
        dias = [5, 6]
    elif m.group("dias"):
        nombres = re.findall(_DIA, m.group("dias"))
        dias = [_DIAS_IDX[n.rstrip("s") if n.rstrip("s") in _DIAS_IDX else n] for n in nombres]
    else:  # "cada semana" → el mismo día de hoy
        dias = [_dt.date.today().weekday()]
    return dias, (texto[:m.start()] + " " + texto[m.end():])


# ── Disparadores: palabra clave + estructura ─────────────────────────────────
# No basta con la palabra "alarma" suelta (rompería "abre alarmas y reloj"), ni
# se exige un verbo concreto: vale CUALQUIER verbo de crear al inicio ("pon",
# "ponme", "crea", "programa", "configura", "quiero"…) o ninguno ("alarma a las
# 6"). Antes "pon una alarma a las 9:30 pm" caía en apps.abrir ("pon X" = abre
# X) e intentaba abrir una app llamada "una alarma".
_VERBO_CREAR = (r"(?:pon(?:me|er|erme)?|crea(?:me|r)?|programa(?:me|r)?|agrega(?:me|r)?|añade(?:me)?"
                r"|configura(?:me|r)?|activa(?:me|r)?|haz(?:me)?|establece(?:me)?|fija(?:me)?"
                r"|guarda(?:me)?|anota(?:me)?|quiero|necesito|nueva|nuevo)")
_DESPERTAR = r"(?:despi[eé]rta(?:me|nos)|despertarme|(?:que\s+)?me\s+despiertes|lev[aá]ntame)"
_RE_ALARMA_CREAR = re.compile(
    rf"^(?:{_VERBO_CREAR}\s+)?(?:(?:una|la|mi|otra|un)\s+)?alarma\b|^{_DESPERTAR}\b")
_RE_REM_CREAR = re.compile(
    rf"^(?:{_VERBO_CREAR}\s+)?(?:(?:un|el|mi|otro)\s+)?recordatorio\b(?!\s+completado)")
_RE_AVISAME = re.compile(r"^av[ií]s(?:ame|enme)\b")

_RE_DISPARADOR = re.compile(
    rf"^(?:(?:{_VERBO_CREAR}\s+)?(?:(?:una|la|mi|otra|un|el|otro)\s+)?(?:alarma|recordatorio)\s*"
    rf"|{_DESPERTAR}\s*|av[ií]s(?:ame|enme)\s*|recu[eé]rdame\s*|recuerda(?:me)?\s*)")
# Restos de gramática al quitar fecha/duración: "que", "de", "a", "para"…
_RE_RELLENO_INICIO = re.compile(r"^(?:que\s+|de\s+|a\s+|para\s+)+")
_RE_RELLENO_FIN = re.compile(r"(?:\s+(?:de|a|para|el|la|que|y))+$")


def _limpiar_mensaje(texto: str) -> str:
    texto = re.sub(r"\s{2,}", " ", texto).strip(" ,.")
    texto = _RE_RELLENO_INICIO.sub("", texto)
    texto = _RE_RELLENO_FIN.sub("", texto)
    return texto.strip(" ,.")


def _sin_disparador(texto: str) -> str:
    return _RE_DISPARADOR.sub("", texto.strip())


def _interpretar(texto: str) -> dict:
    """
    Separa CUÁNDO (recurrencia, duración, fecha, hora) de QUÉ (el mensaje).
    `texto` ya viene sin disparador ("pon una alarma", "recuérdame"…).
    """
    original = texto
    repetir, texto = _extraer_recurrencia(texto)
    dur = None if repetir else _RE_DURACION.search(texto)
    hora = None if dur else _RE_HORA.search(texto)
    # La fecha se busca con la hora tapada: en "a las 6 de la mañana" el
    # "mañana" es la franja, no el día (antes se iba a mañana).
    tapado = texto if not hora else texto[:hora.start()] + " " * len(hora.group(0)) + texto[hora.end():]
    fecha = None if (repetir or dur) else _RE_FECHA.search(tapado)
    resto = texto
    for a, b in sorted((x.span() for x in (dur, fecha, hora) if x), reverse=True):
        resto = resto[:a] + " " + resto[b:]
    minutos = None
    if dur:
        cantidad = float(dur.group("n").replace(",", "."))
        unidad = dur.group("u")
        minutos = cantidad * next(f for k, f in _FACTOR_MIN.items() if unidad.startswith(k))
    if repetir:
        texto_fecha = hora.group(0) if hora else ""
    else:
        texto_fecha = " ".join(x.group(0) for x in (fecha, hora) if x)
        if hora and not fecha:
            texto_fecha = "hoy " + texto_fecha  # solo hora → hoy (o mañana si ya pasó)
    return {
        "texto": original, "repetir": repetir, "minutos": minutos,
        "tiene_hora": bool(hora or dur),
        "tiene_cuando": bool(repetir or dur or fecha or hora),
        "texto_fecha": texto_fecha, "mensaje": _limpiar_mensaje(resto),
    }


def _crear(ctx, texto: str, tipo: str) -> None:
    _guardar(ctx, _interpretar(_sin_disparador(texto)), tipo)


def _guardar(ctx, p: dict, tipo: str) -> None:
    alarma = tipo == "alarma"
    # Lo que falte se pregunta en vez de fallar ("pon una alarma" → "¿A qué hora?").
    falta_cuando = not p["tiene_hora"] if alarma else not p["tiene_cuando"]
    if falta_cuando:
        ctx.ask("¿A qué hora?" if alarma else "¿Para cuándo?",
                lambda r: _completar_cuando(ctx, p, tipo, r))
        return
    if not p["mensaje"] and not alarma:
        ctx.ask("¿Qué quieres que te recuerde?",
                lambda r: _guardar(ctx, {**p, "mensaje": _limpiar_mensaje(r)}, tipo))
        return
    if p["minutos"] is not None:
        if alarma:
            ctx.recordatorios.agregar_en(p["mensaje"], p["minutos"], tipo="alarma")
        else:
            _programar(ctx, p["mensaje"], p["minutos"])
        return
    ctx.recordatorios.agregar(p["mensaje"], p["texto_fecha"], repetir=p["repetir"], tipo=tipo)


def _completar_cuando(ctx, p: dict, tipo: str, respuesta: str) -> None:
    """Respuesta a "¿A qué hora?" / "¿Para cuándo?": "a las 7", "7:30 pm", "mañana", "siete"."""
    clave = "tiene_hora" if tipo == "alarma" else "tiene_cuando"
    for extra in (respuesta, normalize("a las " + respuesta)):
        q = _interpretar(f"{p['texto']} {extra}")
        if q[clave]:
            # El mensaje es el de la frase original, no restos de la respuesta.
            _guardar(ctx, {**q, "mensaje": p["mensaje"]}, tipo)
            return
    ctx.say("No entendí la hora. Dilo otra vez, por ejemplo: pon una alarma a las 7 de la mañana.")


def _recordar(ctx, m):
    _crear(ctx, m.text, "recordatorio")


def _alarma(ctx, m):
    _crear(ctx, m.text, "alarma")


def _quitar_alarma(ctx, m):
    rec = ctx.recordatorios
    if rec.alarma_sonando:
        rec.detener_alarma()
        return
    rec.borrar_alarma(m.text)


def _posponer_alarma(ctx, m):
    n = re.search(r"\b(\d+)\s*minutos?", m.text)
    ctx.recordatorios.posponer_alarma(float(n.group(1)) if n else None)


def _programar(ctx, mensaje: str, mins: float) -> None:
    if mins <= 0:
        mins = 5.0
    if mins > _MAX_REM_MINS:
        ctx.say("Es demasiado tiempo. Lo programo para dentro de 24 horas.")
        mins = float(_MAX_REM_MINS)
    ctx.scheduler.schedule_in(mensaje, mins, kind="recordatorio")
    ctx.say(ctx.persona.recordatorio_creado(mensaje, mins))
    ctx.registrar_actividad(f"Programó recordatorio: {mensaje}")


# Matchers (palabra clave + estructura; ver _RE_ALARMA_CREAR).
def _m_alarma(texto: str):
    return {} if _RE_ALARMA_CREAR.search(texto) else None


def _m_recordatorio(texto: str):
    if _RE_REM_CREAR.search(texto):
        return {}
    # "avísame" solo si dice cuándo ("avísame si llueve" no es un recordatorio).
    if _RE_AVISAME.search(texto) and (_RE_HORA.search(texto) or _RE_DURACION.search(texto)
                                      or _RE_FECHA.search(texto)):
        return {}
    return None


_RE_QUITAR_ALARMA = re.compile(
    r"^(?:ya\s+)?(?:apaga|ap[aá]ga|det[eé]n|para|quita|borra|cancela|elimina|desactiva|silencia|calla)"
    r"(?:la|las|me)?\s+(?:(?:la|las|mi|mis|el|todas\s+(?:las|mis))\s+)?alarmas?\b")
_RE_POSPONER_INICIO = re.compile(r"^(?:pos?p[oó]n\w*|aplaza\w*|retrasa\w*)\b")


def _listar(ctx, m):
    ctx.recordatorios.listar()


def _completar(ctx, m):
    for kw in ("recordatorio completado ", "marcar recordatorio ", "completar recordatorio "):
        if kw in m.text:
            texto = m.text.split(kw, 1)[-1].strip()
            if texto:
                ctx.recordatorios.completar(texto)
            return


class RemindersSkill(Skill):
    name = "reminders"
    category = "recordatorios"

    def intents(self, ctx):
        return [
            IntentSpec(name="alarma.posponer", priority=73,
                       matcher=lambda t: {} if _RE_POSPONER_INICIO.search(t) and (
                           "alarma" in t or getattr(getattr(ctx, "recordatorios", None),
                                                   "alarma_sonando", False)) else None,
                       handler=_posponer_alarma,
                       description="Pospone la alarma que está sonando (5 minutos o los que digas)",
                       aliases=("pospón la alarma",),
                       examples=("pospón la alarma", "pospón la alarma 10 minutos")),
            IntentSpec(name="alarma.quitar", priority=74,
                       matcher=regex(_RE_QUITAR_ALARMA.pattern),
                       handler=_quitar_alarma,
                       description="Apaga la alarma que suena, o quita una alarma puesta",
                       aliases=("apaga la alarma", "quita la alarma de las 7"),
                       examples=("apaga la alarma", "quita la alarma de las 7",
                                 "borra todas las alarmas")),
            IntentSpec(name="alarma.listar", priority=75,
                       matcher=contains_any(("mis alarmas", "qué alarmas", "que alarmas",
                                             "tengo alarmas", "tengo alguna alarma",
                                             "alarmas puestas", "alarmas activas",
                                             "lista de alarmas", "cuáles alarmas",
                                             "cuales alarmas")),
                       handler=lambda ctx, m: ctx.recordatorios.listar_alarmas(),
                       description="Dice qué alarmas tienes puestas",
                       aliases=("mis alarmas",),
                       examples=("mis alarmas", "qué alarmas tengo")),
            IntentSpec(name="alarma.crear", priority=81,
                       matcher=_m_alarma, handler=_alarma,
                       description="Pon una alarma: suena hasta que digas 'ya' o 'pospón'",
                       aliases=("pon una alarma a las 7",),
                       examples=("pon una alarma a las 9:30 pm", "despiértame mañana a las 6",
                                 "pon una alarma en 20 minutos",
                                 "pon una alarma entre semana a las 6:30")),
            IntentSpec(name="rem.crear", priority=82,
                       matcher=_m_recordatorio, handler=_recordar,
                       description="Pon un recordatorio ('pon un recordatorio a las 6:45 de la tarde')",
                       aliases=("pon un recordatorio mañana a las 9 de pagar la luz",),
                       examples=("pon un recordatorio a las 6:45 de la tarde",
                                 "crea un recordatorio el viernes a las 10 para la junta",
                                 "avísame a las 4 que salga")),
            IntentSpec(name="rem.minutos", priority=360,
                       matcher=lambda t: {} if (("recuerd" in t or "recuérd" in t)
                                                 and _RE_DURACION.search(t)) else None,
                       handler=_recordar,
                       description="Recordatorio en N minutos u horas (persiste aunque reinicies)",
                       aliases=("recuerda llamar a ana en 10 minutos",),
                       examples=("recuerda llamar a Ana en 10 minutos",
                                 "recuérdame en 2 horas sacar la ropa")),
            IntentSpec(name="rem.fecha", priority=370,
                       matcher=contains_any(("recuerda", "recuérdame", "recuerdame")),
                       handler=_recordar,
                       description="Recordatorio para una fecha (mañana, el 15 de julio...)",
                       aliases=("recuerda pagar la luz mañana",),
                       examples=("recuerda pagar la luz el 15 de julio",
                                 "recuérdame la cita mañana")),
            IntentSpec(name="rem.listar", priority=380,
                       matcher=contains_any(("mis recordatorios", "lista de recordatorios",
                                             "qué recordatorios tengo", "que recordatorios tengo",
                                             "recordatorios pendientes")),
                       handler=_listar,
                       description="Lista tus recordatorios pendientes",
                       aliases=("mis recordatorios",),
                       examples=("mis recordatorios",)),
            IntentSpec(name="rem.borrar", priority=355,
                       matcher=regex(r"^(?:borra|elimina|cancela|quita)\s+(?:el\s+|mi\s+)?"
                                     r"recordatorio\s+(?:de\s+|del\s+|para\s+)?(?P<q>.+)$"),
                       handler=lambda ctx, m: ctx.recordatorios.borrar(m.slot("q", "")),
                       description="Borra un recordatorio (y su serie, si se repite)",
                       aliases=("borra el recordatorio de la basura",),
                       examples=("borra el recordatorio de la basura",)),
            IntentSpec(name="rem.completar", priority=390,
                       matcher=contains_any(("recordatorio completado ", "marcar recordatorio ",
                                             "completar recordatorio ")),
                       handler=_completar,
                       description="Marca un recordatorio como completado",
                       aliases=("recordatorio completado pagar luz",),
                       examples=("recordatorio completado pagar luz",)),
        ]
