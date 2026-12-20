#!/usr/bin/env python3
"""
dictado.py — Escribir por voz en cualquier ventana y usar el portapapeles.

  "escribe nos vemos mañana"        → lo teclea donde esté el cursor
  "abre el bloc de notas y escribe hola"
  "modo dictado"                    → escribe cada frase, sin decir "Lia",
                                      hasta "fin del dictado"
  "lee lo que copié" / "lee lo seleccionado" / "copia esto" / "pega"

En modo dictado:
  • puntuación hablada: "coma", "punto", "punto y aparte", "nueva línea"…
  • "borra eso" quita la última frase;
  • "Lia, <comando>" termina el dictado y ejecuta el comando;
  • termina solo tras 60 s de silencio o si cambias de ventana (lo que digas
    no debe acabar en un chat por accidente).

Lo dictado y lo copiado no se guarda en el historial ni en la caché de voz.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from urllib.parse import urlparse

from core.intent import IntentSpec
from core.matchers import regex
from core.skill import Skill
from services import portapapeles, teclado

logger = logging.getLogger("lia.plugin.dictado")

_SILENCIO_MAX_S = 60.0
_MAX_LECTURA = 800       # caracteres que se leen en voz alta
_ESPERA_COPIA_S = 1.0

# ── Puntuación hablada ───────────────────────────────────────────────────────
# "coma" y "punto" también son palabras normales ("que coma bien", "el punto
# es…"): no se convierten tras estas.
_NO_COMA = r"(?<!\bque )(?<!\bno )(?<!\ben )(?<!\bme )(?<!\bse )(?<!\blo )(?<!\bla )(?<!\bun )(?<!\bel )"
_NO_PUNTO = (r"(?<!\bel )(?<!\bun )(?<!\bal )(?<!\bdel )(?<!\ba )(?<!\ben )(?<!\bde )"
             r"(?<!\beste )(?<!\bese )(?<!\bcada )(?<!\bbuen )(?<!\bning[uú]n )")
_NO_DOS = r"(?<!\bpor )(?<!\bde )(?<!\bcon )(?<!\blos )(?<!\bson )(?<!\ba )(?<!\bhay )(?<!\btiene )"
_PUNTUACION = [(re.compile(rx, re.I), rep) for rx, rep in (
    (r"\s*\b(?:punto y aparte|nuevo p[aá]rrafo)\b\s*", ".\n"),
    (r"\s*\b(?:nueva l[ií]nea|salto de l[ií]nea|siguiente l[ií]nea)\b\s*", "\n"),
    (r"\s*\bpunto y seguido\b", "."),
    (r"\s*\bpunto final\b", "."),
    (r"\s*\bpunto y coma\b", ";"),
    (rf"\s*{_NO_DOS}\bdos puntos\b", ":"),
    (r"\s*\bpuntos suspensivos\b", "…"),
    (r"\babre (?:signo de )?interrogaci[oó]n\b\s*", "¿"),
    (r"\s*\bcierra (?:signo de )?interrogaci[oó]n\b", "?"),
    (r"\babre (?:signo de )?(?:exclamaci[oó]n|admiraci[oó]n)\b\s*", "¡"),
    (r"\s*\bcierra (?:signo de )?(?:exclamaci[oó]n|admiraci[oó]n)\b", "!"),
    (r"\babre par[eé]ntesis\b\s*", "("),
    (r"\s*\bcierra par[eé]ntesis\b", ")"),
    (r"\babre comillas\b\s*", "“"),
    (r"\s*\bcierra comillas\b", "”"),
    (r"\s*\barroba\b\s*", "@"),
    (r"\s+punto\s+(com|mx|net|org|edu|gob)\b", r".\1"),
    (rf"\s*{_NO_COMA}\bcoma\b", ","),
    (rf"\s*{_NO_PUNTO}\bpunto\b(?!\s+de\b)", "."),
)]
_RE_TRAS_PUNTO = re.compile(r"([.?!…]\s+|\n)([a-záéíóúñ])")


def puntuar(texto: str) -> str:
    """'hola coma qué tal punto' → 'hola, qué tal.'"""
    for rx, rep in _PUNTUACION:
        texto = rx.sub(rep, texto)
    texto = _RE_TRAS_PUNTO.sub(lambda m: m.group(1) + m.group(2).upper(), texto)
    return texto.strip(" ")


# ── "escribe X" ──────────────────────────────────────────────────────────────
# El texto se toma de lo que transcribió Google (con mayúsculas y signos), no
# del texto normalizado para el ruteo.
_RE_ESCRIBIR_ORIGINAL = re.compile(
    r"\b(?:escr[ií]b(?:e|ir|a|as|eme|ame)|teclea(?:r|me)?)\b\s*[:,]?\s+(?P<texto>.+)$", re.I | re.S)


def _texto_dictado(m) -> str:
    original = _RE_ESCRIBIR_ORIGINAL.search(m.original or "")
    return (original.group("texto") if original else m.slot("texto", "")).strip()


def _preparar_ventana(ctx, nombre: str) -> bool:
    """Para "abre X y escribe Y": True si X es la ventana que recibirá el texto."""
    nombre = nombre.lower()
    if nombre in teclado.ventana_activa()[1].lower():
        return True
    desktop = ctx.service("desktop")
    if desktop is not None and desktop.focus_window(nombre):
        time.sleep(0.3)
    return nombre in teclado.ventana_activa()[1].lower()


def _escribir(ctx, m):
    ventana = m.slot("ventana")
    if ventana and not _preparar_ventana(ctx, ventana):
        ctx.say(f"No pude poner {ventana} al frente, así que no escribí nada.")
        return
    if not teclado.ventana_activa()[0]:
        ctx.say("Pon el cursor donde quieras que escriba y vuelve a pedírmelo.")
    elif teclado.escribir(puntuar(_texto_dictado(m))):
        ctx.registrar_actividad("Escribió por voz")
    else:
        ctx.say("Windows no me dejó escribir en esa ventana.")


# ── Modo dictado ─────────────────────────────────────────────────────────────
_RE_FIN = re.compile(
    r"^(?P<previo>.*?)[\s,.]*\b(?:fin (?:del?|de el) dictado"
    r"|termin(?:a|ar|[eé]|amos) (?:el |con el |de )?(?:dictado|dictar)"
    r"|(?:deja|para) de (?:escribir|dictar))\b[\s.]*$", re.I | re.S)
_RE_FIN_CON_LIA = re.compile(r"^(?:termina|para|detente|listo|basta|ya|ya est[aá])[\s.]*$", re.I)
_RE_BORRAR = re.compile(
    r"^(?:borra|elimina|quita|corrige)\s+(?:eso|esa frase|lo [uú]ltimo|lo anterior"
    r"|la [uú]ltima frase)[\s.]*$", re.I)
_RE_LIA = re.compile(r"^\W*(?:l[ií]a|leah)\b[\s,]*(?P<resto>.*)$", re.I | re.S)


class _Dictado:
    """Una sesión: cada frase llega por ctx.ask(literal=True) y se teclea."""

    def __init__(self, ctx, ventana: int):
        self._ctx = ctx
        self._ventana = ventana
        self._fragmentos: list[str] = []
        self._temporizador: threading.Timer | None = None

    def esperar(self) -> None:
        accion = self._ctx.ask("", self._frase, on_cancel=self._cancelado,
                               caduca_s=None, literal=True)
        self._temporizador = threading.Timer(_SILENCIO_MAX_S,
                                             lambda: self._ctx.cancel_pending(accion))
        self._temporizador.daemon = True
        self._temporizador.start()

    def _cancelado(self) -> None:  # silencio largo o "aborta"
        self._temporizador.cancel()
        self._ctx.say("Dictado terminado.")

    def _frase(self, texto: str) -> None:
        self._temporizador.cancel()
        llamada = _RE_LIA.match(texto)
        if llamada:
            resto = llamada.group("resto").strip()
            if _RE_FIN_CON_LIA.match(resto) or _RE_FIN.match(resto):
                self._ctx.say("Dictado terminado.")
                return
            kernel = self._ctx.kernel
            if resto and kernel is not None and kernel.router.reconoce(resto):
                kernel.handle_text(resto)
                return
        if _RE_BORRAR.match(texto):
            if self._fragmentos and self._misma_ventana():
                teclado.borrar(len(self._fragmentos.pop()))
            self.esperar()
            return
        fin = _RE_FIN.match(texto)
        if self._teclear(fin.group("previo") if fin else texto):
            if fin:
                self._ctx.say("Dictado terminado.")
            else:
                self.esperar()

    def _misma_ventana(self) -> bool:
        return teclado.ventana_activa()[0] == self._ventana

    def _teclear(self, texto: str) -> bool:
        """False si el dictado debe terminar."""
        texto = puntuar(texto)
        if not texto:
            return True
        if not self._misma_ventana():
            self._ctx.say("Cambiaste de ventana, así que terminé el dictado.")
            return False
        previo = self._fragmentos[-1] if self._fragmentos else "\n"
        if previo.rstrip(" ")[-1:] in (".", "?", "!", "…", "\n"):
            texto = texto[0].upper() + texto[1:]
        if not previo.endswith("\n") and texto[0] not in ",.;:?!)”…\n":
            texto = " " + texto
        if not teclado.escribir(texto):
            self._ctx.say("Windows no me dejó escribir en esa ventana. Terminé el dictado.")
            return False
        self._fragmentos.append(texto)
        return True


def _dictar(ctx, m):
    ventana, _ = teclado.ventana_activa()
    if not ventana:
        ctx.say("Pon el cursor donde quieras que escriba y vuelve a pedírmelo.")
        return
    ctx.say("Te escucho. Di fin del dictado cuando acabes.")
    ctx.registrar_actividad("Modo dictado")
    _Dictado(ctx, ventana).esperar()


# ── Portapapeles ─────────────────────────────────────────────────────────────
_RE_URL = re.compile(r"https?://\S+", re.I)


def _para_leer(texto: str) -> tuple[str, bool]:
    """(texto listo para la voz, ¿se recortó?). Los enlaces se resumen al sitio."""
    texto = _RE_URL.sub(lambda m: f"enlace a {urlparse(m.group(0)).hostname or 'una página'}", texto)
    texto = re.sub(r"\s*\n+\s*", ". ", texto.strip())
    texto = re.sub(r"\s+", " ", re.sub(r"([.,;:?!])\.\s", r"\1 ", texto))
    if len(texto) <= _MAX_LECTURA:
        return texto, False
    return texto[:_MAX_LECTURA].rsplit(" ", 1)[0], True


def _leer(ctx, m=None):
    try:
        tipo, texto = portapapeles.leer()
    except OSError as ex:
        logger.warning("No se pudo leer el portapapeles: %s", ex)
        ctx.say("No pude leer el portapapeles; otra aplicación lo está usando.")
        return
    if tipo == "texto":
        lectura, recortado = _para_leer(texto)
        ctx.say(lectura, registrar=False, privado=True)
        if recortado:
            ctx.say("Es largo; te leí solo el principio.")
    elif tipo == "privado":
        ctx.say("Lo que copiaste está marcado como privado, así que no lo leo en voz alta.")
    elif tipo == "archivos":
        ctx.say("Copiaste un archivo, no texto." if texto == "1"
                else f"Copiaste {texto} archivos, no texto.")
    elif tipo == "imagen":
        ctx.say("Copiaste una imagen, no texto.")
    else:
        ctx.say("No has copiado nada.")


def _copiar_seleccion() -> bool:
    antes = portapapeles.secuencia()
    if not teclado.copiar_seleccion():
        return False
    fin = time.monotonic() + _ESPERA_COPIA_S
    while time.monotonic() < fin:
        if portapapeles.secuencia() != antes:
            return True
        time.sleep(0.03)
    return False


def _copiar(ctx, m):
    ctx.say("Copiado." if _copiar_seleccion() else "No encontré nada seleccionado para copiar.")


def _leer_seleccion(ctx, m):
    if _copiar_seleccion():
        _leer(ctx)
    else:
        ctx.say("No encontré nada seleccionado para leer.")


def _pegar(ctx, m):
    if not teclado.pegar():
        ctx.say("Windows no me dejó pegar en esa ventana.")


class DictadoSkill(Skill):
    name = "dictado"
    category = "utilidades"

    def intents(self, ctx):
        # Prioridad 11-14 y todo anclado al inicio: lo que se dicta puede
        # contener cualquier otro comando ("escribe buenos días, gracias").
        return [
            IntentSpec(
                name="dictado.dictar", priority=11,
                matcher=regex(r"^(?:(?:empieza|inicia|comienza|activa)\s+(?:a\s+|con\s+)?(?:el\s+)?)?"
                              r"(?:modo\s+)?(?:dictado|dictar|dicta)(?:\s+(?:un\s+)?texto)?$"
                              r"|^toma(?:\s+el)?\s+dictado$|^escribe$"
                              r"|^escribe\s+lo\s+que\s+(?:te\s+)?(?:diga|digo|dicte|voy\s+a\s+decir)$"),
                handler=_dictar,
                description="Escribe todo lo que digas donde esté el cursor, hasta 'fin del dictado'",
                aliases=("modo dictado", "empieza a dictar"),
                examples=("modo dictado", "escribe lo que te diga"),
            ),
            IntentSpec(
                name="dictado.escribir", priority=12, atomic=True,
                matcher=regex(r"^(?:escribe|teclea)\s*[:,]?\s+(?P<texto>.+)$", re.S),
                handler=_escribir,
                description="Escribe una frase donde esté el cursor",
                aliases=("escribe nos vemos mañana",),
                examples=("escribe nos vemos mañana", "teclea hola a todos"),
            ),
            IntentSpec(
                name="portapapeles.leer", priority=13,
                matcher=regex(r"^(?:l[eé]e(?:me)?\s+)?(?:qu[eé]\s+copi[eé]|lo\s+que\s+copi[eé]"
                              r"|lo\s+copiado|(?:qu[eé]\s+hay\s+en\s+)?el\s+portapapeles)$"
                              r"|^qu[eé]\s+hay\s+en\s+el\s+portapapeles$"),
                handler=_leer,
                description="Lee en voz alta el texto que copiaste",
                aliases=("lee lo que copié", "lee el portapapeles"),
                examples=("lee lo que copié", "qué copié"),
            ),
            IntentSpec(
                name="portapapeles.leer_seleccion", priority=14,
                matcher=regex(r"^l[eé]e(?:me)?\s+(?:esto|eso|lo\s+seleccionado|la\s+selecci[oó]n"
                              r"|lo\s+que\s+seleccion[eé])$"),
                handler=_leer_seleccion,
                description="Lee en voz alta el texto seleccionado (queda copiado)",
                aliases=("lee lo seleccionado", "lee esto"),
                examples=("lee lo seleccionado", "léeme esto"),
            ),
            IntentSpec(
                name="portapapeles.copiar", priority=14,
                matcher=regex(r"^c[oó]pia(?:lo|r)?(?:\s+(?:esto|eso|lo\s+seleccionado"
                              r"|la\s+selecci[oó]n|el\s+texto))?$"),
                handler=_copiar,
                description="Copia el texto seleccionado",
                aliases=("copia esto",),
                examples=("copia esto", "copia lo seleccionado"),
            ),
            IntentSpec(
                name="portapapeles.pegar", priority=14,
                matcher=regex(r"^p[eé]ga(?:lo|r)?(?:\s+(?:esto|eso|aqu[ií]|lo\s+que\s+copi[eé]"
                              r"|lo\s+copiado|el\s+texto))?$"),
                handler=_pegar,
                description="Pega lo que copiaste donde esté el cursor",
                aliases=("pega",),
                examples=("pega", "pega lo que copié"),
            ),
        ]
