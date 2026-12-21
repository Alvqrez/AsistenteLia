#!/usr/bin/env python3
"""
smoke_compuestos.py — Verifica los comandos de doble instrucción
(core/compound.py) sin ejecutar nada: solo inspecciona el PLAN que generaría
el router (qué intención, con qué texto y si espera a una ventana).

Uso:  python scripts/smoke_compuestos.py
"""

import os
import sys

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.context import AssistantContext  # noqa: E402
from core.event_bus import EventBus  # noqa: E402
from core.normalizer import normalize  # noqa: E402
from core.router import IntentRouter  # noqa: E402
from core.skill import SkillRegistry  # noqa: E402
from plugins.musica.spotify import _consulta_spotify, _limpiar_query  # noqa: E402
from skills.internet import _consulta_youtube  # noqa: E402

ctx = AssistantContext(EventBus(), config=None, persona=None, memory=None)
router = IntentRouter(ctx)
_reg = SkillRegistry()
_reg.register_all(router, ctx, package_name="skills")
_reg.register_all(router, ctx, package_name="plugins")

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


# (frase, [(intención, texto esperado o None, espera_app o None), ...] | None)
CASOS = [
    # Contexto de app + absorción del "abre X" (la acción ya abre la app)
    ("abre spotify y reproduce bohemian rhapsody",
     [("musica.spotify_poner", "reproduce bohemian rhapsody en spotify", None)]),
    ("abre spotify y reproduce la canción bohemian rhapsody",
     [("musica.spotify_poner", None, None)]),
    ("abre spotify y pon flowers de miley cyrus",
     [("musica.spotify_cancion_artista", None, None)]),
    ("abre spotify y luego busca queen",
     [("musica.spotify_buscar", "busca queen en spotify", None)]),
    ("abre google y busca recetas de pasta",
     [("files.buscar", "busca recetas de pasta en google", None)]),
    ("abre chrome y busca vuelos a cancún",
     [("files.buscar", "busca vuelos a cancún en google", None)]),
    ("abre youtube y pon lofi",
     [("internet.youtube", "pon lofi en youtube", None)]),
    ("por favor abre youtube y busca tutoriales de python",
     [("internet.youtube", None, None)]),
    # Dos acciones reales: se ejecutan ambas y se espera a la ventana
    ("abre spotify y sube el volumen",
     [("apps.abrir", None, "spotify"), ("musica.subir_volumen", None, None)]),
    ("abre spotify y pon música",
     [("apps.abrir", None, "spotify"), ("musica.reproducir", None, None)]),
    ("abre discord, luego modo estudio",
     [("apps.abrir", None, "discord"), ("system.modo_estudio", None, None)]),
    ("abre spotify y abre discord",
     [("apps.abrir", None, "spotify"), ("apps.abrir", None, None)]),
    ("anota comprar pan y abre spotify",
     [("tasks.anotar", "anota comprar pan", None), ("apps.abrir", None, None)]),
    # Verbo heredado por apps conocidas
    ("abre spotify y discord",
     [("apps.abrir", "abre spotify", "spotify"), ("apps.abrir", "abre discord", None)]),
    ("abre spotify, discord y whatsapp",
     [("apps.abrir", None, "spotify"), ("apps.abrir", "abre discord", "discord"),
      ("apps.abrir", "abre whatsapp", None)]),
    ("cierra chrome y discord",
     [("apps.cerrar_app", "cierra chrome", None), ("apps.cerrar_app", "cierra discord", None)]),
    ("qué hora es y cómo está el clima",
     [("prod.hora", None, None), ("internet.clima", None, None)]),
    ("dime la hora y cómo está el clima",
     [("prod.hora", None, None), ("internet.clima", None, None)]),
    # "pausa"/"para"/"sigue" tras una app de música: para la música, no para Lia
    ("abre spotify y pausa",
     [("apps.abrir", None, "spotify"), ("musica.pausar", "pausa la música", None)]),
    ("abre spotify y para",
     [("apps.abrir", None, "spotify"), ("musica.pausar", None, None)]),
    ("abre youtube y pausa",
     [("apps.abrir", None, "youtube"), ("musica.pausar", None, None)]),
    ("abre spotify y sigue",
     [("apps.abrir", None, "spotify"), ("musica.reproducir", "reanuda la música", None)]),
    ("abre spotify, sube el volumen y para",
     [("apps.abrir", None, "spotify"), ("musica.subir_volumen", None, None),
      ("musica.pausar", None, None)]),
    ("abre discord y pausa",
     [("apps.abrir", None, "discord"), ("control.pausa", None, None)]),
    ("anota comprar pan y para la cena", None),
    # La segunda parte no es un comando: abre la app y avisa
    ("abre whatsapp y manda un mensaje a ana",
     [("apps.abrir", "abre whatsapp", None), (None, "manda un mensaje a ana", None)]),
    ("abre whatsapp y manda un mensaje a ana y sube el volumen",
     [("apps.abrir", "abre whatsapp", None), (None, None, None),
      ("musica.subir_volumen", None, None)]),
    ("abre spotify y blender",
     [("apps.abrir", "abre spotify", "spotify"), ("apps.abrir", "abre blender", None)]),
    ("abre el vs code y haz magia negra",
     [("apps.abrir", None, None), (None, "haz magia negra", None)]),
    ("abre tom y jerry", None),   # "tom" no es una app conocida
    # "reproduce X" ya va a Spotify solo, pero el contexto de YouTube manda
    ("abre youtube y reproduce lofi",
     [("internet.youtube", "reproduce lofi en youtube", None)]),
    ("modo estudio y reproduce lofi",
     [("system.modo_estudio", None, None), ("musica.reproducir_cancion", None, None)]),
    # NO deben dividirse
    ("busca tom y jerry", None),
    ("pon bad bunny y feid en spotify", None),
    ("recuérdame comprar pan y leche", None),
    ("crea una macro que abra spotify y suba el volumen", None),   # atómica
    ("crea alias trabajo para abre spotify y sube el volumen", None),  # atómica
]

print("── Planes de comandos compuestos ──")
for frase, esperado in CASOS:
    plan = router._plan_compuesto(normalize(frase))
    if esperado is None:
        check(plan is None, f"'{frase}' → no se divide"
              + ("" if plan is None else f"  (obtuvo {[p.match.name for p in plan]})"))
        continue
    if plan is None:
        check(False, f"'{frase}' → esperaba {[e[0] for e in esperado]}, obtuvo None")
        continue
    obtenido = [(p.match and p.match.name, p.texto, p.esperar_app) for p in plan]
    ok = len(obtenido) == len(esperado) and all(
        o[0] == e[0] and (e[1] is None or o[1] == e[1]) and o[2] == e[2]
        for o, e in zip(obtenido, esperado))
    check(ok, f"'{frase}' → {[(o[0], o[1]) + ((f'espera:{o[2]}',) if o[2] else ()) for o in obtenido]}")

print("── Tres pasos ──")
plan = router._plan_compuesto(normalize("abre discord, abre spotify y luego sube el volumen"))
check(plan is not None and [p.match.name for p in plan]
      == ["apps.abrir", "apps.abrir", "musica.subir_volumen"]
      and [p.esperar_app for p in plan] == ["discord", "spotify", None],
      f"3 pasos → {[(p.match.name, p.esperar_app) for p in plan] if plan else None}")

print("── Ningún comando simple del catálogo se divide por error ──")
divididos = []
for spec in router.specs:
    for frase in set(spec.aliases) | set(spec.examples):
        if router._plan_compuesto(normalize(frase)) is not None:
            divididos.append((spec.name, frase))
check(not divididos, f"aliases/ejemplos que se dividirían: {divididos or 'ninguno'}")

print("── Extracción de consultas ──")
for entrada, salida in [
    ("la canción bohemian rhapsody", "bohemian rhapsody"),
    ("bohemian rhapsody canción", "bohemian rhapsody"),
    ("la rola de la bachata", "la bachata"),
    ("queen", "queen"),
    ("la canción de 505", "505"),
    ("la de 505", "505"),
    ("algo de the strokes", "the strokes"),
    ("canciones de the strokes", "the strokes"),
    ("la playlist de lofi", "lofi"),
    ("canción del mariachi", "canción del mariachi"),
    ("música ligera", "música ligera"),
]:
    check(_limpiar_query(entrada) == salida, f"spotify: '{entrada}' → '{_limpiar_query(entrada)}'")
for entrada, salida in [
    ("reptilia de the strokes", ("reptilia the strokes", "reptilia de the strokes")),
    ("la canción de 505 de arctic monkeys", ("505 arctic monkeys", "505 de arctic monkeys")),
    ("hijo de la luna", ("hijo de la luna", "hijo de la luna")),
    ("hijo de la luna de mecano", ("hijo de la luna mecano", "hijo de la luna de mecano")),
]:
    check(_consulta_spotify(entrada) == salida, f"spotify: '{entrada}' → {_consulta_spotify(entrada)}")
for entrada, salida in [
    ("pon lofi en youtube", "lofi"),
    ("busca en youtube tutoriales de python", "tutoriales de python"),
    ("youtube lofi", "lofi"),
    ("busca tutoriales de python en youtube", "tutoriales de python"),
]:
    check(_consulta_youtube(entrada) == salida, f"youtube: '{entrada}' → '{_consulta_youtube(entrada)}'")

print("── 'pon X' sin decir Spotify ──")
import plugins.musica.spotify as SP  # noqa: E402

puestas, abiertas = [], []
SP.poner_en_spotify = lambda c, texto: puestas.append(texto)


class _Sistema:
    """Solo existe la app 'calculadora'."""
    WEB_MAP = {}

    def open_application(self, nombre, al_no_encontrar=None):
        if nombre == "calculadora":
            abiertas.append(nombre)
        else:
            al_no_encontrar(nombre)


import skills.apps as APPS  # noqa: E402
ctx.attach_service("sistema", _Sistema())
APPS._proyecto_o_archivo = lambda c, n: abiertas.append(f"archivo {n}") or True
for frase, cancion, app in [
    ("pon 505 de arctic monkeys", ["505 de arctic monkeys"], []),
    ("ponme la de 505", ["la de 505"], []),
    ("quiero escuchar hijo de la luna", ["hijo de la luna"], []),
    ("pon la calculadora", [], ["calculadora"]),
    ("abre 505 de arctic monkeys", [], ["archivo 505 de arctic monkeys"]),
    ("pon el modo avión", [], ["archivo modo avión"]),
]:
    puestas.clear(), abiertas.clear()
    router.handle_text(frase)
    check(puestas == cancion and abiertas == app, f"'{frase}' → canción {puestas}, app {abiertas}")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
