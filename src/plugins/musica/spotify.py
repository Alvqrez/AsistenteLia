#!/usr/bin/env python3
"""
spotify.py — Control de música por voz (Windows).

Reproducir/pausar/siguiente/anterior usan las teclas multimedia del sistema
(funcionan con Spotify, YouTube, VLC... lo que tenga el foco de medios).
El volumen es el maestro de Windows. "Qué canción está sonando" lee el título
de la ventana de Spotify ("Artista - Canción" cuando reproduce).

Prioridades 92–99: deben ganar a control.pausa (100), que captura la
subcadena "pausa".
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
import urllib.parse

from core.intent import IntentSpec
from core.matchers import any_of, contains_any, equals_any, regex, without
from core.skill import Skill

logger = logging.getLogger("lia.plugin.spotify")

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

# Teclas virtuales multimedia de Windows.
_VK_MEDIA_PLAY_PAUSE = 0xB3
_VK_MEDIA_NEXT = 0xB0
_VK_MEDIA_PREV = 0xB1
_KEYEVENTF_KEYUP = 0x0002


def _tecla(vk: int, veces: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(veces):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


def _titulo_spotify() -> str | None:
    """Título de la ventana principal de Spotify, o None si no está abierto."""
    if psutil is None:
        return None
    user32 = ctypes.windll.user32
    titulos: list[str] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            if psutil.Process(pid.value).name().lower() != "spotify.exe":
                return True
        except Exception:
            return True
        largo = user32.GetWindowTextLengthW(hwnd)
        if largo > 0:
            buf = ctypes.create_unicode_buffer(largo + 1)
            user32.GetWindowTextW(hwnd, buf, largo + 1)
            titulos.append(buf.value)
        return True

    user32.EnumWindows(_enum, 0)
    # Preferir el título "Artista - Canción" si existe.
    for t in titulos:
        if " - " in t:
            return t
    return titulos[0] if titulos else None


def _reproducir(ctx, m):
    _tecla(_VK_MEDIA_PLAY_PAUSE)
    ctx.say("Reproduciendo.")
    ctx.registrar_actividad("Reproducir/pausar música")


def _pausar(ctx, m):
    _tecla(_VK_MEDIA_PLAY_PAUSE)
    ctx.say("Música pausada.")
    ctx.registrar_actividad("Pausó la música")


def _siguiente(ctx, m):
    _tecla(_VK_MEDIA_NEXT)
    ctx.say("Siguiente canción.")


def _anterior(ctx, m):
    _tecla(_VK_MEDIA_PREV)
    ctx.say("Canción anterior.")


# Volumen del SISTEMA vía services.sistema_win: exacto con pycaw (y dice el
# nivel); sin pycaw, cae a las teclas multimedia como antes.
_PASO_VOLUMEN = 10


def _decir_volumen(ctx, nivel, por_defecto: str) -> None:
    ctx.say(f"Volumen al {nivel} por ciento." if nivel is not None else por_defecto)


def _subir_volumen(ctx, m):
    from services import sistema_win
    _decir_volumen(ctx, sistema_win.cambiar_volumen(+_PASO_VOLUMEN), "Volumen arriba.")


def _bajar_volumen(ctx, m):
    from services import sistema_win
    _decir_volumen(ctx, sistema_win.cambiar_volumen(-_PASO_VOLUMEN), "Volumen abajo.")


def _volumen_a(ctx, m):
    from services import sistema_win
    try:
        pct = int(m.slot("pct", "50"))
    except ValueError:
        pct = 50
    ctx.say(f"Volumen al {sistema_win.fijar_volumen(pct)} por ciento.")


def _cancion_actual(ctx, m):
    titulo = _titulo_spotify()
    if titulo is None:
        ctx.say("No veo Spotify abierto.")
        return
    if " - " in titulo:
        artista, cancion = titulo.split(" - ", 1)
        ctx.say(f"Suena {cancion}, de {artista}.")
    else:
        ctx.say("Spotify está abierto pero no está reproduciendo nada.")


# ── Búsqueda y reproducción por nombre ───────────────────────────────────────

def _hwnd_spotify() -> int | None:
    """Devuelve el hwnd de la ventana principal de Spotify, o None."""
    if psutil is None:
        return None
    user32 = ctypes.windll.user32
    resultado: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _enum(hwnd, _):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = ctypes.c_ulong()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            if psutil.Process(pid.value).name().lower() == "spotify.exe":
                largo = user32.GetWindowTextLengthW(hwnd)
                if largo > 3:
                    resultado.append(hwnd)
                    return False
        except Exception:
            pass
        return True

    user32.EnumWindows(_enum, 0)
    return resultado[0] if resultado else None


_RE_MULETILLA_INICIO = re.compile(
    r"^(?:"
    # "la canción (de) X", "el tema X" — pero no "canción del mariachi".
    r"(?:la\s+|el\s+|una\s+|un\s+)?(?:canci[oó]n|rola|tema|pista)\s+(?!del\s)"
    r"(?:de\s+|que\s+se\s+llama\s+|llamada\s+)?"
    # "canciones de X", "la playlist de X", "algo de X", "la de X": con "de"
    # obligatorio, para no comerse "música ligera".
    r"|(?:(?:la|las|el|los|una|unas|un|unos|mi)\s+)?"
    r"(?:canciones|rolas|temas|m[uú]sica|playlist|lista(?:\s+de\s+reproducci[oó]n)?|"
    r"disco|[aá]lbum)\s+de\s+"
    r"|(?:algo|un\s+poco|la|las|una|unas)\s+de\s+"
    r")"
)
# "en" suelto: a "pon reptilia en Spotify" a veces le falta la última palabra.
_RE_MULETILLA_FIN = re.compile(r"\s+(?:canci[oó]n|rola|tema|en)$")


def _limpiar_query(query: str) -> str:
    """'la canción bohemian rhapsody' / 'bohemian rhapsody canción' → 'bohemian rhapsody'."""
    q = _RE_MULETILLA_INICIO.sub("", query.strip())
    q = _RE_MULETILLA_FIN.sub("", q)
    return q.strip(" ,.") or query.strip()


# " de " entre canción y artista. Con artículo o posesivo detrás casi siempre es
# parte del título ("hijo de la luna", "amor de mis amores"): no se separa.
_RE_DE_ARTISTA = re.compile(
    r"^(?P<cancion>.+)\s+de\s+(?!(?:la|el|lo|las|los|un|una|mi|mis|tu|tus|su|sus)\s)(?P<artista>.+)$")


def _consulta_spotify(texto: str) -> tuple[str, str]:
    """
    (lo que se busca, lo que Lia dice). Spotify busca mejor "reptilia the
    strokes" que "reptilia de the strokes"; al hablar, el "de" se conserva.
    """
    dicho = _limpiar_query(texto)
    m = _RE_DE_ARTISTA.match(dicho)
    return (f"{m['cancion']} {m['artista']}" if m else dicho), dicho


def _abrir_busqueda_spotify(query: str) -> None:
    encoded = urllib.parse.quote(query)
    os.startfile(f"spotify:search:{encoded}")


# Sube con cada petición: si pides otra canción mientras la anterior aún carga,
# la vieja se retira en vez de pulsar play encima de la nueva.
_peticion = 0


def _dar_play(ctx, query: str, dicho: str) -> None:
    """Busca `query` y reproduce el primer resultado (en su propio hilo)."""
    global _peticion
    _peticion += 1
    mia = _peticion

    def _run():
        from services import spotify_ui
        titulo_antes = _titulo_spotify()

        def _sonando() -> bool:
            # Al sonar, el título pasa de "Spotify Premium" a "Artista - Canción".
            titulo = _titulo_spotify() or ""
            return " - " in titulo and titulo != titulo_antes

        try:
            pantalla = spotify_ui.PantallaSpotify(_hwnd_spotify)
        except Exception as ex:
            logger.error("UI Automation no disponible: %s", ex)
            _abrir_busqueda_spotify(query)
            ok = False
        else:
            try:
                ok = spotify_ui.reproducir_primero(
                    query, pantalla,
                    buscar=lambda: _abrir_busqueda_spotify(query),
                    sonando=_sonando,
                    vigente=lambda: mia == _peticion)
            except Exception as ex:
                logger.error("No se pudo reproducir '%s': %s", query, ex)
                ok = False
            finally:
                pantalla.cerrar()
        if not ok:
            ctx.say(f"Busqué {dicho}, pero no pude darle play.")

    threading.Thread(target=_run, daemon=True, name="LiaSpotify").start()


def _buscar_spotify(ctx, m):
    query, dicho = _consulta_spotify(m.slot("query", ""))
    if not query:
        ctx.say("¿Qué quieres buscar en Spotify?")
        return
    _abrir_busqueda_spotify(query)
    ctx.say(f"Buscando {dicho} en Spotify.")
    ctx.registrar_actividad(f"Búsqueda en Spotify: {query}")


def _poner_spotify(ctx, m):
    poner_en_spotify(ctx, m.slot("query", ""))


def poner_en_spotify(ctx, texto: str) -> None:
    query, dicho = _consulta_spotify(texto)
    if not query:
        ctx.say("¿Qué canción quieres poner en Spotify?")
        return
    ctx.say(f"Poniendo {dicho} en Spotify.")
    _dar_play(ctx, query, dicho)
    ctx.registrar_actividad(f"Poner en Spotify: {query}")


def _poner_cancion_artista_spotify(ctx, m):
    # Se vuelve a unir: "la canción de 505" llega partida como "la canción" + "505".
    poner_en_spotify(ctx, f"{m.slot('cancion', '')} de {m.slot('artista', '')}")


class SpotifySkill(Skill):
    name = "spotify"
    category = "musica"

    def intents(self, ctx):
        return [
            # Prioridad 85–87: más específicos que files.buscar (250) y apps.abrir (270).
            IntentSpec(
                name="musica.spotify_cancion_artista", priority=85,
                matcher=regex(
                    r"(?:pon|ponme|reproduce)\s+(?P<cancion>.+?)\s+de\s+(?P<artista>.+?)\s+en\s+spotify"
                ),
                handler=_poner_cancion_artista_spotify,
                description="Busca una canción de un artista concreto en Spotify y la reproduce",
                aliases=("pon bohemian rhapsody de queen en spotify",),
                examples=(
                    "pon bohemian rhapsody de queen en spotify",
                    "reproduce flowers de miley cyrus en spotify",
                ),
            ),
            IntentSpec(
                name="musica.spotify_poner", priority=86,
                matcher=regex(
                    r"(?:pon|ponme|reproduce)\s+(?P<query>.+?)\s+en\s+spotify"
                ),
                handler=_poner_spotify,
                description="Busca una canción o álbum en Spotify y reproduce el primer resultado",
                aliases=("pon bohemian rhapsody en spotify",),
                examples=(
                    "pon bohemian rhapsody en spotify",
                    "ponme reggaeton en spotify",
                    "reproduce lo que sea en spotify",
                ),
            ),
            IntentSpec(
                name="musica.spotify_buscar", priority=87,
                matcher=regex(
                    r"(?:busca|buscar|encuentra)\s+(?P<query>.+?)\s+en\s+spotify"
                ),
                handler=_buscar_spotify,
                description="Busca una canción, artista o álbum en Spotify (sin auto-reproducir)",
                aliases=("busca queen en spotify",),
                examples=(
                    "busca queen en spotify",
                    "busca bohemian rhapsody en spotify",
                    "encuentra bad bunny en spotify",
                ),
            ),
            IntentSpec(
                name="musica.volumen_a", priority=92,
                matcher=regex(r"volumen\s+al?\s+(?P<pct>\d{1,3})"),
                handler=_volumen_a,
                description="Fija el volumen del sistema a un porcentaje",
                aliases=("volumen al 50",),
                examples=("volumen al 50", "pon el volumen a 30"),
            ),
            IntentSpec(
                name="musica.subir_volumen", priority=93,
                matcher=any_of(
                    contains_any(("sube el volumen", "sube volumen",
                                  "más volumen", "mas volumen", "súbele", "subele")),
                    equals_any(("sube", "más fuerte", "mas fuerte", "más alto", "mas alto"))),
                handler=_subir_volumen,
                description="Sube el volumen del sistema",
                aliases=("sube volumen", "sube el volumen"),
                examples=("sube el volumen",),
            ),
            IntentSpec(
                name="musica.bajar_volumen", priority=94,
                matcher=any_of(
                    contains_any(("baja el volumen", "baja volumen",
                                  "menos volumen", "bájale", "bajale")),
                    equals_any(("baja", "más bajito", "mas bajito", "más bajo", "mas bajo"))),
                handler=_bajar_volumen,
                description="Baja el volumen del sistema",
                aliases=("baja volumen", "baja el volumen"),
                examples=("baja el volumen",),
            ),
            IntentSpec(
                name="musica.pausar", priority=95,
                matcher=contains_any(("pausa la música", "pausa la musica",
                                      "pausa la canción", "pausa la cancion",
                                      "pausa música", "pausa musica",
                                      "pausa spotify", "detén la canción",
                                      "deten la cancion", "detén la música",
                                      "deten la musica")),
                handler=_pausar,
                description="Pausa la música que está sonando",
                aliases=("pausa la música", "pausa spotify"),
                examples=("pausa la música", "detén la canción"),
            ),
            IntentSpec(
                name="musica.reproducir", priority=96,
                matcher=any_of(
                    contains_any(("reproduce música", "reproduce musica",
                                  "reproduce la música", "reproduce la musica",
                                  "reproduce spotify", "reproduce en spotify",
                                  "pon música", "pon musica",
                                  "pon spotify", "play spotify",
                                  "reanuda la música", "reanuda la musica",
                                  "dale play", "continúa la música",
                                  "continua la musica")),
                    # Formas cortas reales del log de no reconocidos.
                    equals_any(("reproduce", "play", "reanuda", "reanudar",
                                "continúa", "continua", "dale play"))),
                handler=_reproducir,
                description="Reproduce o reanuda la música",
                aliases=("reproduce música", "pon música", "reproduce spotify"),
                examples=("reproduce música", "dale play", "reproduce spotify", "pon spotify"),
            ),
            IntentSpec(
                name="musica.siguiente", priority=97,
                matcher=any_of(
                    contains_any(("siguiente canción", "siguiente cancion",
                                  "salta la canción", "salta la cancion",
                                  "cambia la canción", "cambia la cancion",
                                  "cambia de canción", "cambia de cancion",
                                  "siguiente tema", "pasa la canción",
                                  "pasa la cancion", "otra canción", "otra cancion",
                                  "pon otra")),
                    # "salta" / "salta la" aparecían en el log de no reconocidos.
                    equals_any(("salta", "salta la", "sáltala", "saltala",
                                "siguiente", "la siguiente", "la que sigue",
                                "cámbiala", "cambiala", "otra", "pásala", "pasala"))),
                handler=_siguiente,
                description="Salta a la siguiente canción",
                aliases=("siguiente canción",),
                examples=("siguiente canción", "salta la canción"),
            ),
            IntentSpec(
                name="musica.anterior", priority=98,
                matcher=any_of(
                    contains_any(("canción anterior", "cancion anterior",
                                  "anterior canción", "anterior cancion",
                                  "regresa la canción", "regresa la cancion",
                                  "tema anterior")),
                    equals_any(("anterior", "la anterior", "regrésala", "regresala"))),
                handler=_anterior,
                description="Vuelve a la canción anterior",
                aliases=("canción anterior",),
                examples=("canción anterior",),
            ),
            IntentSpec(
                name="musica.cancion_actual", priority=99,
                matcher=contains_any(("qué canción está sonando", "que cancion esta sonando",
                                      "qué canción suena", "que cancion suena",
                                      "qué está sonando", "que esta sonando",
                                      "quién canta", "quien canta",
                                      "cómo se llama esta canción",
                                      "como se llama esta cancion")),
                handler=_cancion_actual,
                description="Dice qué canción está sonando en Spotify y quién la canta",
                aliases=("qué canción está sonando", "quién canta"),
                examples=("qué canción está sonando", "quién canta esta canción"),
            ),
            # "reproduce X" sin decir dónde → Spotify. Va al final (99, tras las
            # órdenes de arriba) y cede lo que nombra otro sitio.
            IntentSpec(
                name="musica.reproducir_cancion", priority=99,
                matcher=without(
                    regex(r"^reproduce\s+(?P<query>.+)$"),
                    (" en youtube", "youtube ", " en spotify")),
                handler=_poner_spotify,
                description="Busca en Spotify y reproduce, sin tener que decir 'en Spotify'",
                aliases=("reproduce bohemian rhapsody de queen",),
                examples=("reproduce bohemian rhapsody de queen", "reproduce 505"),
            ),
        ]
