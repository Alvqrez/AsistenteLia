#!/usr/bin/env python3
"""
smoke_router.py — Verifica que CADA comando histórico se enruta a la skill
correcta tras la migración (sin tocar micrófono/audio/red).

Construye el IntentRouter con todas las skills reales y comprueba una batería
de frases contra el nombre de intención esperado, incluyendo los casos de
colisión que el diseño anterior resolvía con el orden del if/elif.

Uso:  python scripts/smoke_router.py
"""

import os
import sys

import _sandbox  # noqa: F401 — aísla data/ y Notas/ en una carpeta temporal
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from core.context import AssistantContext
from core.event_bus import EventBus
from core.normalizer import normalize
from core.router import IntentRouter
from core.skill import SkillRegistry

# Contexto mínimo: el matching solo usa funciones de texto puras.
ctx = AssistantContext(EventBus(), config=None, persona=None, memory=None)
router = IntentRouter(ctx)
_registry = SkillRegistry()
n = _registry.register_all(router, ctx, package_name="skills")
n += _registry.register_all(router, ctx, package_name="plugins")

CASOS = [
    ("abre spotify", "apps.abrir"),
    ("abre el proyecto lia", "ws.abrir_proyecto"),
    ("abre documentos", "files.abrir_carpeta"),
    ("abre vscode en miapp", "dev.vscode_en"),
    ("abre maps madrid", "internet.maps"),
    ("a programar", "system.modo_codigo"),
    ("modo estudio", "system.modo_estudio"),
    ("a jugar", "system.modo_juego"),
    ("crea archivo python hola en documentos", "files.crear_archivo"),
    ("crea carpeta x en escritorio", "files.crear_carpeta"),
    ("busca gatos en internet", "files.buscar"),
    ("pendientes", "tasks.pendientes"),
    ("anota comprar pan", "tasks.anotar"),
    ("agrega meta correr 5k", "vida.agregar_meta"),          # colisión con anotar
    ("tarea comprar pan lista", "tasks.completar"),
    ("nota wifi clave1234", "tasks.nota"),
    ("recuerda nota wifi", "tasks.leer_nota"),
    ("pomodoro 30", "prod.pomodoro"),
    ("qué hora es", "prod.hora"),
    ("qué fecha es hoy", "prod.fecha"),
    ("cuánto es 12 por 8", "prod.calcular"),
    ("convierte 100 dólares a pesos", "prod.convertir"),
    ("recuerda llamar a ana en 10 minutos", "rem.minutos"),
    ("recuerda pagar la luz el 15 de julio", "rem.fecha"),
    ("mis recordatorios", "rem.listar"),
    ("recordatorio completado pagar luz", "rem.completar"),
    ("clima", "internet.clima"),
    ("wikipedia einstein", "internet.wikipedia"),
    ("youtube lofi", "internet.youtube"),
    ("mi ip", "internet.ip"),
    ("noticias", "internet.noticias"),
    # Saludo simple vs rutina mañanera (el saludo ya NO dispara la rutina)
    ("buenos días", "control.saludo"),
    ("buen día", "control.saludo"),
    ("buenas tardes", "control.saludo"),
    ("buenas noches", "control.saludo"),
    ("hola", "control.saludo"),
    ("hola lia", "control.saludo"),
    ("oye buenos días", "control.saludo"),
    ("rutina mañanera", "internet.rutina"),
    ("rutina de la mañana", "internet.rutina"),
    ("inicia la rutina", "internet.rutina"),
    ("empecemos el día", "internet.rutina"),
    ("inicio", "internet.rutina"),
    ("anota revisar la rutina de ejercicio", "tasks.anotar"),   # no secuestrar
    ("buenos días abre spotify", "apps.abrir"),                 # saludo + orden
    # Formas cortas y variantes reales (log de no reconocidos)
    ("abre", "apps.abrir"),
    ("reproduce", "musica.reproducir"),
    ("salta", "musica.siguiente"),
    ("salta la", "musica.siguiente"),
    ("otra canción", "musica.siguiente"),
    ("baja", "musica.bajar_volumen"),
    ("súbele", "musica.subir_volumen"),
    ("comando", "control.ayuda"),
    ("abre spotify por favor", "apps.abrir"),
    ("oye, abre spotify", "apps.abrir"),
    ("ábreme discord", "apps.abrir"),
    ("quiero escuchar bohemian rhapsody en spotify", "musica.spotify_poner"),
    ("pon lofi en youtube", "internet.youtube"),
    ("busca tutoriales de python en youtube", "internet.youtube"),
    # Números con palabras (el normalizador los pasa a dígitos)
    ("volumen al cincuenta", "musica.volumen_a"),
    ("recuérdame en cinco minutos llamar a ana", "rem.minutos"),
    ("recuérdame sacar la ropa en dos horas", "rem.minutos"),
    ("recuérdame en media hora revisar el horno", "rem.minutos"),
    ("recuérdame pasado mañana pagar la luz", "rem.fecha"),
    ("pomodoro de veinte minutos", "prod.pomodoro"),
    # Proyectos y archivos
    ("abre proyecto vexa", "ws.abrir_proyecto"),
    ("abre el proyecto sistema rca", "ws.abrir_proyecto"),
    ("abre mi proyecto nodo", "ws.abrir_proyecto"),               # antes: proyecto ACTIVO
    ("abre el proyecto de tech week prep", "ws.abrir_proyecto"),
    ("abre proyecto vexa en vs code", "ws.abrir_proyecto"),
    ("abre el proyecto ruver en visual studio code", "ws.abrir_proyecto"),
    ("abre mi proyecto", "dev.proyecto_actual"),
    ("abre mi proyecto en vs code", "dev.proyecto_actual"),
    ("abre vscode en vexa", "dev.vscode_en"),
    ("qué proyectos tengo", "ws.listar_proyectos"),
    ("busca mi curp en mi computadora", "files.buscar_pc"),
    ("busca curp en el buscador de windows", "files.buscar_pc"),    # antes: Google
    ("busca el archivo del reporte", "files.buscar_pc"),
    ("dónde está mi curp", "files.buscar_pc"),
    ("abre el archivo de la curp", "files.abrir_archivo"),
    ("abre mi documento de la tesis", "files.abrir_archivo"),
    ("abre la carpeta proyectos", "files.abrir_carpeta"),
    ("busca recetas de pasta en google", "files.buscar"),          # web sigue igual
    # Controles de Windows
    ("toma una captura", "sistema.captura"),
    ("brillo al sesenta", "sistema.brillo_a"),
    ("pon el brillo al treinta", "sistema.brillo_a"),          # colisión con apps.abrir ("pon ")
    ("sube el brillo", "sistema.brillo_subir"),
    ("mutea", "sistema.sonido_off"),                           # colisión con control.silencio ("mute")
    ("activa el sonido", "sistema.sonido_on"),
    ("silencio", "control.silencio"),                          # sigue silenciando la VOZ de Lia
    ("vacía la papelera", "sistema.papelera"),
    ("cuánta batería me queda", "sistema.bateria"),
    ("modo no molestar", "sistema.no_molestar_on"),
    ("desactiva no molestar", "sistema.no_molestar_off"),     # "desactiva" contiene "activa"
    ("discord", "apps.abrir_por_nombre"),                      # antes: espacio en disco
    ("calculadora", "apps.abrir_por_nombre"),                  # antes: "no entendí"
    ("hora", "prod.hora"),
    ("tareas", "tasks.pendientes"),
    ("qué tengo hoy", "prod.agenda_dia"),
    ("qué dijiste", "control.repetir_respuesta"),
    ("mande", "control.repetir_respuesta"),
    ("recuérdame todos los lunes a las ocho sacar la basura", "rem.fecha"),
    ("borra el recordatorio de la basura", "rem.borrar"),
    # Alarmas y recordatorios con cualquier verbo (antes "pon una alarma" → apps.abrir)
    ("pon una alarma a las 9:30 pm", "alarma.crear"),
    ("ponme una alarma para mañana a las seis", "alarma.crear"),
    ("programa una alarma a las ocho y media", "alarma.crear"),
    ("despiértame a las siete", "alarma.crear"),
    ("necesito que me despiertes a las 5 de la madrugada", "alarma.crear"),
    ("alarma a las 6", "alarma.crear"),
    ("pon un recordatorio a las 6:45 de la tarde", "rem.crear"),
    ("crea un recordatorio a las 5 para llamar a mamá", "rem.crear"),
    ("agrega un recordatorio el viernes a las 10 junta", "rem.crear"),   # antes tasks.anotar
    ("avísame a las 4 que salga", "rem.crear"),
    ("apaga la alarma", "alarma.quitar"),
    ("quita la alarma de las 7", "alarma.quitar"),
    ("mis alarmas", "alarma.listar"),
    ("pospón la alarma", "alarma.posponer"),
    ("abre alarmas y reloj", "apps.abrir"),          # la app de Windows sigue abriéndose
    # Motor de voz
    ("usa voz offline", "control.voz_offline"),
    ("activa voz offline", "control.voz_offline"),             # colisión con control.habla
    ("usa voz online", "control.voz_online"),
    ("voz de edge", "control.voz_online"),
    ("git status", "dev.git_status"),
    ("git push", "dev.git_push"),
    ("nueva rama feature", "dev.nueva_rama"),
    ("clona https://github.com/x/y", "dev.clonar"),
    ("sistema", "system.info"),
    ("disco", "system.disco"),
    ("apaga la pc", "system.apagar"),
    ("cancela apagado", "system.cancelar_apagado"),
    ("modo enfoque 50", "focus.activar"),
    ("mis metas", "vida.metas"),
    ("mis hábitos", "vida.habitos"),
    ("mis proyectos", "vida.proyectos"),
    ("resumen personal", "vida.resumen"),                    # colisión con resumen.dia
    ("resumen", "resumen.dia"),
    ("qué estoy haciendo", "ws.que_hago"),
    ("ejecuta", "ws.ejecutar"),
    ("abre lo último", "ws.abrir_ultimo"),
    ("cierra lo último", "ws.cerrar_ultimo"),
    ("abortar", "ws.abortar"),
    ("cierra todo", "apps.cerrar_todo"),
    ("cierra todo lo que abriste", "ws.abortar"),            # colisión con cerrar_todo
    ("gracias", "control.gracias"),
    ("comandos", "control.ayuda"),
    ("inicia con windows", "control.inicio_windows_on"),
    ("desactiva el inicio con windows", "control.inicio_windows_off"),  # "desactiva" contiene "activa"
    ("no inicies con windows", "control.inicio_windows_off"),
    ("silencio", "control.silencio"),
    ("pausate", "control.pausa"),
    ("ya regresé", "control.reactivar"),
    ("apagate", "control.apagate"),
    ("recalibra", "control.calibrar"),
    # ── Plugins (v5.1) ─────────────────────────────────────────────────
    ("pausa la música", "musica.pausar"),                    # colisión con control.pausa
    ("pausa", "control.pausa"),                              # exacto sigue pausando a Lia
    ("reproduce música", "musica.reproducir"),
    ("siguiente canción", "musica.siguiente"),
    ("canción anterior", "musica.anterior"),
    ("sube el volumen", "musica.subir_volumen"),
    ("volumen al 50", "musica.volumen_a"),
    ("qué canción está sonando", "musica.cancion_actual"),
    ("quién canta esta canción", "musica.cancion_actual"),
    ("abre mi proyecto actual", "dev.proyecto_actual"),      # colisión con ws.abrir_proyecto
    ("abre la carpeta del proyecto", "dev.carpeta_proyecto"),
    ("abre el proyecto lia", "ws.abrir_proyecto"),           # no debe romperse
    ("ejecuta flutter run", "dev.ejecutar_comando"),
    ("ejecuta npm run dev", "dev.ejecutar_comando"),
    ("ejecuta npm install", "dev.ejecutar_comando"),
    ("abre powershell", "apps.abrir"),
    ("abre android studio", "apps.abrir"),
    ("pausa el pomodoro", "prod.pomodoro_pausar"),           # colisión con control.pausa y prod.pomodoro
    ("cancela el pomodoro", "prod.pomodoro_cancelar"),
    ("reanuda el pomodoro", "prod.pomodoro_reanudar"),
    ("pomodoro 30", "prod.pomodoro"),                        # no debe romperse
    ("agenda mi día", "prod.agenda_dia"),
    ("cuál es mi prioridad", "prod.prioridad"),
    ("qué debería hacer hoy", "prod.prioridad"),
    ("en qué debería enfocarme", "prod.prioridad"),
    ("recuérdame mis objetivos", "prod.objetivos"),          # colisión con rem.fecha
    ("inicia modo profundo", "prod.modo_profundo"),
    ("agrega idea app de recetas", "proy.agregar_idea"),     # colisión con tasks.anotar
    ("recuérdame mis ideas", "proy.listar_ideas"),           # colisión con rem.fecha
    ("lista ideas", "proy.listar_ideas"),
    ("lista proyectos", "proy.listar"),
    ("proyecto activo", "proy.activo"),
    ("cambia proyecto activo a lia", "proy.cambiar_activo"),
    ("agrega examen de física el 20 de junio", "uni.agregar_examen"),
    ("próximos exámenes", "uni.proximos_examenes"),
    ("cuánto falta para el examen", "uni.cuanto_falta"),     # 'para' ya no pausa a Lia
    ("recuerda pagar la luz para mañana", "rem.fecha"),      # 'para' ya no pausa a Lia
    ("agrega tarea estudiar cálculo", "tasks.anotar"),
    ("lista tareas", "tasks.pendientes"),
    ("uso de cpu", "salud.cpu"),                             # colisión con system.info
    ("uso de ram", "salud.ram"),
    ("salud del disco", "salud.disco"),                      # colisión con system.disco
    ("temperatura cpu", "salud.temp_cpu"),
    ("temperatura gpu", "salud.temp_gpu"),
    ("optimiza memoria", "salud.optimizar"),
    ("limpia temporales", "salud.temporales"),
    ("estado del sistema", "system.info"),
    ("abre mi entorno de trabajo", "auto.entorno_trabajo"),  # colisión con apps.abrir
    ("abre entorno flutter", "auto.entorno_flutter"),
    ("abre entorno web", "auto.entorno_web"),
    ("genera contraseña segura", "util.password"),
    ("genera contraseña de 20 caracteres", "util.password"),
    ("apaga la pantalla", "util.apagar_pantalla"),           # colisión con system.apagar
    ("bloquea la pc", "system.bloquear"),
    ("desbloquea sitios", "focus.desactivar"),               # bug corregido en v5.1
    ("busca comando git", "control.buscar_comando"),
    ("qué comandos tienes", "control.ayuda"),
    ("qué puedes hacer", "control.ayuda"),
    # ── Regresión: meta-comandos (alias/macro) que envuelven otros verbos.
    # Antes quedaban "secuestrados" por apps.abrir / ws.* / system.* y la
    # feature era inalcanzable. Auditoría 2026-06: precedencia + guardas.
    ("crea alias fluter para abre el proyecto de flutter", "aliases.crear"),
    ("cuando diga mi correo ejecuta abre gmail", "aliases.crear"),
    ("crea macro modo trabajo", "macros.crear"),
    ("crea una macro que abra vs code y spotify", "macros.crear_inline"),
    ("ejecuta macro modo trabajo", "macros.ejecutar"),
    ("borra macro modo trabajo", "macros.borrar"),
    ("qué hiciste hoy", "history.hoy"),          # no lo secuestra resumen.dia
    ("qué hice hoy", "resumen.dia"),             # dueño oficial del alias
    # Spotify: búsqueda y reproducción por nombre (no debe abrir el navegador)
    ("busca queen en spotify", "musica.spotify_buscar"),
    ("busca bohemian rhapsody en spotify", "musica.spotify_buscar"),
    ("pon bohemian rhapsody en spotify", "musica.spotify_poner"),
    ("ponme reggaeton en spotify", "musica.spotify_poner"),
    ("pon bohemian rhapsody de queen en spotify", "musica.spotify_cancion_artista"),
    ("reproduce flowers de miley cyrus en spotify", "musica.spotify_cancion_artista"),
    ("reproduce bohemian rhapsody de queen", "musica.reproducir_cancion"),
    ("reproduce lofi en youtube", "internet.youtube"),
    ("reproduce la siguiente canción", "musica.siguiente"),
]

fallos = 0
for frase, esperado in CASOS:
    m = router.match(normalize(frase))  # mismo pipeline que handle_text
    got = m.spec.name if m else "<sin match>"
    estado = "OK " if got == esperado else "FAIL"
    if got != esperado:
        fallos += 1
        print(f"  [{estado}] '{frase}'  ->  {got}   (esperaba {esperado})")

print(f"\nIntenciones totales registradas: {n}")
print(f"Casos probados: {len(CASOS)} | Fallos: {fallos}")
sys.exit(1 if fallos else 0)
