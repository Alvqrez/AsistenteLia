#!/usr/bin/env python3
"""
spotify_ui.py — Da play al primer resultado de una búsqueda en Spotify.

Usa UI Automation (la interfaz de accesibilidad de Windows): busca el botón
"Reproducir" por su nombre y lo acciona, sin ratón ni teclado. Antes se
mandaban Tab + Enter a ciegas, y con la interfaz actual de Spotify el foco cae
en otro sitio: buscaba, pero no sonaba.

Cuidado con los resultados viejos: al buscar, la caja ya dice lo nuevo mientras
la lista aún es la de antes. Por eso se compara con lo que había (`foto`) y se
exige que la lista quede quieta entre dos lecturas.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger("lia.spotify_ui")

# Identificadores de UI Automation (UIAutomationClient.h).
_BOTON, _COMBO, _EDIT, _GRUPO = 50000, 50003, 50004, 50026
_PROP_TIPO, _PROP_NOMBRE, _PROP_VALOR, _PROP_ROL = 30003, 30005, 30045, 30101
_PATRON_INVOCAR = 10000
_DESCENDIENTES = 4

_RE_PLAY = re.compile(r"^(?:reproducir|play)\b", re.I)
_RE_SONANDO = re.compile(r"^(?:pausar|pausa|pause)\b", re.I)

_ESPERA_S = 20.0        # Spotify cerrado tarda en abrir y cargar
_MISMA_LISTA_S = 5.0    # pasado esto, la lista igual a la de antes ES la nueva
_POLL_S = 0.3


@dataclass(frozen=True)
class Resultados:
    """Lo que se ve en la página de búsqueda."""
    consulta: str               # texto de la caja de búsqueda
    botones: tuple              # nombres de los primeros botones de la lista
    boton: object = None        # el de reproducir/pausar del primer resultado
    nombre_boton: str = ""


def _igual(a: str, b: str) -> bool:
    def plano(t):
        return re.sub(r"\W+", " ", t.replace("+", " ").casefold()).strip()
    return plano(a) == plano(b)


def interpretar(elementos: list) -> Optional[Resultados]:
    """
    Resultados a partir de [(tipo, nombre, valor, elemento)] en orden de
    pantalla, o None si la página de búsqueda aún no está lista. En los grupos,
    `valor` es su rol ARIA.
    """
    # Los resultados van en el grupo "main". Antes están la biblioteca y el
    # reproductor, que tiene su propio "Reproducir". Por el nombre no se puede:
    # el título de la página cambia a la canción cuando suena algo.
    inicio = next((i for i, (t, _, v, _) in enumerate(elementos)
                   if t == _GRUPO and v == "main"), None)
    if inicio is None:
        return None
    consulta = next((v for t, _, v, _ in elementos[:inicio] if t == _COMBO and v), None)
    if consulta is None:
        # Según la versión la caja es Edit; la otra Edit es la dirección interna.
        consulta = next((v for t, _, v, _ in elementos[:inicio]
                         if t == _EDIT and v and "app.spotify.com" not in v), "")
    botones = [(n, e) for t, n, _, e in elementos[inicio:] if t == _BOTON and n]
    elegido = next(((n, e) for n, e in botones
                    if _RE_PLAY.match(n) or _RE_SONANDO.match(n)), None)
    if elegido is None:
        return None
    return Resultados(consulta, tuple(n for n, _ in botones[:8]), elegido[1], elegido[0])


def es_la_nueva(ahora: Resultados, antes: Optional[Resultados], consulta: str,
                transcurrido: float) -> bool:
    """¿`ahora` ya es la lista de `consulta`, y no la de la búsqueda anterior?"""
    if transcurrido > _MISMA_LISTA_S:
        return True
    if not _igual(ahora.consulta, consulta):
        return False
    return (antes is None or _igual(antes.consulta, consulta)
            or ahora.botones != antes.botones)


class PantallaSpotify:
    """Lee la ventana de Spotify. Usar entera dentro de un mismo hilo."""

    def __init__(self, hwnd: Callable[[], Optional[int]]) -> None:
        import comtypes
        import comtypes.client
        self._hwnd = hwnd
        comtypes.CoInitialize()
        self._descargar = comtypes.CoUninitialize
        try:
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as U
            self._U = U
            self._uia = comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
        except Exception:
            comtypes.CoUninitialize()
            raise

    def cerrar(self) -> None:
        self._uia = None
        self._descargar()

    def leer(self) -> Optional[Resultados]:
        hwnd = self._hwnd()
        if not hwnd:
            return None
        try:
            # La caché trae todo en un viaje; elemento a elemento tarda segundos.
            cache = self._uia.CreateCacheRequest()
            for prop in (_PROP_TIPO, _PROP_NOMBRE, _PROP_VALOR, _PROP_ROL):
                cache.AddProperty(prop)
            cache.AddPattern(_PATRON_INVOCAR)
            encontrados = self._uia.ElementFromHandle(hwnd).FindAllBuildCache(
                _DESCENDIENTES, self._uia.CreateTrueCondition(), cache)
            elementos = []
            for i in range(encontrados.Length):
                e = encontrados.GetElement(i)
                tipo = e.CachedControlType
                valor = (e.GetCachedPropertyValue(_PROP_VALOR) if tipo in (_COMBO, _EDIT)
                         else e.GetCachedPropertyValue(_PROP_ROL) if tipo == _GRUPO else "")
                elementos.append((tipo, e.CachedName or "", valor or "", e))
            return interpretar(elementos)
        except Exception as ex:  # COMError: la página cambió a media lectura
            logger.debug("Lectura de Spotify interrumpida: %s", ex)
            return None

    def pulsar(self, r: Resultados) -> None:
        patron = r.boton.GetCachedPattern(_PATRON_INVOCAR)
        patron.QueryInterface(self._U.IUIAutomationInvokePattern).Invoke()


def reproducir_primero(consulta: str, pantalla, buscar: Callable[[], None],
                       sonando: Callable[[], bool],
                       vigente: Callable[[], bool] = lambda: True,
                       espera_s: float = _ESPERA_S) -> bool:
    """
    Lanza la búsqueda y da play al primer resultado. True si quedó sonando (o
    si ya no hace falta porque el usuario pidió otra canción).
    """
    antes = pantalla.leer()
    buscar()
    inicio, previa = None, None
    limite = time.monotonic() + espera_s
    while time.monotonic() < limite:
        time.sleep(_POLL_S)
        if not vigente():
            return True
        ahora = pantalla.leer()
        if ahora is None:
            previa = None
            continue
        if inicio is None:
            inicio = time.monotonic()  # Spotify ya responde: empieza a contar
        if not es_la_nueva(ahora, antes, consulta, time.monotonic() - inicio):
            previa = None
            continue
        if previa is None or previa.botones != ahora.botones:
            previa = ahora  # aún se está pintando: exigir dos lecturas iguales
            continue
        if _RE_SONANDO.match(ahora.nombre_boton):
            return True  # ya es la que suena
        try:
            pantalla.pulsar(ahora)
        except Exception as ex:
            logger.debug("El botón cambió al pulsarlo: %s", ex)
            previa = None
            continue
        fin = time.monotonic() + 5.0
        while time.monotonic() < fin:
            time.sleep(_POLL_S)
            r = pantalla.leer()
            if sonando() or (r is not None and _RE_SONANDO.match(r.nombre_boton)):
                return True
        logger.warning("Spotify no empezó a sonar tras pulsar '%s'.", ahora.nombre_boton)
        return False
    logger.warning("No apareció el botón de reproducir para '%s'.", consulta)
    return False
