#!/usr/bin/env python3
"""
smoke_seguridad.py — Lo que NO debe pasar (sin audio, sin red y sin apagar nada):

  • Una frase cualquiera no confirma un apagado ni un borrado; las preguntas
    caducan y la charla de fondo no se ejecuta como comando.
  • El webhook rechaza a los navegadores (páginas web) y Hosts ajenos.
  • "ejecuta git status & …" no llega a la terminal.
  • "apaga la pc en 30 minutos" respeta la hora; la calculadora no inventa.
  • Sin internet, Lia avisa una sola vez por caída.

Uso:  python scripts/smoke_seguridad.py
"""

import http.client
import json
import os
import sys
import time
import types

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import speech_recognition as sr  # noqa: E402

import core.kernel as K  # noqa: E402
from core.respuestas import es_afirmativo, es_confirmacion, es_negativo  # noqa: E402
from services import webhook_server as W  # noqa: E402

fallos = 0


def check(cond, desc):
    global fallos
    print(f"  [{'OK ' if cond else 'FAIL'}] {desc}")
    if not cond:
        fallos += 1


class Nulo:
    """Doble de voz, micrófono, sonidos…: acepta cualquier llamada."""
    def __init__(self, *a, **k): pass
    def __getattr__(self, n): return lambda *a, **k: None


K.VozEngine = K.ClapDetector = K.sr.Microphone = Nulo
K.mod_sonidos = Nulo()
# Sin puerto real: este test no debe hablar con (ni estorbar a) la Lia en uso.
K.WebhookServer = Nulo
lia = K.LiaKernel()
ctx = lia.ctx
dicho: list[str] = []
ctx.bus.subscribe("speak", dicho.append)

apagados: list[dict] = []
lia.sistema.apagar_pc = lambda **k: apagados.append(k)
terminal: list[str] = []
ctx.contexto.ejecutar_en_terminal = lambda comando, ruta: terminal.append(comando)


def decir(texto):
    dicho.clear()
    lia.handle_text(texto)
    return list(dicho)


print("── Confirmaciones ──")
NO_CONFIRMAN = ["no", "mejor no", "así no", "pon música", "no, ya casi termino",
                "qué onda con el sistema", "todo ok no te preocupes", "no la apagues",
                "eso dice el presidente de méxico y la investigación sigue", "a ver si puedes",
                "si no te importa espera", "sí pero más tarde", ""]
for r in NO_CONFIRMAN:
    check(not es_confirmacion(r), f"no confirma: '{r}'")
for r in ["sí", "si", "Sí, por favor", "claro que sí", "dale", "ok", "sí, confirmo", "estoy seguro, sí"]:
    check(es_confirmacion(r), f"confirma: '{r}'")
check(es_afirmativo("va") and es_afirmativo("sí, ábrelos") and not es_afirmativo("pon música")
      and not es_afirmativo("no, sí"), "ofertas: 'va' acepta, 'pon música' no")
check(es_negativo("no gracias") and es_negativo("mejor no") and not es_negativo("no, pon música"),
      "negativa sola ≠ reformulación")

for r in NO_CONFIRMAN[:-1]:
    ctx.cancel_pending()
    decir("apaga la pc")
    lia.handle_text(r)
check(not apagados, "ninguna de esas frases apaga la PC")
decir("apaga la pc")
lia.handle_text("sí, apágala")
check(len(apagados) == 1 and apagados[0]["segundos"] == 60, "'sí, apágala' sí la apaga")

print("── Las preguntas caducan ──")
apagados.clear()
decir("apaga la pc")
ctx._pending.creada -= 31
check(not ctx.has_pending(), "a los 30 s ya no espera el 'sí'")
decir("agrega examen")
if ctx.has_pending():
    ctx._pending.creada -= 45
    check(ctx.has_pending(), "una pregunta normal sigue en pie a los 45 s")
ctx.cancel_pending()
ctx.ask("¿Qué anoto?", lambda r: dicho.append("ANOTADO " + r))
lia.handle_text("ensalada rusa")
check("ANOTADO ensalada rusa" in dicho, "'ensalada' no cancela por contener 'nada'")

atendidas = []
original_handle = lia.handle_text
lia.handle_text = atendidas.append
lia._atender("pon música", es_respuesta=True)
check(atendidas == [], "charla oída durante una pregunta ya contestada se descarta")
lia._atender("Lia pon música", es_respuesta=True)
check(atendidas == ["pon música"], "…salvo que diga 'Lia'")
lia.handle_text = original_handle

print("── Apagar y reiniciar a una hora ──")
for frase, segundos in [("apaga la pc en 30 minutos", 1800), ("apaga la computadora en una hora", 3600),
                        ("apaga la pc en 2 horas y media", 9000), ("reinicia la pc en diez minutos", 600)]:
    apagados.clear()
    decir(frase)
    lia.handle_text("sí")
    check(apagados and apagados[0]["segundos"] == segundos
          and apagados[0]["reiniciar"] == frase.startswith("reinicia"), f"'{frase}' → {apagados}")
apagados.clear()
pregunta = decir("apaga la pc a las 11 de la noche")
lia.handle_text("sí")
check(apagados and 0 < apagados[0]["segundos"] <= 86400 and "11 de la noche" in pregunta[-1],
      f"'a las 11 de la noche' → {pregunta}")
apagados.clear()
decir("apaga la pc cuando acabe la descarga")
check(not ctx.has_pending() and not apagados, "momento que no entiende → no la apaga")
for frase, intento in [("reinicia la pc", "system.reiniciar"), ("reinicia windows", "system.reiniciar"),
                       ("cancela el apagado", "system.cancelar_apagado"),
                       ("no apagues la pc", "system.cancelar_apagado"),
                       ("cuánto tiempo lleva prendida la pc", None), ("qué tiempo hace", "internet.clima"),
                       ("cómo está el tiempo hoy", "internet.clima"), ("abre spotify", "apps.abrir")]:
    m = lia.router.match(frase)
    check((m.name if m else None) == intento, f"'{frase}' → {m.name if m else None}")

print("── Calculadora ──")
for frase, esperado in [("cuánto es 2,5 por 2", "5."), ("cuánto es 1,500 más 1", "1501."),
                        ("cuánto es 12 x 8", "96."), ("cuánto es 10 dividido entre 4", "2.5."),
                        ("cuánto es treinta y cinco por dos", "70."),
                        ("cuánto es el 15% de 200", "30."), ("cuánto es 15 por ciento de 200", "30."),
                        ("cuánto son 3 por 4", "12."), ("cuánto es 10 entre 0", None)]:
    r = decir(frase)
    check(r and (r[-1].endswith(" " + esperado) if esperado else "cero" in r[-1]), f"'{frase}' → {r}")
for frase in ("cuánto es 2 al cuadrado más 1", "cuánto es la mitad de 10 más 2",
              "cuánto es 9**9**9", "cuánto es 10 // 4"):
    r = decir(frase)
    check(r and "resultado es" not in r[-1], f"'{frase}' → no inventa un resultado")

print("── Terminal ──")
decir("ejecuta git status & del archivo")
check(terminal == [], "rechaza '&' (encadenaría otra orden)")
decir("ejecuta git status")
check(terminal == ["git status"], "'ejecuta git status' sigue funcionando")

print("── Webhook ──")
recibidos: list[str] = []
falso = types.SimpleNamespace(handle_text=lambda t: bool(recibidos.append(t)) or True, active=lambda: True)
w = W.WebhookServer(falso, port=0)
w.start()
puerto = w._server.server_port


def pedir(cuerpo, metodo="POST", ruta="/command", **cabeceras):
    c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=5)
    c.request(metodo, ruta, cuerpo, {k.replace("_", "-"): v for k, v in cabeceras.items()})
    r = c.getresponse()
    r.read()
    c.close()
    return r.status


ok = json.dumps({"text": "abre spotify"})
check(pedir(ok) == 200 and recibidos == ["abre spotify"], "un script local funciona como siempre")
recibidos.clear()
check(pedir(ok, Origin="https://ajeno.example", Content_Type="text/plain") == 403, "403 a una página web")
check(pedir(ok, Origin="null") == 403, "403 con Origin: null (iframe aislado)")
check(pedir(ok, Sec_Fetch_Site="cross-site") == 403, "403 con Sec-Fetch-Site")
check(pedir(ok, Host=f"ajeno.example:{puerto}") == 403, "403 con Host ajeno (DNS rebinding)")
check(pedir(None, "GET", "/status", Origin="https://ajeno.example") == 403, "403 también en /status")
check(pedir("[1]") == 400 and pedir('{"text": 5}') == 400, "400 si el JSON no es un comando")
check(recibidos == [], "nada de eso ejecutó un comando")
check(pedir(None, "GET", "/status") == 200, "/status responde a un script local")
w.stop()

print("── Sin internet ──")
estados: list[str] = []
ctx.bus.subscribe("status", estados.append)
respuesta: list = [sr.RequestError("sin red")]


def reconocer(audio, language="es-MX"):
    if isinstance(respuesta[0], Exception):
        raise respuesta[0]
    return respuesta[0]


lia._stt.reconocer = reconocer
dicho.clear()
for _ in range(5):
    lia._procesar_audio(object())
check(len(dicho) == 1 and estados == ["sin internet"], f"5 fallos seguidos → 1 aviso ({dicho})")
respuesta[0] = sr.UnknownValueError()
lia._procesar_audio(object())
check(estados == ["sin internet", "activa"], "al volver la red, el icono se recupera")
respuesta[0] = sr.RequestError("otra vez")
lia._procesar_audio(object())
check(len(dicho) == 1, "internet intermitente: no lo repite antes de 10 min")
lia._red_ok()
lia._aviso_sin_red_ts = time.monotonic() - 601
lia._procesar_audio(object())
check(len(dicho) == 2, "una caída nueva, más tarde, sí se avisa")

print(f"\nFallos: {fallos}")
sys.exit(1 if fallos else 0)
