"""Arranque de Jarvis: ventana por defecto, o consola con --consola."""
import argparse
import ctypes
import os
import sys
import threading

from .config import DATA_DIR, WINDOW_TITLE, load_config, load_env

ERROR_ALREADY_EXISTS = 183
ROLE_PREFIX = {"jarvis": "Jarvis: ", "recordatorio": "Jarvis: ", "voz": "Tú (voz): ", "sistema": "[aviso] "}


def claim_single_instance(name: str = "Local\\JarvisAsistente"):
    """Devuelve el mutex si somos el único Jarvis, o None si ya hay otro (se oirían los dos)."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, name)
    return None if ctypes.get_last_error() == ERROR_ALREADY_EXISTS else handle


def focus_existing_window() -> None:
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, WINDOW_TITLE)
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # 9 = restaurar si está minimizada
        user32.SetForegroundWindow(hwnd)


def fatal(message: str, gui: bool) -> None:
    if gui:
        ctypes.windll.user32.MessageBoxW(None, message, "Jarvis", 0x10)
    sys.exit(message)


def log_to_file_if_windowless() -> None:
    # Con pythonw no hay consola: sin esto, los errores se perderían.
    if sys.stdout is None or sys.stderr is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        log = open(DATA_DIR / "jarvis.log", "w", encoding="utf-8", buffering=1)  # noqa: SIM115
        sys.stdout = sys.stderr = log


class ConsoleUI:
    def message(self, role: str, text: str) -> None:
        if role != "tu":  # lo escrito ya se ve en pantalla
            print(f"\n{ROLE_PREFIX.get(role, '')}{text}\n", flush=True)

    def state(self, name: str, label: str, detail: str) -> None:
        if name in ("thinking", "awake"):
            print(f"[{label.capitalize()}{' · ' + detail if detail else ''}]", flush=True)


def run_console(cfg, voice: bool) -> None:
    from .core import Assistant
    assistant = Assistant(cfg, ConsoleUI(), voice)

    def read_keyboard() -> None:
        while True:
            try:
                assistant.submit(input())
            except (EOFError, KeyboardInterrupt):
                assistant.request_exit()
                return

    threading.Thread(target=read_keyboard, daemon=True, name="teclado").start()
    assistant.start()
    try:
        assistant.run()
    except KeyboardInterrupt:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis", description="Asistente personal por voz y texto.")
    parser.add_argument("--consola", action="store_true", help="en la terminal, sin ventana")
    parser.add_argument("--texto", action="store_true", help="sin micrófono ni voz: solo teclado")
    args = parser.parse_args()
    gui = not args.consola
    if gui:
        log_to_file_if_windowless()

    instance = claim_single_instance()  # se mantiene vivo hasta salir de main
    if instance is None:
        if gui:
            focus_existing_window()
            return
        sys.exit("Jarvis ya está en marcha: búscalo en la barra de tareas.")

    # Heredada de VS Code: hace que las apps Electron que se abran salgan sin mostrar nada.
    os.environ.pop("ELECTRON_RUN_AS_NODE", None)
    load_env()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        fatal("Falta la clave de Claude: copia .env.example como .env y pon tu ANTHROPIC_API_KEY.", gui)
    try:
        cfg = load_config()
        if gui:
            from .gui import run_gui
            run_gui(cfg, voice=not args.texto)
        else:
            run_console(cfg, voice=not args.texto)
    except (ValueError, RuntimeError) as e:  # config.json o datos/*.json dañados
        fatal(str(e), gui)
