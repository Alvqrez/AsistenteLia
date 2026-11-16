#!/usr/bin/env python3
"""
smoke_pipeline.py — Rendimiento del pipeline de voz (sin micrófono ni red):

  • Escucha → reconocimiento → comandos en hilos separados: un comando lento
    no deja a Lia sorda y "aborta" se atiende EN EL ACTO (descarta lo encolado).
  • "aborta" corta un comando compuesto a medias.
  • STT de Google con conexión persistente: parseo y reconexión si caducó.
  • Caché de voz de Edge: guarda/lee/poda y suena sin red.

Uso:  python scripts/smoke_pipeline.py
"""

import http.client
import os
import sys
import tempfile
import threading
import time

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import speech_recognition as sr  # noqa: E402

import core.kernel as K  # noqa: E402
import mod_voz  # noqa: E402
import services.stt_google as G  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


class FakeVoz:
    def __init__(self, *a, **k): pass
    def decir(self, t): pass
    def set_silencioso(self, b): pass


class FakeDetector:
    def __init__(self, *a, **k): pass
    def set_active(self, b): pass
    def set_lia_hablando(self, b): pass
    def notificar_voz_detectada(self, **k): pass
    def start_loop(self, shutdown_flag=None): pass


class FakeSonidos:
    def __getattr__(self, n): return lambda *a, **k: None


class FakeMic:
    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False


K.VozEngine = FakeVoz
K.ClapDetector = FakeDetector
K.sr.Microphone = FakeMic
K.mod_sonidos = FakeSonidos()

# ── Pipeline ──────────────────────────────────────────────────────────────
print("── Pipeline escucha → reconocimiento → comandos ──")
lia = K.LiaKernel()
T0 = time.monotonic()
frases = ["lia lento", "lia abre uno", "lia abre dos", "lia aborta", "lia abre tres"]
capturadas = []       # (frase, instante) en que el micrófono la entregó
ejecutadas = []       # (texto, inicio, fin)


class FakeRecognizer:
    energy_threshold = 300

    def adjust_for_ambient_noise(self, src, duration=1.0):
        pass

    def listen(self, src, timeout=None, phrase_time_limit=None):
        time.sleep(0.15)  # lo que tarda decir una frase
        if frases:
            f = frases.pop(0)
            capturadas.append((f, time.monotonic() - T0))
            return f
        time.sleep(0.2)
        return None   # silencio: el STT falso lo descarta


class FakeSTT:
    def reconocer(self, audio, language="es-MX"):
        if not isinstance(audio, str):
            raise sr.UnknownValueError()
        time.sleep(0.1)  # red
        return audio

    def cerrar(self): pass


def handle_text(texto):
    inicio = time.monotonic() - T0
    if texto == "lento":
        time.sleep(1.5)   # p.ej. Spotify esperando su ventana
    ejecutadas.append((texto, inicio, time.monotonic() - T0))
    return True


lia.recognizer = FakeRecognizer()
lia._stt = FakeSTT()
lia.handle_text = handle_text
lia._iniciar_pipeline()
time.sleep(2.6)
lia._shutdown_flag.set()

orden = [e[0] for e in ejecutadas]
lento = next((e for e in ejecutadas if e[0] == "lento"), None)
aborta = next((e for e in ejecutadas if e[0] == "aborta"), None)
check(len(capturadas) == 5 and capturadas[-1][1] < 1.4,
      f"siguió escuchando mientras corría el comando lento "
      f"(5 frases en {capturadas[-1][1]:.2f} s)" if capturadas else "no capturó nada")
check(lento is not None and aborta is not None and aborta[1] < lento[2],
      "'aborta' se ejecutó DURANTE el comando lento, sin esperar a que terminara")
check("uno" not in " ".join(orden) and "dos" not in " ".join(orden),
      f"'aborta' descartó lo que estaba en cola ({orden})")
check(orden and orden[-1] == "abre tres", "lo dicho después de 'aborta' sí se ejecuta")

# Sin pipeline (tests, webhook) todo sigue en línea como antes
lia2 = K.LiaKernel()
vistos = []
lia2.handle_text = lambda t: vistos.append(t)
lia2._ejecutar("abre spotify")
check(vistos == ["abre spotify"], "sin pipeline, _ejecutar corre en línea")

# ── 'aborta' corta un compuesto a medias ─────────────────────────────────
print("── Comando compuesto cancelado ──")
router = lia2.router
hechos = []


def _dispatch_espia(ctx, m):
    hechos.append(m.name)
    if len(hechos) == 1:
        router._cortes += 1   # lo que hace "aborta" desde el hilo de reconocimiento


router._dispatch = _dispatch_espia
router.handle_text("abre discord y luego modo estudio")
check(hechos == ["apps.abrir"], f"no ejecuta los pasos restantes ({hechos})")
check(router.es_global("aborta") and router.es_global("aborta ya") and not router.es_global("abre spotify"),
      "es_global reconoce solo los kill switches")

# ── STT de Google ─────────────────────────────────────────────────────────
print("── STT con conexión persistente ──")
R = '{"result":[]}\n{"result":[{"alternative":[{"transcript":"lia qué hora es","confidence":0.9},' \
    '{"transcript":"lía que hora es"}],"final":true}],"result_index":0}\n'
check(G._transcripcion(R) == "lia qué hora es", "toma la primera alternativa")
for vacio in ("", '{"result":[]}\n', '{"result":[{"alternative":[]}]}'):
    try:
        G._transcripcion(vacio)
        check(False, f"respuesta vacía {vacio!r} debería ser UnknownValueError")
    except sr.UnknownValueError:
        pass
check(True, "respuestas vacías → UnknownValueError (igual que la librería)")


class FakeResp:
    def __init__(self, status=200, cuerpo=R):
        self.status, self.reason, self._c, self.will_close = status, "OK", cuerpo, False
    def read(self): return self._c.encode()


conexiones = []


class FakeConn:
    def __init__(self, host, timeout=None):
        self.muerta = False
        self.peticiones = 0
        conexiones.append(self)
    def request(self, *a, **k):
        if self.muerta:
            raise http.client.RemoteDisconnected("Remote end closed connection")
        self.peticiones += 1
    def getresponse(self): return FakeResp()
    def close(self): pass


G.http.client.HTTPSConnection = FakeConn
stt = G.GoogleSTT()
audio = sr.AudioData(b"\x00\x00" * 1600, 16000, 2)
try:
    a = stt.reconocer(audio)
    b = stt.reconocer(audio)
    check(a == b == "lia qué hora es" and len(conexiones) == 1 and conexiones[0].peticiones == 2,
          "reutiliza UNA conexión para varias frases")
    conexiones[0].muerta = True
    c = stt.reconocer(audio)
    check(c == "lia qué hora es" and len(conexiones) == 2,
          "si Google cerró la conexión, reconecta sola y no pierde la frase")
    stt._ultimo_uso -= G._MAX_INACTIVA_S + 1
    stt.reconocer(audio)
    check(len(conexiones) == 3, "tras >60 s inactiva no la reutiliza (evita colgarse)")
except Exception as ex:  # p.ej. falta el binario flac
    check(False, f"STT falló: {ex!r}")


class ConnSinRed(FakeConn):
    def request(self, *a, **k):
        raise OSError("sin red")


G.http.client.HTTPSConnection = ConnSinRed
try:
    G.GoogleSTT().reconocer(audio)
    check(False, "sin red debería lanzar RequestError")
except sr.RequestError:
    check(True, "sin red → RequestError (Lia dice 'sin conexión' como antes)")

# ── Caché de voz ──────────────────────────────────────────────────────────
print("── Caché de voz ──")
carpeta = tempfile.mkdtemp(prefix="lia_tts_")
cache = mod_voz._CacheVoz(carpeta)
r = cache.ruta("Abriendo Spotify.", "es-MX-DaliaNeural", "+0%", "+0%")
check(r is not None and r != cache.ruta("Abriendo Spotify.", "es-MX-JorgeNeural", "+0%", "+0%"),
      "la clave depende de la voz")
check(cache.ruta("x" * 200, "v", "+0%", "+0%") is None, "frases largas no se guardan")
cache.guardar(r, b"mp3")
check(cache.leer(r) == b"mp3", "guarda y lee")
mod_voz._CacheVoz.MAX_ARCHIVOS = 5
for i in range(9):
    ruta = cache.ruta(f"frase {i}", "v", "+0%", "+0%")
    cache.guardar(ruta, b"x")
    os.utime(ruta, (time.time() - 100 + i, time.time() - 100 + i))
check(len([n for n in os.listdir(carpeta) if n.endswith(".mp3")]) == 5, "poda a MAX_ARCHIVOS")
check(os.path.isfile(cache.ruta("frase 8", "v", "+0%", "+0%")), "conserva las más recientes")

v = mod_voz.VozEngine.__new__(mod_voz.VozEngine)
v._cache, v._voice, v._rate, v._volume = cache, "v", "+0%", "+0%"
v._motor, v._edge_ok, v._miniaudio_ok, v._piper_ok, v._piper_error = "edge", True, True, True, False
v._edge_bloqueado_hasta = time.monotonic() + 60  # sin internet
check(list(v._cadena_motores("frase 8")) == ["edge", "piper"], "sin red, una frase en caché usa Dalia")
check(list(v._cadena_motores("frase nueva")) == ["piper"], "sin red, una frase nueva usa Piper")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
