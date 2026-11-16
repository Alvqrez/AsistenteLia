#!/usr/bin/env python3
"""
habitos.py — Aprende qué abres y a qué hora, 100% local.

Cada vez que abres una app, web o proyecto se guarda (comando, fecha y hora)
en data/lia_habitos.json (últimos 60 días). Un HÁBITO es algo que abriste
en al menos _MIN_DIAS días distintos, cerca de la hora actual (±_VENTANA_MIN),
dentro de las últimas _DIAS_ANALISIS semanas.

Sin IA: solo cuenta días. Explicable ("lo abres casi todos los días a esta
hora") y sin falsos hábitos por una sola sesión larga.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import tempfile
import threading

from core.event_bus import Event

logger = logging.getLogger("lia.habitos")

_INTENTS_APERTURA = {"apps.abrir", "apps.abrir_por_nombre", "ws.abrir_proyecto"}
_RETENCION_DIAS = 60
_DIAS_ANALISIS = 21
_MIN_DIAS = 3
_VENTANA_MIN = 90
_RE_VERBO = re.compile(r"^(?:abre|abrir|lanza|inicia|arranca)\s+(?:el\s+|la\s+)?")


def clave_de(comando: str) -> str:
    """'abre el spotify' → 'spotify'; 'abre proyecto vexa' → 'proyecto vexa'."""
    return _RE_VERBO.sub("", comando.strip().lower()).strip()


class Habitos:
    def __init__(self, bus, data_dir: str, historial_legacy: str | None = None) -> None:
        self._ruta = os.path.join(data_dir, "lia_habitos.json")
        self._lock = threading.Lock()
        self._eventos: list[dict] = self._cargar(historial_legacy)
        bus.subscribe(Event.COMMAND_EXECUTED, self._on_executed)

    # ── Persistencia ──────────────────────────────────────────────────────
    def _cargar(self, historial_legacy: str | None) -> list[dict]:
        if os.path.exists(self._ruta):
            try:
                with open(self._ruta, encoding="utf-8") as f:
                    return json.load(f).get("eventos", [])
            except Exception as ex:
                logger.warning("No se pudo leer %s: %s", self._ruta, ex)
                return []
        return self._importar_legacy(historial_legacy)

    @staticmethod
    def _importar_legacy(ruta: str | None) -> list[dict]:
        """Primera vez: aprovecha los "Abrió X" que ya había en lia_historial.json."""
        if not ruta or not os.path.exists(ruta):
            return []
        try:
            from mod_sistema import SystemTools
            conocidas = set(SystemTools.APP_MAP) | set(SystemTools.WEB_MAP)
            with open(ruta, encoding="utf-8") as f:
                actividades = json.load(f).get("actividades", [])
        except Exception as ex:
            logger.debug("Sin historial legacy: %s", ex)
            return []
        eventos = []
        for a in actividades:
            m = re.match(r"^Abri[oó] (.+)$", a.get("actividad", ""))
            if m and m.group(1).lower() in conocidas:
                eventos.append({"ts": a["timestamp"], "comando": f"abre {m.group(1).lower()}"})
        logger.info("Hábitos: importadas %d aperturas del historial.", len(eventos))
        return eventos

    def _guardar(self) -> None:
        limite = (dt.datetime.now() - dt.timedelta(days=_RETENCION_DIAS)).isoformat()
        self._eventos = [e for e in self._eventos if e["ts"] >= limite]
        try:
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self._ruta), suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"eventos": self._eventos}, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self._ruta)
        except Exception as ex:
            logger.warning("No se pudieron guardar los hábitos: %s", ex)

    # ── Registro ──────────────────────────────────────────────────────────
    def _on_executed(self, payload: dict) -> None:
        if not payload or payload.get("name") not in _INTENTS_APERTURA:
            return
        texto = payload.get("text", "").strip()
        if not texto.startswith(("abre", "abrir", "lanza", "inicia", "arranca")):
            texto = f"abre {texto}"  # "spotify" a secas → "abre spotify"
        self.registrar(texto)

    def registrar(self, comando: str, cuando: dt.datetime | None = None) -> None:
        with self._lock:
            self._eventos.append({"ts": (cuando or dt.datetime.now()).isoformat(),
                                  "comando": comando})
            self._guardar()

    # ── Consulta ──────────────────────────────────────────────────────────
    def sugerencias(self, ahora: dt.datetime | None = None, limite: int = 4) -> list[str]:
        """
        Comandos que sueles ejecutar a esta hora y que AÚN no ejecutaste hoy,
        del más habitual al menos.
        """
        ahora = ahora or dt.datetime.now()
        desde = ahora - dt.timedelta(days=_DIAS_ANALISIS)
        minuto_ahora = ahora.hour * 60 + ahora.minute
        dias_por_clave: dict[str, set] = {}
        comando_de: dict[str, str] = {}
        hoy_hecho: set[str] = set()
        with self._lock:
            eventos = list(self._eventos)
        for e in eventos:
            t = dt.datetime.fromisoformat(e["ts"])
            clave = clave_de(e["comando"])
            if t.date() == ahora.date():
                hoy_hecho.add(clave)
                continue
            if t < desde:
                continue
            minuto = t.hour * 60 + t.minute
            if abs(minuto - minuto_ahora) <= _VENTANA_MIN:
                dias_por_clave.setdefault(clave, set()).add(t.date())
                comando_de[clave] = e["comando"]
        habituales = sorted(((len(d), c) for c, d in dias_por_clave.items()
                             if len(d) >= _MIN_DIAS and c not in hoy_hecho), reverse=True)
        return [comando_de[c] for _, c in habituales[:limite]]

    _NOMBRES_BONITOS = {"vscode": "VS Code", "visual studio code": "VS Code",
                        "github": "GitHub", "whatsapp": "WhatsApp", "chatgpt": "ChatGPT",
                        "youtube": "YouTube", "gmail": "Gmail"}

    def nombre(self, comando: str) -> str:
        """Cómo decirlo en voz alta: 'abre vscode' → 'VS Code'."""
        clave = clave_de(comando)
        return self._NOMBRES_BONITOS.get(clave, clave.capitalize())
