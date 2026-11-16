"""
stt_google.py — Reconocimiento de voz de Google con conexión persistente.

`speech_recognition.recognize_google` abre una conexión nueva en CADA frase
(DNS + TCP + TLS). Reutilizar una sola conexión HTTPS (keep-alive) ahorra
~150-200 ms por comando (medido en este equipo: ~920 ms → ~750 ms).

Mismo servicio, misma clave pública y mismo formato de respuesta que la
librería; si la conexión reutilizada está muerta (Google la cierra tras un
rato sin uso) se reintenta UNA vez con una nueva. Las excepciones son las de
la librería (`sr.UnknownValueError`, `sr.RequestError`), así que el kernel no
cambia su manejo de errores.

No es thread-safe a propósito: lo usa un único hilo (LiaReconoce).
"""

from __future__ import annotations

import http.client
import json
import logging
import socket
import time
from urllib.parse import urlencode

import speech_recognition as sr

logger = logging.getLogger("lia.stt")

_HOST = "www.google.com"
_RUTA = "/speech-api/v2/recognize"
# Clave pública de Chromium que usa speech_recognition por defecto.
_CLAVE_PUBLICA = "AIzaSyBOti4mM-6x9WDnZIjIeyEU21OpBXqWBgw"
# Solo se reutiliza una conexión usada hace poco (ráfagas de comandos). Una
# inactiva más tiempo podría haber sido descartada EN SILENCIO por el router
# y la frase se quedaría colgada hasta el timeout: mejor abrir una nueva.
_MAX_INACTIVA_S = 60.0


class GoogleSTT:
    def __init__(self, timeout: float = 8.0, key: str | None = None) -> None:
        self._timeout = timeout
        self._key = key or _CLAVE_PUBLICA
        self._conn: http.client.HTTPSConnection | None = None
        self._ultimo_uso = 0.0

    def cerrar(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def reconocer(self, audio: sr.AudioData, language: str = "es-MX") -> str:
        rate = audio.sample_rate if audio.sample_rate >= 8000 else 8000
        flac = audio.get_flac_data(
            convert_rate=None if audio.sample_rate >= 8000 else 8000,
            convert_width=2,  # Google exige muestras de 16 bits
        )
        ruta = _RUTA + "?" + urlencode(
            {"client": "chromium", "lang": language, "key": self._key, "pFilter": 0})
        cabeceras = {"Content-Type": f"audio/x-flac; rate={rate}"}
        return _transcripcion(self._post(ruta, flac, cabeceras))

    def _post(self, ruta: str, cuerpo: bytes, cabeceras: dict) -> str:
        if self._conn is not None and time.monotonic() - self._ultimo_uso > _MAX_INACTIVA_S:
            self.cerrar()
        for intento in (1, 2):
            reutilizada = self._conn is not None
            if self._conn is None:
                self._conn = http.client.HTTPSConnection(_HOST, timeout=self._timeout)
            try:
                self._conn.request("POST", ruta, body=cuerpo, headers=cabeceras)
                resp = self._conn.getresponse()
                texto = resp.read().decode("utf-8")
            except (http.client.HTTPException, ConnectionError, socket.timeout, OSError) as ex:
                self.cerrar()
                # Conexión vieja cerrada por Google: reintento inmediato con una nueva.
                if reutilizada and intento == 1 and not isinstance(ex, socket.timeout):
                    logger.debug("Conexión STT caducada (%s); reconecto.", ex)
                    continue
                raise sr.RequestError(f"recognition connection failed: {ex}") from ex
            if resp.status != 200:
                self.cerrar()
                raise sr.RequestError(f"recognition request failed: HTTP {resp.status} {resp.reason}")
            if resp.will_close:
                self.cerrar()
            self._ultimo_uso = time.monotonic()
            return texto
        raise sr.RequestError("recognition connection failed")  # inalcanzable


def _transcripcion(respuesta: str) -> str:
    """Mismo criterio que speech_recognition: primer bloque con resultados,
    primera alternativa (la de mayor confianza según Google)."""
    for linea in respuesta.split("\n"):
        if not linea.strip():
            continue
        try:
            resultados = json.loads(linea).get("result", [])
        except ValueError:
            continue
        if resultados:
            alternativas = resultados[0].get("alternative") or []
            if alternativas and "transcript" in alternativas[0]:
                return alternativas[0]["transcript"]
            raise sr.UnknownValueError()
    raise sr.UnknownValueError()
