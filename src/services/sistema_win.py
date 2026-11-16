#!/usr/bin/env python3
"""
sistema_win.py — Controles de Windows: volumen/silencio exactos, brillo,
captura de pantalla, papelera, batería y "no molestar".

Cada función degrada con elegancia: devuelve None/False si el equipo no lo
soporta (p.ej. PC de escritorio sin batería, monitor sin DDC/CI) y el skill
lo explica en vez de fallar.

Dependencias opcionales: pycaw (volumen exacto), monitorcontrol (brillo de
monitores externos por DDC/CI), Pillow (captura), psutil (batería).
"""

from __future__ import annotations

import ctypes
import datetime
import logging
import os
import subprocess

logger = logging.getLogger("lia.sistema_win")

_VK_VOLUME_MUTE, _VK_VOLUME_DOWN, _VK_VOLUME_UP = 0xAD, 0xAE, 0xAF
_KEYEVENTF_KEYUP = 0x0002


def _tecla(vk: int, veces: int = 1) -> None:
    user32 = ctypes.windll.user32
    for _ in range(veces):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, _KEYEVENTF_KEYUP, 0)


# ── Volumen del sistema ──────────────────────────────────────────────────────
def _endpoint():
    try:
        from pycaw.pycaw import AudioUtilities
        return AudioUtilities.GetSpeakers().EndpointVolume
    except Exception as ex:
        logger.debug("pycaw no disponible: %s", ex)
        return None


def volumen_actual() -> int | None:
    ep = _endpoint()
    return round(ep.GetMasterVolumeLevelScalar() * 100) if ep else None


def fijar_volumen(pct: int) -> int:
    """Fija el volumen del sistema (0-100). Devuelve el valor aplicado."""
    pct = max(0, min(100, int(pct)))
    ep = _endpoint()
    if ep:
        ep.SetMute(0, None)
        ep.SetMasterVolumeLevelScalar(pct / 100, None)
    else:  # sin pycaw: teclas multimedia (cada pulsación = 2 %)
        _tecla(_VK_VOLUME_DOWN, 50)
        _tecla(_VK_VOLUME_UP, round(pct / 2))
    return pct


def cambiar_volumen(delta: int) -> int | None:
    """Sube/baja el volumen `delta` puntos. Devuelve el nuevo nivel (si se sabe)."""
    actual = volumen_actual()
    if actual is None:
        _tecla(_VK_VOLUME_UP if delta > 0 else _VK_VOLUME_DOWN, abs(delta) // 2)
        return None
    return fijar_volumen(actual + delta)


def silenciado() -> bool | None:
    ep = _endpoint()
    return bool(ep.GetMute()) if ep else None


def silenciar(activar: bool) -> bool:
    """Silencia (True) o reactiva (False) el sonido. Devuelve False si no se pudo saber/aplicar."""
    ep = _endpoint()
    if ep:
        ep.SetMute(1 if activar else 0, None)
        return True
    _tecla(_VK_VOLUME_MUTE)  # sin pycaw solo se puede alternar
    return False


# ── Brillo ───────────────────────────────────────────────────────────────────
def _monitores_ddc():
    try:
        from monitorcontrol import get_monitors
    except Exception:
        return []
    utiles = []
    for m in get_monitors():
        try:
            with m:
                m.get_luminance()
            utiles.append(m)
        except Exception:
            continue  # monitor sin DDC/CI
    return utiles


def brillo_actual() -> int | None:
    for m in _monitores_ddc():
        with m:
            return int(m.get_luminance())
    try:  # portátiles: WMI
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness"],
            capture_output=True, text=True, timeout=8)
        return int(out.stdout.strip().splitlines()[0]) if out.stdout.strip() else None
    except Exception:
        return None


def fijar_brillo(pct: int) -> bool:
    """Brillo 0-100 en todos los monitores que lo permitan. False si ninguno."""
    pct = max(0, min(100, int(pct)))
    hecho = False
    for m in _monitores_ddc():
        try:
            with m:
                m.set_luminance(pct)
            hecho = True
        except Exception as ex:
            logger.debug("No se pudo fijar brillo: %s", ex)
    if hecho:
        return True
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods)"
             f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1;Brightness={pct}}}"],
            capture_output=True, text=True, timeout=8)
        return r.returncode == 0 and not r.stderr.strip()
    except Exception:
        return False


# ── Captura de pantalla ──────────────────────────────────────────────────────
def carpeta_capturas() -> str:
    ruta = os.path.join(os.path.expanduser("~"), "Pictures", "Screenshots")
    os.makedirs(ruta, exist_ok=True)
    return ruta


def captura() -> str | None:
    """Guarda una captura de TODAS las pantallas. Devuelve la ruta del PNG."""
    try:
        from PIL import ImageGrab
        img = ImageGrab.grab(all_screens=True)
        nombre = datetime.datetime.now().strftime("Captura_%Y-%m-%d_%H-%M-%S.png")
        ruta = os.path.join(carpeta_capturas(), nombre)
        img.save(ruta)
        return ruta
    except Exception as ex:
        logger.error("No se pudo tomar la captura: %s", ex)
        return None


def recorte() -> bool:
    """Abre la herramienta de recorte de Windows (Win+Shift+S)."""
    try:
        os.startfile("ms-screenclip:")
        return True
    except Exception:
        return False


# ── Papelera ─────────────────────────────────────────────────────────────────
class _SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("i64Size", ctypes.c_longlong),
                ("i64NumItems", ctypes.c_longlong)]


def papelera_info() -> tuple[int, int] | None:
    """(número de elementos, bytes) en la Papelera de reciclaje."""
    info = _SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
        return None
    return int(info.i64NumItems), int(info.i64Size)


def vaciar_papelera() -> bool:
    # SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND (Lia ya confirmó por voz)
    res = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)
    return res in (0, -2147418113)  # S_OK, o E_UNEXPECTED si ya estaba vacía


# ── Batería ──────────────────────────────────────────────────────────────────
def bateria():
    """psutil battery (percent, power_plugged, secsleft) o None si no hay batería."""
    try:
        import psutil
        return psutil.sensors_battery()
    except Exception:
        return None


# ── No molestar ──────────────────────────────────────────────────────────────
_CLAVE_NOTIF = r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings"
_VALOR_NOTIF = "NOC_GLOBAL_SETTING_TOASTS_ENABLED"


def no_molestar(activar: bool) -> bool:
    """
    Activa/desactiva 'No molestar' de Windows (el mismo valor que escribe el
    interruptor de Configuración > Notificaciones). True si quedó aplicado.
    """
    import winreg
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _CLAVE_NOTIF) as k:
            winreg.SetValueEx(k, _VALOR_NOTIF, 0, winreg.REG_DWORD, 0 if activar else 1)
        return no_molestar_activo() == activar
    except Exception as ex:
        logger.error("No se pudo cambiar 'No molestar': %s", ex)
        return False


def no_molestar_activo() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _CLAVE_NOTIF) as k:
            return winreg.QueryValueEx(k, _VALOR_NOTIF)[0] == 0
    except OSError:
        return False
