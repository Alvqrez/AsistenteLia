#!/usr/bin/env python3
"""
kernel.py — LiaKernel: orquestador delgado (reemplaza al god-object LiaAssistant).

Responsabilidades, deliberadamente acotadas:
  • Ensamblar infraestructura (EventBus, Config, Persona, MemoryStore, Context).
  • Instanciar los servicios `mod_*` ya probados y registrarlos en el contexto.
  • Cablear voz (TTS/STT) y detector de aplausos.
  • Descubrir y registrar las skills en el IntentRouter.
  • Exponer ciclo de vida (pause/resume/shutdown) y el bucle de escucha.

Toda la lógica de "qué hace cada comando" vive en `skills/`; el ruteo, en
`core/router.py`. El kernel ya NO conoce comandos concretos.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import platform
import queue
import re
import sys
import threading
import time

import speech_recognition as sr

from core.context import AssistantContext
from core.event_bus import Event, EventBus
from core.registry import CommandRegistry
from core.respuestas import es_afirmativo, es_negativo
from core.router import IntentRouter
from core.skill import SkillRegistry
from core.suggester import CommandSuggester

# Servicios legacy reutilizados como capa de implementación.
from mod_audio import ClapDetector
from mod_config import ConfigManager
from mod_contexto import ContextoConversacional
from mod_dev import DevTools
from mod_focus import FocusTools
from mod_internet import InternetTools
from mod_memoria import MemoryTools
from mod_personalidad import Persona
from mod_productividad import ProductividadTools
from mod_recordatorios import RecordatoriosTools
from mod_resumen import ResumenTools
from mod_sistema import SystemTools
from mod_sistema_extra import FileOpsTools
from mod_vida import VidaTools
from mod_voz import VozEngine
import mod_sonidos

from services.command_history import CommandHistory
from services.habitos import Habitos
from services.unrecognized_log import UnrecognizedLog
from services.webhook_server import WebhookServer
from services.desktop.base import NullDesktopService
from services.desktop.windows import WindowsDesktopService
from services.memory_store import MemoryStore
from services.monitor import Monitor
from services.scheduler import PersistentScheduler
from services.sistema_win import no_molestar_activo
from services.stt_google import GoogleSTT
from paths import DATA_DIR, ROOT_DIR

logger = logging.getLogger("lia.kernel")

# Palabra de activación. Google a veces transcribe "Lia" como "Leah", "Lea" u
# otras variantes fonéticas en es-MX; se aceptan todas, pero SOLO como palabra
# completa (\b): "familia", "alias" o "pelea" ya no activan ni se mutilan.
_WAKE_RX = re.compile(r"\b(?:l[ií]a|leah|lea)\b,?", re.IGNORECASE)
_WAKE_SOLO_RX = re.compile(r"^\s*(?:l[ií]a|leah|lea)\s*[,.!?]*\s*$")

_ROOT_DIR = ROOT_DIR
_DATA_DIR = DATA_DIR  # ver paths.py (LIA_DATA_DIR)


class ExtendedSystemTools(FileOpsTools, SystemTools):
    """Combina SystemTools con las operaciones de archivo/carpeta (igual que antes)."""
    pass


class LiaKernel:
    def __init__(self) -> None:
        self.is_active = True
        self._sin_red = False            # hay una caída de internet en curso
        self._aviso_sin_red_ts = None    # monotonic del último aviso hablado
        self._active_lock = threading.Lock()
        self._shutdown_flag = threading.Event()
        self.reiniciar_al_salir = False
        self._resume_event = threading.Event()
        self._resume_event.set()  # activa al inicio
        # Colas del pipeline de voz (las crea run(); sin ellas —tests— todo
        # corre en línea en el hilo que llama).
        self._cola_audio: queue.Queue | None = None
        self._cola_comandos: queue.Queue | None = None
        self._stt = GoogleSTT()

        # ── Infraestructura ──────────────────────────────────────────────
        self.bus = EventBus()
        self.config = ConfigManager(_ROOT_DIR, data_dir=_DATA_DIR)
        self.persona = Persona(nombre=self.config.get("usuario", "Leonardo")
                               if self.config.get("usuario") else "Leonardo")
        self.persona.set_modo(self.config.get("tts_mode", "normal"))
        self.memory = MemoryStore(_DATA_DIR)

        self.ctx = AssistantContext(self.bus, self.config, self.persona, self.memory)
        self.ctx.kernel = self

        # ── Voz (TTS) ────────────────────────────────────────────────────
        # Resiliencia: si falla un subsistema de audio, Lia arranca igual en
        # modo degradado (los comandos por texto/webhook siguen funcionando).
        try:
            self.voz = VozEngine(
                voice=self.config.get("tts_voz_edge", "es-MX-DaliaNeural"),
                motor=self.config.get("tts_motor", "edge"),
                piper_voice=self.config.get("tts_voz_piper", "es_MX-claude-high"),
                on_speak_start=lambda: self.detector.set_lia_hablando(True)
                               if getattr(self, "detector", None) else None,
                on_speak_end=lambda: self.detector.set_lia_hablando(False)
                             if getattr(self, "detector", None) else None,
            )
        except Exception as ex:
            logger.error("TTS no disponible (%s). Lia funcionará sin voz.", ex)
            self.voz = None
        self.ctx.voz = self.voz

        # ── Reconocimiento de voz (STT) ──────────────────────────────────
        try:
            self.recognizer = sr.Recognizer()
            self.microphone = sr.Microphone()
            # Umbral configurable en lia_config.json con "mic_energy_threshold".
            # Con aplausos desactivados, sounddevice no compite por el mic y los
            # niveles pueden ser distintos. 1500 es más permisivo que 3500.
            energy = int(self.config.get("mic_energy_threshold", 1500))
            self.recognizer.energy_threshold = energy
            # dynamic=True: el reconocedor ajusta el umbral automáticamente según
            # el ruido ambiente. Más robusto que un valor fijo cuando se cambia
            # de entorno o se desactiva sounddevice.
            self.recognizer.dynamic_energy_threshold = True
            self.recognizer.dynamic_energy_adjustment_damping = 0.10
            # Bajados de 1.2/0.7 para reducir la latencia percibida al final de
            # cada frase. Trade-off: frases con pausas internas largas (pensar
            # en voz alta a media oración) se pueden cortar antes; si molesta
            # en uso real, estos son los primeros valores a revertir.
            self.recognizer.pause_threshold = 0.9
            self.recognizer.non_speaking_duration = 0.5
            logger.info("STT: energy_threshold=%d, dynamic=True", energy)
        except Exception as ex:
            logger.error("Micrófono no disponible (%s). Modo solo-texto (webhook).", ex)
            self.recognizer = None
            self.microphone = None

        # ── Servicios (mod_* legacy, reciben el contexto como parent_lia) ─
        self._build_services()

        # ── Scheduler persistente (arregla recordatorios efímeros) ───────
        self.scheduler = PersistentScheduler(
            _DATA_DIR, on_fire=self._on_timer_fire,
            shutdown_flag=self._shutdown_flag,
        )
        self.ctx.attach_service("scheduler", self.scheduler)
        self.scheduler.start()

        # ── Detector de aplausos ─────────────────────────────────────────
        # Para desactivarlo temporalmente: "clap_enabled": false en lia_config.json
        _clap_on = self.config.get("clap_enabled", True)
        if not _clap_on:
            logger.info("Detector de aplausos DESACTIVADO (clap_enabled=false en config).")
            print("   Aplausos desactivados. Solo control por voz.")
            self.detector = None
        else:
            try:
                self.detector = ClapDetector(on_sequence=self._handle_clap_sequence)
            except Exception as ex:
                logger.error("Detector de aplausos no disponible (%s).", ex)
                self.detector = None
        self.ctx.detector = self.detector

        # ── Router + skills + plugins (sustituye el if/elif) ─────────────
        self.router = IntentRouter(self.ctx)
        self.router.on_unhandled = self._on_unhandled
        self.registry = SkillRegistry()
        self.registry.register_all(self.router, self.ctx, package_name="skills")
        self.registry.register_all(self.router, self.ctx, package_name="plugins")

        # Catálogo consultable de comandos (help dinámico, búsqueda, validación).
        self.commands = CommandRegistry(self.router)
        self.ctx.attach_service("commands", self.commands)

        # Sugeridor offline: ante un comando no reconocido, propone el más cercano
        # ("¿quisiste decir...?"). Cero IA; reutiliza aliases/ejemplos del registry.
        self.suggester = CommandSuggester(self.commands)
        self.ctx.attach_service("suggester", self.suggester)

        # Historial de comandos de la sesión (para "repite el último", etc.)
        self.command_history = CommandHistory(self.bus)
        self.ctx.attach_service("command_history", self.command_history)

        # Hábitos: qué abres y a qué hora (persistente, local) → "lo de siempre".
        self.habitos = Habitos(self.bus, _DATA_DIR,
                               historial_legacy=os.path.join(_DATA_DIR, "lia_historial.json"))
        self.ctx.attach_service("habitos", self.habitos)

        # Registro de comandos NO reconocidos: alimenta el aprendizaje de aliases
        # (las frases que más se repiten sin entenderse son candidatas a alias).
        self.unrecognized = UnrecognizedLog(_DATA_DIR)
        self.ctx.attach_service("unrecognized", self.unrecognized)
        problemas = self.commands.validate()
        if problemas:
            # ASCII puro: este print va a la consola, que en Windows puede ser
            # cp1252; un carácter como "⚠" lanzaba UnicodeEncodeError y abortaba
            # el arranque en terminales no reconfiguradas a UTF-8.
            print(f"   [!] Validacion de comandos: {len(problemas)} advertencia(s) "
                  "(detalle en data/lia.log)")

        # ── Avisos automáticos (descargas, disco, "avísame cuando termine") ──
        self.monitor = Monitor(self.config, hablar=self.ctx.say,
                               en_silencio=self._en_silencio,
                               shutdown_flag=self._shutdown_flag)
        self.ctx.attach_service("monitor", self.monitor)
        self.monitor.start()

        # ── Servidor webhook (integración con sistemas externos) ──────────
        _webhook_port = int(self.config.get("webhook_port", 7845))
        self.webhook = WebhookServer(self, port=_webhook_port)
        self.webhook.start()

        # ── Feedback sonoro en modo TTS mínimo ────────────────────────────
        self._wire_audio_feedback()

        # ── Arranque ─────────────────────────────────────────────────────
        from skills import _help
        _help.generar_txt_comandos(self.commands)
        self.ctx.say(self.persona.saludo_inicio())
        mod_sonidos.sonido_inicio()

        # Briefing proactivo (hora + clima + pendientes) una vez al día.
        # DESACTIVADO por defecto (decisión del usuario: al arrancar solo un
        # saludo corto; la rutina completa es a pedido con "rutina mañanera").
        # Se reactiva con "briefing_automatico": true en lia_config.json.
        if self.config.get("briefing_automatico", False):
            self._programar_briefing()

    def _programar_briefing(self) -> None:
        # Hilo demorado: deja que el STT calibre adjust_for_ambient_noise sin
        # la voz de Lia de fondo (si no, el umbral de energía queda muy alto).
        def _lanzar_briefing():
            try:
                hoy = datetime.date.today().isoformat()
                if self.config.get("ultimo_briefing_fecha") != hoy:
                    self.internet.briefing_corto()
                    self.config.set("ultimo_briefing_fecha", hoy)
            except Exception as ex:
                logger.error("Error en briefing automático: %s", ex)

        t = threading.Timer(3.0, _lanzar_briefing)
        t.daemon = True
        t.start()

    # ── Construcción de servicios ──────────────────────────────────────────
    def _build_services(self) -> None:
        ctx = self.ctx
        self.sistema = ExtendedSystemTools(ctx)
        self.memoria = MemoryTools(ctx)
        self.internet = InternetTools(ctx)
        self.dev = DevTools(ctx)
        self.productividad = ProductividadTools(ctx)
        self.focus = FocusTools(ctx)
        self.resumen = ResumenTools(ctx)
        self.contexto = ContextoConversacional(ctx)
        self.recordatorios = RecordatoriosTools(ctx)
        self.recordatorios._shutdown = self._shutdown_flag
        self.vida = VidaTools(ctx)
        self.memoria._shutdown_flag = self._shutdown_flag
        self.desktop = (WindowsDesktopService() if platform.system() == "Windows"
                        else NullDesktopService())

        for nombre in ("sistema", "memoria", "internet", "dev", "productividad",
                       "focus", "resumen", "contexto", "recordatorios", "vida",
                       "desktop"):
            ctx.attach_service(nombre, getattr(self, nombre))

        # El escritor primario del historial sigue siendo mod_memoria (evita
        # doble escritura con MemoryStore).
        ctx.set_activity_logger(self.memoria.registrar_actividad)


    # ── Feedback sonoro ───────────────────────────────────────────────────
    # Categorías de acción "muda" en modo mínimo: el éxito se confirma con un
    # beep en vez de una frase larga. Se excluyen categorías informativas
    # (ayuda, control) donde la respuesta hablada YA es el contenido pedido.
    _CATEGORIAS_BEEP_EXITO = {"aplicaciones", "sistema", "desarrollo", "internet"}

    def _wire_audio_feedback(self) -> None:
        def _on_command_executed(payload):
            if self.persona.modo_tts != "minimal":
                return
            categoria = (payload or {}).get("category", "")
            if categoria in self._CATEGORIAS_BEEP_EXITO:
                mod_sonidos.sonido_confirmacion()

        self.bus.subscribe(Event.COMMAND_EXECUTED, _on_command_executed)

    # ── Fallback de intención no reconocida ───────────────────────────────
    _MAX_PALABRAS_SIN_RESPUESTA = 12

    def _on_unhandled(self, cmd_l: str) -> None:
        # Persistir antes de responder: así Lia "aprende" qué frases falla y
        # puede sugerir aliases nuevos ("qué no entendiste").
        try:
            self.unrecognized.record(cmd_l)
        except Exception as ex:
            logger.debug("No se pudo registrar comando no reconocido: %s", ex)

        # Frase larga sin comando = casi siempre charla de fondo (TV, videos):
        # en el log real, 85 de 200 frases no reconocidas tenían >12 palabras y
        # ninguna era una orden. Responder "no le he entendido" a eso solo
        # interrumpe; basta el sonido de error.
        if len(cmd_l.split()) > self._MAX_PALABRAS_SIN_RESPUESTA:
            logger.info("Frase larga no reconocida (probable charla de fondo); sin respuesta hablada.")
            mod_sonidos.sonido_error()
            return

        # Inteligencia offline: ¿hay un comando registrado MUY parecido? Si lo
        # hay, lo ofrecemos en vez de rendirnos. El usuario confirma con "sí"
        # (se ejecuta el comando sugerido) o reformula (se rutea como nuevo).
        try:
            sugerencia = self.suggester.suggest(cmd_l)
        except Exception as ex:
            logger.debug("Sugeridor falló: %s", ex)
            sugerencia = None

        if sugerencia is not None:
            frase = sugerencia.phrase

            def _resolver_sugerencia(resp: str) -> None:
                if es_afirmativo(resp):
                    self.handle_text(frase)
                elif es_negativo(resp):
                    self.ctx.say("Entendido.")
                else:
                    # El usuario reformuló ("no, pon música"): comando nuevo.
                    self.handle_text(re.sub(r"^nop?\s*,?\s+", "", resp.strip(), flags=re.I))

            mod_sonidos.sonido_escuchando()
            self.ctx.ask(self.persona.quizas_quisiste(frase), _resolver_sugerencia)
            return

        mod_sonidos.sonido_error()
        self.ctx.say(self.persona.no_entendi())

    # ── Scheduler ──────────────────────────────────────────────────────────
    def _on_timer_fire(self, timer: dict) -> None:
        msg = timer.get("mensaje", "")
        self.ctx.say(self.persona.recordatorio_disparado(msg))
        try:
            self.sistema.notificar("Lia – Recordatorio", msg)
        except Exception:
            pass
        try:
            mod_sonidos.sonido_confirmacion()
        except Exception:
            pass
        self.ctx.registrar_actividad(f"Recordatorio disparado: {msg}")

    def _en_silencio(self) -> bool:
        """True si un aviso no pedido debe esperar: Lia en pausa, modo enfoque,
        No molestar de Windows, o a media pregunta o dictado."""
        return (not self.active() or self.focus.activo
                or self.ctx.has_pending() or no_molestar_activo())

    # ── API pública usada por skills y webhook ─────────────────────────────
    def handle_text(self, raw: str) -> bool:
        """Punto de entrada de un comando ya limpio. Lo usa el bucle STT y el webhook."""
        return self.router.handle_text(raw)

    # Compat: el bridge web llamaba lia._parse_command(...).
    def _parse_command(self, cmd: str) -> None:
        self.handle_text(cmd)

    # ── Ciclo de vida ──────────────────────────────────────────────────────
    def pause(self) -> None:
        with self._active_lock:
            self.is_active = False
        self._resume_event.clear()
        # Desactiva el análisis de audio del detector; el stream de sounddevice
        # sigue abierto pero el callback sale inmediatamente sin hacer FFT.
        # Reactivación exclusivamente via tray o voz (cuando se reanude).
        if self.detector is not None:
            self.detector.set_active(False)
        self.ctx.set_status("pausada")

    def resume(self) -> bool:
        """Reactiva. Devuelve True si estaba en pausa."""
        with self._active_lock:
            estaba_en_pausa = not self.is_active
            self.is_active = True
        if self.detector is not None:
            self.detector.set_active(True)
        self._resume_event.set()
        if estaba_en_pausa:
            self.ctx.set_status("activa")
        return estaba_en_pausa

    def request_restart(self) -> None:
        """Como apagarse, pero main.py abre otra Lia al terminar."""
        self.reiniciar_al_salir = True
        self.request_shutdown()

    def request_shutdown(self) -> None:
        self._shutdown_flag.set()
        self.ctx.set_status("apagada")

    def active(self) -> bool:
        with self._active_lock:
            return self.is_active

    # ── Aplausos ───────────────────────────────────────────────────────────
    def _handle_clap_sequence(self, count: int) -> None:
        modos_path = os.path.join(_DATA_DIR, "lia_modos.json")
        modos = []
        try:
            if os.path.exists(modos_path):
                with open(modos_path, "r", encoding="utf-8") as f:
                    modos = json.load(f).get("modos", [])
        except Exception:
            pass

        with self._active_lock:
            if not self.is_active and count >= 3:
                self.is_active = True
                reactivar = True
            else:
                reactivar = False
            activo = self.is_active

        if reactivar:
            self.detector.set_active(True)
            self.ctx.say(self.persona.reactivacion())
            self.ctx.set_status("activa")
            return

        if not activo:
            return

        modo = next((m for m in modos if m.get("aplausos") == count), None)
        accion = modo.get("accion", "") if modo else ""

        if accion == "modo_estudio" or count == 1:
            self.sistema.modo_estudio()
        elif accion == "modo_programacion" or count == 2:
            self.sistema.modo_programacion()
        elif count >= 3:
            self.sistema.modo_juego()

    # ── Bucle de escucha (STT) ─────────────────────────────────────────────
    # Estructura:
    #   _listen_loop      → abre el micrófono y lo REABRE si Windows lo cierra
    #   _sesion_escucha   → escucha frases mientras el micrófono esté sano
    #   _procesar_audio   → palabra de activación + transcripción + ruteo
    #
    # Pipeline en 3 hilos (lo arma run()):
    #   LiaSTT       escucha frases y las encola; nunca espera a la red
    #   LiaReconoce  transcribe (Google, conexión persistente) + activación
    #   LiaComandos  ejecuta los comandos en orden
    # Antes todo corría en LiaSTT: mientras Google transcribía (~0.9 s) o un
    # comando esperaba (Spotify espera su ventana hasta 12 s, buscar archivos
    # hasta 2.5 s) el micrófono no capturaba: Lia estaba sorda y "aborta" no
    # se oía hasta que el comando terminaba. Ahora "aborta" corta al instante.
    _MAX_FRASES_EN_COLA = 3     # ruido continuo (TV) no acumula retraso
    #
    # Antes el micrófono se abría UNA vez: al suspender la PC, apagar unos
    # audífonos Bluetooth o cambiar de dispositivo, cada listen() fallaba con
    # "Stream closed" y el bucle reintentaba cada 0.5 s con el stream muerto
    # PARA SIEMPRE (Lia sorda hasta reiniciar; ~5.300 líneas de error en el log).
    _REINTENTO_MIC_MAX_S = 30.0
    _ERRORES_SEGUIDOS_MAX = 5   # errores no-OSError seguidos → reabrir micrófono

    class _MicrofonoPerdido(Exception):
        """El stream de audio murió: hay que reabrir el micrófono."""

    def _nuevo_microfono(self):
        indice = self.config.get("mic_device_index")
        return sr.Microphone(device_index=int(indice)) if indice not in (None, "") else sr.Microphone()

    def _listen_loop(self) -> None:
        if self.microphone is None or self.recognizer is None:
            logger.warning("Sin micrófono: el bucle de voz no arranca (usa el webhook por texto).")
            return
        intentos = 0
        while not self._shutdown_flag.is_set():
            try:
                if intentos:
                    # Objeto nuevo: PyAudio vuelve a enumerar dispositivos y toma
                    # el predeterminado ACTUAL (p.ej. tras reconectar audífonos).
                    self.microphone = self._nuevo_microfono()
                with self.microphone as src:
                    self.recognizer.adjust_for_ambient_noise(src, duration=1.5 if intentos else 2.0)
                    if intentos:
                        logger.info("Micrófono recuperado tras %d intento(s).", intentos)
                        mod_sonidos.sonido_confirmacion()
                        self.ctx.say("Micrófono reconectado.")
                    else:
                        print(f"   [STT] Umbral de energía: {self.recognizer.energy_threshold:.0f}  (dynamic=ON)")
                        print("   [STT] Escuchando... di 'Lia' seguido de tu comando")
                    intentos = 0
                    self._sesion_escucha(src)
            except Exception as ex:  # incluye _MicrofonoPerdido y fallos al abrir
                if self._shutdown_flag.is_set():
                    break
                intentos += 1
                espera = min(self._REINTENTO_MIC_MAX_S, 2.0 ** min(intentos, 5))
                if intentos == 1:
                    logger.warning("Perdí el micrófono (%s). Reintentando…", ex)
                    mod_sonidos.sonido_error()
                    self.ctx.say("Perdí el micrófono. Lo vuelvo a intentar.")
                else:
                    logger.debug("Micrófono aún no disponible (%s); próximo intento en %.0f s.",
                                 ex, espera)
                self._shutdown_flag.wait(espera)

    def _sesion_escucha(self, src) -> None:
        """Escucha frases hasta el apagado. Lanza _MicrofonoPerdido si el stream muere."""
        errores_seguidos = 0
        while not self._shutdown_flag.is_set():
            if not self.active():
                # En pausa: dormir sin capturar audio. Despierta con resume() o
                # cada 60 s para re-chequear el apagado.
                self._resume_event.wait(timeout=60)
                continue
            try:
                audio = self.recognizer.listen(src, timeout=None, phrase_time_limit=10)
            except OSError as ex:
                raise self._MicrofonoPerdido(str(ex)) from ex
            except Exception as ex:
                errores_seguidos += 1
                if errores_seguidos >= self._ERRORES_SEGUIDOS_MAX:
                    raise self._MicrofonoPerdido(str(ex)) from ex
                logger.warning("Error escuchando (%d seguidos): %s", errores_seguidos, ex)
                time.sleep(0.5)
                continue
            errores_seguidos = 0
            self._entregar_audio(audio)

    def _entregar_audio(self, audio) -> None:
        """Pasa una frase capturada a LiaReconoce (o la procesa en línea sin pipeline)."""
        # Suprimir el detector de aplausos YA, antes del reconocimiento: evita
        # que la "L" plosiva de "Lia" cuente como aplauso mientras se transcribe.
        if self.detector is not None:
            self.detector.notificar_voz_detectada(duracion_supresion=2.0)
        cola = self._cola_audio
        if cola is None:
            self._procesar_audio_seguro(audio)
            return
        while True:
            try:
                cola.put_nowait(audio)
                return
            except queue.Full:
                try:
                    cola.get_nowait()  # descarta la frase más vieja (ruido acumulado)
                    logger.debug("Cola de audio llena; descarté la frase más antigua.")
                except queue.Empty:
                    pass

    def _procesar_audio_seguro(self, audio) -> None:
        try:
            self._procesar_audio(audio)
        except Exception as ex:
            logger.warning("Error procesando una frase: %s", ex, exc_info=True)

    def _bucle_reconocimiento(self) -> None:
        while not self._shutdown_flag.is_set():
            try:
                audio = self._cola_audio.get(timeout=1.0)
            except queue.Empty:
                continue
            self._procesar_audio_seguro(audio)
        self._stt.cerrar()

    def _bucle_comandos(self) -> None:
        while not self._shutdown_flag.is_set():
            try:
                texto, es_respuesta = self._cola_comandos.get(timeout=1.0)
            except queue.Empty:
                continue
            try:
                self._atender(texto, es_respuesta)
            except Exception as ex:
                logger.error("Error ejecutando '%s': %s", texto, ex, exc_info=True)

    def _atender(self, texto: str, es_respuesta: bool) -> None:
        """
        es_respuesta: la frase se oyó con una pregunta en pie, así que pudo no
        llevar "Lia". Si al llegar su turno ya nadie espera respuesta (otra
        frase la contestó, o caducó) solo se atiende si sí la llamó: si no,
        sería charla de fondo ejecutada como comando.
        """
        if es_respuesta:
            if not self.ctx.has_pending() and not _WAKE_RX.search(texto):
                logger.debug("Descarto '%s': la pregunta ya no está en pie.", texto)
                return
            if not self.ctx.pendiente_literal():
                texto = self._limpiar(texto)
        if texto:
            self.handle_text(texto)

    def _ejecutar(self, texto: str, es_respuesta: bool = False) -> None:
        """Ejecuta un comando de voz. Los kill switches ("aborta") se atienden
        en el acto y descartan lo que estuviera en cola; el resto va en orden
        al hilo de comandos para no bloquear la escucha."""
        cola = self._cola_comandos
        if cola is None:
            self._atender(texto, es_respuesta)
            return
        if self.router.es_global(self._limpiar(texto)):
            try:
                while True:
                    cola.get_nowait()
            except queue.Empty:
                pass
            self.handle_text(self._limpiar(texto))
            return
        cola.put((texto, es_respuesta))

    # ── Sin internet ──────────────────────────────────────────────────────
    # Sin red no se puede saber si la frase era para Lia, y avisar cada 15 s
    # hacía que hablara sola con cualquier ruido (276 fallos en el log real).
    # Ahora: UN aviso por caída, y el estado queda visible en el icono.
    _AVISO_SIN_RED_MIN_S = 600.0   # internet intermitente: no repetir antes de 10 min

    def _red_caida(self, ex: Exception) -> None:
        if self._sin_red:
            logger.debug("Sigue sin red: %s", ex)
            return
        self._sin_red = True
        logger.warning("STT RequestError (red): %s", ex)
        if self.active():
            self.ctx.set_status("sin internet")
        ahora = time.monotonic()
        ultimo = self._aviso_sin_red_ts
        if ultimo is None or ahora - ultimo > self._AVISO_SIN_RED_MIN_S:
            self._aviso_sin_red_ts = ahora
            mod_sonidos.sonido_error()
            self.ctx.say(self.persona.sin_conexion())

    def _red_ok(self) -> None:
        if not self._sin_red:
            return
        self._sin_red = False
        logger.info("Reconocimiento de voz recuperado: hay red otra vez.")
        if self.active():
            self.ctx.set_status("activa")

    def _procesar_audio(self, audio) -> None:
        # Nota (2026-11): se evaluó filtrar "Lia" localmente con Vosk antes de
        # mandar el audio a Google. Descartado con datos: el modelo pequeño
        # (40 MB) solo reconoció "Lia" en 29/60 comandos (la confunde con "ya",
        # "la", "día", "guía"); el grande (1.4 GB) es demasiado pesado para este
        # equipo. El filtro sigue siendo el regex sobre el texto (_WAKE_RX).
        try:
            original = self._stt.reconocer(audio, language="es-MX")
        except sr.UnknownValueError:
            self._red_ok()  # Google contestó: solo que no era voz clara
            return
        except sr.RequestError as ex:
            # Sin esto el usuario percibe "Lia no escucha": el micrófono SÍ
            # capturó, pero la API (red) falló.
            self._red_caida(ex)
            return
        self._red_ok()
        cmd = original.lower()

        print(f"[STT] Escuché: '{cmd}'")
        self.bus.publish(Event.LISTENING, cmd)

        # Solo "Lia" (o variantes que Google transcribe: Leah, Lea…).
        if _WAKE_SOLO_RX.match(cmd):
            self.ctx.say(self.persona.saludo_corto())
            return

        # Si hay acción pendiente, cualquier respuesta la completa. Se mira
        # DESPUÉS de transcribir: la pregunta pudo hacerse mientras tanto en
        # el hilo de comandos.
        if self.ctx.has_pending():
            # Dictando, "fin del dictado" repite parte del aviso de Lia y no es eco.
            corta = self.ctx.pendiente_literal() and len(cmd.split()) < 4
            if not corta and self.ctx.es_eco(cmd):
                logger.debug("Ignoro eco de mi propia voz: '%s'", cmd)
                return
            self._ejecutar(original, es_respuesta=True)
            return

        # Palabra de activación obligatoria (segunda verificación, sobre el texto).
        if not _WAKE_RX.search(cmd):
            return

        mod_sonidos.sonido_escuchando()
        limpio = self._limpiar(original)  # con mayúsculas: las usa el dictado
        if limpio:
            self.memory.remember_short("user", limpio.lower())
            if hasattr(self, "contexto"):
                self.contexto.registrar_comando(limpio.lower())
            self._ejecutar(limpio)

    @staticmethod
    def _limpiar(cmd: str) -> str:
        # Solo quita la palabra de activación COMPLETA. Antes se usaba
        # str.replace("lia", ""), que mutilaba palabras: "alias" → "as",
        # "familia" → "fam", "auxiliar" → "auxir" (rompía "crea alias ..." por voz).
        limpio = _WAKE_RX.sub(" ", cmd)
        return re.sub(r"\s{2,}", " ", limpio).strip().strip(",. ")

    def _iniciar_pipeline(self) -> None:
        """Arranca los 3 hilos de voz: escucha → reconocimiento → comandos."""
        self._cola_audio = queue.Queue(maxsize=self._MAX_FRASES_EN_COLA)
        self._cola_comandos = queue.Queue()
        threading.Thread(target=self._bucle_comandos, daemon=True, name="LiaComandos").start()
        threading.Thread(target=self._bucle_reconocimiento, daemon=True, name="LiaReconoce").start()
        threading.Thread(target=self._listen_loop, daemon=True, name="LiaSTT").start()

    def run(self) -> None:
        self._iniciar_pipeline()
        try:
            if self.detector is not None:
                self.detector.start_loop(shutdown_flag=self._shutdown_flag)
            else:
                # Sin detector de aplausos: el hilo se mantiene vivo hasta el apagado
                # (el webhook y el icono de bandeja siguen operando).
                self._shutdown_flag.wait()
        except KeyboardInterrupt:
            print("\nLia detenida.")
        finally:
            self._shutdown_flag.set()
