#!/usr/bin/env python3
"""
tray.py — Icono ligero de Lia en la bandeja de Windows (reemplaza la GUI).

Menú: estado · Pausar/Reanudar · Silenciar voz · Ver comandos ·
      Iniciar con Windows (casilla) · Reiniciar · Salir.

Usa pystray (~10 MB de RAM) en lugar de PySide6 + QWebEngine (~200 MB).
Se entera del estado por el EventBus (Event.STATUS), igual que antes la GUI:
el kernel no sabe que el icono existe.
"""

from __future__ import annotations

import logging
import os
import threading

from core.event_bus import Event
from paths import ASSETS_DIR, DATA_DIR
from services import startup

logger = logging.getLogger("lia.tray")

_LOGO_DIR = os.path.join(ASSETS_DIR, "logo")


def _cargar_icono(nombre: str):
    """Logo de Lia (assets/logo). Los .svg de esa carpeta son los originales."""
    from PIL import Image

    with Image.open(os.path.join(_LOGO_DIR, nombre)) as ico:
        return ico.convert("RGBA")


class LiaTray:
    def __init__(self, kernel):
        import pystray

        self._kernel = kernel
        self._pystray = pystray
        self._estado = "activa"
        self._iconos = {
            "activa": _cargar_icono("lia.ico"),
            "pausada": _cargar_icono("lia_pausada.ico"),
        }
        Item, Menu = pystray.MenuItem, pystray.Menu
        menu = Menu(
            Item(lambda _: f"Lia — {self._estado}", None, enabled=False),
            Menu.SEPARATOR,
            Item(lambda _: "Reanudar" if self._estado == "pausada" else "Pausar",
                 self._toggle_pausa, default=True),
            Item("Silenciar voz", self._toggle_silencio,
                 checked=lambda _: self._silenciosa()),
            Item("Ver comandos", self._ver_comandos),
            Item("Iniciar con Windows", self._toggle_inicio,
                 checked=lambda _: startup.esta_activo()),
            Menu.SEPARATOR,
            Item("Reiniciar", self._reiniciar),
            Item("Salir", self._salir),
        )
        self._icon = pystray.Icon("Lia", self._iconos["activa"], "Lia — activa", menu)
        kernel.bus.subscribe(Event.STATUS, self._on_status)

    # ── Estado ─────────────────────────────────────────────────────────────
    def _on_status(self, estado):
        self._estado = str(estado or "activa")
        try:
            self._icon.icon = self._iconos.get(self._estado, self._iconos["activa"])
            self._icon.title = f"Lia — {self._estado}"
            self._icon.update_menu()
        except Exception as ex:
            logger.debug("No se pudo actualizar el icono: %s", ex)

    def _silenciosa(self) -> bool:
        voz = getattr(self._kernel, "voz", None)
        return bool(voz is not None and voz.silencioso)

    # ── Acciones del menú ──────────────────────────────────────────────────
    def _toggle_pausa(self, *_):
        if self._kernel.active():
            self._kernel.pause()
        else:
            self._kernel.resume()

    def _toggle_silencio(self, *_):
        voz = getattr(self._kernel, "voz", None)
        if voz is not None:
            voz.set_silencioso(not voz.silencioso)
            self._icon.update_menu()

    def _ver_comandos(self, *_):
        ruta = os.path.join(DATA_DIR, "lia_comandos.txt")
        try:
            os.startfile(ruta)
        except Exception as ex:
            logger.warning("No se pudo abrir %s: %s", ruta, ex)

    def _toggle_inicio(self, *_):
        startup.alternar()
        self._icon.update_menu()

    def _reiniciar(self, *_):
        self._kernel.request_restart()

    def _salir(self, *_):
        self._kernel.request_shutdown()

    # ── Ciclo de vida ──────────────────────────────────────────────────────
    def run(self) -> None:
        """Bloquea hasta stop(). Llamar desde el hilo principal."""
        self._icon.run()

    def run_detached(self) -> threading.Thread:
        t = threading.Thread(target=self.run, daemon=True, name="LiaTray")
        t.start()
        return t

    def stop(self) -> None:
        try:
            self._icon.stop()
        except Exception:
            pass
