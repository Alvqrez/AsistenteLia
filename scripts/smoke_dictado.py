#!/usr/bin/env python3
"""
smoke_dictado.py — Dictado y portapapeles (sin audio; no teclea ni toca el
portapapeles real: ambos servicios se sustituyen por dobles).

Uso:  python scripts/smoke_dictado.py
"""

import os
import sys

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import core.kernel as K  # noqa: E402
import core.router as R  # noqa: E402
import mod_voz  # noqa: E402
from services import portapapeles, teclado  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


class Nulo:
    def __init__(self, *a, **k): pass
    def __getattr__(self, n): return lambda *a, **k: None


class Pantalla:
    """Ventana activa simulada: guarda lo tecleado."""
    def __init__(self):
        self.texto, self.hwnd, self.titulo, self.teclas = "", 100, "Sin título: Bloc de notas", []

    def escribir(self, t):
        self.texto += t
        return True

    def borrar(self, n):
        self.texto = self.texto[:len(self.texto) - n]
        return True


p = Pantalla()
porta = {"contenido": ("vacio", ""), "n": 0, "seleccion": None}
teclado.escribir, teclado.borrar = p.escribir, p.borrar
teclado.ventana_activa = lambda: (p.hwnd, p.titulo)
teclado.pegar = lambda: p.teclas.append("pegar") or True


def copiar_seleccion():
    if porta["seleccion"] is not None:
        porta["contenido"], porta["n"] = ("texto", porta["seleccion"]), porta["n"] + 1
    return True


teclado.copiar_seleccion = copiar_seleccion
portapapeles.leer = lambda: porta["contenido"]
portapapeles.secuencia = lambda: porta["n"]
portapapeles.copiar = lambda texto, privado=False: porta.update(
    contenido=("privado", "") if privado else ("texto", texto))

K.VozEngine = K.ClapDetector = K.sr.Microphone = K.WebhookServer = Nulo
K.mod_sonidos = Nulo()
lia = K.LiaKernel()
ctx = lia.ctx
dicho: list[str] = []
ctx.bus.subscribe("speak", dicho.append)
abiertas: list[str] = []
lia.sistema.open_application = lambda nombre, **k: abiertas.append(nombre)
R.esperar_ventana = lambda *a, **k: None
lia.desktop.focus_window = lambda t: False

from plugins.utilidades import dictado as D  # noqa: E402


def oir(frase):
    """Como si Google hubiera transcrito `frase` (con sus mayúsculas)."""
    dicho.clear()
    lia._stt.reconocer = lambda audio, language="es-MX": frase
    lia._procesar_audio(object())


print("── Rutas ──")
for frase, esperado in [
    ("escribe nos vemos mañana", "dictado.escribir"), ("escribe buenos días", "dictado.escribir"),
    ("escribe gracias y abre la puerta", "dictado.escribir"), ("puedes escribir hola", "dictado.escribir"),
    ("modo dictado", "dictado.dictar"), ("empieza a dictar", "dictado.dictar"), ("quiero dictar", "dictado.dictar"),
    ("escribe lo que te diga", "dictado.dictar"), ("dicta un texto", "dictado.dictar"),
    ("lee lo que copié", "portapapeles.leer"), ("lee el portapapeles", "portapapeles.leer"),
    ("qué hay en el portapapeles", "portapapeles.leer"), ("¿qué copié?", "portapapeles.leer"),
    ("léeme lo seleccionado", "portapapeles.leer_seleccion"), ("lee esto", "portapapeles.leer_seleccion"),
    ("copia esto", "portapapeles.copiar"), ("pega", "portapapeles.pegar"), ("pégalo", "portapapeles.pegar"),
    ("lee las noticias", "internet.noticias"), ("anota escribe a ana", "tasks.anotar"),
]:
    m = lia.router.match(R.normalize(frase, ctx.config))
    check(m is not None and m.name == esperado, f"'{frase}' → {m.name if m else None}")

print("── Puntuación hablada ──")
for entrada, salida in [
    ("hola coma qué tal punto", "hola, qué tal."),
    ("nos vemos punto llevo pan", "nos vemos. Llevo pan"),
    ("lista dos puntos pan coma leche", "lista: pan, leche"),
    ("hola punto y aparte te escribo luego", "hola.\nTe escribo luego"),
    ("uno nueva línea dos", "uno\nDos"),
    ("desde mi punto de vista", "desde mi punto de vista"),
    ("quiero que coma bien", "quiero que coma bien"),
    ("perdimos por dos puntos", "perdimos por dos puntos"),
    ("ese es el punto", "ese es el punto"),
    ("abre interrogación vienes cierra interrogación", "¿vienes?"),
    ("ana arroba correo punto com", "ana@correo.com"),
]:
    r = D.puntuar(entrada)
    check(r == salida, f"'{entrada}' → {r!r}")

print("── 'escribe X' ──")
oir("Lia escribe Hola México, ¿cómo están?")
check(p.texto == "Hola México, ¿cómo están?", f"conserva mayúsculas y signos → {p.texto!r}")
p.texto = ""
oir("Lia abre el bloc de notas y escribe Compra pan y abre la puerta")
check(abiertas == ["bloc de notas"] and p.texto == "Compra pan y abre la puerta",
      f"abre la app y escribe todo lo demás → {abiertas} {p.texto!r}")
p.texto, p.titulo = "", "Chat con Ana"
oir("Lia abre el bloc de notas y escribe secreto")
check(p.texto == "" and "no escribí" in dicho[-1], f"si la app no quedó al frente, no escribe → {dicho[-1:]}")

print("── Modo dictado ──")
p.texto = ""
oir("Lia modo dictado")
check(ctx.pendiente_literal(), "espera texto")
for f in ("hola equipo coma", "la junta es a las 5 punto", "no importa si llegan tarde", "cancela la comida"):
    oir(f)
check(p.texto == "Hola equipo, la junta es a las 5. No importa si llegan tarde cancela la comida",
      f"sin decir 'Lia' y sin cancelar → {p.texto!r}")
oir("borra eso")
check(p.texto.endswith("llegan tarde") and ctx.pendiente_literal(), "'borra eso' quita la última frase")
oir("Lea el documento punto")
check(p.texto.endswith("Lea el documento.") or p.texto.endswith("lea el documento."), "'Lea…' es texto")
oir("saludos fin del dictado")
check(p.texto.endswith(" Saludos") and not ctx.has_pending(), f"termina y escribe lo previo → {p.texto[-30:]!r}")
antes = p.texto
oir("pon música")
check(p.texto == antes and dicho == [], "ya no escribe ni obedece sin 'Lia'")

oir("Lia modo dictado")
oir("fin del dictado")
check(not ctx.has_pending(), "'fin del dictado' recién empezado no se toma por eco")
oir("Lia modo dictado")
oir("Lia qué hora es")
check(not ctx.has_pending() and any("son las" in d.lower() or "es la" in d.lower() for d in dicho),
      f"'Lia, qué hora es' termina y contesta → {dicho}")
oir("Lia modo dictado")
p.hwnd, antes = 200, p.texto
oir("esto iba para otra ventana")
check(p.texto == antes and not ctx.has_pending() and "ventana" in dicho[-1], "al cambiar de ventana se detiene")
oir("Lia modo dictado")
oir("aborta")
check(not ctx.has_pending(), "'aborta' lo termina")
D._SILENCIO_MAX_S = 0.05
oir("Lia modo dictado")
temporizador = next(t for t in __import__("threading").enumerate() if type(t).__name__ == "Timer")
temporizador.join(5)
check(not ctx.has_pending() and "Dictado terminado." in dicho, "termina solo tras el silencio")
oir("Lia modo dictado")  # arranca otro y lo deja terminar, para no dejar hilos
ctx.cancel_pending()

print("── Portapapeles ──")
porta["contenido"] = ("texto", "Hola.\n\nMira https://www.ejemplo.com/a/b?c=1")
oir("Lia lee lo que copié")
check(dicho == ["Hola. Mira enlace a www.ejemplo.com"], f"lee el texto y resume enlaces → {dicho}")
check(not any("ejemplo" in f for _, f in ctx._dichos), "lo copiado no queda en '¿qué dijiste?'")
porta["contenido"] = ("texto", "palabra " * 300)
oir("Lia qué copié")
check(len(dicho[0]) <= 800 and "principio" in dicho[-1], "si es largo lee el principio y avisa")
for contenido, trozo in [(("vacio", ""), "No has copiado"), (("imagen", ""), "imagen"),
                         (("archivos", "3"), "3 archivos"), (("privado", ""), "privado")]:
    porta["contenido"] = contenido
    oir("Lia lee el portapapeles")
    check(trozo in dicho[-1], f"{contenido[0]} → {dicho[-1]}")
porta["seleccion"] = "texto marcado"
oir("Lia lee lo seleccionado")
check(dicho == ["texto marcado"], "lee la selección")
oir("Lia copia esto")
check(dicho == ["Copiado."], "copia la selección")
D._ESPERA_COPIA_S, porta["seleccion"] = 0.05, None
oir("Lia copia esto")
check("nada seleccionado" in dicho[-1], "sin selección lo dice")
oir("Lia pega")
check(p.teclas == ["pegar"], "pega")
oir("Lia genera contraseña segura")
oir("Lia lee lo que copié")
check("privado" in dicho[-1], "una contraseña generada por Lia no se lee en voz alta")

cache = mod_voz._CacheVoz(os.path.join(_sandbox.DATA_DIR, "tts"))
check(cache.ruta("hola", "v", "r", "x") and cache.ruta(mod_voz._Privada("hola"), "v", "r", "x") is None,
      "lo privado no se guarda en la caché de voz")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
