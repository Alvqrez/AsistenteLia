#!/usr/bin/env python3

import os
import json
import tempfile
import threading


# Valores por defecto razonables
_DEFAULTS: dict = {
    # Rutas de archivos de usuario
    "pendientes_path": os.path.join(
        os.path.expanduser("~"), "Documents", "Notas", "Pendientes.md"
    ),
    "notas_dir": os.path.join(
        os.path.expanduser("~"), "Documents", "Notas"
    ),
    # Carpeta donde viven tus proyectos ("abre proyecto X"). Más carpetas:
    # "proyectos_dirs": ["D:/Trabajo", ...]
    "proyectos_dir": os.path.join(
        os.path.expanduser("~"), "Documents", "Proyectos"
    ),

    # TTS
    "tts_rate": 175,          # palabras por minuto
    "tts_mode": "normal",     # "normal" (personalidad completa) | "minimal" (respuestas cortas)
    "tts_motor": "edge",      # "edge" (online) | "piper" (offline, sin internet)
    "tts_voz_edge": "es-MX-DaliaNeural",   # ver mod_voz.VOCES
    "tts_voz_piper": "es_MX-claude-high",   # archivo en assets/voices/

    # Detección de aplausos
    "clap_threshold_multiplier": 3.0,   # noise_floor * este valor
    "clap_window": 2.5,                 # segundos de ventana
    "sequence_gap": 0.90,               # silencio para cerrar secuencia

    # Comportamiento
    "monitor_activo": True,             # avisos: descarga terminada, disco casi lleno
    "monitor_disco_gb": 15,             # avisa con menos GB libres que esto
    "briefing_automatico": False,       # True: hora/clima/pendientes al arrancar (1 vez/día)
    "idioma_reconocimiento": "es-MX",
    "pendientes_limite": 5,             # máximo de pendientes que lee Lia
    "pomodoro_minutos": 25,             # duración por defecto del pomodoro
}


class ConfigManager:
    """
    Gestor de configuración para Lia.
    Lee/escribe lia_config.json. Si no existe, lo crea con valores por defecto.
    """

    def __init__(self, root_dir: str, data_dir: str | None = None):
        _data_dir = data_dir or os.path.join(root_dir, "data")
        os.makedirs(_data_dir, exist_ok=True)
        self._config_path = os.path.join(_data_dir, "lia_config.json")
        self._config      = dict(_DEFAULTS)
        # set() lo llaman varios hilos (scheduler, briefing, handlers de voz y de
        # la GUI). El RLock evita lecturas/escrituras intercaladas del dict y
        # actualizaciones perdidas al persistir. Reentrante porque set() lee.
        self._lock        = threading.RLock()
        self._cargar()

    # ════════════════════════════════════════════════════════
    #  LECTURA Y ESCRITURA
    # ════════════════════════════════════════════════════════

    def _cargar(self):
        """Carga la configuración del archivo. Crea el archivo si no existe."""
        if os.path.exists(self._config_path):
            try:
                with open(self._config_path, "r", encoding="utf-8") as f:
                    guardado = json.load(f)
                # Expandir variables de entorno en valores de ruta (%USERPROFILE%, ~, etc.)
                # para que el config sea portable entre máquinas.
                for k, v in guardado.items():
                    if isinstance(v, str) and (os.sep in v or "/" in v or "%" in v or "~" in v):
                        guardado[k] = os.path.expandvars(os.path.expanduser(v))
                self._config.update(guardado)
            except Exception as e:
                print(f"⚠️  No se pudo leer config: {e}. Usando valores por defecto.")
        else:
            # Primera vez: guardar config con defaults
            self._guardar()
            print(f"✅ Archivo de configuración creado en:\n   {self._config_path}")

    def _guardar(self):
        """Persiste la configuración actual en el archivo JSON (escritura atómica)."""
        dir_ = os.path.dirname(self._config_path)
        try:
            fd, tmp = tempfile.mkstemp(dir=dir_, suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(self._config, f, indent=2, ensure_ascii=False)
                os.replace(tmp, self._config_path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except Exception as e:
            print(f"❌ No se pudo guardar config: {e}")

    def get(self, clave: str, default=None):
        """Retorna el valor de una clave de configuración."""
        with self._lock:
            return self._config.get(clave, default if default is not None
                                    else _DEFAULTS.get(clave))

    def set(self, clave: str, valor):
        """Actualiza una clave y persiste el cambio."""
        with self._lock:
            self._config[clave] = valor
            self._guardar()
        print(f"⚙️  Config: {clave} = {valor}")

    def mostrar_todas(self):
        """Imprime toda la configuración en consola."""
        with self._lock:
            items = list(self._config.items())
        print("\n⚙️  CONFIGURACIÓN ACTUAL DE LIA")
        print("=" * 50)
        for k, v in items:
            print(f"  {k:<35} : {v}")
        print("=" * 50)

    # ════════════════════════════════════════════════════════
    #  ASISTENTE DE CONFIGURACIÓN POR VOZ
    # ════════════════════════════════════════════════════════

    def asistente_configuracion(self, lia):
        """
        Lia guía al usuario a través de la configuración básica.
        Se activa con: 'Lia, configurar'
        """
        self.mostrar_todas()
        lia.hablar(
            "Te mostraré la configuración en pantalla. "
            "Puedes editar el archivo lia_config.json directamente "
            "para cambiar rutas, velocidad de voz y otras opciones."
        )

        # Verificar si el archivo de pendientes existe y avisar
        pendientes = self.get("pendientes_path")
        if not os.path.exists(pendientes):
            lia.hablar(
                f"No encontré tu archivo de pendientes. "
                f"Crearé uno vacío en la ruta configurada."
            )
            print(f"\n⚠️  Pendientes no encontrado en:\n   {pendientes}")
            print("   Edita 'pendientes_path' en lia_config.json si tu ruta es diferente.\n")
            # Crear carpeta y archivo si no existen
            try:
                os.makedirs(os.path.dirname(pendientes), exist_ok=True)
                if not os.path.exists(pendientes):
                    with open(pendientes, "w", encoding="utf-8") as f:
                        f.write("# Pendientes\n\n- [ ] Ejemplo de tarea\n")
                    lia.hablar("Creé un archivo de ejemplo. Puedes agregar tus tareas ahí.")
            except Exception as e:
                print(f"❌ No pude crear el archivo: {e}")
        else:
            lia.hablar("Tu archivo de pendientes está disponible.")

        lia.hablar(
            "Para cambiar cualquier ajuste, edita lia_config.json "
            "en la carpeta raíz del proyecto."
        )
        lia.registrar_actividad("Abrió configuración")