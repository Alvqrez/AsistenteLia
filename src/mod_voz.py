#!/usr/bin/env python3
# mod_voz.py — Motor TTS de Lia: voces neuronales con streaming y respaldo offline.
#
# Motores, en orden de preferencia (configurable con "tts_motor"):
#   1. Edge TTS  (online)  — voz neural de Microsoft. Default:
#                            es-MX-DaliaNeural (acento mexicano, la más rápida
#                            en responder, ~0.5 s). Las "Multilingual" (Emma,
#                            Ava) se probaron y se descartaron: en uso real el
#                            usuario les nota acento inglés al hablar español.
#   2. Piper     (offline) — voz neural local, femenina mexicana
#                            (assets/voices/es_MX-claude-high.onnx).
#   3. pyttsx3 / SAPI5     — voz de Windows (robótica), último recurso.
#   4. PowerShell System.Speech — si incluso pyttsx3 falla.
#
# Si tts_motor = "piper", el orden de 1 y 2 se invierte (Lia nunca depende
# de internet para hablar).
#
# Requiere:  pip install edge-tts miniaudio sounddevice piper-tts
#            (pygame opcional: reproductor de respaldo)
# Voz offline: python scripts/descargar_voz.py
#
# STREAMING (latencia baja):
#   • Edge: los fragmentos MP3 se decodifican con miniaudio A MEDIDA QUE
#     LLEGAN de la red y se reproducen con sounddevice. Lia empieza a hablar
#     con el primer fragmento (~0.6–1.2 s) en vez de esperar el MP3 completo.
#   • Piper: se reproduce oración por oración mientras sintetiza el resto.
#   • La escritura al dispositivo se hace en bloques de ~85 ms comprobando una
#     bandera de parada entre bloques. NO se aborta el stream desde otro hilo:
#     abortar un write() bloqueado de PortAudio desde otro hilo provoca un
#     segfault (verificado). detener_inmediato() solo levanta la bandera.
#   • Si sounddevice no puede abrir la salida, el PCM se guarda en un WAV y se
#     reproduce con pygame / PowerShell (comportamiento anterior).
#
# Circuit breaker de Edge: tras un fallo (sin internet, 403 de Microsoft…)
# Edge se salta durante _EDGE_COOLDOWN segundos, así cada frase no paga el
# timeout de red antes de caer al respaldo.

import asyncio
import hashlib
import logging
import os
import platform
import queue
import tempfile
import threading
import time
import wave
from contextlib import aclosing

logger = logging.getLogger("lia.voz")

_SENTINEL = object()

# Cota de la cola TTS: con una cola ilimitada, una ráfaga de respuestas (p.ej.
# un modo que abre varias apps, o un bug que llama say() en bucle) podía
# acumular decenas de frases y dejar a Lia "hablando del pasado" durante
# segundos, además de crecer en memoria. 32 es holgado para uso normal.
_MAX_QUEUE = 32

# Segundos que Edge queda "en pausa" tras un fallo antes de reintentarlo.
_EDGE_COOLDOWN = 60.0
# Timeouts de Edge. Bajos a propósito: sin internet preferimos caer a Piper
# en ~3 s y no en los 10/60 s por defecto de edge-tts.
_EDGE_CONNECT_TIMEOUT = 3
_EDGE_RECEIVE_TIMEOUT = 10

# Formato PCM de salida de Edge tras decodificar (su MP3 es 24 kHz mono).
_EDGE_RATE = 24000
# Bloque de escritura al dispositivo: 2048 frames ≈ 85 ms a 24 kHz.
_BLOQUE_FRAMES = 2048

MOTORES = ("edge", "piper")

# ── Catálogo de voces Edge ───────────────────────────────────────────────────
VOCES = {
    "dalia":   "es-MX-DaliaNeural",             # default — mexicana, la más rápida (~0.5 s)
    "emma":    "en-US-EmmaMultilingualNeural",  # natural, pero con acento inglés
    "ava":     "en-US-AvaMultilingualNeural",   # muy expresiva; acento inglés y ~3 s de latencia
    "ximena":  "es-ES-XimenaNeural",            # española femenina
    "elvira":  "es-ES-ElviraNeural",            # española femenina
    "elena":   "es-AR-ElenaNeural",             # argentina femenina
    "jorge":   "es-MX-JorgeNeural",             # mexicano masculino
    "alvaro":  "es-ES-AlvaroNeural",            # español masculino
}
VOZ_EDGE_DEFAULT = VOCES["dalia"]

# ── Voz offline (Piper) ──────────────────────────────────────────────────────
# es_MX-claude-high: femenina, español de México, calidad "high", Apache-2.0.
# Fuente: https://huggingface.co/rhasspy/piper-voices (es/es_MX/claude/high)
_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPER_VOICES_DIR = os.path.join(_ROOT_DIR, "assets", "voices")
PIPER_VOZ_DEFAULT = "es_MX-claude-high"


def piper_model_path(nombre: str = PIPER_VOZ_DEFAULT) -> str:
    """Ruta del .onnx de una voz Piper (acepta nombre corto o ruta completa)."""
    if nombre.endswith(".onnx") or os.sep in nombre or "/" in nombre:
        return nombre
    return os.path.join(PIPER_VOICES_DIR, f"{nombre}.onnx")


def _check_module(nombre: str) -> bool:
    import importlib.util
    try:
        return importlib.util.find_spec(nombre) is not None
    except (ImportError, ValueError):
        return False


def _rate_a_escala(rate: str) -> float:
    """'+10%' → length_scale de Piper (menor = más rápido)."""
    try:
        pct = float(rate.strip().rstrip("%"))
    except (ValueError, AttributeError):
        return 1.0
    factor = 1.0 + pct / 100.0
    return 1.0 / factor if factor > 0.1 else 1.0


class _CacheVoz:
    """
    MP3 de Edge ya sintetizados para frases cortas, en disco (LRU por mtime).

    Lia repite mucho las mismas frases ("Abriendo Spotify.", "Listo.",
    "Aquí estoy, Leo."). Pedirlas a Edge cuesta ~550-750 ms hasta el primer
    sonido (medido); desde la caché suenan en el acto. Además siguen sonando
    con la voz de Dalia aunque no haya internet.
    """
    MAX_CARACTERES = 120   # frases largas casi nunca se repiten
    MAX_ARCHIVOS = 400     # ~15 KB c/u → ~6 MB como máximo

    def __init__(self, carpeta):
        self._dir = carpeta

    def ruta(self, texto, voz, rate, volumen):
        if isinstance(texto, _Privada):
            return None
        texto = (texto or "").strip()
        if not self._dir or not texto or len(texto) > self.MAX_CARACTERES:
            return None
        clave = hashlib.sha1(f"{voz}|{rate}|{volumen}|{texto}".encode("utf-8")).hexdigest()
        return os.path.join(self._dir, clave + ".mp3")

    def leer(self, ruta):
        if not ruta:
            return None
        try:
            with open(ruta, "rb") as f:
                datos = f.read()
            os.utime(ruta, None)  # recién usada → la última en podarse
        except OSError:
            return None
        return datos or None

    def guardar(self, ruta, datos):
        try:
            os.makedirs(self._dir, exist_ok=True)
            tmp = ruta + ".tmp"
            with open(tmp, "wb") as f:
                f.write(datos)
            os.replace(tmp, ruta)  # atómico: nunca queda un MP3 a medias
            self._podar()
        except OSError as ex:
            logger.debug("No se pudo guardar en la caché de voz: %s", ex)

    def borrar(self, ruta):
        if ruta:
            try:
                os.remove(ruta)
            except OSError:
                pass

    def _podar(self):
        archivos = [e for e in os.scandir(self._dir) if e.name.endswith(".mp3")]
        sobran = len(archivos) - self.MAX_ARCHIVOS
        if sobran <= 0:
            return
        archivos.sort(key=lambda e: e.stat().st_mtime)
        for e in archivos[:sobran]:
            try:
                os.remove(e.path)
            except OSError:
                pass


class _Privada(str):
    """Frase que no debe quedar guardada en la caché de voz (p.ej. portapapeles)."""


def _drenar_tareas(loop, timeout: float = 1.0) -> None:
    """Deja terminar las tareas de limpieza que edge-tts programa al cortar
    una frase (cierre de su sesión HTTP). Sin esto quedaban colgadas y al
    apagar salía "Event loop is closed" / "Unclosed client session"."""
    try:
        pendientes = [t for t in asyncio.all_tasks(loop) if not t.done()]
        if pendientes:
            loop.run_until_complete(asyncio.wait(pendientes, timeout=timeout))
    except Exception as ex:
        logger.debug("No se pudieron drenar tareas de edge-tts: %s", ex)


def _carpeta_cache_default():
    try:
        from paths import DATA_DIR
    except ImportError:
        return None
    return os.path.join(DATA_DIR, "tts_cache")


class _Interrumpido(Exception):
    """La frase se cortó a propósito (detener_inmediato)."""


class _FuenteMp3:
    """
    Fuente de bytes MP3 alimentada por la red y leída por el decodificador
    de miniaudio (que corre en otro hilo). read() bloquea solo si no hay NADA
    disponible; si hay algo, devuelve lo que haya (lectura corta) para que el
    decodificador avance sin esperar a llenar su búfer de 64 KB.
    """

    def __init__(self, stop_event: threading.Event):
        self._q = queue.Queue()
        self._buf = b""
        self._eof = False
        self._stop = stop_event

    def alimentar(self, datos: bytes) -> None:
        self._q.put(datos)

    def terminar(self) -> None:
        self._q.put(None)

    def _tomar(self, item) -> None:
        if item is None:
            self._eof = True
        else:
            self._buf += item

    def read(self, num_bytes: int) -> bytes:
        while not self._buf and not self._eof:
            if self._stop.is_set():
                self._eof = True
                break
            try:
                self._tomar(self._q.get(timeout=0.1))
            except queue.Empty:
                continue
        while not self._eof and len(self._buf) < num_bytes:
            try:
                self._tomar(self._q.get_nowait())
            except queue.Empty:
                break
        out, self._buf = self._buf[:num_bytes], self._buf[num_bytes:]
        return out


def _crear_fuente_miniaudio(fuente: "_FuenteMp3"):
    """Adapta _FuenteMp3 a miniaudio.StreamableSource (import perezoso)."""
    import miniaudio

    class _Adaptador(miniaudio.StreamableSource):
        def read(self, num_bytes: int):
            return fuente.read(num_bytes)

    return _Adaptador()


class VozEngine:

    def __init__(self,
                 voice: str = VOZ_EDGE_DEFAULT,
                 rate:  str = "+0%",
                 volume: str = "+0%",
                 motor: str = "edge",
                 piper_voice: str = PIPER_VOZ_DEFAULT,
                 on_speak_start=None,
                 on_speak_end=None,
                 cache_dir=None):
        """
        voice       — voz Edge TTS (ShortName o alias del catálogo VOCES).
        rate        — velocidad relativa: "-10%" más lento, "+10%" más rápido.
        volume      — volumen relativo (solo Edge): "-20%" / "+20%".
        motor       — motor preferido: "edge" (online) o "piper" (offline).
        piper_voice — nombre de la voz Piper en assets/voices/ o ruta a .onnx.
        cache_dir   — caché de frases de Edge (default: data/tts_cache).
        """
        self._voice  = VOCES.get(voice.lower(), voice)
        self._rate   = rate
        self._volume = volume
        self._motor  = motor if motor in MOTORES else "edge"
        self._queue  = queue.Queue(maxsize=_MAX_QUEUE)
        self._cache  = _CacheVoz(cache_dir or _carpeta_cache_default())

        self._hablando        = False
        self._silencioso      = False
        self._lock            = threading.Lock()
        self._stop_event      = threading.Event()
        self._pyttsx3_engine  = None  # singleton: se crea una vez y se reutiliza

        self._on_start = on_speak_start
        self._on_end   = on_speak_end

        # Estado de Edge (circuit breaker)
        self._edge_bloqueado_hasta = 0.0
        self._edge_caido_avisado   = False

        # Estado de Piper (carga perezosa: ~180 MB de RAM una vez cargado)
        self._piper_model = piper_model_path(piper_voice)
        self._piper_voice = None
        self._piper_lock  = threading.Lock()
        self._piper_error = False

        # Detectar disponibilidad
        self._edge_ok      = _check_module("edge_tts")
        self._stream_ok    = _check_module("sounddevice")
        self._miniaudio_ok = _check_module("miniaudio")
        self._pygame_ok    = _check_module("pygame")
        self._piper_ok     = _check_module("piper") and os.path.isfile(self._piper_model)

        if not self._edge_ok:
            logger.warning("edge-tts no instalado (pip install edge-tts).")
        if self._edge_ok and not self._miniaudio_ok:
            logger.warning("miniaudio no instalado: Edge funcionará sin streaming "
                           "(pip install miniaudio).")
        if not self._piper_ok:
            logger.info(
                "Voz offline Piper no disponible (pip install piper-tts y "
                "python scripts/descargar_voz.py). Respaldo: voz de Windows."
            )

        self._thread = threading.Thread(target=self._loop, daemon=True, name="LiaTTS")
        self._thread.start()

        # Si Piper es el motor principal, precargar el modelo en segundo plano
        # para que la primera frase no espere los ~4 s de carga.
        if self._motor == "piper" and self._piper_ok:
            threading.Thread(target=self._cargar_piper, daemon=True,
                             name="LiaPiperLoad").start()

    # ── Salida de audio ───────────────────────────────────────────────────────

    def _reproducir_pcm(self, bloques, rate: int) -> bool:
        """
        Reproduce un iterable de bloques PCM int16 mono a `rate` Hz, en
        streaming. Bloquea hasta terminar. Devuelve True si sonó algo.
        Lanza _Interrumpido si se pidió detener a media frase.
        """
        stream = None
        if self._stream_ok:
            try:
                import sounddevice as sd
                stream = sd.RawOutputStream(samplerate=rate, channels=1, dtype="int16")
                stream.start()
            except Exception as ex:
                logger.warning("No se pudo abrir la salida de audio en streaming (%s); "
                               "uso reproducción por archivo.", ex)
                self._stream_ok = False
                stream = None

        if stream is None:
            return self._reproducir_pcm_por_archivo(bloques, rate)

        paso = _BLOQUE_FRAMES * 2  # bytes (int16 mono)
        sono = False
        try:
            for bloque in bloques:
                for i in range(0, len(bloque), paso):
                    if self._stop_event.is_set():
                        stream.abort()
                        raise _Interrumpido()
                    stream.write(bloque[i:i + paso])
                    sono = True
            if self._stop_event.is_set():
                stream.abort()
                raise _Interrumpido()
            stream.stop()  # espera a que suene lo que queda en el búfer
        finally:
            try:
                stream.close()
            except Exception:
                pass
        return sono

    def _reproducir_pcm_por_archivo(self, bloques, rate: int) -> bool:
        """Respaldo sin streaming: junta el PCM en un WAV y lo reproduce."""
        datos = b"".join(bloques)
        if not datos:
            return False
        fd, tmp_path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        try:
            with wave.open(tmp_path, "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(rate)
                wav.writeframes(datos)
            self._reproducir_archivo(tmp_path)
        finally:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass
        return True

    def _reproducir_archivo(self, filepath: str):
        """Reproduce un MP3/WAV de forma bloqueante. Prueba pygame → PowerShell."""
        if self._pygame_ok:
            try:
                import pygame
                if not pygame.mixer.get_init():
                    pygame.mixer.init(frequency=24000, size=-16, channels=1, buffer=512)
                pygame.mixer.music.load(filepath)
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    if self._stop_event.is_set():
                        pygame.mixer.music.stop()
                        break
                    time.sleep(0.04)
                pygame.mixer.music.stop()
                try:
                    pygame.mixer.music.unload()  # liberar el archivo (Windows lo bloquea)
                except Exception:
                    pass
                return
            except Exception as ex:
                logger.debug("pygame falló al reproducir: %s", ex)

        if platform.system() == "Windows":
            try:
                import subprocess
                # Ruta del archivo por variable de entorno: evita problemas con
                # caracteres especiales en la ruta.
                script = (
                    "Add-Type -AssemblyName presentationCore;"
                    "$mp = New-Object System.Windows.Media.MediaPlayer;"
                    "$mp.Open([uri]::new($env:LIA_AUDIO_URI));"
                    "$mp.Play();"
                    "Start-Sleep -Seconds 15;"
                    "$mp.Stop()"
                )
                uri = "file:///" + filepath.replace("\\", "/").lstrip("/")
                env = os.environ.copy()
                env["LIA_AUDIO_URI"] = uri
                subprocess.run(
                    ["powershell", "-WindowStyle", "Hidden", "-Command", script],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=20, env=env,
                )
                return
            except Exception as ex:
                logger.debug("PowerShell MediaPlayer falló: %s", ex)

        logger.error("No se encontró ningún reproductor de audio disponible.")

    # ── Loop TTS ──────────────────────────────────────────────────────────────

    def _loop(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        while True:
            texto = self._queue.get()
            if texto is _SENTINEL:
                break
            if self._silencioso:
                continue

            self._stop_event.clear()
            with self._lock:
                self._hablando = True
            if self._on_start:
                try:
                    self._on_start()
                except Exception:
                    pass

            try:
                self._hablar(texto, loop)
            except _Interrumpido:
                logger.debug("Frase interrumpida: '%s'", texto[:40])
            except Exception as ex:
                logger.error("Error TTS: %s | texto='%s'", ex,
                             "(privado)" if isinstance(texto, _Privada) else texto[:40])
            finally:
                with self._lock:
                    self._hablando = False
                if self._on_end:
                    try:
                        self._on_end()
                    except Exception:
                        pass

        # Una frase interrumpida deja el generador interno de edge-tts por
        # cerrar: sin esto, loop.close() lo abandona ("Event loop is closed",
        # "Unclosed client session") al apagar.
        _drenar_tareas(loop)
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()

    def _en_cache(self, texto: str) -> bool:
        ruta = self._cache.ruta(texto, self._voice, self._rate, self._volume)
        return ruta is not None and os.path.isfile(ruta)

    def _cadena_motores(self, texto: str = ""):
        """Motores neuronales a intentar, en orden, para la frase actual."""
        orden = ("piper", "edge") if self._motor == "piper" else ("edge", "piper")
        for m in orden:
            # Con la frase en caché Edge no necesita red: suena aunque el
            # circuit breaker lo tenga bloqueado (sin internet).
            if m == "edge" and self._edge_ok and (
                    time.monotonic() >= self._edge_bloqueado_hasta
                    or (self._miniaudio_ok and self._en_cache(texto))):
                yield m
            elif m == "piper" and self._piper_ok and not self._piper_error:
                yield m

    def _hablar(self, texto: str, loop):
        for motor in self._cadena_motores(texto):
            try:
                if motor == "edge":
                    sono = self._hablar_edge(texto, loop)
                    self._marcar_edge_ok()
                else:
                    sono = self._hablar_piper(texto)
            except _Interrumpido:
                raise
            except Exception as ex:
                if motor == "edge":
                    self._marcar_edge_caido(ex)
                else:
                    logger.error("Piper falló: %s", ex)
                continue
            if sono or self._stop_event.is_set():
                return
        if self._stop_event.is_set():
            raise _Interrumpido()
        # Último recurso: voz del sistema.
        self._fallback_pyttsx3(texto)

    # ── Edge ──────────────────────────────────────────────────────────────────

    def _marcar_edge_ok(self):
        if self._edge_caido_avisado:
            logger.info("Edge TTS recuperado.")
        self._edge_caido_avisado = False

    def _marcar_edge_caido(self, ex: Exception):
        self._edge_bloqueado_hasta = time.monotonic() + _EDGE_COOLDOWN
        if self._edge_caido_avisado:
            logger.debug("Edge TTS sigue sin responder: %s", ex)
            return
        self._edge_caido_avisado = True
        respaldo = "voz offline (Piper)" if self.piper_disponible else "voz de Windows"
        if "403" in str(ex):
            logger.warning(
                "Edge TTS rechazó la conexión (403). Microsoft suele cambiar el "
                "protocolo; actualiza con:  pip install -U edge-tts. Usando %s.",
                respaldo)
        else:
            logger.warning("Edge TTS no disponible (%s). Usando %s.",
                           ex or type(ex).__name__, respaldo)

    def _comunicador_edge(self, texto: str):
        import edge_tts
        return edge_tts.Communicate(
            texto, self._voice, rate=self._rate, volume=self._volume,
            connect_timeout=_EDGE_CONNECT_TIMEOUT,
            receive_timeout=_EDGE_RECEIVE_TIMEOUT,
        )

    def _hablar_edge(self, texto: str, loop) -> bool:
        if not self._miniaudio_ok:
            return self._hablar_edge_archivo(texto, loop)

        import miniaudio

        ruta_cache = self._cache.ruta(texto, self._voice, self._rate, self._volume)
        guardado = self._cache.leer(ruta_cache)

        fuente = _FuenteMp3(self._stop_event)
        resultado = {"sono": False, "error": None}

        def _decodificar_y_reproducir():
            # OJO: miniaudio solo guarda un handle cffi a la fuente; si no se
            # mantiene una referencia fuerte aquí, el GC la libera a media
            # decodificación y el proceso aborta (verificado).
            fuente_ma = _crear_fuente_miniaudio(fuente)
            try:
                pcm = miniaudio.stream_any(
                    fuente_ma,
                    source_format=miniaudio.FileFormat.MP3,
                    output_format=miniaudio.SampleFormat.SIGNED16,
                    nchannels=1, sample_rate=_EDGE_RATE,
                    frames_to_read=_BLOQUE_FRAMES,
                )
                bloques = (b.tobytes() for b in pcm)
                resultado["sono"] = self._reproducir_pcm(bloques, _EDGE_RATE)
            except Exception as ex:  # incluye _Interrumpido y DecodeError
                resultado["error"] = ex

        reproductor = threading.Thread(target=_decodificar_y_reproducir,
                                       daemon=True, name="LiaTTSPlay")
        hubo_audio = False
        completo = False
        recibido = bytearray()

        async def _recibir():
            nonlocal hubo_audio, completo
            async with aclosing(self._comunicador_edge(texto).stream()) as chunks:
                async for chunk in chunks:
                    if self._stop_event.is_set():
                        return
                    if chunk["type"] == "audio" and chunk["data"]:
                        if not hubo_audio:
                            hubo_audio = True
                            reproductor.start()
                        fuente.alimentar(chunk["data"])
                        if ruta_cache:
                            recibido.extend(chunk["data"])
            completo = True

        try:
            if guardado is not None:
                hubo_audio = True
                reproductor.start()
                fuente.alimentar(guardado)
            else:
                loop.run_until_complete(_recibir())
        finally:
            fuente.terminar()
            if hubo_audio:
                reproductor.join()
            if guardado is None and not completo:
                _drenar_tareas(loop)

        if isinstance(resultado["error"], _Interrumpido):
            raise resultado["error"]
        if guardado is not None and resultado["error"] is not None:
            self._cache.borrar(ruta_cache)  # MP3 dañado: se vuelve a pedir a Edge
        if completo and recibido and resultado["error"] is None:
            self._cache.guardar(ruta_cache, bytes(recibido))
        if resultado["error"] is not None:
            if resultado["sono"]:
                logger.debug("Edge se cortó a media frase: %s", resultado["error"])
                return True
            raise resultado["error"]
        return resultado["sono"]

    def _hablar_edge_archivo(self, texto: str, loop) -> bool:
        """Edge sin streaming (si falta miniaudio): MP3 completo → reproductor."""
        fd, tmp_path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            loop.run_until_complete(self._comunicador_edge(texto).save(tmp_path))
            self._reproducir_archivo(tmp_path)
            return True
        finally:
            try:
                os.unlink(tmp_path)
            except Exception:
                pass

    # ── Piper (offline) ───────────────────────────────────────────────────────

    def _cargar_piper(self):
        """Carga el modelo Piper una sola vez (thread-safe). Devuelve la voz o None."""
        with self._piper_lock:
            if self._piper_voice is not None or self._piper_error:
                return self._piper_voice
            try:
                t0 = time.monotonic()
                from piper import PiperVoice
                self._piper_voice = PiperVoice.load(self._piper_model)
                logger.info("Voz offline Piper cargada en %.1f s (%s).",
                            time.monotonic() - t0, os.path.basename(self._piper_model))
            except Exception as ex:
                logger.error("No se pudo cargar la voz Piper: %s", ex)
                self._piper_error = True
            return self._piper_voice

    def _hablar_piper(self, texto: str) -> bool:
        voz = self._cargar_piper()
        if voz is None:
            raise RuntimeError("voz Piper no disponible")
        from piper import SynthesisConfig
        cfg = SynthesisConfig(length_scale=_rate_a_escala(self._rate))
        rate = int(voz.config.sample_rate)
        # synthesize() produce un AudioChunk por oración: suena la primera
        # mientras se sintetiza la siguiente.
        bloques = (c.audio_int16_bytes for c in voz.synthesize(texto, syn_config=cfg))
        return self._reproducir_pcm(bloques, rate)

    # ── Fallback pyttsx3 ──────────────────────────────────────────────────────

    def _fallback_pyttsx3(self, texto: str):
        try:
            import pythoncom
            pythoncom.CoInitialize()
        except Exception:
            pass
        try:
            import pyttsx3
            # Singleton: crear/destruir instancias de pyttsx3 repetidamente
            # puede causar fugas de objetos COM en Windows.
            if self._pyttsx3_engine is None:
                engine = pyttsx3.init("sapi5")
                engine.setProperty("rate", 175)
                for v in engine.getProperty("voices"):
                    nombre = (v.name or "").lower()
                    if any(s in nombre for s in ("sabina", "helena", "laura", "mexico", "spanish", "espanol")):
                        engine.setProperty("voice", v.id)
                        break
                self._pyttsx3_engine = engine
            self._pyttsx3_engine.say(texto)
            self._pyttsx3_engine.runAndWait()
        except Exception as ex:
            logger.error("Fallback pyttsx3 falló: %s", ex)
            self._pyttsx3_engine = None  # el siguiente intento recrea el engine
            self._fallback_powershell(texto)

    def _fallback_powershell(self, texto: str):
        try:
            import subprocess
            # El texto va por variable de entorno para evitar inyección de
            # expresiones PowerShell contenidas en el texto del usuario.
            script = (
                "Add-Type -AssemblyName System.Speech;"
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
                "$s.Rate = 1; $s.Speak($env:LIA_TTS_TEXT)"
            )
            env = os.environ.copy()
            env["LIA_TTS_TEXT"] = texto
            subprocess.run(
                ["powershell", "-WindowStyle", "Hidden", "-Command", script],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=30, env=env,
            )
        except Exception:
            pass

    # ── API pública ───────────────────────────────────────────────────────────

    @property
    def hablando(self) -> bool:
        with self._lock:
            return self._hablando

    @property
    def ocupado(self) -> bool:
        """True si está hablando o le quedan frases en cola."""
        return self.hablando or not self._queue.empty()

    @property
    def silencioso(self) -> bool:
        return self._silencioso

    @property
    def motor(self) -> str:
        return self._motor

    @property
    def voz_edge(self) -> str:
        return self._voice

    @property
    def piper_disponible(self) -> bool:
        return self._piper_ok and not self._piper_error

    def set_silencioso(self, estado: bool):
        self._silencioso = estado

    def set_motor(self, motor: str) -> bool:
        """
        Cambia el motor preferido ("edge" | "piper"). Devuelve False si el
        motor pedido no está disponible (y no cambia nada).
        """
        if motor not in MOTORES:
            return False
        if motor == "piper" and not self.piper_disponible:
            return False
        if motor == "edge" and not self._edge_ok:
            return False
        self._motor = motor
        if motor == "edge":
            # Dar una oportunidad inmediata a Edge aunque estuviera en cooldown.
            self._edge_bloqueado_hasta = 0.0
        else:
            threading.Thread(target=self._cargar_piper, daemon=True,
                             name="LiaPiperLoad").start()
        logger.info("Motor de voz preferido: %s", motor)
        return True

    def set_voice(self, voice: str):
        """Cambia la voz Edge en tiempo de ejecución (ShortName o alias)."""
        self._voice = VOCES.get(voice.lower(), voice)
        logger.info("Voz cambiada a: %s", self._voice)

    def set_rate(self, rate: str):
        """Ejemplo: '+10%' para hablar más rápido, '-10%' para más lento."""
        self._rate = rate

    def decir(self, texto: str, privado: bool = False):
        if not texto:
            return
        item = _Privada(texto) if privado else str(texto)
        # No bloquear nunca al productor (los handlers corren en hilos de UI/STT).
        try:
            self._queue.put_nowait(item)
        except queue.Full:
            # Cola saturada: descarta la frase pendiente más antigua y encola la
            # nueva. Prioriza lo más reciente y mantiene la latencia de voz baja.
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(item)
            except queue.Full:
                logger.debug("Cola TTS saturada; se descartó: %s", item[:40])

    def vaciar(self):
        """Vacía la cola de TTS pendiente."""
        try:
            while True:
                self._queue.get_nowait()
        except queue.Empty:
            pass

    def detener_inmediato(self):
        """
        Corta la voz YA: vacía la cola y detiene la frase en curso (no solo lo
        pendiente). Lo usa el comando global "aborta". Solo levanta la bandera:
        el hilo de reproducción la ve en ≤ ~85 ms y cierra el stream él mismo.
        """
        self.vaciar()
        self._stop_event.set()
        if self._pyttsx3_engine is not None:
            try:
                self._pyttsx3_engine.stop()
            except Exception as ex:
                logger.debug("No se pudo detener pyttsx3: %s", ex)

    def detener(self):
        # Vaciar primero garantiza espacio para el centinela en la cola acotada.
        self.vaciar()
        self._stop_event.set()
        try:
            self._queue.put_nowait(_SENTINEL)
        except queue.Full:
            pass
        self._thread.join(timeout=3)
