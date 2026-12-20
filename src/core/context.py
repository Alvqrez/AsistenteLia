#!/usr/bin/env python3
"""
context.py — AssistantContext: la fachada que ven las skills.

Resuelve la violación de DIP del diseño anterior. Antes cada módulo recibía el
god-object `LiaAssistant` completo y dependía de su implementación concreta.
Ahora las skills (y, por compatibilidad, los módulos `mod_*` existentes)
dependen de esta fachada estable.

Doble rol, deliberado, para una migración sin romper nada:

  • API nueva y limpia para las skills:
        ctx.say(...)            ctx.bus           ctx.memory
        ctx.ask(...)            ctx.config        ctx.persona
        ctx.service("dev")      ctx.emit(...)

  • API legacy idéntica a la que esperaba `parent_lia`, de modo que los módulos
    `mod_sistema`, `mod_dev`, etc. funcionen SIN CAMBIOS al recibir `ctx` como
    su `parent_lia`:
        ctx.hablar(...)         ctx.registrar_actividad(...)
        ctx.persona             ctx.sistema / ctx.dev / ctx.contexto / ...

Los servicios concretos (sistema, dev, internet, ...) los inyecta el kernel
con `attach_service()`; quedan accesibles como atributos (`ctx.sistema`) y por
nombre (`ctx.service("sistema")`).
"""

from __future__ import annotations

import difflib
import logging
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Optional

from core.event_bus import Event, EventBus
from core.session_context import SessionContext

logger = logging.getLogger("lia.context")


@dataclass
class PendingAction:
    """Una acción incompleta: Lia hizo una pregunta y espera la respuesta."""
    question: str
    on_answer: Callable[[str], None]
    # Se llama si la pregunta se cancela ("cancela", "aborta") en vez de
    # responderse. La alarma lo usa para dejar de sonar.
    on_cancel: Optional[Callable[[], None]] = None
    cancel_words: tuple = (
        "cancela", "cancelar", "cancélalo", "cancelalo", "cancel", "olvida",
        "olvídalo", "olvidalo", "nada", "no importa", "déjalo", "dejalo",
    )
    # Mientras hay una pregunta pendiente, cualquier frase vale como respuesta
    # (sin decir "Lia"). Sin caducidad, la TV podía contestar horas después.
    caduca_s: Optional[float] = 60.0
    # literal=True (dictado): la respuesta llega tal cual se transcribió, sin
    # normalizar y sin palabras de cancelación.
    literal: bool = False
    creada: float = field(default_factory=time.monotonic)

    def vencida(self) -> bool:
        return self.caduca_s is not None and time.monotonic() - self.creada > self.caduca_s

    def es_cancelacion(self, respuesta: str) -> bool:
        # Palabra completa: "nada" no debe cancelar por estar en "ensalada".
        return not self.literal and any(
            re.search(rf"\b{re.escape(w)}\b", respuesta) for w in self.cancel_words)


class AssistantContext:
    def __init__(self, bus: EventBus, config, persona, memory) -> None:
        self.bus = bus
        self.config = config
        self.persona = persona
        self.memory = memory

        # Servicios inyectados por el kernel (sistema, dev, internet, ...).
        self._services: dict[str, object] = {}

        # Referencia al kernel para operaciones de ciclo de vida (pausar,
        # reactivar, apagar). El kernel se asigna a sí mismo al arrancar. Es la
        # raíz de composición de la app, así que es legítimo que las skills de
        # control la usen a través de la fachada.
        self.kernel = None

        # Motor TTS y detector de aplausos: los conecta el kernel cuando existen.
        self.voz = None
        self.detector = None

        # Escritor primario del historial de actividades. El kernel lo apunta al
        # servicio legacy `mod_memoria` para que haya UN solo escritor de
        # historial.json (evita doble escritura con MemoryStore).
        self._activity_logger = None

        # Contexto de sesión: estado de corta duración de la conversación.
        # Handlers anotan claves como "last_app", "current_topic", etc.
        self.session = SessionContext()

        # Últimas frases dichas (monotonic, texto) → "¿qué dijiste?".
        self._dichos: deque = deque(maxlen=20)

        # Estado de acción pendiente (pregunta de seguimiento).
        self._pending: Optional[PendingAction] = None
        self._pending_lock = threading.Lock()

    # ── Inyección de servicios (DI) ───────────────────────────────────────
    def attach_service(self, nombre: str, instancia: object) -> None:
        self._services[nombre] = instancia
        # Exponer también como atributo para compatibilidad legacy (ctx.sistema).
        setattr(self, nombre, instancia)

    def service(self, nombre: str):
        return self._services.get(nombre)

    # ── Salida de voz / logs (API nueva) ──────────────────────────────────
    # Frases separadas por menos de esto pertenecen a la misma respuesta
    # (p.ej. la rutina mañanera dice 4-5 frases seguidas).
    _RAFAGA_S = 3.0

    def ultima_respuesta(self) -> list[str]:
        """Frases de la última respuesta de Lia (para "¿qué dijiste?")."""
        if not self._dichos:
            return []
        rafaga = [self._dichos[-1]]
        for anterior in reversed(list(self._dichos)[:-1]):
            if rafaga[0][0] - anterior[0] > self._RAFAGA_S:
                break
            rafaga.insert(0, anterior)
        return [texto for _, texto in rafaga]

    def say(self, texto: str, registrar: bool = True, privado: bool = False) -> None:
        """
        Dice algo: lo registra, lo publica al bus y lo manda al TTS.
        registrar=False: no entra al historial de "¿qué dijiste?" (lo usa la
        propia repetición, para que se pueda pedir varias veces).
        privado=True: el audio no se guarda en la caché de voz (portapapeles).
        """
        if not texto:
            return
        if registrar:
            self._dichos.append((time.monotonic(), texto))
        print(f"Lia: {texto}")
        self.bus.publish(Event.SPEAK, texto)
        if self.voz is not None:
            if privado:
                self.voz.decir(texto, privado=True)
            else:
                self.voz.decir(texto)

    # ── Eco: Lia oyéndose a sí misma ──────────────────────────────────────
    # Con bocinas, el micrófono capta la voz de Lia. Normalmente da igual (sin
    # "Lia" se ignora), pero con una pregunta pendiente cualquier frase cuenta
    # como respuesta: la alarma se "apagaría" sola al oír su propio aviso.
    _ECO_S = 12.0
    _ECO_SIMILITUD = 0.75

    @staticmethod
    def _plano(texto: str) -> str:
        return re.sub(r"[^\w\s]", "", texto.lower()).strip()

    def es_eco(self, oido: str) -> bool:
        """True si `oido` es (casi) algo que Lia dijo hace unos segundos."""
        oido = self._plano(oido)
        if len(oido) < 4:
            return False
        limite = time.monotonic() - self._ECO_S
        for ts, dicho in reversed(list(self._dichos)):
            if ts < limite:
                break
            dicho = self._plano(dicho)
            if oido in dicho or difflib.SequenceMatcher(None, oido, dicho).ratio() >= self._ECO_SIMILITUD:
                return True
        return False

    def emit(self, topic: str, payload=None) -> None:
        self.bus.publish(topic, payload)

    def set_activity_logger(self, fn: Callable[[str], None]) -> None:
        self._activity_logger = fn

    def registrar_actividad(self, actividad: str) -> None:
        """Registra una actividad (escritor primario legacy) y lo publica al bus."""
        try:
            if self._activity_logger is not None:
                self._activity_logger(actividad)
            else:
                self.memory.log_activity(actividad)
        except Exception as ex:
            logger.debug("No se pudo registrar actividad '%s': %s", actividad, ex)
        self.bus.publish(Event.ACTIVITY, actividad)

    def set_status(self, estado: str) -> None:
        self.bus.publish(Event.STATUS, estado)

    # ── API legacy (para que mod_* funcionen sin cambios) ─────────────────
    # Los módulos existentes llaman self.lia.hablar(...). Lo mapeamos a say().
    def hablar(self, texto: str) -> None:
        self.say(texto)

    # ── Preguntas de seguimiento (sustituye _pedir/_resolver_pendiente) ───
    def ask(self, question: str, on_answer: Callable[[str], None],
            on_cancel: Optional[Callable[[], None]] = None,
            caduca_s: Optional[float] = 60.0, literal: bool = False) -> PendingAction:
        """
        Hace una pregunta y guarda un callback que se ejecutará con la respuesta.
        En lugar del antiguo dispatch central por `tipo` string, cada skill pasa
        su propio closure → menos acoplamiento, abierto a extensión.
        question="" → espera respuesta sin decir nada (la alarma ya habló).
        caduca_s → segundos que sigue en pie (None = hasta que la cancelen).
        literal=True → `on_answer` recibe la frase exacta, sin normalizar (dictado).
        Devuelve la acción, para poder cancelarla solo si sigue siendo la vigente.
        """
        accion = PendingAction(question=question, on_answer=on_answer, on_cancel=on_cancel,
                               caduca_s=caduca_s, literal=literal)
        with self._pending_lock:
            self._pending = accion
        if question:
            self.say(question)
        return accion

    def _vigente(self) -> Optional[PendingAction]:
        """La pregunta en pie, o None. Retira la que ya caducó."""
        with self._pending_lock:
            pending = self._pending
            if pending is None or not pending.vencida():
                return pending
            self._pending = None
        logger.info("Pregunta caducada sin respuesta: '%s'", pending.question)
        self._avisar_cancelada(pending)
        return None

    def has_pending(self) -> bool:
        return self._vigente() is not None

    def pendiente_literal(self) -> bool:
        """True si lo que se espera es texto dictado."""
        pending = self._vigente()
        return pending is not None and pending.literal

    def cancel_pending(self, accion: Optional[PendingAction] = None) -> None:
        """Cancela la pregunta pendiente. Con `accion`, solo si sigue siendo esa."""
        with self._pending_lock:
            pending = self._pending
            if pending is None or (accion is not None and pending is not accion):
                return
            self._pending = None
        self._avisar_cancelada(pending)

    @staticmethod
    def _avisar_cancelada(pending: PendingAction) -> None:
        if pending.on_cancel is not None:
            try:
                pending.on_cancel()
            except Exception as ex:
                logger.error("Error al cancelar acción pendiente: %s", ex, exc_info=True)

    def resolve_pending(self, respuesta: str) -> None:
        with self._pending_lock:
            pending = self._pending
            self._pending = None
        if pending is None:
            return  # otro hilo ya lo resolvió (race prevenida)

        resp = respuesta.lower().strip()
        if pending.es_cancelacion(resp):
            self.say("Entendido, cancelado.")
            self._avisar_cancelada(pending)
            return
        try:
            pending.on_answer(respuesta.strip())
        except Exception as ex:
            logger.error("Error al resolver acción pendiente: %s", ex, exc_info=True)
            self.say(self.persona.error_generico("completar lo que pediste"))
