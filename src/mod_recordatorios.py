#!/usr/bin/env python3

import json
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Optional

from hablado import DIAS, fecha_relativa, hora_hablada
from paths import DATA_DIR

logger = logging.getLogger("lia.recordatorios")

_DATA_DIR = DATA_DIR  # ver paths.py (LIA_DATA_DIR)
REC_PATH  = os.path.join(_DATA_DIR, "lia_recordatorios.json")

_MESES = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "octubre": 10, "noviembre": 11, "diciembre": 12,
}
_DIAS_SEMANA = {
    "lunes": 0, "martes": 1, "miércoles": 2, "miercoles": 2,
    "jueves": 3, "viernes": 4, "sábado": 5, "sabado": 5, "domingo": 6,
}


def _parsear_fecha(texto: str) -> Optional[date]:
    texto = texto.lower().strip()
    hoy   = date.today()

    # "pasado mañana" ANTES que "mañana": antes se evaluaba después y
    # "pasado mañana" se programaba para mañana.
    if "pasado mañana" in texto or "pasado manana" in texto:
        return hoy + timedelta(days=2)
    if "mañana" in texto or "manana" in texto:
        return hoy + timedelta(days=1)
    if re.search(r"\bhoy\b", texto):
        return hoy

    m = re.search(r"en (\d+) día[s]?", texto)
    if m:
        return hoy + timedelta(days=int(m.group(1)))

    for nombre, num in _DIAS_SEMANA.items():
        if nombre in texto:
            dias_hasta = (num - hoy.weekday()) % 7
            if dias_hasta == 0:
                dias_hasta = 7
            return hoy + timedelta(days=dias_hasta)

    m = re.search(r"(\d{1,2})\s+de\s+(\w+)(?:\s+de\s+(\d{4}))?", texto)
    if m:
        dia  = int(m.group(1))
        mes_nombre = m.group(2)
        anio = int(m.group(3)) if m.group(3) else hoy.year
        mes  = _MESES.get(mes_nombre)
        if mes:
            try:
                fecha = date(anio, mes, dia)
                if fecha < hoy:
                    fecha = date(anio + 1, mes, dia)
                return fecha
            except ValueError:
                pass

    m = re.search(r"(\d{1,2})[/\-](\d{1,2})(?:[/\-](\d{2,4}))?", texto)
    if m:
        dia  = int(m.group(1))
        mes  = int(m.group(2))
        anio = int(m.group(3)) if m.group(3) else hoy.year
        if anio < 100:
            anio += 2000
        try:
            fecha = date(anio, mes, dia)
            if fecha < hoy:
                fecha = date(anio + 1, mes, dia)
            return fecha
        except ValueError:
            pass

    return None


def _parsear_hora(texto: str, default: Optional[str] = "09:00") -> Optional[str]:
    texto = texto.lower()
    m = re.search(r"a las? (\d{1,2})(?::(\d{2}))?\s*(am|pm|de la mañana|de la manana|de la tarde|de la noche)?",
                  texto)
    if m:
        hora = int(m.group(1))
        mins = int(m.group(2)) if m.group(2) else 0
        sufijo = m.group(3) or ""
        if hora > 23 or mins > 59:
            return default
        if "pm" in sufijo or "tarde" in sufijo or "noche" in sufijo:
            if hora < 12:
                hora += 12
        if hora == 12 and ("am" in sufijo or "noche" in sufijo):
            hora = 0  # "12 am" / "12 de la noche" = medianoche
        return f"{hora:02d}:{mins:02d}"
    return default


# Atrasados (fecha ya pasada, p.ej. con la PC apagada): se avisan si tienen a
# lo mucho estos días; los más viejos se dan por perdidos sin hablar.
_ATRASO_MAX_DIAS = 3

# Alarmas
_ALARMA_MAX_S = 120          # suena hasta 2 min si nadie la apaga
_ALARMA_TOLERANCIA_MIN = 15  # PC dormida: si se despierta a tiempo, aún suena
POSPONER_MIN = 5
_RE_POSPONER = re.compile(
    r"\b(?:pos?p[oó]n\w*|aplaza\w*|retrasa\w*|m[aá]s\s+tarde|otro\s+rato(?:\s+m[aá]s)?"
    r"|un\s+rato\s+m[aá]s|d[eé]jame\s+dormir|\d+\s+minutos?\s+m[aá]s|otros?\s+\d+\s+minutos?)\b")
# Respuestas que solo apagan (no se reenvían como comando).
_RE_SOLO_APAGAR = re.compile(
    r"^(?:ya|listo|ok|okay|va|vale|gracias|ya\s+desperté|ya\s+me\s+levanté|ya\s+estoy|apaga\w*"
    r"|ap[aá]gala|det[eé]n\w*|para(?:la)?|silencio|c[aá]llate|basta|suficiente|alarma)\b")


def dias_hablados(dias: list[int]) -> str:
    """[0..6] → 'todos los días' / 'entre semana' / 'cada lunes y jueves'."""
    dias = sorted(set(dias))
    if dias == list(range(7)):
        return "todos los días"
    if dias == list(range(5)):
        return "entre semana"
    if dias == [5, 6]:
        return "los fines de semana"
    nombres = [DIAS[d] for d in dias]
    return "cada " + (nombres[0] if len(nombres) == 1 else ", ".join(nombres[:-1]) + " y " + nombres[-1])


def proxima_fecha(dias: list[int], hora: str, desde: Optional[datetime] = None) -> date:
    """Siguiente fecha (hoy incluido si la hora no pasó) cuyo día de semana está en `dias`."""
    ahora = desde or datetime.now()
    h, m = (int(x) for x in hora.split(":"))
    for delta in range(8):
        candidata = ahora.date() + timedelta(days=delta)
        if candidata.weekday() not in dias:
            continue
        if delta == 0 and ahora.replace(hour=h, minute=m, second=0, microsecond=0) <= ahora:
            continue
        return candidata
    return ahora.date() + timedelta(days=1)


_RE_SUFIJO_HORARIO = re.compile(r"\b(?:am|pm|de la mañana|de la manana|de la tarde|de la noche)\b")


def _ajustar_a_futuro(fecha: date, hora: str, texto: str) -> tuple[date, str]:
    """
    Un recordatorio nunca debe quedar en el pasado. Si es para HOY y la hora ya
    pasó: sin am/pm explícito se asume la tarde ("a las 5" dicho a las 10 →
    17:00); si aun así ya pasó, se mueve a mañana.
    """
    ahora = datetime.now()
    if fecha != ahora.date():
        return fecha, hora
    h, m = (int(x) for x in hora.split(":"))
    if datetime.combine(fecha, datetime.min.time()).replace(hour=h, minute=m) > ahora:
        return fecha, hora
    if h < 12 and not _RE_SUFIJO_HORARIO.search(texto.lower()):
        tarde = datetime.combine(fecha, datetime.min.time()).replace(hour=h + 12, minute=m)
        if tarde > ahora:
            return fecha, f"{h + 12:02d}:{m:02d}"
    return fecha + timedelta(days=1), hora


class RecordatoriosTools:

    def __init__(self, parent_lia):
        self.lia           = parent_lia
        self._shutdown     = None
        self._lock         = threading.RLock()
        self._alarma: Optional[threading.Event] = None   # sonando ahora
        self._alarma_pendiente = None                    # PendingAction de "apágala"
        self._alarma_ultima: Optional[dict] = None
        self._datos        = self._cargar()
        self._verificar_hoy_al_inicio()
        self._iniciar_monitor()

    def _cargar(self) -> dict:
        try:
            if os.path.exists(REC_PATH):
                with open(REC_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as ex:
            logger.error("Error cargando recordatorios: %s", ex)
        return {"recordatorios": []}

    def _guardar(self):
        dir_ = os.path.dirname(REC_PATH) or "."
        try:
            fd, tmp = tempfile.mkstemp(dir=dir_, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self._datos, f, indent=2, ensure_ascii=False)
                os.replace(tmp, REC_PATH)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except Exception as ex:
            logger.error("Error guardando recordatorios: %s", ex)

    def agregar(self, mensaje: str, texto_fecha: str, repetir: Optional[list[int]] = None,
                tipo: str = "recordatorio"):
        """
        repetir: días de la semana (0=lunes … 6=domingo) para un recordatorio
        recurrente ("todos los lunes a las 8"). Sin él, es de una sola vez.
        tipo: "recordatorio" (aviso hablado) o "alarma" (suena hasta que la apagas).
        """
        alarma = tipo == "alarma"
        # Una alarma sin hora no tiene sentido; un recordatorio va a las 9 por defecto.
        hora = _parsear_hora(texto_fecha, default=None if alarma else "09:00")
        if hora is None:
            self.lia.hablar("No entendí la hora de la alarma.")
            return None
        if repetir:
            fecha = proxima_fecha(repetir, hora)
        else:
            fecha = _parsear_fecha(texto_fecha)
            if not fecha:
                self.lia.hablar("No entendí la fecha del recordatorio.")
                logger.warning("No se pudo parsear fecha: '%s'", texto_fecha)
                return None
            fecha, hora = _ajustar_a_futuro(fecha, hora, texto_fecha)
        return self._crear(mensaje, fecha, hora, repetir, tipo)

    def agregar_en(self, mensaje: str, minutos: float, tipo: str = "alarma",
                   confirmacion: Optional[str] = None):
        """Alarma/recordatorio dentro de N minutos ("pon una alarma en 10 minutos")."""
        # Redondeo al minuto más cercano: el monitor revisa al inicio de cada minuto.
        momento = datetime.now() + timedelta(minutes=max(1.0, minutos), seconds=30)
        momento = momento.replace(second=0, microsecond=0)
        if confirmacion is None:
            n = int(round(minutos))
            confirmacion = (f"Alarma puesta en {n} minuto{'s' if n != 1 else ''}, "
                            f"a {hora_hablada(momento.strftime('%H:%M'))}.")
        return self._crear(mensaje, momento.date(), momento.strftime("%H:%M"), None, tipo,
                           confirmacion=confirmacion)

    def _crear(self, mensaje: str, fecha: date, hora: str, repetir: Optional[list[int]],
               tipo: str, confirmacion: Optional[str] = None) -> dict:
        alarma = tipo == "alarma"
        rec = {
            "id":        str(uuid.uuid4())[:8],
            "mensaje":   mensaje,
            "fecha":     fecha.isoformat(),
            "hora":      hora,
            "creado":    datetime.now().isoformat(),
            "mostrado":  False,
        }
        if alarma:
            rec["tipo"] = "alarma"
        if repetir:
            rec["repetir"] = sorted(set(repetir))
        with self._lock:
            self._datos["recordatorios"].append(rec)
            self._guardar()
        para = f", para {mensaje}" if mensaje else ""
        if confirmacion:
            self.lia.hablar(confirmacion)
        elif alarma and repetir:
            self.lia.hablar(f"Alarma puesta {dias_hablados(repetir)} a {hora_hablada(hora)}{para}.")
        elif alarma:
            self.lia.hablar(f"Alarma puesta para {fecha_relativa(fecha)} a {hora_hablada(hora)}{para}.")
        elif repetir:
            self.lia.hablar(f"Listo: {dias_hablados(repetir)} a {hora_hablada(hora)}, {mensaje}.")
        else:
            self.lia.hablar(f"Recordatorio guardado para {fecha_relativa(fecha)} a {hora_hablada(hora)}: {mensaje}.")
        self.lia.registrar_actividad(
            f"{'Alarma' if alarma else 'Recordatorio'}: {mensaje or hora} el {fecha.isoformat()}")
        return rec

    def _verificar_hoy_al_inicio(self):
        hoy     = date.today().isoformat()
        ahora   = datetime.now()
        pendientes = []

        for rec in self._datos["recordatorios"]:
            if rec.get("mostrado"):
                continue
            if rec["fecha"] == hoy or rec["fecha"] < hoy:
                pendientes.append(rec)

        if pendientes:
            print(f"\n{'='*50}")
            print(f"  🔔 RECORDATORIOS PENDIENTES ({len(pendientes)})")
            print(f"{'='*50}")
            for rec in pendientes:
                estado = "HOY" if rec["fecha"] == hoy else f"VENCIDO ({rec['fecha']})"
                print(f"  [{estado}] {rec['mensaje']} — {rec['hora']}")
            print(f"{'='*50}\n")

        return pendientes

    def obtener_hoy(self) -> list:
        hoy = date.today().isoformat()
        return [r for r in self._datos["recordatorios"]
                if r["fecha"] == hoy and not r.get("mostrado")]

    def obtener_proximos(self, dias: int = 7) -> list:
        hoy    = date.today()
        limite = (hoy + timedelta(days=dias)).isoformat()
        hoy_s  = hoy.isoformat()
        return sorted(
            [r for r in self._datos["recordatorios"]
             if not r.get("mostrado") and hoy_s <= r["fecha"] <= limite],
            key=lambda x: x["fecha"]
        )

    def listar(self):
        proximos = self.obtener_proximos(dias=30)
        if not proximos:
            self.lia.hablar("No tienes recordatorios pendientes.")
            return
        self.lia.hablar(f"Tienes {len(proximos)} recordatorio{'s' if len(proximos) != 1 else ''}.")
        for r in proximos[:5]:
            if r.get("repetir"):
                cuando = dias_hablados(r["repetir"])
            else:
                cuando = fecha_relativa(date.fromisoformat(r["fecha"]))
            hora = hora_hablada(r.get('hora', '09:00'))
            if r.get("tipo") == "alarma":
                que = f": {r['mensaje']}" if r.get("mensaje") else ""
                self.lia.hablar(f"{cuando}, alarma a {hora}{que}.")
            else:
                self.lia.hablar(f"{cuando}, a {hora}: {r['mensaje']}.")

    def _buscar(self, texto: str) -> Optional[dict]:
        texto_lower = texto.lower().strip()
        for rec in self._datos["recordatorios"]:
            if texto_lower in rec["mensaje"].lower() and not rec.get("mostrado"):
                return rec
        return None

    def completar(self, texto: str):
        """Lo marca como hecho. Si es recurrente, salta a la siguiente vez."""
        rec = self._buscar(texto)
        if rec is None:
            self.lia.hablar("No encontré ese recordatorio.")
            return
        if rec.get("repetir"):
            siguiente = proxima_fecha(rec["repetir"], rec["hora"],
                                      desde=datetime.combine(date.fromisoformat(rec["fecha"]),
                                                             datetime.max.time()))
            rec["fecha"] = siguiente.isoformat()
            self.lia.hablar(f"Hecho. El próximo es {fecha_relativa(siguiente)}.")
        else:
            rec["mostrado"] = True
            self.lia.hablar(f"Recordatorio completado: {rec['mensaje']}.")
        self._guardar()

    def borrar(self, texto: str):
        """Elimina el recordatorio (incluida toda la serie si es recurrente)."""
        rec = self._buscar(texto)
        if rec is None:
            self.lia.hablar("No encontré ese recordatorio.")
            return
        self._datos["recordatorios"].remove(rec)
        self._guardar()
        serie = " y ya no se repetirá" if rec.get("repetir") else ""
        self.lia.hablar(f"Borré el recordatorio {rec['mensaje']}{serie}.")

    def _iniciar_monitor(self):
        def _loop():
            while True:
                if self._shutdown and self._shutdown.is_set():
                    break
                try:
                    self._disparar_pendientes()
                except Exception as ex:
                    logger.error("Error en monitor de recordatorios: %s", ex)
                # Despertar justo al empezar el minuto siguiente: antes dormía 60 s
                # contados desde el arranque y una alarma de las 9:30 podía sonar
                # hasta las 9:30:59.
                ahora = datetime.now()
                time.sleep(60 - ahora.second - ahora.microsecond / 1e6 + 0.2)

        t = threading.Thread(target=_loop, daemon=True, name="LiaRecMon")
        t.start()

    def _avisar(self, texto: str, mensaje: str) -> None:
        self.lia.hablar(texto)
        try:
            self.lia.sistema.notificar("Lia – Recordatorio", mensaje)
        except Exception:
            pass
        try:
            from mod_sonidos import sonido_confirmacion
            sonido_confirmacion()
        except Exception:
            pass

    def _disparar_pendientes(self, ahora: Optional[datetime] = None):
        ahora    = ahora or datetime.now()
        hoy      = ahora.date()
        ahora_h  = ahora.strftime("%H:%M")
        guardado = False

        for rec in self._datos["recordatorios"]:
            if rec.get("mostrado"):
                continue
            fecha = date.fromisoformat(rec["fecha"])
            vencido = fecha < hoy or (fecha == hoy and rec.get("hora", "00:00") <= ahora_h)
            if not vencido:
                continue

            atrasado = fecha < hoy
            if rec.get("tipo") == "alarma":
                self._disparar_alarma(rec, fecha, ahora)
            elif not atrasado:
                self._avisar(f"Recordatorio: {rec['mensaje']}.", rec["mensaje"])
            elif (hoy - fecha).days <= _ATRASO_MAX_DIAS and not rec.get("repetir"):
                # Sonó con la PC apagada: avisar una vez, tarde pero no perdido.
                self._avisar(f"Tenías pendiente {fecha_relativa(fecha).replace('el ', 'del ')}: "
                             f"{rec['mensaje']}.", rec["mensaje"])

            if rec.get("repetir"):
                # Recurrente: pasa a la siguiente vez (saltando las perdidas).
                rec["fecha"] = proxima_fecha(rec["repetir"], rec["hora"], desde=ahora).isoformat()
            else:
                rec["mostrado"] = True
            guardado = True

        if guardado:
            self._guardar()

    # ── Alarmas ──────────────────────────────────────────────────────────────
    def _disparar_alarma(self, rec: dict, fecha: date, ahora: datetime) -> None:
        programada = datetime.combine(fecha, datetime.min.time()).replace(
            hour=int(rec["hora"][:2]), minute=int(rec["hora"][3:5]))
        retraso_min = (ahora - programada).total_seconds() / 60
        if retraso_min <= _ALARMA_TOLERANCIA_MIN:
            self._sonar_alarma(rec)
        elif retraso_min <= _ATRASO_MAX_DIAS * 24 * 60 and not rec.get("repetir"):
            # La PC estaba apagada/dormida: sonar horas tarde no sirve; avisar.
            self.lia.hablar(f"No pude sonar tu alarma de {hora_hablada(rec['hora'])} "
                            f"{fecha_relativa(fecha)}; la computadora estaba apagada.")

    @property
    def alarma_sonando(self) -> bool:
        return self._alarma is not None and not self._alarma.is_set()

    def _sonar_alarma(self, rec: dict) -> None:
        self.detener_alarma(hablar=False)  # una a la vez
        parar = threading.Event()
        self._alarma = parar
        self._alarma_ultima = rec
        hora = hora_hablada(rec["hora"])
        mensaje = (rec.get("mensaje") or "").strip()
        aviso = f"{'Es' if hora.startswith('la ') else 'Son'} {hora}. "
        aviso += f"{mensaje[0].upper()}{mensaje[1:]}." if mensaje else "Es hora de tu alarma."
        # Pregunta SILENCIOSA: cualquier cosa que digas (sin "Lia") la apaga;
        # "pospón" / "5 minutos más" la pospone. Ver _respuesta_alarma.
        try:
            self._alarma_pendiente = self.lia.ask(
                "", self._respuesta_alarma, on_cancel=lambda: self.detener_alarma(hablar=False),
                caduca_s=None)
        except Exception as ex:
            logger.debug("Sin pregunta pendiente para la alarma: %s", ex)
        self._quitar_silencio()
        self.lia.hablar(aviso)
        try:
            self.lia.sistema.notificar("Lia – Alarma", mensaje or f"Son {hora}")
        except Exception:
            pass
        logger.info("Alarma sonando: %s %s", rec["hora"], mensaje)
        threading.Thread(target=self._bucle_alarma, args=(parar,), daemon=True,
                         name="LiaAlarma").start()

    def _bucle_alarma(self, parar: threading.Event) -> None:
        try:
            from mod_sonidos import sonido_alarma
        except Exception:
            sonido_alarma = None
        voz = getattr(self.lia, "voz", None)
        fin = time.monotonic() + _ALARMA_MAX_S
        while not parar.is_set() and time.monotonic() < fin:
            self._suprimir_aplausos()
            # No pitar encima de la voz de Lia (el aviso o una respuesta).
            if sonido_alarma and not (voz is not None and getattr(voz, "ocupado", False)):
                sonido_alarma()
            parar.wait(1.0)
        if not parar.is_set():
            logger.info("La alarma dejó de sonar sola tras %d s.", _ALARMA_MAX_S)
            self.detener_alarma(hablar=False)

    def _suprimir_aplausos(self) -> None:
        # Los pitidos no deben contar como aplausos (abrirían apps).
        detector = getattr(getattr(self.lia, "kernel", None), "detector", None)
        if detector is not None:
            try:
                detector.notificar_voz_detectada(duracion_supresion=2.5)
            except Exception:
                pass

    @staticmethod
    def _quitar_silencio() -> None:
        """Una alarma con la computadora en silencio no sirve: se reactiva el sonido."""
        try:
            from services import sistema_win
            if sistema_win.silenciado():
                sistema_win.silenciar(False)
        except Exception as ex:
            logger.debug("No se pudo quitar el silencio para la alarma: %s", ex)

    def detener_alarma(self, hablar: bool = True) -> bool:
        """Apaga la alarma que está sonando. Devuelve True si había una."""
        parar, self._alarma = self._alarma, None
        accion, self._alarma_pendiente = self._alarma_pendiente, None
        sonaba = parar is not None and not parar.is_set()
        if parar is not None:
            parar.set()
        if accion is not None:
            self.lia.cancel_pending(accion)  # solo si sigue siendo la de la alarma
        if sonaba and hablar:
            self.lia.hablar("Alarma apagada.")
        return sonaba

    def posponer_alarma(self, minutos: Optional[float] = None) -> bool:
        rec = self._alarma_ultima
        if not self.detener_alarma(hablar=False) or rec is None:
            self.lia.hablar("No hay ninguna alarma sonando.")
            return False
        minutos = minutos or POSPONER_MIN
        n = int(round(minutos))
        self.agregar_en(rec.get("mensaje", ""), minutos, tipo="alarma",
                        confirmacion=f"Va, te vuelvo a avisar en {n} minuto{'s' if n != 1 else ''}.")
        return True

    def _respuesta_alarma(self, respuesta: str) -> None:
        """Lo que digas mientras suena (sin necesidad de decir "Lia")."""
        r = respuesta.lower().strip()
        self._alarma_pendiente = None  # ya se resolvió
        if _RE_POSPONER.search(r):
            m = re.search(r"\b(\d+)\s*minutos?", r)
            self.posponer_alarma(float(m.group(1)) if m else None)
            return
        self.detener_alarma(hablar=False)
        if _RE_SOLO_APAGAR.match(r):
            self.lia.hablar("Alarma apagada.")
            return
        # Dijo otra cosa ("qué hora es", "pon música"): apagar Y hacerla.
        kernel = getattr(self.lia, "kernel", None)
        router = getattr(kernel, "router", None)
        m = router.match(r) if router is not None else None
        if m is not None and not m.name.startswith("alarma."):
            kernel.handle_text(r)
        else:
            self.lia.hablar("Alarma apagada.")

    def alarmas(self) -> list[dict]:
        return sorted((r for r in self._datos["recordatorios"]
                       if r.get("tipo") == "alarma" and not r.get("mostrado")),
                      key=lambda r: (r["fecha"], r["hora"]))

    @staticmethod
    def describir_alarma(r: dict) -> str:
        cuando = dias_hablados(r["repetir"]) if r.get("repetir") else \
            fecha_relativa(date.fromisoformat(r["fecha"]))
        que = f", {r['mensaje']}" if r.get("mensaje") else ""
        return f"{cuando} a {hora_hablada(r['hora'])}{que}"

    def listar_alarmas(self) -> None:
        alarmas = self.alarmas()
        if not alarmas:
            self.lia.hablar("No tienes alarmas puestas.")
            return
        n = len(alarmas)
        detalle = "; ".join(self.describir_alarma(a) for a in alarmas[:5])
        self.lia.hablar(f"Tienes {n} alarma{'s' if n != 1 else ''}: {detalle}.")

    def borrar_alarma(self, texto: str = "") -> None:
        """'quita la alarma de las 7' / 'borra todas las alarmas' / 'cancela la alarma'."""
        alarmas = self.alarmas()
        if not alarmas:
            self.lia.hablar("No tienes alarmas puestas.")
            return
        t = (texto or "").lower()
        if re.search(r"\btodas\b", t):
            with self._lock:
                for a in alarmas:
                    self._datos["recordatorios"].remove(a)
                self._guardar()
            self.lia.hablar(f"Quité tus {len(alarmas)} alarmas." if len(alarmas) > 1
                            else "Quité tu alarma.")
            return
        # "la de las 7" → "a las 7" (sin tocar "de la noche", que es la franja).
        hora = _parsear_hora(re.sub(r"\bde\s+(las?\s+\d)", r"a \1", t), default=None)
        if hora is not None:
            h, mm = int(hora[:2]), hora[3:]
            validas = {hora, f"{(h + 12) % 24:02d}:{mm}"} if not re.search(
                r"\b(?:am|pm|mañana|tarde|noche)\b", t) and h < 12 else {hora}
            candidatas = [a for a in alarmas if a["hora"] in validas]
        else:
            palabras = [w for w in re.findall(r"\w{4,}", t) if w not in ("alarma", "alarmas")]
            candidatas = [a for a in alarmas if palabras and
                          all(w in (a.get("mensaje") or "").lower() for w in palabras)] or \
                (alarmas if len(alarmas) == 1 else [])
        if len(candidatas) == 1:
            a = candidatas[0]
            with self._lock:
                self._datos["recordatorios"].remove(a)
                self._guardar()
            self.lia.hablar(f"Quité la alarma de {self.describir_alarma(a)}.")
            return
        if not candidatas and hora is not None:
            self.lia.hablar(f"No tienes una alarma a {hora_hablada(hora)}.")
            return
        opciones = candidatas or alarmas
        detalle = "; ".join(self.describir_alarma(a) for a in opciones[:5])
        self.lia.ask(f"Tienes {len(opciones)} alarmas: {detalle}. ¿Cuál quito?",
                     self.borrar_alarma)
