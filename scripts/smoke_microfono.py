#!/usr/bin/env python3
"""
smoke_microfono.py — El bucle de escucha sobrevive a que Windows cierre el
micrófono (suspensión, audífonos Bluetooth, cambio de dispositivo).

Simula: el stream muere ("Stream closed") → los primeros reintentos de abrir
fallan → el micrófono vuelve. Verifica que Lia lo reabre, avisa UNA vez, sigue
procesando frases y no inunda el log.

Uso:  python scripts/smoke_microfono.py
"""

import logging
import os
import sys
import threading
import time

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import core.kernel as K  # noqa: E402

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


# Estado del "hardware" simulado
estado = {"aperturas": 0, "aperturas_fallidas_pendientes": 0, "escuchas": 0, "muerto": False}


class FakeMic:
    def __init__(self, *a, **k): pass

    def __enter__(self):
        estado["aperturas"] += 1
        if estado["aperturas_fallidas_pendientes"] > 0:
            estado["aperturas_fallidas_pendientes"] -= 1
            raise OSError(-9996, "Invalid input device (no default output device)")
        estado["muerto"] = False
        return self

    def __exit__(self, *a):
        return False


K.VozEngine = FakeVoz
K.ClapDetector = FakeDetector
K.sr.Microphone = FakeMic
K.mod_sonidos = FakeSonidos()
K.LiaKernel._REINTENTO_MIC_MAX_S = 0.05  # reintentos rápidos para el test

lia = K.LiaKernel()
dicho = []
lia.bus.subscribe("speak", dicho.append)
procesadas = []
lia._procesar_audio = lambda audio: procesadas.append(audio)


class FakeRecognizer:
    energy_threshold = 300

    def adjust_for_ambient_noise(self, src, duration=1.0):
        pass

    def listen(self, src, timeout=None, phrase_time_limit=None):
        estado["escuchas"] += 1
        n = estado["escuchas"]
        if n == 3:  # el stream muere a mitad de la sesión
            estado["muerto"] = True
            estado["aperturas_fallidas_pendientes"] = 2  # y tarda en volver
        if estado["muerto"]:
            raise OSError(-9988, "Stream closed")
        if n > 12:
            lia._shutdown_flag.set()
        time.sleep(0.01)
        return f"audio{n}"


lia.recognizer = FakeRecognizer()

# Contar líneas de log del kernel durante el episodio
registros = []


class _H(logging.Handler):
    def emit(self, record):
        registros.append(record)


h = _H(level=logging.DEBUG)
logging.getLogger("lia.kernel").addHandler(h)
logging.getLogger("lia.kernel").setLevel(logging.DEBUG)

t = threading.Thread(target=lia._listen_loop, daemon=True)
t.start()
t.join(10)

check(not t.is_alive(), "el bucle termina limpio al apagar")
check(estado["aperturas"] >= 4, f"reabrió el micrófono ({estado['aperturas']} aperturas: 1 + 2 fallidas + 1 buena)")
check(len(procesadas) >= 8, f"siguió procesando frases tras reconectar ({len(procesadas)})")
check(sum("Perdí el micrófono" in d for d in dicho) == 1, "avisó UNA sola vez que perdió el micrófono")
check(sum("reconectado" in d for d in dicho) == 1, "avisó que el micrófono se reconectó")
warnings = [r for r in registros if r.levelno >= logging.WARNING]
check(len(warnings) <= 2, f"sin inundar el log ({len(warnings)} warnings en todo el episodio)")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
