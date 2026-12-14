"""Puente de voz para el mod de Claude Code: Jarvis con Claude Code de cerebro.

  python -m jarvis.puente escuchar <carpeta>   abre la cara, escucha «Jarvis…» y escribe eventos JSON
  python -m jarvis.puente hablar                lee el texto de stdin y lo dice; matar el proceso lo calla

En <carpeta>, el mod escribe «hablando», «micro», «seguir» y «estado.json»: así se coordinan sin canal abierto.
"""
import ctypes
import json
import os
import sys
import threading
import time
from pathlib import Path

ERROR_ALREADY_EXISTS = 183
LOG_LIMIT = 200_000  # bytes: el registro se reinicia al pasar de aquí
_log_path: Path | None = None


def emit(**event) -> None:
    print(json.dumps(event), flush=True)  # ensure_ascii: la consola de Windows no siempre es UTF-8
    if _log_path is not None and event.get("evento") != "telemetria":
        try:
            mode = "a" if _log_path.exists() and _log_path.stat().st_size < LOG_LIMIT else "w"
            with _log_path.open(mode, encoding="utf-8") as log:
                log.write(f"{time.strftime('%H:%M:%S')} {json.dumps(event, ensure_ascii=False)}\n")
        except OSError:
            pass


class FollowUpWindow:
    """El mod escribe en «seguir» hasta cuándo vale una frase sin «Jarvis»; cada ventana sirve una vez."""

    def __init__(self, path: Path):
        self.path = path
        self._used = None

    def __call__(self) -> bool:
        try:
            stamp = self.path.stat().st_mtime_ns
            until = float(self.path.read_text(encoding="utf-8").strip() or 0)
        except (OSError, ValueError):
            return False
        if stamp == self._used or time.time() > until:
            return False
        self._used = stamp  # evita mandar dos frases seguidas antes de que el mod cierre la ventana
        return True


class AlwaysListening:
    """Con auriculares el micro no capta la voz de Jarvis: se escucha también mientras habla."""

    busy = staticmethod(lambda: False)
    generation = 0


class SpeakingFlag:
    """Hace de Speaker para Listener: el mod marca en un archivo cuándo está hablando."""

    def __init__(self, path: Path):
        self.path = path

    def busy(self) -> bool:
        try:
            return self.path.read_text(encoding="utf-8").strip() == "1"
        except OSError:
            return False

    @property
    def generation(self) -> int:
        # Cambia con cada escritura del mod, así se descarta lo oído mientras hablaba.
        try:
            return self.path.stat().st_mtime_ns
        except OSError:
            return 0


def watch_mic(listener, path: Path) -> None:
    while True:
        try:
            wanted = path.read_text(encoding="utf-8").strip() != "0"
        except OSError:
            wanted = True
        if wanted != listener.enabled:
            listener.set_enabled(wanted)
        time.sleep(0.5)


CLOSED_BY_USER = 3  # código de salida: el mod no la vuelve a abrir hasta /jarvis
ALREADY_OWNED = 4  # otra sesión de Claude Code ya es Jarvis: esta se queda callada


def listen(folder: Path) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel32.CreateMutexW(None, False, "Local\\JarvisVoz")  # noqa: F841 — vive lo que el proceso
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        emit(evento="ocupado")
        sys.exit(ALREADY_OWNED)

    from .config import load_config
    from .voice import Listener

    global _log_path
    folder.mkdir(parents=True, exist_ok=True)
    _log_path = folder.parent / "voz.log"
    cfg = load_config()
    listener = Listener(
        cfg, AlwaysListening() if cfg.headphones else SpeakingFlag(folder / "hablando"),
        on_command=lambda text: emit(evento="orden", texto=text),
        on_notice=lambda text: emit(evento="aviso", texto=text),
        on_awake=lambda awake: emit(evento="despierto" if awake else "dormido"),
        on_heard=lambda text: emit(evento="oido", texto=text),
        follow_up=FollowUpWindow(folder / "seguir"),
        on_partial=lambda text: emit(evento="parcial", texto=text),
    )
    threading.Thread(target=watch_mic, args=(listener, folder / "micro"), daemon=True).start()
    listener.start()
    emit(evento="listo")

    import faulthandler
    crash_log = (folder.parent / "cara-crash.log").open("w", encoding="utf-8")
    faulthandler.enable(crash_log)  # un fallo nativo (WebView2, .NET) no deja traza de Python sin esto
    try:
        from .cara import run_face
        run_face(listener, emit, folder)  # vuelve cuando se cierra la ventana
    except Exception as e:  # noqa: BLE001 — el mod no ve stderr: el detalle va a un archivo
        import traceback
        (folder.parent / "cara-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        emit(evento="aviso", texto=f"La ventana falló: {e!r}")
        raise
    emit(evento="cerrada")
    sys.exit(CLOSED_BY_USER)


def _mci(command: str) -> None:
    error = ctypes.windll.winmm.mciSendStringW(command, None, 0, 0)
    if error:
        raise OSError(f"MCI {error}: {command}")


def split_sentences(text: str) -> list[str]:
    """Frases de tamaño razonable: la primera suena antes si es corta."""
    import re
    pieces = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", text) if p.strip()]
    return pieces or [text]


class StopFlag:
    """El mod escribe en «callar» la hora a la que pidió silencio; vale si es posterior al inicio de esta frase."""

    def __init__(self, folder: Path | None):
        self.path = folder / "callar" if folder else None
        self.started = time.time()

    def __call__(self) -> bool:
        if self.path is None:
            return False
        try:
            return float(self.path.read_text(encoding="utf-8").strip() or 0) >= self.started
        except (OSError, ValueError):
            return False


def _mci_mode(alias: str) -> str:
    buffer = ctypes.create_unicode_buffer(64)
    ctypes.windll.winmm.mciSendStringW(f"status {alias} mode", buffer, 64, 0)
    return buffer.value


def _play_file(path: Path, alias: str, should_stop) -> bool:
    """Reproduce el MP3 vigilando la señal de callar; False si se cortó."""
    _mci(f'open "{path}" type mpegvideo alias {alias}')
    try:
        _mci(f"play {alias}")
        while _mci_mode(alias) == "playing":
            if should_stop():
                ctypes.windll.winmm.mciSendStringW(f"stop {alias}", None, 0, 0)
                return False
            time.sleep(0.05)
        return True
    finally:
        ctypes.windll.winmm.mciSendStringW(f"close {alias}", None, 0, 0)
        path.unlink(missing_ok=True)


def play_neural(text: str, voice: str, pitch: str = "+0Hz", should_stop=lambda: False) -> int:
    """Voz neuronal de Microsoft (la de Edge, por internet) reproducida con MCI de Windows.

    Genera la frase siguiente mientras suena la actual. Devuelve cuántas frases sonaron, y si
    falla a mitad, lanza la excepción para que lo que falte lo diga la voz de Windows.
    """
    import queue
    import tempfile

    import edge_tts

    folder = Path(tempfile.gettempdir())
    for old in folder.glob("jarvis-voz-*.mp3"):  # restos de frases cortadas a mitad
        if time.time() - old.stat().st_mtime > 60:
            old.unlink(missing_ok=True)
    sentences = split_sentences(text)
    ready: queue.Queue = queue.Queue()

    def produce() -> None:
        try:
            for index, sentence in enumerate(sentences):
                path = folder / f"jarvis-voz-{os.getpid()}-{index}.mp3"
                edge_tts.Communicate(sentence, voice, rate="+5%", pitch=pitch).save_sync(str(path))
                ready.put(path)
            ready.put(None)
        except Exception as e:  # noqa: BLE001 — se relanza en el hilo que reproduce
            ready.put(e)

    threading.Thread(target=produce, daemon=True).start()
    played = 0
    while (item := ready.get()) is not None:
        if isinstance(item, Exception):
            item.spoken = played  # type: ignore[attr-defined]
            raise item
        if not _play_file(item, f"jarvis{os.getpid()}x{played}", should_stop):
            break  # me han mandado callar
        played += 1
    return played


def speak() -> None:
    from .config import load_config
    from .voice import clean_for_speech, sapi_voice

    cfg = load_config()
    should_stop = StopFlag(Path(sys.argv[2]) if len(sys.argv) > 2 else None)
    text = clean_for_speech(sys.stdin.buffer.read().decode("utf-8", errors="replace"))
    if not text:
        return
    if cfg.neural_voice:
        try:
            play_neural(text, cfg.neural_voice, cfg.voice_pitch, should_stop)
            return
        except Exception as e:  # noqa: BLE001 — sin internet o sin el servicio: la voz de Windows
            print(f"Voz neuronal no disponible ({e}); uso la de Windows.", file=sys.stderr)
            text = " ".join(split_sentences(text)[getattr(e, "spoken", 0):])  # solo lo que faltaba
    if text and not should_stop():
        voice = sapi_voice(cfg.voice_rate)
        voice.Speak(text, 1)  # asíncrono, para poder cortarla
        while not voice.WaitUntilDone(100):
            if should_stop():
                voice.Speak("", 3)  # purga lo que suena
                break


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "escuchar":
        listen(Path(sys.argv[2]))
    elif len(sys.argv) in (2, 3) and sys.argv[1] == "hablar":
        speak()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
