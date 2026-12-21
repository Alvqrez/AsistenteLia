# Asistente Lia 🤖

Asistente personal en Python (estilo JARVIS) con voz, detección de aplausos y
una arquitectura modular basada en **skills** auto-registradas.

## Arquitectura (v5.0)

Lia usa un núcleo desacoplado: `EventBus` + `IntentRouter` + **skills**
auto-registradas, con los módulos `mod_*` como capa de implementación. Añadir
una habilidad nueva = crear un archivo en `src/skills/` (no se toca el núcleo).

Ver **[docs/ARQUITECTURA.md](docs/ARQUITECTURA.md)** para el detalle (diagrama,
plan de migración, riesgos y prioridades).

```
src/
  core/      EventBus, IntentRouter, AssistantContext, Skill registry, LiaKernel
  skills/    una skill por dominio (apps, dev, internet, tasks, vida, ...)
  services/  memory_store (memoria unificada), scheduler (recordatorios
             persistentes), stt_google, launcher, sistema_win, desktop/, ...
  mod_*.py   implementación reutilizada (sistema, voz, audio, git, ...)
```

## Funciones
- Comandos de voz (es-MX) con palabra de activación "Lia"
- Apertura de apps/sitios por aplausos y por voz
- Tareas, notas, recordatorios (persistentes), pomodoro, modo enfoque
- Git, creación de proyectos, apertura de carpetas/proyectos
- Clima, búsquedas, sistema, rutina mañanera, metas/hábitos/proyectos
- Comandos dobles: "abre spotify y reproduce X", "abre google y busca Y"
  - Tras abrir Spotify o YouTube, "pausa", "para" y "sigue" son para la música, no para Lia
  - Si no entiende la segunda parte, abre la app y te dice qué parte no sabe hacer
- "reproduce X" va a Spotify sin tener que decir "en Spotify"; "pon X" también, si no hay una app con ese nombre
- **Avisos sin preguntar**: descarga terminada y disco con menos de 15 GB libres (una vez al día)
  - "avísame cuando termine" espera al último comando de la terminal; "avísame cuando termine flutter", a ese programa
  - "qué avisos tienes", "ya no me avises", "apaga los avisos", "activa los avisos"
  - En pausa, en modo enfoque o con No molestar, los guarda y los dice después
  - Desde un script: `curl -X POST http://127.0.0.1:7845/aviso -d '{"text":"terminó el build"}'`
- Voz neural con streaming (Edge, Dalia es-MX) y respaldo offline (Piper)
- Sin interfaz gráfica: icono ligero en la bandeja (Pausar / Silenciar / Iniciar con Windows / Reiniciar / Salir)

## Ejecutar
```bash
pip install -r requirements.txt
python scripts/descargar_voz.py   # primera vez: voz offline (~63 MB)
python src/main.py
```

Lia arranca aunque falte el micrófono o el audio (modo degradado; webhook por texto).
Solo corre una Lia a la vez (si ya hay una abierta, la nueva se cierra).
Los logs van a consola y a `data/lia.log` (rotatorio).

### Iniciar con Windows
Cualquiera de estas opciones:
- Decirle **"Lia, inicia con windows"** (o "no inicies con windows").
- Casilla **Iniciar con Windows** en el icono de la bandeja.
- Doble clic en `scripts/lia_agregar_inicio.bat` / `scripts/lia_quitar_inicio.bat`.

### Proyectos y archivos
- **"abre proyecto X"** → abre la carpeta del proyecto (de `Documents/Proyectos`, configurable con
  `proyectos_dir` en `data/lia_config.json`) y lo deja como proyecto activo.
- **"abre proyecto X en vs code"** → lo abre en VS Code. "abre mi proyecto en vs code" usa el activo.
- Entiende el nombre hablado: "sistema rca" → `Sistema_RCA`, "sii plus" → `SII+`. Si hay varios
  parecidos ("sistema") pregunta cuál. "qué proyectos tengo" los enumera.
- **"busca mi curp en mi computadora"** / "dónde está mi curp" → buscador de Windows.
- **"abre el archivo X"** / "abre mi X" → lo busca en tus carpetas y lo abre (si hay varios, te los muestra).

### Conversación y día a día
- **"¿Qué dijiste?"** / "¿mande?" → repite su última respuesta.
- **Seguimiento**: tras "sube el volumen" di **"más"** o "menos"; tras "abre spotify" di **"y discord"**;
  "ciérralo" cierra lo último que abrió. "abre spotify y discord" también funciona en una frase.
- **"¿Qué tengo hoy?"** → recordatorios (con hora), exámenes, pendientes y metas.
- **Alarmas**: "pon una alarma a las 9:30 pm", "despiértame mañana a las 6", "alarma en 20 minutos",
  "pon una alarma entre semana a las 6:30". Suena hasta que le contestas (sin decir "Lia"): **"ya"** la
  apaga, **"5 minutos más"** / "pospón" la pospone, "qué hora es" la apaga y te contesta. Si nadie
  responde se apaga sola a los 2 min. "mis alarmas", "quita la alarma de las 7", "borra todas las alarmas".
- **Recordatorios con cualquier verbo**: "pon un recordatorio a las 6:45 de la tarde" (te pregunta qué),
  "crea un recordatorio mañana a las 9 para pagar la luz", "avísame a las 4 que salga".
  Entiende "9:30 p.m.", "y media", "menos cuarto", "al mediodía", "de la madrugada".
- **Recordatorios recurrentes**: "recuérdame todos los lunes a las 8 sacar la basura", "cada día a las 10
  tomar agua", "entre semana…", "los fines de semana…". "borra el recordatorio de X" quita la serie.
  Si un recordatorio sonó con la PC apagada, te avisa al volver (hasta 3 días).
- **"Lo de siempre"** → abre lo que sueles abrir a esta hora (lo aprende solo; hacen falta ≥3 días).
  Al abrir una app de un hábito, Lia ofrece abrir el resto.
- **Windows**: "toma una captura", "recorta la pantalla", "brillo al 60", "sube/baja el brillo",
  "silencia la computadora" / "activa el sonido", "vacía la papelera" (confirma), "batería",
  "modo no molestar" / "desactiva no molestar". Volumen exacto: "volumen al 30".
- Órdenes de una palabra: "hora", "fecha", "tareas", "agenda", "spotify", "calculadora"…
- Si Windows corta el micrófono (suspensión, audífonos Bluetooth), Lia lo reconecta sola.

### Dictado y portapapeles
- **"escribe nos vemos mañana"** → lo teclea donde esté el cursor. "abre el bloc de notas y escribe
  hola" abre la app y escribe solo si quedó al frente.
- **"modo dictado"** → escribe cada frase sin decir "Lia", hasta **"fin del dictado"**. Entiende "coma",
  "punto", "punto y aparte", "nueva línea", "dos puntos", "abre/cierra interrogación"… "borra eso" quita la
  última frase. Termina solo tras 60 s de silencio o si cambias de ventana.
- **"lee lo que copié"**, **"lee lo seleccionado"**, **"copia esto"**, **"pega"**. No lee lo que un gestor de
  contraseñas marca como privado.

### Apagar y reiniciar
- "apaga la pc", "apaga la pc en 30 minutos", "apaga la pc a las 11 de la noche", "reinicia la pc",
  "cancela el apagado". Piden un "sí" claro; la pregunta caduca a los 30 s.

### Voz
- "usa la voz de dalia" / "usa la voz de emma" (ver `mod_voz.VOCES`).
- "usa voz offline" (Piper, sin internet) / "usa voz online" (Edge).
- Si Edge falla (sin internet o Microsoft cambia el protocolo), Lia usa la voz offline sola.
- Las frases cortas que Lia repite se guardan en `data/tts_cache/` (máx. ~6 MB): suenan al instante
  y con la voz de Dalia aunque no haya internet. Se puede borrar esa carpeta sin problema.
  Si el log muestra `403`: `pip install -U edge-tts`.

## Pruebas (sin micrófono)
```bash
python scripts/smoke_router.py     # cada comando enruta a la skill correcta
python scripts/smoke_behavior.py   # dispatch + flujo de preguntas pendientes
python scripts/smoke_semantic.py   # recall semántico de la memoria
python scripts/smoke_kernel.py     # construye el kernel completo (audio simulado)
python scripts/smoke_compuestos.py # comandos dobles ("abre X y pon Y")
python scripts/smoke_registry.py   # catálogo de comandos sin conflictos
python scripts/smoke_alarmas.py    # alarmas y recordatorios con frases naturales
python scripts/smoke_monitor.py    # avisos: descargas, disco, "avísame cuando termine"
python scripts/smoke_reinicio.py   # "Reiniciar" del icono: sale una Lia y entra otra
python scripts/smoke_spotify.py    # play al primer resultado (simulado; --real lo prueba con tu Spotify)
python scripts/smoke_seguridad.py  # confirmaciones, webhook, apagado con hora, sin internet
python scripts/smoke_dictado.py    # dictado y portapapeles (simulados)
python scripts/smoke_pipeline.py   # escucha/reconocimiento/comandos en paralelo, caché de voz
```
Los tests usan una carpeta temporal (`scripts/_sandbox.py`): no tocan tus datos ni tus notas.

## Tecnologías
Python · SpeechRecognition · sounddevice · edge-tts · miniaudio · piper-tts · pystray
