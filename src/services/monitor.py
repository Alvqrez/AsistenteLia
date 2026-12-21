#!/usr/bin/env python3
"""
monitor.py — Lia avisa sola, sin que le pregunten.

    • Descarga terminada: mira los NOMBRES de la carpeta Descargas, no abre nada.
    • Disco casi lleno: menos de `monitor_disco_gb` libres, una vez al día.
    • "avísame cuando termine": espera a que acabe un programa concreto.
    • Avisos externos: POST /aviso del webhook (scripts, builds).

Todo pasa por `avisar()`, que decide CUÁNDO hablar: con Lia en pausa, en modo
enfoque, con No molestar o a media pregunta, el aviso se guarda y se dice
después (decisión del usuario, 2026-12).

Config: "monitor_activo" (True), "monitor_disco_gb" (15).
"apaga los avisos" apaga lo automático; "avísame cuando termine" funciona
igualmente, porque se pide a propósito.
"""

from __future__ import annotations

import datetime
import logging
import os
import re
import shutil
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

logger = logging.getLogger("lia.monitor")

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

_POLL_S = 3.0
_DISCO_CADA_S = 300.0
_MAX_GUARDADOS = 20
_MAX_LEIDOS = 5        # al ponerse al día no recita más de esto
_ATRASADO_S = 60.0     # un aviso más viejo se anuncia con "Mientras tanto"

# Nombres que usan los navegadores mientras el archivo aún se está bajando.
_TEMPORALES = (".crdownload", ".part", ".partial", ".tmp", ".download", ".opdownload")
_IGNORADOS = frozenset({"desktop.ini", "thumbs.db"})

_TERMINALES = frozenset({"cmd.exe", "powershell.exe", "pwsh.exe", "bash.exe", "sh.exe",
                         "zsh.exe", "nu.exe"})
# Lo que cuelga de una terminal sin ser el trabajo del usuario.
_NO_ES_TRABAJO = _TERMINALES | {"conhost.exe", "openconsole.exe", "code.exe", "explorer.exe"}
_INTERPRETES = frozenset({"python", "pythonw", "py", "node", "java", "ruby", "php", "dart"})


def carpeta_descargas() -> str:
    """La carpeta Descargas real (el usuario pudo moverla a otro disco)."""
    try:
        import winreg
        clave = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, clave) as k:
            ruta = winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0]
            return os.path.expandvars(ruta)
    except (ImportError, OSError):
        return os.path.join(os.path.expanduser("~"), "Downloads")


def nombre_hablado(archivo: str) -> str:
    """'mi_tarea-final (1).pdf' → 'mi tarea final'."""
    base = os.path.splitext(archivo)[0]
    base = re.sub(r"\s*\(\d+\)$", "", base)
    base = re.sub(r"[_\-+\s]+", " ", base).strip() or archivo
    return base if len(base) <= 60 else base[:60].rsplit(" ", 1)[0]


class VigiaDescargas:
    """Detecta qué archivos acaban de terminar de bajar entre dos revisiones."""

    def __init__(self, carpeta: str) -> None:
        self.carpeta = carpeta
        self._listos: Optional[dict[str, int]] = None  # nombre → id de archivo
        self._creciendo: dict[str, int] = {}           # nombre → tamaño anterior

    def reiniciar(self) -> None:
        """Lo que haya ahora se da por visto (al encender los avisos)."""
        self._listos = None
        self._creciendo = {}

    def _leer(self) -> dict[str, os.stat_result]:
        archivos = {}
        with os.scandir(self.carpeta) as it:
            for e in it:
                try:
                    if e.is_file() and e.name.lower() not in _IGNORADOS \
                            and not e.name.startswith(("~$", ".")):
                        archivos[e.name] = os.stat(e.path)  # DirEntry.stat no da st_ino
                except OSError:
                    continue  # desapareció a media lectura
        return archivos

    def revisar(self) -> list[str]:
        try:
            archivos = self._leer()
        except OSError as ex:
            logger.debug("No se pudo leer Descargas: %s", ex)
            return []
        completos = {n: st for n, st in archivos.items()
                     if not n.lower().endswith(_TEMPORALES)}
        if self._listos is None:
            # Lo que ya estaba no se anuncia, salvo lo que sigue bajando.
            self._listos = {n: st.st_ino for n, st in completos.items()
                            if not self._bajando(n, archivos)}
            return []

        ids_vistos = set(self._listos.values())
        nuevos, creciendo = [], {}
        listos = {n: st.st_ino for n, st in completos.items() if n in self._listos}
        for n, st in completos.items():
            if n in listos:
                continue
            if st.st_ino in ids_vistos:      # el usuario solo le cambió el nombre
                listos[n] = st.st_ino
            elif (st.st_size and self._creciendo.get(n) == st.st_size
                  and not self._bajando(n, archivos)):
                listos[n] = st.st_ino        # mismo tamaño dos veces: terminó
                nuevos.append(n)
            else:
                creciendo[n] = st.st_size
        self._listos, self._creciendo = listos, creciendo
        return nuevos

    @staticmethod
    def _bajando(nombre: str, archivos: dict) -> bool:
        """Firefox reserva 'x.zip' vacío mientras baja 'x.<algo>.zip.part'."""
        if not archivos[nombre].st_size:
            return True
        raiz, ext = os.path.splitext(nombre)
        return any(a.startswith(raiz) and a.endswith(ext + ".part") for a in archivos)


@dataclass
class Trabajo:
    nombre: str
    proceso: object
    desde: float
    cancelado: bool = False


def _ajenos_a_lia(procesos: dict) -> set[int]:
    """PIDs de Lia, de quien la lanzó y de lo que ella lanzó: no se vigilan."""
    propio = os.getpid()
    excluidos = {propio}
    pid = propio
    while pid in procesos and procesos[pid]["ppid"] not in excluidos:
        pid = procesos[pid]["ppid"]
        excluidos.add(pid)
    hijos = {propio}
    while hijos:
        hijos = {p for p, i in procesos.items() if i["ppid"] in hijos} - excluidos
        excluidos |= hijos
    return excluidos


def elegir_proceso(procesos: dict, que: str = "", excluidos=frozenset()) -> Optional[int]:
    """
    PID que el usuario quiere vigilar, o None.

    Sin nombre: el programa más reciente lanzado desde una terminal. Con nombre
    ("flutter"): el más reciente que se llame así, subiendo hasta el primero de
    su cadena (python.exe de un entorno virtual lanza otro python.exe).
    `procesos`: {pid: {"ppid", "name", "create_time"}}.
    """
    que = que.lower().replace(" ", "")

    def nombre(pid):
        return (procesos.get(pid, {}).get("name") or "").lower()

    if que:
        candidatos = [p for p in procesos if p not in excluidos and que in nombre(p)
                      and que not in nombre(procesos[p]["ppid"])]
    else:
        candidatos = [p for p in procesos if p not in excluidos
                      and nombre(p) and nombre(p) not in _NO_ES_TRABAJO
                      and nombre(procesos[p]["ppid"]) in _TERMINALES]
    return max(candidatos, key=lambda p: procesos[p]["create_time"] or 0, default=None)


def _duracion(segundos: float) -> str:
    minutos = round(segundos / 60)
    if minutos < 1:
        return "menos de un minuto"
    if minutos < 60:
        return f"{minutos} minuto{'s' if minutos != 1 else ''}"
    horas, resto = divmod(minutos, 60)
    texto = f"{horas} hora{'s' if horas != 1 else ''}"
    return texto + (f" y {resto} minuto{'s' if resto != 1 else ''}" if resto else "")


class Monitor:
    def __init__(self, config, hablar: Callable[[str], None],
                 en_silencio: Callable[[], bool],
                 shutdown_flag: Optional[threading.Event] = None,
                 descargas: Optional[str] = None) -> None:
        self._config = config
        self._hablar = hablar
        self._en_silencio = en_silencio
        self._shutdown = shutdown_flag or threading.Event()
        self._descargas = VigiaDescargas(descargas or carpeta_descargas())
        self._lock = threading.Lock()
        self._guardados: list[tuple[float, str]] = []
        self._trabajos: list[Trabajo] = []
        self._proximo_disco = 0.0
        self._estaba_activo = False
        self._thread: Optional[threading.Thread] = None

    # ── Encendido ─────────────────────────────────────────────────────────
    @property
    def activo(self) -> bool:
        return bool(self._config.get("monitor_activo", True))

    def activar(self, valor: bool) -> None:
        self._config.set("monitor_activo", bool(valor))

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, daemon=True, name="LiaMonitor")
        self._thread.start()

    def _loop(self) -> None:
        while not self._shutdown.wait(_POLL_S):
            try:
                self.revisar()
            except Exception as ex:
                logger.error("Error en el monitor: %s", ex, exc_info=True)

    def revisar(self) -> None:
        activo = self.activo
        if activo:
            if not self._estaba_activo:
                self._descargas.reiniciar()
            self._revisar_descargas()
            self._revisar_disco()
        self._estaba_activo = activo
        self.entregar()

    # ── Avisos ────────────────────────────────────────────────────────────
    def avisar(self, texto: str) -> None:
        """Dice `texto` ya, o lo guarda si no es buen momento."""
        texto = texto.strip()
        if not texto:
            return
        with self._lock:
            if texto not in (t for _, t in self._guardados):
                self._guardados.append((time.monotonic(), texto))
                del self._guardados[:-_MAX_GUARDADOS]
        self.entregar()

    def entregar(self, forzar: bool = False) -> bool:
        """Dice lo guardado. `forzar`: el usuario lo pidió. True si dijo algo."""
        if not self._guardados or (not forzar and self._en_silencio()):
            return False
        with self._lock:
            avisos, self._guardados = self._guardados, []
        if not avisos:
            return False
        textos = [t for _, t in avisos[:_MAX_LEIDOS]]
        if len(avisos) > _MAX_LEIDOS:
            textos.append(f"Y {len(avisos) - _MAX_LEIDOS} avisos más.")
        if not forzar and time.monotonic() - avisos[0][0] > _ATRASADO_S:
            textos.insert(0, "Mientras tanto:")
        self._hablar(" ".join(textos))
        return True

    # ── Descargas y disco ─────────────────────────────────────────────────
    def _revisar_descargas(self) -> None:
        nuevos = [nombre_hablado(n) for n in self._descargas.revisar()]
        if len(nuevos) == 1:
            self.avisar(f"Terminó la descarga de {nuevos[0]}.")
        elif nuevos:
            detalle = f": {', '.join(nuevos)}" if len(nuevos) <= 3 else ""
            self.avisar(f"Terminaron {len(nuevos)} descargas{detalle}.")

    def _revisar_disco(self) -> None:
        ahora = time.monotonic()
        if ahora < self._proximo_disco:
            return
        self._proximo_disco = ahora + _DISCO_CADA_S
        hoy = datetime.date.today().isoformat()
        if self._config.get("monitor_disco_ultimo") == hoy:
            return
        unidad = os.environ.get("SystemDrive", "C:")
        libres = shutil.disk_usage(unidad + os.sep).free / 1024 ** 3
        if libres < float(self._config.get("monitor_disco_gb", 15)):
            self._config.set("monitor_disco_ultimo", hoy)
            self.avisar(f"Queda poco espacio: {libres:.0f} gigas libres en el disco "
                        f"{unidad.rstrip(':')}.")

    # ── "Avísame cuando termine" ──────────────────────────────────────────
    def vigilar(self, que: str = "") -> Optional[str]:
        """Empieza a esperar un programa. Devuelve su nombre, o None si no hay."""
        if psutil is None:
            return None
        procesos = {p.pid: p.info for p in
                    psutil.process_iter(["ppid", "name", "create_time"])}
        pid = elegir_proceso(procesos, que, _ajenos_a_lia(procesos))
        if pid is None:
            return None
        try:
            proceso = psutil.Process(pid)
            trabajo = Trabajo(self._nombre_de(proceso), proceso, proceso.create_time())
        except psutil.Error:
            return None  # terminó justo ahora
        with self._lock:
            if any(t.proceso == proceso for t in self._trabajos):
                return trabajo.nombre  # ya lo vigilaba
            self._trabajos.append(trabajo)
        threading.Thread(target=self._esperar, args=(trabajo,), daemon=True,
                         name="LiaEspera").start()
        return trabajo.nombre

    @staticmethod
    def _nombre_de(proceso) -> str:
        """'python.exe smoke_router.py' → 'python smoke router'."""
        base = os.path.splitext(proceso.name())[0].lower()
        if base in _INTERPRETES:
            try:
                for arg in proceso.cmdline()[1:]:
                    if arg.lower().endswith((".py", ".js", ".mjs", ".ts", ".jar", ".rb",
                                             ".php", ".dart")):
                        return f"{base} {nombre_hablado(os.path.basename(arg))}"
            except psutil.Error:
                pass
        return base

    def _esperar(self, trabajo: Trabajo) -> None:
        codigo = None
        try:
            # Sin timeout: mantiene abierto el proceso y así Windows todavía
            # puede decir con qué código terminó.
            codigo = trabajo.proceso.wait()
        except psutil.AccessDenied:
            while trabajo.proceso.is_running() and not self._shutdown.wait(2):
                pass
        except psutil.Error:
            pass
        with self._lock:
            if trabajo in self._trabajos:
                self._trabajos.remove(trabajo)
        if trabajo.cancelado or self._shutdown.is_set():
            return
        final = "con un error" if codigo else "sin errores" if codigo == 0 else ""
        self.avisar(f"Terminó {trabajo.nombre}{' ' + final if final else ''}, "
                    f"tras {_duracion(time.time() - trabajo.desde)}.")

    def vigilando(self) -> list[str]:
        with self._lock:
            return [t.nombre for t in self._trabajos]

    def dejar_de_vigilar(self) -> int:
        with self._lock:
            trabajos, self._trabajos = self._trabajos, []
            for t in trabajos:
                t.cancelado = True
        return len(trabajos)
