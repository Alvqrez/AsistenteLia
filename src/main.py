# main.py — Punto de entrada de Lia (sin interfaz gráfica).
#
# Arranca el LiaKernel (EventBus + IntentRouter + CommandRegistry + Skills/
# Plugins auto-descubiertos) y un icono ligero en la bandeja de Windows
# (pystray) para Pausar / Silenciar / Iniciar con Windows / Salir.
#
# La GUI PySide6 + React se eliminó (decisión del usuario, 2026-11): Lia se
# controla por voz; el icono solo da presencia y una salida sin voz.
import logging
import os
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


def _adquirir_instancia_unica():
    """Devuelve el handle del mutex, o None si ya hay otra Lia corriendo."""
    if sys.platform != "win32":
        return True
    import ctypes
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NOMBRE)
    if kernel32.GetLastError() == _ERROR_ALREADY_EXISTS:
        return None
    return handle  # se mantiene vivo mientras corre el proceso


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

    mutex = _adquirir_instancia_unica()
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


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Con pythonw no hay consola: el traceback queda en data/startup_error.log.
        import traceback
        with open(os.path.join(DATA_DIR, "startup_error.log"), "a", encoding="utf-8") as f:
            f.write(f"Error al iniciar Lia:\n{traceback.format_exc()}\n\n")
        sys.exit(1)
