"""Cara de Jarvis en modo Claude Code: la ventana con la esfera de partículas.

Solo enseña y escucha: el cerebro es la sesión de Claude Code, que escribe el estado en
estado.json (el mod) y recibe por stdout lo que se oye y los botones que se pulsan.
"""
import json
import threading
import time
from pathlib import Path

PAGE = Path(__file__).parent / "cara" / "index.html"
TITLE = "Jarvis"


class FaceApi:
    """Lo que la página pide con window.pywebview.api (los atributos con _ no se exponen)."""

    def __init__(self, listener, emit, state_path: Path):
        from .musica import Media
        from .telemetria import Telemetry
        self._listener = listener
        self._emit = emit
        self._state_path = state_path
        self._telemetry = Telemetry()
        self._media = Media()
        self._window = None

    def level(self) -> float:
        return self._listener.level

    def telemetry(self) -> dict:
        return self._telemetry.read()

    def media(self) -> dict | None:
        return self._media.read()

    def media_press(self, action: str) -> None:
        self._media.press(action)

    def snapshot(self) -> dict | None:
        return read_state(self._state_path)

    def press(self, action: str) -> None:
        if action in ("micro", "voz", "callar"):
            self._emit(evento="boton", accion=action)

    def minimize(self) -> None:
        self._window.minimize()

    def toggle_fullscreen(self) -> None:
        self._window.toggle_fullscreen()

    def close(self) -> None:
        self._window.destroy()


def read_state(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def watch_state(window, path: Path) -> None:
    """Lleva a la página cada cambio de estado.json que escribe el mod."""
    seen = None
    while True:
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            stamp = None
        if stamp != seen:
            seen = stamp
            state = read_state(path)
            if state is not None:
                try:
                    window.evaluate_js(f"window.jarvis && jarvis.update({json.dumps(state)})")
                except Exception:  # noqa: BLE001 — la página aún carga o ya se cierra
                    seen = None
        time.sleep(0.15)


def tray_image(size: int = 64):
    """El icono de la bandeja: la esfera azul con su núcleo, como en la ventana."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    blue, light, edge = (90, 140, 255, 255), (170, 225, 255, 255), max(2, size // 20)
    draw.ellipse((2, 2, size - 3, size - 3), fill=(3, 4, 10, 255), outline=blue, width=edge)
    third = size // 3
    draw.ellipse((4, third, size - 5, size - third), outline=blue, width=max(1, edge // 2))  # ecuador
    draw.ellipse((third, 4, size - third, size - 5), outline=blue, width=max(1, edge // 2))  # meridiano
    core = size // 7
    draw.ellipse((size // 2 - core, size // 2 - core, size // 2 + core, size // 2 + core), fill=light)
    return image


class Tray:
    """El icono junto al reloj, en la flecha de los programas en segundo plano: minimizada, la ventana se
    esconde ahí —sin botón en la barra de tareas y sin dibujar la esfera, que gasta— y un clic la trae de vuelta.
    Jarvis sigue escuchando y hablando igual."""

    def __init__(self, window):
        import pystray

        self._window = window
        self.hidden = False
        self.icon = pystray.Icon(
            "jarvis", tray_image(), TITLE,
            menu=pystray.Menu(
                pystray.MenuItem("Mostrar Jarvis", self.show, default=True),  # también el clic en el icono
                pystray.MenuItem("Cerrar la ventana", self.close),
            ),
        )

    def start(self) -> None:
        threading.Thread(target=self.icon.run, daemon=True, name="bandeja").start()

    def hide(self) -> None:
        self.hidden = True
        self._window.hide()

    def show(self) -> None:
        self.hidden = False
        self._window.show()
        self._window.restore()  # se escondió minimizada: vuelve a su tamaño

    def close(self) -> None:
        self.icon.stop()
        self._window.destroy()


def run_face(listener, emit, folder: Path) -> None:
    """Abre la ventana (bloquea en el hilo principal hasta que se cierra)."""
    import webview

    api = FaceApi(listener, emit, folder / "estado.json")
    window = webview.create_window(
        TITLE, url=str(PAGE), js_api=api, width=1200, height=720, min_size=(640, 520),
        frameless=True, easy_drag=False, background_color="#03040a", fullscreen=True,  # F11 la alterna
        focus=False,  # al reabrirse no le quita el teclado a lo que estés usando
    )
    api._window = window

    # Minimizar por donde sea (su botón, la barra de tareas, Win+D) la manda a la bandeja.
    try:
        tray = Tray(window)
        tray.start()
        window.events.minimized += tray.hide
        window.events.closed += tray.icon.stop
    except Exception:  # noqa: BLE001 — sin pystray la ventana funciona igual, minimizando a la barra
        pass

    def after_load() -> None:
        window.events.loaded.wait()
        watch_state(window, folder / "estado.json")

    threading.Thread(target=after_load, daemon=True, name="estado").start()
    webview.start()
