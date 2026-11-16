#!/usr/bin/env python3
"""
descargar_voz.py — Descarga la voz offline (Piper) que Lia usa cuando Edge TTS
no está disponible (sin internet, o Microsoft cambia su protocolo).

Voz: es_MX-claude-high — femenina, español de México, calidad alta.
Licencia: Apache-2.0. Fuente: https://huggingface.co/rhasspy/piper-voices
Destino: assets/voices/  (≈63 MB, ignorado por git)

Requiere además:  pip install piper-tts

Uso:  python scripts/descargar_voz.py [nombre_voz]
      (por defecto es_MX-claude-high; alternativa femenina: es_AR-daniela-high)
"""

import os
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DESTINO = os.path.join(ROOT, "assets", "voices")
BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


def _ruta_hf(nombre: str) -> str:
    # "es_MX-claude-high" -> "es/es_MX/claude/high/es_MX-claude-high"
    locale, hablante, calidad = nombre.split("-")
    idioma = locale.split("_")[0]
    return f"{idioma}/{locale}/{hablante}/{calidad}/{nombre}"


def _descargar(url: str, destino: str) -> None:
    tmp = destino + ".part"

    def _progreso(bloques, tam_bloque, total):
        if total > 0:
            pct = min(100, bloques * tam_bloque * 100 // total)
            print(f"\r  {os.path.basename(destino)}: {pct:3d}%", end="", flush=True)

    urllib.request.urlretrieve(url, tmp, _progreso)
    os.replace(tmp, destino)
    print()


def main() -> int:
    nombre = sys.argv[1] if len(sys.argv) > 1 else "es_MX-claude-high"
    os.makedirs(DESTINO, exist_ok=True)
    ruta = _ruta_hf(nombre)
    for ext in (".onnx.json", ".onnx"):
        destino = os.path.join(DESTINO, nombre + ext)
        if os.path.isfile(destino) and os.path.getsize(destino) > 0:
            print(f"  {os.path.basename(destino)}: ya existe, se omite.")
            continue
        try:
            _descargar(f"{BASE_URL}/{ruta}{ext}", destino)
        except Exception as ex:
            print(f"\nError descargando {nombre}{ext}: {ex}")
            return 1
    print(f"Voz '{nombre}' lista en {DESTINO}")
    if nombre != "es_MX-claude-high":
        print(f'Para usarla, pon "tts_voz_piper": "{nombre}" en data/lia_config.json')
    return 0


if __name__ == "__main__":
    sys.exit(main())
