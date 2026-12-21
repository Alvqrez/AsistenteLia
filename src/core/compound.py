#!/usr/bin/env python3
"""
compound.py — Comandos compuestos ("doble instrucción").

    "abre spotify y reproduce bohemian rhapsody"
    "abre google y busca recetas de pasta"
    "abre youtube y pon lofi"
    "abre spotify y sube el volumen"
    "abre discord, luego modo estudio"

Reemplaza al antiguo IntentRouter._try_split_compound, que cortaba en CADA
" y " y no sabía que "reproduce X", tras "abre spotify", se refiere a Spotify.

Reglas (todas deterministas, sin IA):

1. **Solo se corta donde empieza otra orden.** Separadores: "y", "y luego",
   "y después", "luego", "después", "además" o una coma, y SOLO si la palabra
   que sigue es un verbo de orden (abre, pon, busca, sube…). Así
   "pon a bad bunny y feid" o "busca tom y jerry" no se rompen.
2. **Cada parte debe ser un comando reconocido.** Si una parte no lo es, se
   vuelve a pegar a la anterior (el separador era parte del texto).
3. **Contexto de app.** Tras "abre spotify/youtube/google", una orden genérica
   ("reproduce X", "busca X", "pon X") se reescribe a "… en spotify" (o
   youtube/google). Si la orden reescrita ya abre esa app por sí misma (buscar
   en Spotify lanza Spotify; buscar en Google abre el navegador), el "abre X"
   se omite para no duplicar ventanas/pestañas.
4. **Espera a la app.** Si un paso abre una app y el siguiente depende de ella
   ("abre spotify y pon música"), se espera a que su ventana aparezca.
5. **Intenciones atómicas** (IntentSpec.atomic: crear alias/macro) nunca se
   dividen: envuelven otros comandos con su propia " y ".
6. **Control de la música.** Tras "abre spotify/youtube", "pausa", "para" o
   "sigue" son para la música: sueltas, esas palabras pausan a Lia.
7. **Resto desconocido.** "abre whatsapp y manda un mensaje a ana": se abre la
   app y se avisa de lo que no se entendió, en vez de buscar una app llamada
   "whatsapp y manda un mensaje a ana".
8. Si un paso hace una pregunta (deja una acción pendiente), la cadena se
   detiene: la respuesta del usuario manda.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Callable, Optional

from core.intent import IntentMatch

logger = logging.getLogger("lia.compound")

# Separador + palabra siguiente. El grupo "sig" es la primera palabra de la
# orden siguiente (se valida contra VERBOS_ORDEN).
_SEP_RX = re.compile(
    r"(?:\s*,\s*|\s+)"
    r"(?:y\s+(?:también|tambien|luego|después|despues|además|ademas)|"
    r"luego|después|despues|además|ademas|y)\s+"
    r"|\s*,\s+"
)

# Primeras palabras que indican una ORDEN nueva (imperativo tú/usted y
# preguntas típicas). Lista cerrada a propósito: es lo que hace preciso el corte.
VERBOS_ORDEN = frozenset("""
    abre abra ábreme abreme cierra cierre ciérrame cierrame
    pon ponme ponga ponte reproduce reproduzca toca
    busca busque búscame buscame encuentra
    sube suba baja baje pausa pausate páusate silencia
    activa active desactiva desactive enciende apaga apague bloquea
    crea cree anota apunta agrega añade guarda
    recuérdame recuerdame recuerda dime dame muestra muéstrame muestrame
    minimiza maximiza cambia enfoca ejecuta corre inicia lanza
    traduce calcula convierte mira revisa checa lee limpia optimiza
    escribe teclea haz salta siguiente modo qué cuál cuánto cuántos cuántas
    cómo dónde
""".split())

# Lo que sigue a estos verbos es texto libre hasta el final: no se divide
# ("abre el bloc de notas y escribe compra pan y abre la puerta" son 2 órdenes).
_VERBOS_LITERALES = frozenset({"escribe", "teclea"})

# Cómo se llama en la barra de título lo que se dice de otra forma.
_TITULO_VENTANA = {"vs code": "visual studio code", "vscode": "visual studio code",
                   "notepad": "bloc de notas", "bloc": "bloc de notas",
                   "notas": "bloc de notas"}

# Verbos que la siguiente app puede heredar: "abre spotify y discord",
# "cierra chrome y whatsapp".
_VERBOS_HEREDABLES = frozenset({"abre", "abrir", "lanza", "inicia", "cierra", "cerrar", "mata"})

# Intenciones "comodín": si la parte siguiente solo coincide con estas, se
# intenta la versión con contexto de app (más específica).
# apps.abrir entra porque su trigger "pon " captura "pon <canción>".
_INTENTS_GENERICOS = frozenset({"files.buscar", "apps.abrir",
                                "musica.reproducir_cancion"})

# Tras abrir una app de música, estas órdenes sueltas son para ella. Fuera de
# ese contexto "pausa"/"para" pausan a Lia (control.pausa).
_CONTEXTOS_MUSICA = frozenset({"spotify", "youtube"})
_ORDENES_MUSICA = {
    **dict.fromkeys(("pausa", "pausala", "páusala", "para", "párala", "parala",
                     "detente", "detenla", "deténla"), "pausa la música"),
    **dict.fromkeys(("sigue", "síguele", "siguele", "continúa", "continua",
                     "reanuda", "reanúdala", "reanudala", "play"), "reanuda la música"),
}


@dataclass(frozen=True)
class _ContextoApp:
    sufijo: str
    verbos: frozenset
    # Intenciones que ya abren la app por sí solas → el "abre X" sobra.
    absorbe: frozenset


_CONTEXTOS = {
    "spotify": _ContextoApp(
        " en spotify",
        frozenset({"pon", "ponme", "reproduce", "toca", "busca", "búscame",
                   "buscame", "encuentra"}),
        frozenset({"musica.spotify_poner", "musica.spotify_buscar",
                   "musica.spotify_cancion_artista"}),
    ),
    "youtube": _ContextoApp(
        " en youtube",
        frozenset({"pon", "ponme", "reproduce", "busca", "búscame", "buscame",
                   "mira", "encuentra"}),
        frozenset({"internet.youtube"}),
    ),
    "google": _ContextoApp(
        " en google",
        frozenset({"busca", "búscame", "buscame", "encuentra"}),
        frozenset({"files.buscar"}),
    ),
}
_APP_A_CONTEXTO = {
    "spotify": "spotify", "youtube": "youtube",
    "google": "google", "chrome": "google", "navegador": "google",
    "edge": "google", "firefox": "google", "brave": "google",
    "opera": "google", "internet": "google",
}

# "abre spotify", "abre la app de spotify", "inicia el navegador"…
_RE_ABRIR_APP = re.compile(
    r"^(?:abre|abra|ábreme|abreme|inicia|lanza|entra a|ve a)\s+"
    r"(?:el\s+|la\s+|mi\s+)?"
    r"(?:app\s+de\s+|aplicaci[oó]n\s+de\s+|p[aá]gina\s+de\s+)?"
    r"(?P<app>[\wáéíóúñ]+)$"
)

_ESPERA_APP_MAX = 8.0     # s máximos esperando la ventana de la app
_ESPERA_APP_EXTRA = 1.0   # s de margen para que la app termine de cargar


@dataclass
class Paso:
    texto: str
    match: Optional[IntentMatch]       # None: resto que no se entendió (se avisa)
    esperar_app: Optional[str] = None  # nombre a buscar en títulos de ventana


def _primera_palabra(texto: str) -> str:
    partes = texto.split(maxsplit=1)
    return partes[0] if partes else ""


class CompoundPlanner:
    """Convierte un texto en una lista de Pasos, o None si no es compuesto."""

    def __init__(self, match: Callable[[str], Optional[IntentMatch]],
                 normalize: Callable[[str], str]):
        self._match = match
        self._normalize = normalize

    # ── 1-2. Segmentación ─────────────────────────────────────────────────
    def _es_nombre_de_app(self, texto: str) -> bool:
        m = self._match(self._normalize(texto.strip(" ,")))
        return m is not None and m.name == "apps.abrir_por_nombre"

    def _segmentar(self, texto: str) -> list[tuple[int, int, bool]]:
        """
        Spans (inicio, fin, hereda_verbo) de cada orden candidata.

        hereda_verbo: "abre spotify y discord" → "discord" no empieza con verbo,
        pero ES una app conocida → se corta y hereda el verbo ("abre discord").
        Solo con apps conocidas: "busca tom y jerry" no se toca.
        """
        separadores = list(_SEP_RX.finditer(texto))
        spans, inicio, hereda = [], 0, False
        # Verbo del segmento en curso; en uno heredado ("discord" en "abre
        # spotify, discord y whatsapp") sigue valiendo el de antes ("abre").
        verbo_vigente = ""
        ctx_nombre: Optional[str] = None
        for i, m in enumerate(separadores):
            if not texto[inicio:m.start()].strip():
                continue
            if _primera_palabra(self._limpio(texto, (inicio, m.start()))) in _VERBOS_LITERALES:
                break
            if not hereda:
                previo = self._limpio(texto, (inicio, m.start()))
                verbo_vigente = _primera_palabra(previo)
                nuevo_ctx, app = self._contexto_de(previo)
                if app is not None:
                    ctx_nombre = nuevo_ctx
            resto = self._normalize(texto[m.end():])
            fin_sig = separadores[i + 1].start() if i + 1 < len(separadores) else len(texto)
            # "para" y "sigue" no son verbos de orden (serían cortes falsos en
            # "anota pan y para la cena"): solo cuentan enteras y con música.
            if (_primera_palabra(resto) in VERBOS_ORDEN
                    or (ctx_nombre in _CONTEXTOS_MUSICA
                        and self._limpio(texto, (m.end(), fin_sig)) in _ORDENES_MUSICA)):
                spans.append((inicio, m.start(), hereda))
                inicio, hereda = m.end(), False
            elif (verbo_vigente in _VERBOS_HEREDABLES
                  and self._es_nombre_de_app(texto[m.end():fin_sig])):
                spans.append((inicio, m.start(), hereda))
                inicio, hereda = m.end(), True
        spans.append((inicio, len(texto), hereda))
        return spans

    def _limpio(self, texto: str, span: tuple) -> str:
        return self._normalize(texto[span[0]:span[1]].strip(" ,"))

    # ── 3. Contexto de app ────────────────────────────────────────────────
    @staticmethod
    def _contexto_de(texto: str) -> tuple[Optional[str], Optional[str]]:
        """('spotify', 'spotify') si el texto es "abre spotify"; (None, app) si
        abre otra app; (None, None) si no es un "abre X"."""
        m = _RE_ABRIR_APP.match(texto)
        if not m:
            return None, None
        app = m.group("app")
        return _APP_A_CONTEXTO.get(app), app

    def _aplicar_contexto(self, texto: str, match: Optional[IntentMatch],
                          ctx_nombre: Optional[str]) -> tuple[str, Optional[IntentMatch]]:
        if ctx_nombre is None:
            return texto, match
        if ctx_nombre in _CONTEXTOS_MUSICA and texto in _ORDENES_MUSICA:
            orden = _ORDENES_MUSICA[texto]
            return orden, self._match(orden)
        c = _CONTEXTOS[ctx_nombre]
        if _primera_palabra(texto) not in c.verbos or c.sufijo.strip() in texto:
            return texto, match
        if match is not None and match.name not in _INTENTS_GENERICOS:
            return texto, match  # ya es un comando concreto ("pon música")
        reescrito = texto + c.sufijo
        m2 = self._match(reescrito)
        return (reescrito, m2) if m2 is not None else (texto, match)

    # ── 7. Resto desconocido ──────────────────────────────────────────────
    def _separar_resto(self, parte: dict) -> list[dict]:
        """
        "abre whatsapp y manda un mensaje a ana" → [abre whatsapp, resto].

        Solo si lo que va antes del separador abre una app CONOCIDA: "abre tom y
        jerry" puede ser un archivo y se deja entero. Un resto de una palabra se
        toma por otra app ("abre spotify y blender").
        """
        if parte["match"] is None or parte["match"].name != "apps.abrir":
            return [parte]
        texto = parte["texto"]
        sep = _SEP_RX.search(texto)
        if sep is None:
            return [parte]
        cabeza = self._normalize(texto[:sep.start()])
        resto = self._normalize(texto[sep.end():])
        m_cabeza = self._match(cabeza)
        # Nombre sin verbo ni artículo. Vale si por sí solo ya es un comando:
        # "vs code" o "youtube" tienen el suyo, no son apps.abrir_por_nombre.
        app = re.sub(r"^\S+\s+(?:(?:el|la|un|una|mi)\s+)?", "", cabeza)
        if not resto or m_cabeza is None or self._match(self._normalize(app)) is None:
            return [parte]
        m_resto = None
        if len(resto.split()) == 1:
            resto = f"{_primera_palabra(cabeza)} {resto}"
            m_resto = self._match(resto)
        return [dict(parte, texto=cabeza, match=m_cabeza),
                dict(parte, texto=resto, match=m_resto, ctx_antes=None)]

    # ── API ───────────────────────────────────────────────────────────────
    def plan(self, texto: str) -> Optional[list[Paso]]:
        completo = self._match(texto)
        if completo is not None and completo.spec.atomic:
            return None

        spans = self._segmentar(texto)

        # Una sola pasada: cada parte se interpreta con el contexto de app que
        # dejó la anterior ("abre spotify" → "reproduce X" = "… en spotify").
        # Si aun así no es un comando, se vuelve a pegar a la parte anterior
        # con el texto ORIGINAL (su separador era parte de la frase).
        partes: list[dict] = []
        ctx_nombre: Optional[str] = None
        for span in spans:
            seg = self._limpio(texto, span)
            if span[2] and partes:  # "… y discord" → "<verbo anterior> discord"
                seg = f"{_primera_palabra(partes[-1]['texto'])} {seg}"
            seg, m = self._aplicar_contexto(seg, self._match(seg), ctx_nombre)
            if m is None and partes:
                previa = partes[-1]
                previa["span"] = (previa["span"][0], span[1])
                unido = self._limpio(texto, previa["span"])
                previa["texto"], previa["match"] = self._aplicar_contexto(
                    unido, self._match(unido), previa["ctx_antes"])
                continue
            partes.append({"span": span, "texto": seg, "match": m,
                           "ctx_antes": ctx_nombre})
            nuevo_ctx, app = self._contexto_de(seg)
            if app is not None:
                ctx_nombre = nuevo_ctx  # abrir otra app cambia (o borra) el contexto

        if any(p["match"] is None for p in partes):
            return None  # una parte es irreconocible: no adivinar
        partes = [q for p in partes for q in self._separar_resto(p)]
        if len(partes) < 2:
            return None  # no es compuesto

        pasos: list[Paso] = []
        for p in partes:
            seg, m, ctx_antes = p["texto"], p["match"], p["ctx_antes"]
            if m is None:
                pasos.append(Paso(seg, None))
                continue
            # ¿El paso anterior era un "abre X" que este paso ya cubre?
            if (pasos and ctx_antes is not None
                    and m.name in _CONTEXTOS[ctx_antes].absorbe
                    and _RE_ABRIR_APP.match(pasos[-1].texto)):
                logger.debug("Compuesto: '%s' absorbe '%s'", seg, pasos[-1].texto)
                pasos.pop()
            elif pasos and pasos[-1].esperar_app is None:
                _, app_prev = self._contexto_de(pasos[-1].texto)
                if app_prev and pasos[-1].match and pasos[-1].match.name.startswith("apps."):
                    pasos[-1].esperar_app = app_prev
            if m.name == "dictado.escribir" and pasos and pasos[-1].match \
                    and pasos[-1].match.name == "apps.abrir":
                # "abre X y escribe Y": el texto solo se teclea si X está al frente.
                app = re.sub(r"^(?:el|la|un|una|mi)\s+", "", pasos[-1].match.slot("resto", ""))
                app = _TITULO_VENTANA.get(app, app)
                pasos[-1].esperar_app = m.slots["ventana"] = app
            pasos.append(Paso(seg, m))
        return pasos


def esperar_ventana(ctx, nombre: str, cancelado=lambda: False) -> None:
    """Espera (acotado) a que exista una ventana cuyo título contenga `nombre`.
    `cancelado()` True (p.ej. tras "aborta") corta la espera."""
    desktop = None
    try:
        desktop = ctx.service("desktop")
    except Exception:
        pass
    if desktop is None or not getattr(desktop, "is_available", lambda: False)():
        time.sleep(2.5)
        return
    fin = time.monotonic() + _ESPERA_APP_MAX
    nombre = nombre.lower()
    while time.monotonic() < fin and not cancelado():
        try:
            if any(nombre in t.lower() for t in desktop.list_windows()):
                time.sleep(_ESPERA_APP_EXTRA)
                return
        except Exception:
            break
        time.sleep(0.3)
    logger.debug("No apareció una ventana de '%s' a tiempo; continúo.", nombre)
