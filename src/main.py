# main.py — Punto de entrada de Lia (sin interfaz gráfica).
#
# Arranca el LiaKernel (EventBus + IntentRouter + CommandRegistry + Skills/
# Plugins auto-descubiertos) y un icono ligero en la bandeja de Windows
# (pystray) para Pausar / Silenciar / Iniciar con Windows / Reiniciar / Salir.
#
# La GUI PySide6 + React se eliminó (decisión del usuario, 2026-11): Lia se
# controla por voz; el icono solo da presencia y una salida sin voz.
import logging
import os
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

# Fuerza UTF-8 en la consola. Varios módulos imprimen emojis/acentos; en una
# consola cp1252 (Windows) eso provocaba UnicodeEncodeError. Con pythonw.exe
# stdout/stderr son None → se ignora con seguridad.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

# Añade src/ al path para que "from mod_X import ..." y "from core..." funcionen
# tanto en desarrollo como al arrancar desde el launcher de inicio de Windows.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from paths import DATA_DIR  # noqa: E402

logger = logging.getLogger("lia.main")

# Mutex con nombre: impide dos Lias a la vez (p.ej. la del inicio de Windows y
# otra lanzada a mano), que se pelearían por el micrófono y hablarían doble.
_MUTEX_NOMBRE = "Local\\LiaAsistenteVirtual"
_ERROR_ALREADY_EXISTS = 183

# La Lia nueva de "Reiniciar" recibe este argumento: espera a que la anterior
# suelte el mutex (y con él el micrófono y el puerto) en vez de cerrarse.
_ARG_REINICIO = "--reinicio"
_ESPERA_REINICIO_S = 20.0


def setup_logging():
    """Consola (si existe) + archivo rotatorio en data/lia.log."""
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S")

    if sys.stderr is not None:  # con pythonw.exe no hay consola
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        root.addHandler(console)

    try:
        fh = RotatingFileHandler(os.path.join(DATA_DIR, "lia.log"),
                                 maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except Exception as ex:
        logging.getLogger("lia").warning("No se pudo crear el log de archivo: %s", ex)


def _adquirir_instancia_unica(esperar_s: float = 0.0):
    """Handle del mutex, o None si tras `esperar_s` sigue habiendo otra Lia."""
    if sys.platform != "win32":
        return True
    import ctypes
    kernel32 = ctypes.windll.kernel32
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    fin = time.monotonic() + esperar_s
    while True:
        handle = kernel32.CreateMutexW(None, False, _MUTEX_NOMBRE)
        if kernel32.GetLastError() != _ERROR_ALREADY_EXISTS:
            return handle  # se mantiene vivo mientras corre el proceso
        kernel32.CloseHandle(handle)  # si no, el mutex nunca quedaría libre
        if time.monotonic() >= fin:
            return None
        time.sleep(0.2)


def _abrir_otra_lia() -> None:
    """Lanza una Lia nueva, independiente de este proceso."""
    ruta = os.path.abspath(sys.argv[0])
    flags = 0
    if sys.platform == "win32" and sys.stderr is None:  # pythonw: sin consola
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, ruta, _ARG_REINICIO],
                     cwd=os.getcwd(), creationflags=flags)


def _esperar_fin_de_voz(lia, limite: float = 6.0) -> None:
    """Deja terminar la última frase ("Apagando…") antes de salir."""
    voz = getattr(lia, "voz", None)
    if voz is None:
        return
    fin = time.monotonic() + limite
    time.sleep(0.3)  # margen para que la frase entre a la cola
    while time.monotonic() < fin and voz.ocupado:
        time.sleep(0.1)
    try:
        voz.detener()
    except Exception:
        pass


def main():
    setup_logging()

    mutex = _adquirir_instancia_unica(
        _ESPERA_REINICIO_S if _ARG_REINICIO in sys.argv else 0.0)
    if mutex is None:
        logger.info("Lia ya está corriendo; esta instancia se cierra.")
        return

    from core.kernel import LiaKernel
    from services import startup

    # Si el inicio automático venía de una versión anterior, actualizarlo.
    startup.migrar_si_hace_falta()

    logger.info("Iniciando Lia (kernel + skills)...")
    try:
        lia = LiaKernel()
    except Exception:
        logger.exception("No se pudo iniciar Lia")
        raise

    tray = None
    try:
        from tray import LiaTray
        tray = LiaTray(lia)
        tray.run_detached()
    except Exception as ex:
        logger.warning("Icono de bandeja no disponible (%s). Lia sigue solo por voz.", ex)

    logger.info("Lia corriendo. Di 'Lia, ayuda' para ver los comandos.")
    try:
        lia.run()  # bloquea hasta "apágate", "Salir" en el icono o Ctrl+C
    finally:
        _esperar_fin_de_voz(lia)
        if tray is not None:
            tray.stop()
        logger.info("Lia detenida.")

    if lia.reiniciar_al_salir:
        logger.info("Reiniciando Lia...")
        _abrir_otra_lia()
        logging.shutdown()
        # Salida inmediata: un hilo rezagado retendría el mutex y la nueva Lia
        # se cansaría de esperar. Todo lo persistente ya está en disco.
        os._exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Con pythonw no hay consola: el traceback queda en data/startup_error.log.
        import traceback
        with open(os.path.join(DATA_DIR, "startup_error.log"), "a", encoding="utf-8") as f:
            f.write(f"Error al iniciar Lia:\n{traceback.format_exc()}\n\n")
        sys.exit(1)
