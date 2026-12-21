#!/usr/bin/env python3
"""
smoke_spotify.py — Play al primer resultado de Spotify (services/spotify_ui.py).

Uso:  python scripts/smoke_spotify.py            (simulado, no abre nada)
      python scripts/smoke_spotify.py --real     (busca y PONE MÚSICA en tu Spotify)
"""

import os
import sys
import time

import _sandbox  # noqa: F401
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from plugins.musica import spotify as SP  # noqa: E402
from services import spotify_ui as U  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


def pagina(consulta, *botones):
    """Elementos como los da Spotify: biblioteca, reproductor y resultados."""
    return [(U._EDIT, "Address and search bar", "xpui.app.spotify.com/index.html", "url"),
            (U._COMBO, "¿Qué quieres reproducir?", consulta, "caja"),
            (U._GRUPO, "Tus Me Gusta", "group", "bib"),
            (U._BOTON, "Siguiente", "", "sig"),
            (U._BOTON, "Reproducir", "", "reproductor"),
            (U._GRUPO, "Spotify – Buscar", "main", "main")] + [
            (U._BOTON, b, "", f"r{i}") for i, b in enumerate(botones)]


print("── Qué botón se elige ──")
r = U.interpretar(pagina("505", "Más opciones para 505", "Reproducir", "Reproducir 505"))
check(r.boton == "r1" and r.consulta == "505", f"el del primer resultado, no el del reproductor: {r.boton}")
check(U.interpretar(pagina("505")[:5]) is None, "página a medio cargar → esperar")
check(U.interpretar(pagina("505", "Más opciones")) is None, "sin botón de reproducir → esperar")
check(U.interpretar(pagina("505", "Pausar")).nombre_boton == "Pausar", "si ya suena, el botón es Pausar")

print("── Espera a los resultados nuevos ──")
U._POLL_S = 0.01
VIEJO = pagina("reptilia", "Reproducir", "Reproducir Reptilia")
MIXTO = pagina("505+arctic+monkeys", "Reproducir", "Reproducir Reptilia")
NUEVO = pagina("505+arctic+monkeys", "Reproducir", "Reproducir 505")
SONANDO = pagina("505+arctic+monkeys", "Pausar", "Reproducir 505")


class Pantalla:
    def __init__(self, *guion):
        self.guion, self.pulsadas = list(guion), []

    def leer(self):
        p = self.guion.pop(0) if len(self.guion) > 1 else self.guion[0]
        return U.interpretar(p) if p else None

    def pulsar(self, r):
        self.pulsadas.append(r.botones[1])


def correr(*guion, sonando=lambda: True, vigente=lambda: True, espera=1.0):
    p = Pantalla(*guion)
    return U.reproducir_primero("505 arctic monkeys", p, lambda: None, sonando, vigente, espera), p.pulsadas


check(correr(VIEJO, VIEJO, MIXTO, MIXTO, MIXTO, None, NUEVO) == (True, ["Reproducir 505"]),
      "no pulsa mientras se ve la canción anterior")
check(correr(None, None, NUEVO) == (True, ["Reproducir 505"]), "Spotify estaba cerrado: espera a que cargue")
check(correr(NUEVO) == (True, ["Reproducir 505"]), "pedir otra vez lo mismo también funciona")
check(correr(SONANDO) == (True, []), "si ya está sonando no la pausa")
check(correr(VIEJO, NUEVO, vigente=lambda: False) == (True, []), "si pides otra canción, la vieja se retira")
check(correr(None, espera=0.1) == (False, []), "si nunca carga, lo reconoce")

print("── Texto ──")
for entrada, salida in [("reptilia en", "reptilia"), ("la canción de 505", "505"), ("en algún lugar", "en algún lugar")]:
    check(SP._limpiar_query(entrada) == salida, f"'{entrada}' → '{SP._limpiar_query(entrada)}'")

if "--real" in sys.argv:
    print("── Con tu Spotify (sonará música) ──")

    class Ctx:
        dicho = []
        def say(self, t): self.dicho.append(t)
        def registrar_actividad(self, t): pass

    U._POLL_S = 0.3
    ctx = Ctx()
    for pedida, artista in [("505 de arctic monkeys", "arctic monkeys"),
                            ("la canción de reptilia de the strokes", "the strokes")]:
        antes = time.monotonic()
        SP.poner_en_spotify(ctx, pedida)
        while time.monotonic() - antes < 28 and artista not in (SP._titulo_spotify() or "").lower():
            time.sleep(0.2)
        check(artista in (SP._titulo_spotify() or "").lower(),
              f"'{pedida}' → suena {SP._titulo_spotify()!r} a los {time.monotonic() - antes:.1f} s; dijo {ctx.dicho}")
        time.sleep(3)
    if " - " in (SP._titulo_spotify() or ""):
        SP._tecla(SP._VK_MEDIA_PLAY_PAUSE)  # dejarla en pausa
        time.sleep(1.5)
        print("  Al terminar:", SP._titulo_spotify())

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
