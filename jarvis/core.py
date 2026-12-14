"""Núcleo de Jarvis: recibe peticiones por voz o texto, las resuelve con Claude y avisa a la interfaz.

La interfaz (consola o ventana) solo necesita dos métodos: message(rol, texto) y state(nombre, etiqueta, detalle).
"""
import queue
import threading
import time
import winsound
from datetime import datetime
from pathlib import Path

import anthropic

from .brain import Brain
from .config import DATA_DIR
from .store import JsonList
from .tools import Toolbox
from .util import normalize

EXIT_COMMANDS = {"salir", "apagate", "adios", "hasta luego"}
RESET_COMMANDS = {"nueva conversacion", "olvida la conversacion", "empecemos de nuevo"}
PUNCTUATION = " ,.;:¡!¿?"
STATE_LABELS = {
    "idle": "EN ESPERA", "awake": "TE ESCUCHO", "thinking": "PENSANDO",
    "speaking": "HABLANDO", "muted": "MICRO APAGADO",
}
TOOL_LABELS = {
    "abrir": "Abriendo", "cerrar_programa": "Cerrando el programa", "volumen": "Ajustando el volumen",
    "clima": "Consultando el tiempo", "guardar_recuerdo": "Guardando en memoria",
    "olvidar_recuerdo": "Borrando un recuerdo", "crear_recordatorio": "Programando el recordatorio",
    "listar_recordatorios": "Revisando recordatorios", "borrar_recordatorio": "Cancelando el recordatorio",
    "web_search": "Buscando en internet",
}


class ReminderClock(threading.Thread):
    """Anuncia cada recordatorio a su hora, o al arrancar si llegó con Jarvis apagado."""

    def __init__(self, reminders: JsonList, announce):
        super().__init__(daemon=True, name="recordatorios")
        self.reminders = reminders
        self.announce = announce

    def run(self) -> None:
        while True:
            now = datetime.now().isoformat(timespec="seconds")
            for item in self.reminders.pop_where(lambda i: i["cuando"] <= now):
                self.announce(item)
            time.sleep(1)


def reminder_text(item: dict) -> str:
    when = datetime.fromisoformat(item["cuando"])
    late = (datetime.now() - when).total_seconds() > 120
    return f"Recordatorio{' atrasado, era para las ' + when.strftime('%H:%M') if late else ''}: {item['mensaje']}"


class Assistant:
    """Une cerebro, herramientas, voz y recordatorios, y decide qué estado mostrar."""

    def __init__(self, cfg, ui, voice: bool, client=None, data_dir: Path = DATA_DIR):
        self.cfg = cfg
        self.ui = ui
        self.toolbox = Toolbox(cfg, JsonList(data_dir / "memoria.json"), JsonList(data_dir / "recordatorios.json"))
        self.brain = Brain(cfg, self.toolbox, client=client, on_tool=self._on_tool)
        self.requests: queue.Queue = queue.Queue()
        self.speaker = self.listener = None
        if voice:
            from .voice import Listener, Speaker
            self.speaker = Speaker(cfg.voice_rate, on_change=self.refresh)
            self.listener = Listener(cfg, self.speaker, self._heard, self.notice, self._set_awake)
        self._thinking = False
        self._awake = False
        self._detail = ""
        self._shown_state = None
        self._state_lock = threading.Lock()
        self._last_notice = ("", 0.0)

    @property
    def listening(self) -> bool:
        return self.listener is not None and self.listener.enabled

    def start(self) -> None:
        ReminderClock(self.toolbox.reminders, self._announce).start()
        if self.listener:
            self.listener.start()
        self.refresh()
        self.say("Jarvis en línea." + (" Di «Jarvis» y tu petición, o escríbela." if self.listener else ""))

    def submit(self, text: str, source: str = "texto") -> None:
        text = (text or "").strip()
        if text:
            self.requests.put((text, source))

    def request_exit(self) -> None:
        self.requests.put(None)

    def run(self) -> None:
        """Atiende peticiones una a una hasta que se pida salir."""
        while True:
            try:
                item = self.requests.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                return
            text, source = item
            self.ui.message("voz" if source == "voz" else "tu", text)
            command = normalize(text).strip(PUNCTUATION)
            if command in EXIT_COMMANDS:
                self.say("Hasta luego.")
                self._wait_for_speech(5)
                return
            if command in RESET_COMMANDS:
                self.brain.reset()
                self.say("Empezamos de cero. Lo importante lo sigo recordando.")
                continue
            self._set_thinking(True)
            reply = self._answer(text)
            self.say(reply)  # antes de dejar de «pensar», para pasar directo a «hablando»
            self._set_thinking(False)

    def say(self, text: str, role: str = "jarvis") -> None:
        self.ui.message(role, text)
        if self.speaker:
            self.speaker.say(text)

    def stop_speaking(self) -> None:
        if self.speaker:
            self.speaker.stop()

    def toggle_listening(self) -> bool:
        if self.listener is None:
            return False
        self.listener.set_enabled(not self.listener.enabled)
        if not self.listener.enabled:
            self._awake = False
        self.refresh()
        return self.listener.enabled

    def notice(self, text: str) -> None:
        """Aviso del sistema; el mismo no se repite antes de un minuto."""
        last, when = self._last_notice
        if text == last and time.monotonic() - when < 60:
            return
        self._last_notice = (text, time.monotonic())
        self.ui.message("sistema", text)

    def refresh(self) -> None:
        """Calcula el estado visible (hablar > pensar > escuchar > micro apagado > espera)."""
        if self.speaker is not None and self.speaker.busy():
            name, detail = "speaking", ""
        elif self._thinking:
            name, detail = "thinking", self._detail
        elif self._awake:
            name, detail = "awake", "Dime"
        elif self.listener is not None and not self.listener.enabled:
            name, detail = "muted", "Escribe o enciende el micro"
        else:
            name, detail = "idle", "Di «Jarvis» o escribe abajo" if self.listener else "Escribe tu petición"
        with self._state_lock:
            if (name, detail) == self._shown_state:
                return
            self._shown_state = (name, detail)
            self.ui.state(name, STATE_LABELS[name], detail)

    def _answer(self, text: str) -> str:
        try:
            return self.brain.ask(text)
        except anthropic.AuthenticationError:
            return "La clave de API de Claude no es válida. Revisa el archivo punto env."
        except anthropic.PermissionDeniedError:
            return "Tu clave de API no tiene permiso para usar este modelo."
        except anthropic.RateLimitError:
            return "He llegado al límite de peticiones de Claude. Espera un momento y repítemelo."
        except anthropic.APIStatusError as e:
            if "credit balance" in str(e.message).lower():
                return "Tu cuenta de la API de Claude no tiene saldo. Hay que añadir créditos en platform.claude.com, en Billing."
            self.notice(f"Error de la API {e.status_code}: {e.message}")
            return "Claude ha devuelto un error. Prueba otra vez en un momento."
        except anthropic.APIConnectionError:
            return "No consigo conectar con Claude. Revisa la conexión a internet."
        except Exception as e:  # noqa: BLE001 — un fallo propio no debe tumbar a Jarvis
            self.notice(f"Fallo interno: {e!r}")
            return "Algo ha fallado por dentro. Mira el registro para el detalle."

    def _set_thinking(self, value: bool) -> None:
        self._thinking = value
        self._detail = ""
        self.refresh()

    def _set_awake(self, value: bool) -> None:
        self._awake = value
        self.refresh()

    def _on_tool(self, name: str) -> None:
        self._detail = TOOL_LABELS.get(name, "")
        self.refresh()

    def _heard(self, command: str) -> None:
        self.submit(command, "voz")

    def _announce(self, item: dict) -> None:
        winsound.MessageBeep()
        self.say(reminder_text(item), role="recordatorio")

    def _wait_for_speech(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while self.speaker is not None and self.speaker.busy() and time.monotonic() < deadline:
            time.sleep(0.1)
