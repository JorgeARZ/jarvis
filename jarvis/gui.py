"""Ventana de Jarvis: ui/index.html dentro de WebView2 (pywebview), conectada al núcleo."""
import json
import threading
from datetime import datetime
from pathlib import Path

import webview

from .brain import MODEL
from .config import WINDOW_TITLE
from .core import Assistant
from .telemetria import Telemetry

PAGE = Path(__file__).parent / "ui" / "index.html"
BRAIN_NAME = {"claude-opus-5-5": "Claude Opus 5.5"}.get(MODEL, MODEL)


class WebUI:
    """Lo que el núcleo envía a la ventana: mensajes y cambios de estado."""

    def __init__(self):
        self._window = None

    def attach(self, window) -> None:
        self._window = window

    def _call(self, function: str, *args) -> None:
        if self._window is None:
            return
        payload = ", ".join(json.dumps(a) for a in args)
        try:
            self._window.evaluate_js(f"window.jarvis && jarvis.{function}({payload})")
        except Exception:  # noqa: BLE001 — la ventana se está cerrando
            pass

    def message(self, role: str, text: str) -> None:
        self._call("message", role, text, datetime.now().strftime("%H:%M"))

    def state(self, name: str, label: str, detail: str) -> None:
        self._call("state", name, label, detail)


class Api:
    """Lo que la página puede pedir a Python con window.pywebview.api (los atributos con _ no se exponen)."""

    def __init__(self, assistant: Assistant):
        self._assistant = assistant
        self._window = None
        self._telemetry = Telemetry()

    def info(self) -> dict:
        return {"voice": self._assistant.listener is not None, "listening": self._assistant.listening,
                "brain": BRAIN_NAME}

    def send(self, text: str) -> None:
        self._assistant.submit(text)

    def toggle_mic(self) -> bool:
        return self._assistant.toggle_listening()

    def stop_speaking(self) -> None:
        self._assistant.stop_speaking()

    def minimize(self) -> None:
        self._window.minimize()

    def close(self) -> None:
        self._window.destroy()

    def telemetry(self) -> dict:
        return {
            **self._telemetry.read(),
            "reminders": len(self._assistant.toolbox.reminders.all()),
            "memories": len(self._assistant.toolbox.memories.all()),
        }


def run_gui(cfg, voice: bool) -> None:
    ui = WebUI()
    assistant = Assistant(cfg, ui, voice)
    api = Api(assistant)
    window = webview.create_window(
        WINDOW_TITLE, url=str(PAGE), js_api=api, width=1100, height=750, min_size=(900, 680),
        frameless=True, easy_drag=False, text_select=True, background_color="#050a0f",
    )
    api._window = window
    ui.attach(window)

    def boot() -> None:
        window.events.loaded.wait()
        assistant.start()
        assistant.run()  # vuelve cuando se pide «salir»
        window.destroy()

    # Hilo daemon: si se cierra la ventana con la X, el proceso no espera a que acabe.
    threading.Thread(target=boot, daemon=True, name="nucleo").start()
    webview.start()
