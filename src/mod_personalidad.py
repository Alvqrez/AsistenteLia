#!/usr/bin/env python3
# Personalidad J.A.R.V.I.S. para Lia: sarcástica + formal.
# Cada método devuelve una variante aleatoria.
#
# Ortografía: los textos llevan tildes, eñes y signos de apertura (¿¡) porque
# los motores TTS los usan para pronunciar y entonar. Sin ellos, "extranio"
# se leía literal y las preguntas sonaban como afirmaciones.

import random
import datetime


class Persona:

    def __init__(self, nombre="Leonardo"):
        self.nombre = nombre
        # "normal": personalidad J.A.R.V.I.S. completa. "minimal": confirmaciones
        # cortas para acciones exitosas (objetivo de UX de voz minimalista). Los
        # mensajes de error/ambigüedad/confirmación destructiva siempre van
        # completos, sin importar el modo: ver no_entendi/error_generico/pausa/
        # apagado/bloqueando_pc/cpu_ram/app_no_encontrada/sin_conexion más abajo.
        self.modo_tts = "normal"

    def set_modo(self, modo: str):
        self.modo_tts = modo if modo in ("normal", "minimal") else "normal"

    def _r(self, opciones):
        return random.choice(opciones)

    def _corto(self, variantes_cortas, fn_normal):
        if self.modo_tts == "minimal":
            return self._r(variantes_cortas)
        return fn_normal()

    def _saludo_horario(self):
        h = datetime.datetime.now().hour
        if 5 <= h < 12:
            return "Buenos días"
        if 12 <= h < 19:
            return "Buenas tardes"
        return "Buenas noches"

    # ----- Inicio / arranque -----
    def saludo_inicio(self):
        # Corto a propósito (decisión del usuario): solo el saludo al encender.
        return f"{self._saludo_horario()}, {self.nombre}."

    def reactivacion(self):
        return self._r([
            f"De vuelta al servicio, {self.nombre}. ¿Me extrañó?",
            f"Sistemas reactivados. Espero que el descanso le haya servido, {self.nombre}.",
            f"Aquí estoy de nuevo, {self.nombre}. No es que tuviera adónde ir.",
        ])

    def apagado(self):
        return self._r([
            f"Apagando. Procure no extrañarme, {self.nombre}.",
            f"Sistemas en espera. Hasta luego, {self.nombre}.",
            f"Desconectando. Que la productividad lo acompañe, {self.nombre}.",
        ])

    # ----- Modos -----
    def modo_activado(self, nombre_modo):
        return self._r([
            f"Modo {nombre_modo} activado, {self.nombre}.",
            f"{nombre_modo} en marcha. Confío en que sabe lo que hace.",
            f"Modo {nombre_modo} listo, {self.nombre}. Suerte con eso.",
        ])

    def modo_estudio(self):
        return self._corto(["Modo Estudio."], lambda: self._r([
            "Modo Estudio activado.",
            "Modo Estudio listo.",
            "Modo Estudio en marcha.",
        ]))

    def modo_codigo(self):
        return self._corto(["Modo Código."], lambda: self._r([
            "Modo Código activado.",
            "Entorno de desarrollo listo.",
            "Modo Código en línea.",
        ]))

    def modo_juego(self):
        return self._corto(["Modo Juego."], lambda: self._r([
            "Modo Juego activado.",
            "Modo Juego listo.",
            "Modo Juego en línea.",
        ]))

    # ----- Comandos cotidianos -----
    def gracias(self):
        return self._corto(["A la orden."], lambda: self._r([
            f"Es mi trabajo, {self.nombre}. Aunque agradezco el detalle.",
            f"Para servirle, {self.nombre}. Como si tuviera otra opción.",
            f"De nada. Veo que aún recuerda los modales, {self.nombre}.",
            f"Siempre, {self.nombre}. Aquí estaré cuando vuelva a necesitarme.",
        ]))

    def saludo_corto(self):
        return self._r([
            f"Aquí estoy, {self.nombre}.",
            f"A la orden, {self.nombre}.",
            f"Diga, {self.nombre}.",
            f"Le escucho, {self.nombre}.",
        ])

    def confirmacion(self):
        return self._corto(["Hecho.", "Listo.", "Ok."], lambda: self._r([
            "Por supuesto.",
            "De inmediato.",
            "Como ordene.",
            f"Hecho, {self.nombre}.",
            "Procediendo.",
        ]))

    def no_entendi(self):
        return self._r([
            f"Disculpe, {self.nombre}, ¿podría repetirlo?",
            f"No le he entendido, {self.nombre}. Pruebe articulando.",
            f"Mi reconocimiento de voz tiene sus límites, {self.nombre}. Repítalo, por favor.",
        ])

    def quizas_quisiste(self, frase):
        """Sugerencia de comando cercano cuando algo no se reconoce.
        Siempre verbal (es una pregunta), pero corta en modo minimal."""
        return self._corto(
            [f"¿Quería '{frase}'? Diga sí."],
            lambda: self._r([
                f"No le he entendido del todo, {self.nombre}. ¿Quería '{frase}'? Diga sí.",
                f"Eso no lo reconozco, {self.nombre}, pero se parece a '{frase}'. ¿Lo hago? Diga sí.",
                f"¿Quiso decir '{frase}', {self.nombre}? Confirme con un sí.",
            ]),
        )

    def sin_conexion(self):
        # Error: va completo siempre, igual que no_entendi/error_generico (ver nota arriba).
        return self._r([
            f"No tengo conexión para reconocer voz, {self.nombre}. Revise su red.",
            "Fallo de red al transcribir. Inténtelo de nuevo en un momento.",
            f"Me quedé sin internet a medio reconocer, {self.nombre}.",
        ])

    def pausa(self):
        return self._r([
            f"En pausa, {self.nombre}. Tres aplausos cuando me necesite.",
            f"Esperando, {self.nombre}. Tómese su tiempo.",
            "Pausada. Aprovecharé para no hacer absolutamente nada.",
        ])

    def silencio(self):
        return self._corto(["Silencio."], lambda: self._r([
            "Modo silencioso. Entendido.",
            "Callando, como ordene.",
            "En silencio. Aun así, sigo aquí.",
        ]))

    def voz_reactivada(self):
        return self._corto(["Voz activa."], lambda: self._r([
            f"Voz reactivada, {self.nombre}.",
            "De vuelta al aire.",
            "Sonido restablecido. ¿Me extrañó?",
        ]))

    # ----- Acciones del sistema -----
    def abriendo_app(self, nombre_app):
        return self._corto(["Abierto."], lambda: self._r([
            f"Abriendo {nombre_app}.",
            f"Ahí va {nombre_app}, {self.nombre}.",
            f"{nombre_app} en camino.",
            f"Lanzando {nombre_app}.",
        ]))

    def cerrando_todo(self):
        return self._r([
            f"Cerrando todo, {self.nombre}. Espero que haya guardado.",
            "Limpiando el escritorio. Si tenía algo sin guardar, ya es tarde.",
            "Aplicaciones cerradas. Su CPU se lo agradece.",
        ])

    def app_no_encontrada(self, nombre):
        return self._r([
            f"No encuentro {nombre} en este sistema, {self.nombre}.",
            f"{nombre} no está instalada o usted la llama distinto, {self.nombre}.",
            f"No sé dónde quedó {nombre}. Tal vez nunca la instaló.",
        ])

    def bloqueando_pc(self):
        return self._r([
            f"Bloqueando equipo, {self.nombre}. Disfrute la pausa.",
            "Cerrando sesión. No deje secretos a la vista la próxima vez.",
        ])

    # ----- Productividad -----
    def pendiente_agregado(self, texto):
        return self._corto(["Anotado."], lambda: self._r([
            f"Anotado: {texto}. Espero que esta vez sí lo haga.",
            f"Listo, {self.nombre}. Agregué: {texto}.",
            "Apuntado. Otro pendiente más para la pila.",
        ]))

    def tarea_completada(self, texto):
        return self._corto(["Listo."], lambda: self._r([
            f"Excelente, {self.nombre}. Marqué '{texto}' como completada.",
            f"'{texto}' fuera de la lista. Un milagro.",
            f"Hecho. Una menos, {self.nombre}.",
        ]))

    def sin_pendientes(self):
        return self._r([
            f"Su lista está vacía, {self.nombre}. Sospechoso, pero felicidades.",
            "Cero pendientes. Disfrútelo mientras dure.",
            f"Lista limpia, {self.nombre}. ¿Está seguro de que está viviendo?",
        ])

    def pomodoro_inicio(self, minutos):
        return self._r([
            f"Pomodoro de {minutos} minutos, {self.nombre}. Sin distracciones.",
            f"Cronómetro en marcha. {minutos} minutos de concentración real, por favor.",
            f"{minutos} minutos. Veamos cuánto aguanta esta vez.",
        ])

    def pomodoro_fin(self):
        return self._r([
            f"Tiempo, {self.nombre}. Pausa de cinco minutos. Bien merecida.",
            "Pomodoro terminado. Estire las piernas antes de que se le atrofien.",
            "Listo. Cinco minutos para usted, antes de la siguiente ronda.",
        ])

    def recordatorio_creado(self, texto, minutos):
        return self._r([
            f"Le recordaré '{texto}' en {minutos:.0f} minutos.",
            f"Recordatorio en {minutos:.0f} minutos. No se preocupe, no lo olvidaré por usted.",
            f"Anotado para dentro de {minutos:.0f} minutos: {texto}.",
        ])

    def recordatorio_disparado(self, texto):
        return self._r([
            f"Recordatorio, {self.nombre}: {texto}.",
            f"Tal como prometí: {texto}.",
            f"{self.nombre}, no olvide: {texto}.",
        ])

    # ----- Información -----
    def cpu_ram(self, cpu, ram):
        if cpu > 80:
            extra = " Su equipo está sufriendo, por cierto."
        elif cpu < 10:
            extra = " Tranquilidad absoluta. Casi sospechosa."
        else:
            extra = ""
        return f"CPU al {cpu:.0f} por ciento, RAM al {ram:.0f} por ciento.{extra}"

    def error_generico(self, accion):
        return self._r([
            f"No pude {accion}, {self.nombre}. Algo salió mal.",
            f"Error al {accion}. Sucede, ocasionalmente.",
            f"Falló la operación: {accion}. Intentemos otra cosa.",
        ])
