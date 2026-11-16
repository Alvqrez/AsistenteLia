#!/usr/bin/env python3
"""
smoke_mejoras.py — Pase 2026-11 de "más asistente" (sin audio ni red):

  • seguimiento de conversación ("más", "y discord", "ciérralo")
  • "¿qué dijiste?" repite la última respuesta (ráfaga)
  • recordatorios recurrentes, atrasados y fechas en español
  • hábitos ("lo de siempre") y oferta proactiva

Uso:  python scripts/smoke_mejoras.py
"""

import datetime as dt
import os
import sys
import time

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.context import AssistantContext  # noqa: E402
from core.event_bus import Event, EventBus  # noqa: E402
from core.router import IntentRouter  # noqa: E402
from core.skill import SkillRegistry  # noqa: E402
from mod_personalidad import Persona  # noqa: E402
import mod_recordatorios as MR  # noqa: E402
import skills.habitos as SH  # noqa: E402
from services.habitos import Habitos  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


SH._ESPERA_OFERTA_S = 0.2
bus = EventBus()
ctx = AssistantContext(bus, config=None, persona=Persona("Leo"), memory=None)
oido = []
bus.subscribe(Event.SPEAK, oido.append)


class FakeSistema:
    def notificar(self, *a): pass


class FakeKernel:
    def __init__(self): self.reenvios = []
    def handle_text(self, t): self.reenvios.append(t)


ctx.sistema = FakeSistema()
ctx.kernel = FakeKernel()
MR.RecordatoriosTools._iniciar_monitor = lambda self: None
ctx.recordatorios = MR.RecordatoriosTools(ctx)
hab = Habitos(bus, _sandbox.DATA_DIR)
ctx.attach_service("habitos", hab)

router = IntentRouter(ctx)
reg = SkillRegistry()
reg.register_all(router, ctx, package_name="skills")
reg.register_all(router, ctx, package_name="plugins")


def ejecutado(name, text):
    bus.publish(Event.COMMAND_EXECUTED, {"name": name, "text": text})


def reenvio(frase):
    ctx.kernel.reenvios.clear()
    router.handle_text(frase)
    return list(ctx.kernel.reenvios)


print("── Seguimiento de conversación ──")
check(router.match("más") is None, "'más' sin contexto no hace nada")
ejecutado("musica.subir_volumen", "sube el volumen")
check(reenvio("un poco más") == ["sube el volumen"], "'un poco más' repite subir volumen")
check(reenvio("menos") == ["baja el volumen"], "'menos' invierte el ajuste")
ejecutado("apps.abrir", "abre spotify")
check(reenvio("y discord") == ["abre discord"], "'y discord' tras abrir → abre discord")
ejecutado("apps.cerrar_app", "cierra chrome")
check(reenvio("y discord") == ["cierra discord"], "'y discord' tras cerrar → cierra discord")
check(router.match("ciérralo").name == "ws.cerrar_ultimo", "'ciérralo' cierra lo último")

print("── ¿Qué dijiste? ──")
ctx.say("Algo viejo.")
time.sleep(3.2)
ctx.say("Primera frase.")
ctx.say("Segunda frase.")
oido.clear()
router.handle_text("qué dijiste")
check(oido == ["Primera frase.", "Segunda frase."], "repite la última ráfaga completa, sin lo viejo")
oido.clear()
router.handle_text("mande")
check(oido == ["Primera frase.", "Segunda frase."], "se puede pedir otra vez ('mande')")

print("── Recordatorios ──")
oido.clear()
router.handle_text("recuérdame todos los lunes a las ocho sacar la basura")
rec = ctx.recordatorios._datos["recordatorios"][-1]
check(rec.get("repetir") == [0] and rec["hora"] == "08:00" and rec["mensaje"] == "sacar la basura",
      f"recurrente semanal guardado ({rec.get('repetir')}, {rec['hora']}, '{rec['mensaje']}')")
check(dt.date.fromisoformat(rec["fecha"]).weekday() == 0, "su próxima fecha cae en lunes")
check("las 8 de la mañana" in oido[-1], f"lo dice en lenguaje natural: {oido[-1]!r}")
router.handle_text("recuérdame el quince de julio el cumpleaños de mamá")
check("julio" in oido[-1] and "July" not in oido[-1], "meses en español (antes strftime daba 'July')")
hoy = dt.date.today()
ctx.recordatorios.agregar("pagar la luz", "mañana a las 9")
atrasado = ctx.recordatorios._datos["recordatorios"][-1]
atrasado["fecha"] = (hoy - dt.timedelta(days=2)).isoformat()
oido.clear()
ctx.recordatorios._disparar_pendientes()
check(any("Tenías pendiente" in o and "pagar la luz" in o for o in oido),
      "un recordatorio atrasado (PC apagada) se avisa al volver")
router.handle_text("borra el recordatorio de la basura")
check(all("basura" not in r["mensaje"] for r in ctx.recordatorios._datos["recordatorios"]),
      "'borra el recordatorio…' elimina la serie")

print("── Hábitos ──")
# Las secciones anteriores publicaron "abre spotify" (cuenta como abierto HOY,
# y lo abierto hoy no se sugiere): empezar esta sección limpia.
hab._eventos.clear()
oido.clear()
router.handle_text("lo de siempre")
check("Todavía no" in oido[-1], "sin datos no inventa hábitos")
ahora = dt.datetime.now()
for d in (1, 2, 4):
    hab.registrar("abre spotify", ahora - dt.timedelta(days=d, minutes=20))
    hab.registrar("abre vscode", ahora - dt.timedelta(days=d))
hab.registrar("abre discord", ahora - dt.timedelta(days=3))
check(hab.sugerencias() == ["abre vscode", "abre spotify"] or
      sorted(hab.sugerencias()) == ["abre spotify", "abre vscode"],
      f"detecta lo que abres ≥3 días a esta hora ({hab.sugerencias()})")
ctx.kernel.reenvios.clear()
router.handle_text("lo de siempre")
check(sorted(ctx.kernel.reenvios) == ["abre spotify", "abre vscode"], "'lo de siempre' los abre")
ejecutado("apps.abrir", "abre spotify")
hab.registrar("abre spotify")
time.sleep(0.6)
check(ctx.has_pending() and "VS Code" in oido[-1], f"oferta proactiva: {oido[-1]!r}")
ctx.cancel_pending()

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
