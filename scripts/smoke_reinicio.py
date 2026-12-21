#!/usr/bin/env python3
"""
smoke_reinicio.py — "Reiniciar" del icono, con procesos de verdad.

Corre main.main() con un kernel simulado y otro nombre de mutex, así que no
toca a la Lia que tengas abierta. La primera pide reiniciar dejando un hilo
colgado a propósito; la segunda debe entrar cuando la primera ya no exista.

Uso:  python scripts/smoke_reinicio.py
"""

import os
import subprocess
import sys
import time
import types

AQUI = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(AQUI), "src")

if os.environ.get("LIA_PRUEBA_REINICIO"):
    # ── Proceso que hace de Lia ──
    import threading
    sys.path.insert(0, SRC)
    registro = os.environ["LIA_PRUEBA_REINICIO"]
    nueva = "--reinicio" in sys.argv

    def anotar(texto):
        with open(registro, "a", encoding="utf-8") as f:
            f.write(f"{'nueva' if nueva else 'vieja'} {os.getpid()} {texto}\n")

    class Kernel:
        voz = None
        reiniciar_al_salir = not nueva

        def __init__(self):
            anotar("arranca")

        def run(self):
            if not nueva:
                threading.Thread(target=time.sleep, args=(60,)).start()  # hilo rezagado
            time.sleep(0.5)
            anotar("termina")

    sys.modules["core.kernel"] = types.SimpleNamespace(LiaKernel=Kernel)
    sys.modules["tray"] = types.SimpleNamespace(LiaTray=None)  # sin icono
    import main
    from services import startup
    startup.migrar_si_hace_falta = lambda: None
    main._MUTEX_NOMBRE = f"Local\\LiaPrueba{os.environ['LIA_PRUEBA_ID']}"
    main.main()
    sys.exit(0)

import _sandbox  # noqa: E402
sys.path.insert(0, SRC)

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


print("── Reinicio con procesos reales ──")
registro = os.path.join(_sandbox.SANDBOX_DIR, "reinicio.txt")
env = dict(os.environ, LIA_PRUEBA_REINICIO=registro, LIA_PRUEBA_ID=str(os.getpid()))
vieja = subprocess.Popen([sys.executable, os.path.abspath(__file__)], env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    codigo = vieja.wait(timeout=20)
except subprocess.TimeoutExpired:
    vieja.kill()
    codigo = "colgada"
lineas = []
fin = time.monotonic() + 20
while len(lineas) < 4 and time.monotonic() < fin:
    time.sleep(0.2)
    with open(registro, encoding="utf-8") as f:
        lineas = f.read().splitlines()
time.sleep(1)
with open(registro, encoding="utf-8") as f:
    lineas = [ln.split() for ln in f.read().splitlines()]
check(codigo == 0, f"la vieja sale aunque tenga un hilo colgado: {codigo}")
check([(a, c) for a, _, c in lineas] == [("vieja", "arranca"), ("vieja", "termina"),
                                         ("nueva", "arranca"), ("nueva", "termina")],
      f"entra una nueva, una sola vez: {lineas}")
check(len({pid for _, pid, _ in lineas}) == 2, "son procesos distintos")

print("── Menú del icono ──")
import tray  # noqa: E402

suscritos = types.SimpleNamespace(subscribe=lambda *a: None)
pedido = []
k = types.SimpleNamespace(bus=suscritos, request_restart=lambda: pedido.append("reiniciar"),
                          request_shutdown=lambda: pedido.append("salir"))
t = tray.LiaTray(k)
items = {str(i): i for i in t._icon.menu.items}
check("Reiniciar" in items and "Salir" in items, f"opciones: {[i for i in items if i != '- - - -']}")
items["Reiniciar"](t._icon)
check(pedido == ["reiniciar"], "'Reiniciar' reinicia, no solo cierra")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
