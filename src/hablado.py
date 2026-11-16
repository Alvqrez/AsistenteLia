#!/usr/bin/env python3
"""
hablado.py — Fechas y horas como se DICEN en español (para el TTS).

Única fuente de los nombres de días/meses y de las frases de hora: antes había
cuatro copias (mod_internet, mod_productividad, mod_recordatorios, exámenes) y
una usaba strftime("%B"), que en este Windows da los meses en inglés ("July").
"""

from __future__ import annotations

import datetime as _dt

DIAS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
MESES = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def _franja(hora24: int) -> str:
    if hora24 < 6:
        return "de la madrugada"
    if hora24 < 12:
        return "de la mañana"
    if hora24 < 19:
        return "de la tarde"
    return "de la noche"


def frase_hora(momento: _dt.datetime | _dt.time, omitir_en_punto: bool = False) -> str:
    """
    'las 6:05 de la mañana' (sin cero inicial: el TTS leía "cero seis").
    omitir_en_punto=True → 'las 8 de la mañana' en vez de 'las 8:00 …'.
    """
    h12 = momento.hour % 12 or 12
    minutos = "" if (omitir_en_punto and momento.minute == 0) else f":{momento.minute:02d}"
    return f"{'la' if h12 == 1 else 'las'} {h12}{minutos} {_franja(momento.hour)}"


def hora_hablada(hhmm: str) -> str:
    """'08:00' → 'las 8 de la mañana'; '17:30' → 'las 5:30 de la tarde'."""
    h, m = (int(x) for x in hhmm.split(":"))
    return frase_hora(_dt.time(h, m), omitir_en_punto=True)


def frase_fecha(momento: _dt.date) -> str:
    """'jueves 6 de noviembre'."""
    return f"{DIAS[momento.weekday()]} {momento.day} de {MESES[momento.month - 1]}"


def dia_mes(fecha: _dt.date) -> str:
    """'15 de julio'."""
    return f"{fecha.day} de {MESES[fecha.month - 1]}"


def fecha_relativa(fecha: _dt.date) -> str:
    """'hoy' / 'mañana' / 'el 15 de julio'."""
    hoy = _dt.date.today()
    if fecha == hoy:
        return "hoy"
    if fecha == hoy + _dt.timedelta(days=1):
        return "mañana"
    return f"el {dia_mes(fecha)}"
