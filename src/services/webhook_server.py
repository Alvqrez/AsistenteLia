#!/usr/bin/env python3
"""
webhook_server.py — Servidor HTTP minimalista para integración con sistemas externos.

Expone tres endpoints en localhost (127.0.0.1) sin dependencias extra
(solo la librería estándar de Python):

  POST /command  {"text": "abre spotify"}
    → llama kernel.handle_text(text) y devuelve {"ok": true}

  POST /aviso    {"text": "terminó el build"}
    → Lia lo dice en voz alta (o lo guarda si está en silencio). No ejecuta nada.

  GET  /status
    → devuelve {"active": true/false, "version": "5.1"}

Casos de uso:
  • Script de build/CI que avisa a Lia cuando termina:
      curl -X POST http://127.0.0.1:7845/aviso -d '{"text":"el build terminó"}'
  • GitHub Actions, Flutter hot-reload, cualquier herramienta externa.
  • Automatizaciones desde AutoHotkey, PowerShell, batch, etc.

Seguridad: escuchar en 127.0.0.1 NO basta, porque cualquier página abierta en el
navegador puede mandar peticiones a localhost. Se rechaza (403) todo lo que venga
de un navegador (cabeceras Origin / Sec-Fetch-*) y todo Host que no sea local
(DNS rebinding). curl, PowerShell y scripts no envían esas cabeceras.

El puerto por defecto es 7845, configurable con "webhook_port" en lia_config.json.
Se inicia como hilo daemon: se cierra solo cuando el proceso principal termina.
"""

from __future__ import annotations

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

logger = logging.getLogger("lia.webhook")

_LIA_VERSION = "5.1"
_HOSTS_LOCALES = ("127.0.0.1", "localhost")
_MAX_BODY = 64 * 1024
_MAX_AVISO = 300  # caracteres que Lia lee en voz alta


class _Handler(BaseHTTPRequestHandler):
    """Handler sin estado — usa `_Handler.kernel` como referencia compartida."""
    kernel = None

    def _permitido(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].lower()
        navegador = any(k.lower() == "origin" or k.lower().startswith("sec-fetch-")
                        for k in self.headers.keys())
        if host in _HOSTS_LOCALES and not navegador:
            return True
        logger.warning("Webhook: petición rechazada (Host=%r, Origin=%r).",
                       self.headers.get("Host"), self.headers.get("Origin"))
        self.close_connection = True
        self._respond(403, {"error": "solo se aceptan programas de este equipo"})
        return False

    # ── POST ──────────────────────────────────────────────────────────────────
    def do_POST(self) -> None:
        if not self._permitido():
            return
        if self.path not in ("/command", "/aviso"):
            self._respond(404, {"error": "endpoint no encontrado"})
            return

        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if not 0 < length <= _MAX_BODY:
            self._respond(400, {"error": "body vacío o demasiado grande"})
            return

        try:
            body = self.rfile.read(length)
            data = json.loads(body)
        except Exception as ex:
            self._respond(400, {"error": f"JSON inválido: {ex}"})
            return

        text = data.get("text") if isinstance(data, dict) else None
        text = text.strip() if isinstance(text, str) else ""
        if not text:
            self._respond(400, {"error": "campo 'text' vacío o ausente"})
            return

        kernel = _Handler.kernel
        if kernel is None:
            self._respond(503, {"error": "kernel no disponible"})
            return

        if self.path == "/aviso":
            activo = kernel.monitor.activo
            if activo:
                kernel.monitor.avisar(text[:_MAX_AVISO])
            self._respond(200, {"ok": activo, "text": text})
            return

        try:
            handled = kernel.handle_text(text)
            self._respond(200, {"ok": True, "handled": handled, "text": text})
            logger.info("Webhook: comando ejecutado → '%s' (handled=%s)", text, handled)
        except Exception as ex:
            logger.error("Webhook: error al ejecutar '%s': %s", text, ex)
            self._respond(500, {"error": str(ex)})

    # ── GET ───────────────────────────────────────────────────────────────────
    def do_GET(self) -> None:
        if not self._permitido():
            return
        if self.path == "/status":
            kernel = _Handler.kernel
            if kernel is None:
                self._respond(503, {"error": "kernel no disponible"})
                return
            self._respond(200, {
                "active": kernel.active(),
                "version": _LIA_VERSION,
            })
        else:
            self._respond(404, {"error": "endpoint no encontrado"})

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _respond(self, code: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        # Redirigir logs de acceso al logger estándar de Lia (no stdout).
        logger.debug(fmt, *args)


class WebhookServer:
    def __init__(self, kernel, port: int = 7845) -> None:
        _Handler.kernel = kernel
        self._port = port
        try:
            self._server = HTTPServer(("127.0.0.1", port), _Handler)
        except OSError as ex:
            logger.warning("Webhook: no se pudo abrir puerto %d: %s", port, ex)
            self._server = None

    def start(self) -> None:
        if self._server is None:
            return
        t = threading.Thread(
            target=self._server.serve_forever,
            daemon=True,
            name="LiaWebhook",
        )
        t.start()
        logger.info("Webhook escuchando en http://127.0.0.1:%d", self._port)
        print(f"   [Webhook] Escuchando en http://127.0.0.1:{self._port}")
        print(f"   [Webhook] POST /command  {{\"text\": \"tu comando\"}}  →  ejecuta en Lia")
        print(f"   [Webhook] POST /aviso    {{\"text\": \"tu aviso\"}}    →  Lia lo dice")
        print(f"   [Webhook] GET  /status   →  estado del kernel")

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
