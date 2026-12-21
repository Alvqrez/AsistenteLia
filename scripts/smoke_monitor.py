#!/usr/bin/env python3
"""
smoke_monitor.py — Avisos automáticos (services/monitor.py).

Usa una carpeta de descargas temporal y procesos propios: no toca Descargas ni
los programas abiertos.

Uso:  python scripts/smoke_monitor.py
"""

import http.client
import json
import os
import subprocess
import sys
import time
import types

import _sandbox
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.context import AssistantContext  # noqa: E402
from core.event_bus import EventBus  # noqa: E402
from core.router import IntentRouter  # noqa: E402
from core.skill import SkillRegistry  # noqa: E402
from services import monitor as M  # noqa: E402
from services import webhook_server as W  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


class Config(dict):
    def set(self, k, v):
        self[k] = v


DESC = os.path.join(_sandbox.SANDBOX_DIR, "Descargas")
os.makedirs(DESC)


def archivo(nombre, datos=b"x"):
    with open(os.path.join(DESC, nombre), "wb") as f:
        f.write(datos)


dicho, silencio = [], [False]
cfg = Config(monitor_activo=True, monitor_disco_gb=0)
mon = M.Monitor(cfg, dicho.append, lambda: silencio[0], descargas=DESC)


def pasada(n=1):
    dicho.clear()
    for _ in range(n):
        mon.revisar()
    return list(dicho)


print("── Descargas ──")
archivo("viejo.pdf")
check(pasada(3) == [], "lo que ya estaba no se anuncia")
archivo("Sin confirmar 1.crdownload")
check(pasada(3) == [], "a medio bajar (Chrome) no se anuncia")
os.rename(os.path.join(DESC, "Sin confirmar 1.crdownload"), os.path.join(DESC, "mi_tarea-final.pdf"))
check(pasada(3) == ["Terminó la descarga de mi tarea final."], f"al terminar se anuncia una vez: {dicho}")
os.rename(os.path.join(DESC, "mi_tarea-final.pdf"), os.path.join(DESC, "otro nombre.pdf"))
check(pasada(3) == [], "cambiarle el nombre a un archivo no es una descarga")
archivo("juego.zip", b"")
archivo("juego.a1b2.zip.part")
check(pasada(3) == [], "a medio bajar (Firefox) no se anuncia")
os.remove(os.path.join(DESC, "juego.a1b2.zip.part"))
archivo("juego.zip", b"listo")
check(pasada(3) == ["Terminó la descarga de juego."], f"Firefox al terminar: {dicho}")
archivo("lento.iso", b"1")
r = pasada()
archivo("lento.iso", b"12")
check(r + pasada() == [], "mientras crece no se anuncia")
check(pasada(2) == ["Terminó la descarga de lento."], "cuando deja de crecer, sí")
for i in range(5):
    archivo(f"foto{i}.jpg")
check(pasada(3) == ["Terminaron 5 descargas."], f"varias juntas, en una frase: {dicho}")

print("── Apagar y encender ──")
cfg["monitor_activo"] = False
archivo("con avisos apagados.pdf")
check(pasada(3) == [], "apagado no avisa")
cfg["monitor_activo"] = True
check(pasada(3) == [], "al encender no recita lo que bajó estando apagado")

print("── Disco ──")
cfg["monitor_disco_gb"], mon._proximo_disco = 10 ** 6, 0
check(len(pasada()) == 1 and "gigas libres" in dicho[0], f"poco espacio: {dicho}")
mon._proximo_disco = 0
check(pasada() == [], "no lo repite el mismo día")
cfg["monitor_disco_ultimo"], mon._proximo_disco = "2000-01-01", 0
check(len(pasada()) == 1, "otro día sí")
cfg["monitor_disco_gb"], cfg["monitor_disco_ultimo"], mon._proximo_disco = 0, None, 0
check(pasada() == [], "con espacio de sobra no avisa")

print("── Silencio: se guarda y se dice después ──")
silencio[0] = True
mon.avisar("Uno.")
mon.avisar("Dos.")
mon.avisar("Dos.")
check(pasada() == [], "en silencio no habla")
silencio[0] = False
check(pasada() == ["Uno. Dos."], f"al volver lo dice todo, sin repetir: {dicho}")
silencio[0] = True
for i in range(30):
    mon.avisar(f"Aviso {i}.")
mon._guardados = [(t - 120, x) for t, x in mon._guardados]
silencio[0] = False
pasada()
check(len(dicho) == 1 and dicho[0].startswith("Mientras tanto:") and "Y 15 avisos más." in dicho[0],
      f"muchos y atrasados: resumidos: {dicho}")

print("── Qué programa vigilar ──")
P = {
    1: dict(ppid=0, name="explorer.exe", create_time=1),
    2: dict(ppid=1, name="powershell.exe", create_time=2),
    3: dict(ppid=2, name="python.exe", create_time=3),       # entorno virtual…
    4: dict(ppid=3, name="python.exe", create_time=4),       # …y su hijo real
    5: dict(ppid=2, name="conhost.exe", create_time=9),
    6: dict(ppid=2, name="cmd.exe", create_time=5),
    7: dict(ppid=6, name="node.exe", create_time=6),
    8: dict(ppid=1, name="spotify.exe", create_time=8),
}
check(M.elegir_proceso(P) == 7, "sin nombre: el más reciente de una terminal")
check(M.elegir_proceso(P, excluidos={7}) == 3, "sin contar los excluidos")
check(M.elegir_proceso(P, "python") == 3, "con nombre: el primero de su cadena")
check(M.elegir_proceso(P, "spotify") == 8, "con nombre: también fuera de la terminal")
check(M.elegir_proceso(P, "flutter") is None, "si no existe, ninguno")
check(M.elegir_proceso({1: P[1]}) is None, "sin nada en la terminal, ninguno")

print("── Esperar a un proceso de verdad ──")


def esperar_aviso(codigo, cancelar=False):
    dicho.clear()
    p = subprocess.Popen([sys.executable, "-c", f"import sys; sys.stdin.read(); sys.exit({codigo})"],
                         stdin=subprocess.PIPE)  # vive hasta que se le cierra stdin
    original = M.elegir_proceso
    M.elegir_proceso = lambda *a, **k: p.pid
    try:
        nombre = mon.vigilar()
    finally:
        M.elegir_proceso = original
    vigila = mon.vigilando()
    if cancelar:
        mon.dejar_de_vigilar()
    p.stdin.close()
    p.wait()
    fin = time.monotonic() + (1 if cancelar else 5)
    while not dicho and time.monotonic() < fin:
        time.sleep(0.05)
    return nombre, vigila


nombre, vigila = esperar_aviso(0)
check(vigila == [nombre] and dicho and "sin errores" in dicho[0], f"termina bien: {dicho}")
esperar_aviso(3)
check(bool(dicho) and "con un error" in dicho[0], f"termina con error: {dicho}")
check(mon.vigilando() == [], "al terminar deja de vigilar")
esperar_aviso(0, cancelar=True)
check(dicho == [], "'ya no me avises' lo cancela")

print("── Órdenes de voz ──")
ctx = AssistantContext(EventBus(), config=None, persona=None, memory=None)
router = IntentRouter(ctx)
reg = SkillRegistry()
reg.register_all(router, ctx, package_name="skills")
reg.register_all(router, ctx, package_name="plugins")
pedidos, voz = [], []
ctx.bus.subscribe("speak", voz.append)
ctx.attach_service("monitor", mon)
mon.vigilar = lambda que="": pedidos.append(que) or "algo"
for frase, que in [
    ("avísame cuando termine", ""),
    ("avísame cuando termine el build", ""),
    ("avísame cuando el build termine", ""),
    ("avisame cuando acabe de compilar", ""),
    ("avísame en cuanto termine flutter", "flutter"),
]:
    pedidos.clear()
    router.handle_text(frase)
    check(pedidos == [que], f"'{frase}' → vigila {pedidos}")
pedidos.clear()
router.handle_text("avísame cuando termine la descarga")
check(not pedidos and "descargas" in voz[-1], f"la descarga ya se avisa sola: {voz[-1]}")
for frase, intent in [
    ("avísame en 10 minutos que saque la ropa", "rem."),
    ("avísame a las 5 de la junta", "rem."),
    ("apaga los avisos", "avisos.apagar"),
    ("activa los avisos", "avisos.encender"),
    ("qué avisos tienes", "avisos.estado"),
    ("ya no me avises", "avisos.olvidar"),
    ("apaga la computadora", "system.apagar"),
]:
    m = router.match(frase)
    check(m is not None and m.name.startswith(intent), f"'{frase}' → {m and m.name}")
router.handle_text("apaga los avisos")
check(cfg["monitor_activo"] is False, "'apaga los avisos' queda guardado")
router.handle_text("activa los avisos")
check(cfg["monitor_activo"] is True, "'activa los avisos' queda guardado")

print("── Webhook /aviso ──")
w = W.WebhookServer(types.SimpleNamespace(monitor=mon), port=0)
w.start()
puerto = w._server.server_address[1]


def post(cuerpo, **cabeceras):
    c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=5)
    c.request("POST", "/aviso", json.dumps(cuerpo), cabeceras)
    r = c.getresponse()
    r.read()
    return r.status


dicho.clear()
check(post({"text": "Terminó el build."}) == 200 and dicho == ["Terminó el build."], f"se dice: {dicho}")
dicho.clear()
check(post({"text": "hola"}, Origin="https://malo.com") == 403 and not dicho, "una página web no puede")
check(post({"text": ""}) == 400, "vacío → 400")
post({"text": "a" * 5000})
check(len(dicho[-1]) <= 300, "un texto enorme se recorta")
cfg["monitor_activo"] = False
dicho.clear()
check(post({"text": "hola"}) == 200 and not dicho, "con los avisos apagados no habla")
w.stop()

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
