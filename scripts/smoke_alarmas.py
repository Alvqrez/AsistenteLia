#!/usr/bin/env python3
"""
smoke_alarmas.py — Alarmas y recordatorios con frases naturales (sin audio):

  • "pon una alarma a las 9:30 pm", "pon un recordatorio a las 6:45 de la tarde",
    "despiértame mañana a las 6", "alarma en 10 minutos", "entre semana"…
  • Lo que falta se pregunta ("¿A qué hora?", "¿Qué quieres que te recuerde?").
  • La alarma suena hasta que dices algo (sin "Lia"): "ya" la apaga, "5 minutos
    más" la pospone, "qué hora es" la apaga y responde; se apaga sola al rato.
  • Lia no se apaga la alarma al oírse a sí misma (filtro de eco).

Uso:  python scripts/smoke_alarmas.py
"""

import datetime as dt
import os
import sys
import time

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.context import AssistantContext  # noqa: E402
from core.event_bus import Event, EventBus  # noqa: E402
from core.normalizer import normalize  # noqa: E402
from core.router import IntentRouter  # noqa: E402
from core.skill import SkillRegistry  # noqa: E402
from mod_personalidad import Persona  # noqa: E402
import mod_recordatorios as MR  # noqa: E402
import mod_sonidos  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


pitidos = []
mod_sonidos.sonido_alarma = lambda: pitidos.append(time.monotonic())
MR.RecordatoriosTools._iniciar_monitor = lambda self: None
MR.RecordatoriosTools._quitar_silencio = staticmethod(lambda: None)  # no tocar el volumen real

bus = EventBus()
ctx = AssistantContext(bus, config=None, persona=Persona("Leo"), memory=None)
oido = []
bus.subscribe(Event.SPEAK, oido.append)


class FakeSistema:
    def notificar(self, *a): pass


class FakeKernel:
    def __init__(self): self.reenvios = []
    def handle_text(self, t): self.reenvios.append(t)


class FakeScheduler:
    def __init__(self): self.programados = []
    def schedule_in(self, mensaje, mins, kind=None): self.programados.append((mensaje, mins))


ctx.sistema = FakeSistema()
ctx.kernel = FakeKernel()
ctx.scheduler = FakeScheduler()
ctx.recordatorios = MR.RecordatoriosTools(ctx)
router = IntentRouter(ctx)
ctx.kernel.router = router
reg = SkillRegistry()
reg.register_all(router, ctx, package_name="skills")
reg.register_all(router, ctx, package_name="plugins")
R = ctx.recordatorios


def decir(frase):
    """Como el kernel: normaliza y rutea."""
    oido.clear()
    router.handle_text(frase)
    return list(oido)


def ultimo():
    return R._datos["recordatorios"][-1]


ahora = dt.datetime.now()
hoy, manana = ahora.date(), ahora.date() + dt.timedelta(days=1)


def fecha_esperada(hhmm):
    """Hoy si la hora aún no pasa; si no, mañana."""
    h, m = map(int, hhmm.split(":"))
    return (hoy if ahora.replace(hour=h, minute=m, second=0, microsecond=0) > ahora else manana).isoformat()


print("── Horas habladas ──")
for dicho, esperado in [("a las 12 am", "00:00"), ("a las 12 de la noche", "00:00"),
                        ("a las 12 pm", "12:00"), ("a las 9:30 pm", "21:30"),
                        ("a las 6:45 de la tarde", "18:45"), ("a las 5 am", "05:00")]:
    check(MR._parsear_hora(dicho) == esperado, f"'{dicho}' → {MR._parsear_hora(dicho)}")

print("── Crear alarmas ──")
dicho = decir("pon una alarma a las 9:30 p.m.")
a = ultimo()
check(a.get("tipo") == "alarma" and a["hora"] == "21:30" and a["fecha"] == fecha_esperada("21:30"),
      f"'pon una alarma a las 9:30 p.m.' → {a['fecha']} {a['hora']}")
check(dicho and "Alarma puesta" in dicho[-1] and "9:30 de la noche" in dicho[-1], f"confirma: {dicho[-1]!r}")
decir("despiértame mañana a las 6 de la mañana")
a = ultimo()
check(a["fecha"] == manana.isoformat() and a["hora"] == "06:00" and a["mensaje"] == "",
      f"'despiértame mañana a las 6 de la mañana' → {a['fecha']} {a['hora']}")
decir("podrías ponerme una alarma a las 7 para ir al gimnasio por favor")
check(ultimo()["mensaje"] == "ir al gimnasio", f"mensaje de la alarma: {ultimo()['mensaje']!r}")
decir("pon una alarma en 10 minutos")
a = ultimo()
dif = (dt.datetime.fromisoformat(f"{a['fecha']}T{a['hora']}") - dt.datetime.now()).total_seconds() / 60
check(9 <= dif <= 11, f"'en 10 minutos' → {a['hora']} ({dif:.1f} min)")
decir("pon una alarma entre semana a las 6:30")
check(ultimo().get("repetir") == [0, 1, 2, 3, 4] and ultimo()["hora"] == "06:30", "alarma recurrente entre semana")
decir("pon una alarma a la medianoche")
check(ultimo()["hora"] == "00:00" and ultimo()["fecha"] == manana.isoformat(), "'a la medianoche' → mañana 00:00")

print("── Lo que falta se pregunta ──")
dicho = decir("pon una alarma")
check(ctx.has_pending() and dicho == ["¿A qué hora?"], "'pon una alarma' → ¿A qué hora?")
decir("siete y media")
check(ultimo()["hora"] in ("07:30", "19:30") and not ctx.has_pending(), f"responde 'siete y media' → {ultimo()['hora']}")

print("── Recordatorios ──")
dicho = decir("pon un recordatorio a las 6:45 de la tarde")
check(dicho == ["¿Qué quieres que te recuerde?"], "sin mensaje → lo pregunta")
decir("sacar a pasear al perro")
r = ultimo()
check(r.get("tipo") is None and r["hora"] == "18:45" and r["mensaje"] == "sacar a pasear al perro",
      f"recordatorio 18:45 '{r['mensaje']}'")
decir("pon un recordatorio para mañana a las 9 de pagar la luz")
r = ultimo()
check((r["fecha"], r["hora"], r["mensaje"]) == (manana.isoformat(), "09:00", "pagar la luz"),
      f"'para mañana a las 9 de pagar la luz' → {r['fecha']} {r['hora']} '{r['mensaje']}'")
decir("crea un recordatorio a las 5 para llamar a mamá")
check(ultimo()["mensaje"] == "llamar a mamá", f"'para llamar a mamá' → '{ultimo()['mensaje']}'")
dicho = decir("pon un recordatorio de comprar pan")
check(dicho == ["¿Para cuándo?"], "sin hora → ¿Para cuándo?")
decir("mañana a las 8")
check(ultimo()["mensaje"] == "comprar pan" and ultimo()["fecha"] == manana.isoformat(), "completa con la respuesta")
decir("pon un recordatorio en 20 minutos de sacar la ropa")
check(ctx.scheduler.programados[-1] == ("sacar la ropa", 20.0), "en N minutos → scheduler")
decir("recuérdame a las 6 de la mañana tomar la pastilla")
check(ultimo()["hora"] == "06:00" and ultimo()["fecha"] == fecha_esperada("06:00"),
      "'de la mañana' es la franja, no 'mañana' el día")

print("── Listar y quitar ──")
dicho = decir("mis alarmas")
check(dicho and dicho[0].startswith("Tienes ") and "alarmas" in dicho[0], f"lista: {dicho[0][:60]!r}…")
n = len(R.alarmas())
decir("quita la alarma de las 9:30 de la noche")
check(len(R.alarmas()) == n - 1 and all(a["hora"] != "21:30" for a in R.alarmas()), "quita la de las 9:30 pm")
dicho = decir("borra la alarma")
check(ctx.has_pending() and "¿Cuál quito?" in dicho[-1], "varias alarmas → pregunta cuál")
ctx.cancel_pending()
decir("borra todas las alarmas")
check(R.alarmas() == [], "borra todas")

print("── Sonar ──")
MR._ALARMA_MAX_S = 30


def sonar(hhmm="07:00", mensaje="", repetir=None):
    rec = R._crear(mensaje, hoy, hhmm, repetir, "alarma", confirmacion="(creada)")
    h, m = map(int, hhmm.split(":"))
    R._disparar_pendientes(ahora=dt.datetime.combine(hoy, dt.time(h, m, 20)))
    time.sleep(0.15)
    return rec


oido.clear()
pitidos.clear()
sonar("07:00")
aviso = oido[-1] if oido else ""
check(R.alarma_sonando and ctx.has_pending(), "suena y espera respuesta (sin decir 'Lia')")
check(aviso.startswith("Son las 7 de la mañana"), f"aviso: {aviso!r}")
check(len(pitidos) >= 1, "pita")
check(ctx.es_eco(aviso.lower().rstrip(".")), "reconoce su propio aviso como eco")
check(not ctx.es_eco("ya"), "'ya' no es eco")
dicho = decir("ya")
check(not R.alarma_sonando and not ctx.has_pending() and "Alarma apagada." in dicho, "'ya' la apaga")

sonar("07:05")
dicho = decir("5 minutos más")
a = ultimo()
dif = (dt.datetime.fromisoformat(f"{a['fecha']}T{a['hora']}") - dt.datetime.now()).total_seconds() / 60
check(not R.alarma_sonando and 4 <= dif <= 6 and any("5 minutos" in d for d in dicho),
      f"'5 minutos más' la pospone ({dif:.1f} min): {dicho}")

sonar("07:10")
ctx.kernel.reenvios.clear()
decir("qué hora es")
check(not R.alarma_sonando and ctx.kernel.reenvios == ["qué hora es"], "'qué hora es' la apaga y responde")

sonar("07:15")
decir("aborta")
check(not R.alarma_sonando and not ctx.has_pending(), "'aborta' la apaga")

sonar("07:20")
ctx.cancel_pending()  # p.ej. otra pregunta pisó la de la alarma
decir("apaga la alarma")
check(not R.alarma_sonando, "'apaga la alarma' funciona aunque ya no haya pregunta pendiente")

MR._ALARMA_MAX_S = 0.5
sonar("07:25")
time.sleep(1.5)
check(not R.alarma_sonando and not ctx.has_pending(), "se apaga sola si nadie responde")
MR._ALARMA_MAX_S = 30

print("── Casos especiales ──")
rec = sonar("06:00", repetir=[hoy.weekday()])
R.detener_alarma(hablar=False)
check(rec["fecha"] > hoy.isoformat() and not rec.get("mostrado"), "recurrente: tras sonar pasa a la próxima")
oido.clear()
hace_2h = (dt.datetime.now() - dt.timedelta(hours=2)).replace(second=0, microsecond=0)
R._crear("", hace_2h.date(), hace_2h.strftime("%H:%M"), None, "alarma", confirmacion="(creada)")
R._disparar_pendientes()
check(not R.alarma_sonando and any("No pude sonar tu alarma" in o for o in oido),
      "alarma perdida con la PC apagada: avisa en vez de sonar horas tarde")
decir("pospón la alarma")
check(any("No hay ninguna alarma sonando" in o for o in oido), "posponer sin alarma sonando")

print("── No rompe lo de antes ──")
for frase, intent in [("abre alarmas y reloj", "apps.abrir"), ("avísame si llueve", None),
                      ("recordatorio completado pagar luz", "rem.completar"),
                      ("mis recordatorios", "rem.listar"), ("pon música", "musica.reproducir")]:
    m = router.match(normalize(frase))
    check((m.name if m else None) == intent, f"'{frase}' → {m.name if m else None}")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
