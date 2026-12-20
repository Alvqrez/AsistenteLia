#!/usr/bin/env python3
"""
respuestas.py — ¿El usuario dijo que sí? (única fuente para toda confirmación).

Antes cada skill tenía su lista y la buscaba como SUBCADENA: "así no",
"pon música" o "no, ya casi" contienen "si"/"sí" y confirmaban el apagado de
la PC. Aquí se comparan palabras completas, y hay dos niveles:

  • es_confirmacion — acciones riesgosas (apagar, borrar). TODA la frase debe
    ser una confirmación: "sí", "sí, apágala", "claro que sí".
  • es_afirmativo   — ofertas inofensivas ("¿abro también Discord?"). Basta con
    que la frase sea corta, empiece afirmando y no contenga una negación.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Iterable

_SI = frozenset("si claro confirmo confirmado dale hazlo ok okay adelante afirmativo "
                "correcto exacto supuesto simon".split())
# Solo valen para ofertas inofensivas: son demasiado comunes en una charla.
_SI_INFORMAL = frozenset("va vale sale orale porfa porfavor".split())
_RELLENO = frozenset("por favor porfa que la lo el los las ya pues mi pc computadora compu "
                     "lia estoy seguro segura ahora".split())
_NO = frozenset("no nop nel nunca jamas tampoco negativo espera todavia".split())
_NO_RELLENO = frozenset("gracias mejor para nada asi ya dejalo lia pues".split())

_MAX_PALABRAS = 5


def _palabras(texto: str) -> list[str]:
    plano = unicodedata.normalize("NFD", (texto or "").lower())
    plano = "".join(c for c in plano if not unicodedata.combining(c))
    return re.findall(r"\w+", plano)


def es_confirmacion(respuesta: str, extra: Iterable[str] = ()) -> bool:
    """Estricta: cada palabra de la frase confirma o es relleno."""
    palabras, extra = _palabras(respuesta), frozenset(extra)
    return (any(p in _SI or p in extra for p in palabras)
            and all(p in _SI or p in _RELLENO or p in extra for p in palabras))


def es_afirmativo(respuesta: str, extra: Iterable[str] = ()) -> bool:
    """Flexible: frase corta que empieza afirmando y sin ninguna negación."""
    palabras, extra = _palabras(respuesta), frozenset(extra)
    if not palabras or len(palabras) > _MAX_PALABRAS or _NO & set(palabras):
        return False
    if palabras[0] == "eso":  # "eso" / "eso es", pero no "eso dice el presidente"
        return len(palabras) <= 2
    primera = next((p for p in palabras if p not in ("pues", "por", "ay", "lia")), "")
    return primera in _SI or primera in _SI_INFORMAL or primera in extra


def es_negativo(respuesta: str) -> bool:
    """'no', 'mejor no', 'no gracias' — una negativa sin más contenido."""
    palabras = _palabras(respuesta)
    return (any(p in _NO for p in palabras) or palabras == ["para", "nada"]) and all(
        p in _NO or p in _NO_RELLENO for p in palabras)
