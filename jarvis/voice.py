"""Voz de Jarvis: habla con la voz de Windows (SAPI) y escucha por el micrófono."""
import queue
import re
import threading
import time
import winsound

from .util import normalize

FILLERS = {"oye", "eh", "ey", "hey", "ok", "okay", "vale", "a ver", "bueno",
           "em", "emm", "ehm", "mm", "mmm", "ah", "este", "eeh"}  # muletillas sueltas: no son órdenes
PUNCTUATION = " ,.;:¡!¿?"
SVSF_ASYNC, SVSF_PURGE = 1, 2  # banderas de SAPI: hablar sin bloquear y cortar lo que suena


def rms_level(data: bytes) -> float:
    """Volumen (0-1) de un trozo de audio de 16 bits, para que la esfera reaccione."""
    from array import array
    import math
    samples = array("h", data[: len(data) // 2 * 2])
    if not samples:
        return 0.0
    rms = math.sqrt(sum(s * s for s in samples) / len(samples)) / 32768
    return min(1.0, rms * 6)


class MeteredStream:
    """Envuelve el stream del micro de SpeechRecognition y anota el volumen de lo que lee."""

    def __init__(self, stream, on_level):
        self._stream = stream
        self._on_level = on_level

    def read(self, size):
        data = self._stream.read(size)
        self._on_level(rms_level(data))
        return data

    def __getattr__(self, name):
        return getattr(self._stream, name)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*#`_>|]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_command(heard: str, wake_words: list[str]) -> str | None:
    """La orden que acompaña a la palabra de activación: '' si se dijo sola, None si no se dijo."""
    wakes = {normalize(w) for w in wake_words}
    words = heard.split()
    is_wake = lambda word: re.sub(r"\W", "", normalize(word)) in wakes  # noqa: E731
    for index, word in enumerate(words):
        if is_wake(word):
            rest = words[index + 1:]
            while rest and is_wake(rest[0]):  # «Jarvis, Jarvis, ya»
                rest = rest[1:]
            after = " ".join(rest).strip(PUNCTUATION)
            before = " ".join(words[:index]).strip(PUNCTUATION)
            if after:
                return after
            return "" if not before or normalize(before) in FILLERS else before
    return None


def _spanish_voice(voice):
    """El primer token de voz cuyo idioma (LCID) es español, o None."""
    tokens = voice.GetVoices()
    for index in range(tokens.Count):
        token = tokens.Item(index)
        try:
            lcid = int(token.GetAttribute("Language").split(";")[0], 16)
        except Exception:  # noqa: BLE001 — voces sin atributo de idioma
            continue
        if lcid & 0x3FF == 0x0A:
            return token
    return None


def sapi_voice(rate: int):
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    voice = win32com.client.Dispatch("SAPI.SpVoice")
    spanish = _spanish_voice(voice)
    if spanish is not None:
        voice.Voice = spanish
    voice.Rate = rate
    return voice


class Speaker:
    """Lee frases en voz alta desde un hilo propio (SAPI exige su hilo COM) y se puede cortar."""

    def __init__(self, rate: int = 0, on_change=None, voice_factory=sapi_voice):
        self.rate = rate
        self.generation = 0  # sube con cada frase: la escucha descarta lo que se solapó con ella
        self._cancelled = 0  # las frases con generación <= esta se callan
        self._on_change = on_change or (lambda: None)
        self._voice_factory = voice_factory
        self._queue: queue.Queue[tuple[int, str]] = queue.Queue()
        self._speaking = threading.Event()
        self._lock = threading.Lock()
        threading.Thread(target=self._run, daemon=True, name="habla").start()

    def say(self, text: str) -> None:
        clean = clean_for_speech(text)
        if not clean:
            return
        with self._lock:
            self.generation += 1
            self._speaking.set()
            self._queue.put((self.generation, clean))
        self._on_change()

    def stop(self) -> None:
        """Calla lo que suena y descarta lo pendiente."""
        with self._lock:
            self._cancelled = self.generation

    def busy(self) -> bool:
        return self._speaking.is_set()

    def _run(self) -> None:
        try:
            voice = self._voice_factory(self.rate)
        except Exception as e:  # noqa: BLE001
            voice = None
            print(f"[Sin voz: {e}. Sigo respondiendo por escrito.]")
        while True:
            generation, text = self._queue.get()
            if voice is not None and generation > self._cancelled:
                try:
                    voice.Speak(text, SVSF_ASYNC)
                    while not voice.WaitUntilDone(100):
                        if generation <= self._cancelled:
                            voice.Speak("", SVSF_ASYNC | SVSF_PURGE)
                            break
                except Exception as e:  # noqa: BLE001
                    print(f"[No pude hablar: {e}]")
            with self._lock:
                finished = self._queue.empty()
                if finished:
                    self._speaking.clear()
            if finished:
                self._on_change()


class Listener(threading.Thread):
    """Escucha y entrega las órdenes que vienen tras la palabra de activación; se puede apagar."""

    def __init__(self, cfg, speaker: Speaker, on_command, on_notice, on_awake, on_heard=None, follow_up=None,
                 on_partial=None):
        super().__init__(daemon=True, name="escucha")
        self.cfg = cfg
        self.speaker = speaker
        self.on_command = on_command
        self.on_notice = on_notice
        self.on_awake = on_awake
        self.on_heard = on_heard or (lambda text: None)  # todo lo transcrito, para diagnosticar
        self.follow_up = follow_up or (lambda: False)  # True: vale una frase sin «Jarvis» (seguir la charla)
        self.level = 0.0  # volumen del micro; un segundo PyAudio en otro hilo tumba PortAudio
        self.on_partial = on_partial or (lambda text: None)  # la orden según se va oyendo, antes de cerrarla
        self._enabled = threading.Event()
        self._enabled.set()

    @property
    def enabled(self) -> bool:
        return self._enabled.is_set()

    def set_enabled(self, value: bool) -> None:
        if value:
            self._enabled.set()
        else:
            self._enabled.clear()

    def run(self) -> None:
        try:
            import speech_recognition as sr
        except ImportError as e:
            self.on_notice(f"Sin reconocimiento de voz ({e}); sigo solo por texto.")
            return
        while True:
            self._enabled.wait()
            try:
                self._listen(sr)
            except Exception as e:  # noqa: BLE001 — micrófono ocupado o desconectado
                self.on_notice(f"Micrófono no disponible ({e}); reintento en 10 s.")
                time.sleep(10)

    def _listen(self, sr) -> None:
        # Al apagar el micro se sale del bloque y Windows deja de marcarlo en uso.
        recognizer = sr.Recognizer()
        recognizer.pause_threshold = 0.8
        recognizer.dynamic_energy_threshold = True
        awaiting_until = 0.0  # tras oír solo «Jarvis», la siguiente frase es la orden
        with sr.Microphone() as source:
            source.stream = MeteredStream(source.stream, self._set_level)
            recognizer.adjust_for_ambient_noise(source, duration=1)
            while self._enabled.is_set():
                if awaiting_until and time.monotonic() > awaiting_until:
                    awaiting_until = 0.0
                    self.on_awake(False)
                if self.speaker.busy():
                    source.stream.read(source.CHUNK)  # se descarta: es Jarvis hablando
                    continue
                generation = self.speaker.generation
                try:
                    audio = recognizer.listen(source, timeout=5, phrase_time_limit=15)
                except sr.WaitTimeoutError:
                    continue
                self.level = 0.0  # mientras Google transcribe no se lee el micro
                if not self._enabled.is_set() or self.speaker.busy() or self.speaker.generation != generation:
                    continue
                try:
                    heard = recognizer.recognize_google(audio, language=self.cfg.language)
                except sr.UnknownValueError:
                    continue
                except sr.RequestError as e:
                    self.on_notice(f"El reconocimiento de voz no responde ({e}).")
                    time.sleep(5)
                    continue

                self.on_heard(heard)
                command = extract_command(heard, self.cfg.wake_words)
                if awaiting_until:
                    awaiting_until = 0.0
                    self.on_awake(False)
                    if command is None:
                        command = heard.strip(PUNCTUATION)
                if command is None and (self.cfg.always_listening or self.follow_up()):
                    command = heard.strip(PUNCTUATION)
                    words = re.sub(r"[^\w ]", "", normalize(command)).split()
                    if len(command) < 2 or all(w in FILLERS for w in words):  # «eh», «eh oye»: ruido, no orden
                        continue
                if command is None:
                    continue
                if command == "":
                    awaiting_until = time.monotonic() + 8
                    self.on_awake(True)
                    winsound.Beep(880, 150)
                    continue
                self.on_partial(command)
                self.on_command(self._gather(recognizer, source, sr, command))
        self.level = 0.0
        if awaiting_until:
            self.on_awake(False)

    def _set_level(self, value: float) -> None:
        self.level = value

    def _gather(self, recognizer, source, sr, first: str) -> str:
        """Junta las frases que siguen a la orden: se habla a trozos y Google corta en cada pausa."""
        parts = [first]
        # Lo que cierra la orden es el silencio total: la pausa que ya cortó la frase más esta espera.
        wait = max(1.0, self.cfg.end_silence - recognizer.pause_threshold)
        while True:
            try:
                audio = recognizer.listen(source, timeout=wait, phrase_time_limit=15)
                more = recognizer.recognize_google(audio, language=self.cfg.language)
            except (sr.WaitTimeoutError, sr.UnknownValueError, sr.RequestError):
                return " ".join(parts)
            self.on_heard(more)
            parts.append(more.strip(PUNCTUATION))
            self.on_partial(" ".join(parts))
