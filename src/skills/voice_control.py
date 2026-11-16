#!/usr/bin/env python3
"""
voice_control.py — Control de Lia: voz, pausa, apagado, ayuda, dashboard,
configuración y calibración.

Reúne las intenciones "meta" que en el diseño anterior vivían dispersas al
principio del if/elif. La lógica de ciclo de vida (pausar/reactivar/apagar) se
delega al kernel a través de `ctx.kernel`.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading

from core.intent import IntentSpec
from core.matchers import after_trigger, any_of, contains_any, equals_any, regex
from core.skill import Skill
from skills import _help

logger = logging.getLogger("lia.skill.voice")

try:
    import mod_sonidos
except Exception:  # pragma: no cover
    mod_sonidos = None


# ── Handlers ───────────────────────────────────────────────────────────────
def _cancel_sin_pendiente(ctx, match):
    ctx.say("No hay ninguna acción pendiente.")


def _gracias(ctx, match):
    _help.cerrar_txt_comandos()
    ctx.say(ctx.persona.gracias())


def _ayuda(ctx, match):
    registry = ctx.service("commands")
    _help.abrir_txt_comandos(registry)
    if registry is not None:
        ctx.say(_help.resumen_hablado(registry))
    else:
        ctx.say("Aquí tienes todos mis comandos.")
    ctx.registrar_actividad("Abrió Comandos.txt")


def _buscar_comando(ctx, match):
    registry = ctx.service("commands")
    consulta = match.slot("resto", "").strip()
    if registry is None or not consulta:
        ctx.say("Dime qué comando buscas, por ejemplo: busca comando pomodoro.")
        return
    resultados = registry.search(consulta)[:5]
    if not resultados:
        ctx.say(f"No encontré comandos relacionados con '{consulta}'.")
        return
    partes = []
    for s in resultados:
        frase = s.aliases[0] if s.aliases else (s.examples[0] if s.examples else s.name)
        partes.append(f"'{frase}' — {s.description or s.name}")
    ctx.say(f"Encontré {len(resultados)}: " + ". ".join(partes))


def _repetir_respuesta(ctx, match):
    """'¿Qué dijiste?' / '¿mande?' → repite la última respuesta de Lia."""
    frases = ctx.ultima_respuesta()
    if not frases:
        ctx.say("Todavía no he dicho nada.", registrar=False)
        return
    for frase in frases:
        ctx.say(frase, registrar=False)


def _inicio_windows(activar: bool):
    """Fábrica de handlers: activa/desactiva el arranque con Windows."""
    def _handler(ctx, match):
        from services import startup
        ok = startup.activar() if activar else startup.desactivar()
        if not ok:
            ctx.say("No pude cambiar el inicio automático. Revise el log.")
        elif activar:
            ctx.say("Listo. Arrancaré sola cada vez que encienda la computadora.")
        else:
            ctx.say("Listo. Ya no arrancaré con Windows.")
    return _handler


def _config(ctx, match):
    ctx.config.asistente_configuracion(ctx)


def _modo_minimo(ctx, match):
    ctx.config.set("tts_mode", "minimal")
    ctx.persona.set_modo("minimal")
    ctx.say("Modo mínimo.")


def _modo_normal_tts(ctx, match):
    ctx.config.set("tts_mode", "normal")
    ctx.persona.set_modo("normal")
    ctx.say(ctx.persona.saludo_corto())


def _voz_motor(motor: str):
    """Fábrica de handlers para cambiar el motor de voz (edge/piper)."""
    def _handler(ctx, match):
        if ctx.voz is None:
            ctx.say("El motor de voz no está disponible.")
            return
        if not ctx.voz.set_motor(motor):
            if motor == "piper":
                ctx.say("La voz offline no está instalada. Ejecute el script "
                        "descargar voz en la carpeta scripts.")
            else:
                ctx.say("La voz de Edge no está instalada.")
            return
        ctx.config.set("tts_motor", motor)
        if motor == "piper":
            ctx.say("Voz offline activada. Ya no necesito internet para hablar.")
        else:
            ctx.say("Voz de Edge activada. Si falla internet, uso la voz offline.")
    return _handler


def _cambiar_voz(ctx, match):
    """'usa la voz de dalia' → cambia la voz Edge y la persiste."""
    from mod_voz import VOCES
    nombre = match.slot("voz", "").strip().replace("á", "a")
    if ctx.voz is None or nombre not in VOCES:
        ctx.say("No conozco esa voz. Tengo: " + ", ".join(VOCES) + ".")
        return
    ctx.voz.set_voice(nombre)
    ctx.voz.set_motor("edge")
    ctx.config.set("tts_voz_edge", VOCES[nombre])
    ctx.config.set("tts_motor", "edge")
    ctx.say(f"Listo, ahora hablo con la voz de {nombre.capitalize()}.")


# Saludo simple: responde SOLO el saludo (sin rutina). Anclado al texto
# completo para no secuestrar frases como "buenos días, abre spotify".
_SALUDO_RX = (r"^(?:oye\s+)?(?:hola|hey|qu[eé] tal|buenas"
              r"|buen[oa]?s? d[ií]as?|buenas tardes|buenas noches)"
              r"(?:,?\s+l[ií]a)?$")


def _saludo(ctx, match):
    texto = match.text
    if "noche" in texto:
        ctx.say("Buenas noches.")
    elif "tarde" in texto:
        ctx.say("Buenas tardes.")
    elif "día" in texto or "dia" in texto:
        ctx.say("Buenos días.")
    else:
        ctx.say(f"Hola, {ctx.persona.nombre}.")


def _aborta(ctx, match):
    """Kill switch global: detiene voz, modos activos y cualquier pregunta
    pendiente. Registrado con global_override=True para que funcione sin
    importar el estado de la conversación (ver core/router.py)."""
    ctx.cancel_pending()
    if ctx.voz is not None:
        ctx.voz.detener_inmediato()
    focus = getattr(ctx, "focus", None)
    if focus is not None and focus.activo:
        focus.desactivar()
    memoria = getattr(ctx, "memoria", None)
    if memoria is not None and memoria.pomodoro_en_curso():
        memoria.cancelar_pomodoro()
    if mod_sonidos:
        mod_sonidos.sonido_abortado()
    ctx.say("Abortado.")


def _silencio(ctx, match):
    if ctx.voz is not None:
        ctx.voz.set_silencioso(True)
    print("Modo silencioso activado.")


def _habla(ctx, match):
    if ctx.voz is not None:
        ctx.voz.set_silencioso(False)
    ctx.say(ctx.persona.voz_reactivada())


def _pausa(ctx, match):
    if ctx.kernel is not None:
        ctx.kernel.pause()
    ctx.say(ctx.persona.pausa())


def _reactivar(ctx, match):
    estaba_en_pausa = ctx.kernel.resume() if ctx.kernel is not None else False
    if estaba_en_pausa:
        ctx.say(ctx.persona.reactivacion())
    else:
        ctx.say(ctx.persona.saludo_corto())


def _apagate(ctx, match):
    if mod_sonidos:
        mod_sonidos.sonido_apagado()
    ctx.say(ctx.persona.apagado())
    if ctx.kernel is not None:
        ctx.kernel.request_shutdown()


def _calibrar(ctx, match):
    ctx.say("Voy a calibrar el detector de aplausos. Abre la consola y sigue las instrucciones.")
    script = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "calibrar_perfil.py",
    )

    def _run():
        try:
            subprocess.run([sys.executable, script], check=True)
            if ctx.detector is not None:
                ctx.detector.recargar_perfil()
            ctx.say("Calibración completada. Umbrales personalizados cargados.")
        except Exception:
            ctx.say("Hubo un error durante la calibración. Revisa la consola.")

    threading.Thread(target=_run, daemon=True).start()


class VoiceControlSkill(Skill):
    name = "voice_control"
    category = "control"

    def intents(self, ctx):
        return [
            IntentSpec(
                # Nota: deliberadamente NO incluye "abortar" — esa palabra ya la
                # usa ws.abortar (cierra todo lo que Lia abrió en la sesión, otra
                # función). "aborta" (sin r) es la parada de emergencia.
                name="control.aborta", priority=1, global_override=True,
                matcher=any_of(
                    equals_any(("aborta",)),
                    contains_any(("aborta ya", "detente ya", "alto total", "para todo ya")),
                ),
                handler=_aborta,
                description="Parada de emergencia: detiene la voz, cancela modos "
                            "activos (enfoque, pomodoro) y cualquier pregunta "
                            "pendiente. Funciona siempre, sin importar lo que Lia "
                            "esté haciendo",
                aliases=("aborta",),
                examples=("aborta", "aborta ya"),
            ),
            IntentSpec(
                name="control.cancelar_sin_pendiente", priority=15,
                matcher=equals_any(("cancela", "cancel", "olvídalo", "olvidalo", "no importa")),
                handler=_cancel_sin_pendiente,
                description="Cancela la acción en curso",
                aliases=("cancela",),
                examples=("cancela",),
            ),
            IntentSpec(
                name="control.saludo", priority=28,
                matcher=regex(_SALUDO_RX), handler=_saludo,
                description="Responde al saludo (buenos días, buenas tardes, hola). "
                            "Para la rutina completa di 'rutina mañanera'",
                aliases=("buenos días", "hola"),
                examples=("buenos días", "buenas noches", "hola lia"),
            ),
            IntentSpec(
                # 29: antes de history_replay ("repite eso" = rehacer el último
                # COMANDO). Esto repite la última RESPUESTA hablada.
                name="control.repetir_respuesta", priority=29,
                matcher=any_of(
                    contains_any(("qué dijiste", "que dijiste", "repítelo", "repitelo",
                                  "repite lo que dijiste", "no te escuché", "no te escuche",
                                  "no te oí", "no te oi", "cómo dijiste", "como dijiste",
                                  "puedes repetir", "dilo otra vez", "dímelo otra vez")),
                    equals_any(("qué", "que", "mande", "perdón", "perdon", "cómo", "otra vez"))),
                handler=_repetir_respuesta,
                description="Repite lo último que dijo Lia",
                aliases=("qué dijiste",),
                examples=("¿qué dijiste?", "¿mande?", "no te escuché"),
            ),
            IntentSpec(
                name="control.gracias", priority=30,
                matcher=contains_any(("gracias",)), handler=_gracias,
                description="Cierra el menú de comandos y responde con cortesía",
                aliases=("gracias",),
                examples=("gracias", "muchas gracias lia"),
            ),
            IntentSpec(
                name="control.buscar_comando", priority=35,
                matcher=after_trigger(("busca el comando", "busca comando",
                                       "buscar comando", "qué comando hay para",
                                       "que comando hay para"), require_text=True),
                handler=_buscar_comando,
                description="Busca un comando por nombre o tema en el catálogo",
                aliases=("busca comando pomodoro",),
                examples=("busca comando git", "qué comando hay para el clima"),
            ),
            IntentSpec(
                name="control.ayuda", priority=40,
                matcher=any_of(
                    contains_any(("comandos", "ayuda", "menú", "menu",
                                  "qué puedes hacer", "que puedes hacer",
                                  "qué sabes hacer", "que sabes hacer")),
                    equals_any(("comando", "opciones", "qué haces", "que haces"))),
                handler=_ayuda,
                description="Muestra todos los comandos disponibles (lista generada en vivo)",
                aliases=("ayuda", "comandos", "qué puedes hacer"),
                examples=("comandos", "¿qué puedes hacer?"),
            ),
            # "desactiva" contiene "activa": el OFF se evalúa primero (50 < 51).
            IntentSpec(
                name="control.inicio_windows_off", priority=50,
                matcher=contains_any(("no inicies con windows", "no arranques con windows",
                                      "desactiva el inicio con windows",
                                      "desactiva inicio con windows",
                                      "quítate del inicio", "quitate del inicio",
                                      "quita a lia del inicio", "no inicies automáticamente",
                                      "no inicies automaticamente")),
                handler=_inicio_windows(False),
                description="Lia deja de arrancar sola al encender la computadora",
                aliases=("no inicies con windows",),
                examples=("no inicies con windows", "quítate del inicio"),
            ),
            IntentSpec(
                name="control.inicio_windows_on", priority=51,
                matcher=contains_any(("inicia con windows", "arranca con windows",
                                      "activa el inicio con windows",
                                      "activa inicio con windows",
                                      "agrégate al inicio", "agregate al inicio",
                                      "ponte en el inicio", "inicia automáticamente",
                                      "inicia automaticamente")),
                handler=_inicio_windows(True),
                description="Lia arranca sola al encender la computadora",
                aliases=("inicia con windows",),
                examples=("inicia con windows", "agrégate al inicio"),
            ),
            IntentSpec(
                name="control.config", priority=60,
                matcher=contains_any(("configuracion", "configuración", "ajustes",
                                      "ver ajustes", "mi configuracion")),
                handler=_config,
                description="Abre el asistente de configuración",
                aliases=("configuración", "ajustes"),
                examples=("configuracion", "ajustes"),
            ),
            IntentSpec(
                name="control.modo_minimo", priority=65,
                matcher=contains_any(("modo mínimo", "modo minimo", "respuestas cortas",
                                      "modo corto", "sé breve", "se breve")),
                handler=_modo_minimo,
                description="Respuestas cortas en éxito (Hecho/Listo); errores y "
                            "ambigüedad siguen completos. Sonido de confirmación añade contexto",
                aliases=("modo mínimo",),
                examples=("modo mínimo", "respuestas cortas"),
            ),
            IntentSpec(
                name="control.modo_normal_tts", priority=66,
                matcher=contains_any(("modo normal", "respuestas normales",
                                      "modo detallado", "habla con personalidad")),
                handler=_modo_normal_tts,
                description="Vuelve a las respuestas completas con personalidad",
                aliases=("modo normal",),
                examples=("modo normal", "respuestas normales"),
            ),
            IntentSpec(
                name="control.cambiar_voz", priority=83,
                matcher=regex(r"(?:usa|pon|ponte|cambia a|cambiate a|cámbiate a)\s+"
                              r"(?:la\s+)?voz\s+(?:de\s+)?(?P<voz>emma|ava|dalia|ximena|"
                              r"elvira|elena|jorge|alvaro|álvaro)\b"),
                handler=_cambiar_voz,
                description="Cambia la voz de Lia (emma, ava, dalia, ximena, elvira, elena, jorge, alvaro)",
                aliases=("usa la voz de dalia",),
                examples=("usa la voz de dalia", "cambia a la voz de emma"),
            ),
            IntentSpec(
                name="control.voz_offline", priority=84,
                matcher=contains_any(("voz offline", "voz sin internet", "voz local",
                                      "voz de piper", "voz piper")),
                handler=_voz_motor("piper"),
                description="Usa la voz offline (Piper): Lia habla sin internet",
                aliases=("usa voz offline",),
                examples=("usa voz offline", "voz sin internet"),
            ),
            IntentSpec(
                name="control.voz_online", priority=85,
                matcher=contains_any(("voz online", "voz de edge", "voz edge",
                                      "voz con internet")),
                handler=_voz_motor("edge"),
                description="Usa la voz online (Edge); la offline queda de respaldo",
                aliases=("usa voz online",),
                examples=("usa voz online", "voz de edge"),
            ),
            IntentSpec(
                name="control.silencio", priority=80,
                matcher=contains_any(("silencio", "cállate", "callate", "modo silencioso",
                                      "sin voz", "no hables", "mute", "ya no hables",
                                      "deja de hablar", "silencia tu voz")),
                handler=_silencio,
                description="Silencia la voz de Lia (sigue escuchando)",
                aliases=("silencio", "mute"),
                examples=("silencio", "cállate", "mute"),
            ),
            IntentSpec(
                name="control.habla", priority=90,
                matcher=contains_any(("habla", "activa voz", "voz normal", "ya puedes hablar")),
                handler=_habla,
                description="Reactiva la voz de Lia",
                aliases=("habla", "activa voz"),
                examples=("habla", "activa voz"),
            ),
            IntentSpec(
                name="control.pausa", priority=100,
                # Las palabras cortas ("pausa", "para", "detente"...) solo por
                # igualdad EXACTA: como subcadenas secuestraban cualquier frase
                # con la preposición "para" o con "pausa X" ("cuánto falta para
                # el examen" pausaba a Lia).
                matcher=any_of(
                    equals_any(("pausa", "pausate", "para", "detente", "descansa",
                                "espérate", "esperate", "un momento")),
                    contains_any(("pausate", "modo descanso", "silencia los aplausos",
                                  "voy a descansar", "voy a dormir", "tengo sueño",
                                  "me voy un momento")),
                ),
                handler=_pausa,
                description="Pausa la escucha (reactivar con 'ya regresé' o 3 aplausos)",
                aliases=("pausate", "descansa"),
                examples=("pausate", "voy a descansar"),
            ),
            IntentSpec(
                name="control.reactivar", priority=110,
                matcher=contains_any(("ya regresé", "ya regrese", "ya volví", "ya volvi",
                                      "estoy de vuelta", "aquí estoy", "aqui estoy")),
                handler=_reactivar,
                description="Reactiva a Lia después de una pausa",
                aliases=("ya regresé", "estoy de vuelta"),
                examples=("ya regresé", "ya volví"),
            ),
            IntentSpec(
                name="control.apagate", priority=120,
                matcher=contains_any(("apagate", "apagar lia", "ciérrate", "cierrate",
                                      "hasta luego", "hasta mañana", "hasta manana",
                                      "chao lia", "adiós lia", "adios lia")),
                handler=_apagate,
                description="Apaga el asistente por completo",
                aliases=("apagate", "hasta luego"),
                examples=("apagate", "adiós lia"),
            ),
            IntentSpec(
                name="control.calibrar", priority=480,
                matcher=contains_any(("calibrar aplausos", "calibrar micrófono",
                                      "calibrar microfono", "recalibrar", "recalibra")),
                handler=_calibrar,
                description="Calibra el detector de aplausos con tu micrófono",
                aliases=("recalibra", "calibrar aplausos"),
                examples=("recalibra", "calibrar aplausos"),
            ),
        ]
