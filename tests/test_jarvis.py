"""Pruebas sin red, API, micro ni altavoz: herramientas, memoria, escucha, voz, núcleo y cerebro."""
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

from jarvis import tools
from jarvis.app import claim_single_instance
from jarvis.brain import Brain
from jarvis.config import Config
from jarvis.core import Assistant
from jarvis.gui import Api
from jarvis.store import JsonList
from jarvis.tools import Toolbox, best_match
from jarvis.voice import Speaker, clean_for_speech, extract_command


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "tiempo agotado"
        time.sleep(0.01)


@pytest.fixture
def toolbox(tmp_path):
    cfg = Config(apps={"calculadora": "calc.exe"})
    return Toolbox(cfg, JsonList(tmp_path / "m.json"), JsonList(tmp_path / "r.json"))


def use(name, **input):
    return NS(type="tool_use", id=f"tu_{name}", name=name, input=input)


# --- Escucha ---

@pytest.mark.parametrize("heard, expected", [
    ("Jarvis abre Spotify", "abre Spotify"),
    ("oye Jarvis, ¿qué tiempo hace?", "qué tiempo hace"),
    ("Jarvis", ""),
    ("oye jarvis", ""),
    ("abre Spotify Jarvis", "abre Spotify"),
    ("hola Jarvis", "hola"),
    ("pon música", None),
    ("Yarvis sube el volumen", "sube el volumen"),
    ("jarvis jarvis ya", "ya"),
])
def test_extract_command(heard, expected):
    assert extract_command(heard, ["jarvis", "yarvis"]) == expected


def test_single_instance():
    name = "Local\\JarvisPrueba"
    first = claim_single_instance(name)
    assert first is not None
    assert claim_single_instance(name) is None


def test_clean_for_speech():
    assert clean_for_speech("**Hola** mira https://x.com/a ya") == "Hola mira ya"


# --- Almacén ---

def test_jsonlist_persists_and_removes(tmp_path):
    store = JsonList(tmp_path / "x.json")
    first = store.add(texto="a")
    store.add(texto="b")
    assert store.remove(first["id"])["texto"] == "a"
    assert [i["texto"] for i in JsonList(tmp_path / "x.json").all()] == ["b"]
    assert store.remove(99) is None


def test_jsonlist_corrupt_file_is_reported(tmp_path):
    path = tmp_path / "x.json"
    path.write_text("{roto", encoding="utf-8")
    with pytest.raises(RuntimeError, match="dañado"):
        JsonList(path)


# --- Herramientas ---

def test_unknown_tool_and_bad_input_return_errors(toolbox):
    assert toolbox.run(use("inexistente"))["is_error"]
    assert toolbox.run(use("guardar_recuerdo", otra=1))["is_error"]


def test_reminders(toolbox):
    future = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
    ok = toolbox.run(use("crear_recordatorio", mensaje="llamar", fecha_hora=future))
    assert not ok["is_error"] and "Recordatorio 1" in ok["content"]
    assert toolbox.run(use("crear_recordatorio", mensaje="x", fecha_hora="2020-01-01 10:00"))["is_error"]
    assert toolbox.run(use("crear_recordatorio", mensaje="x", fecha_hora="mañana"))["is_error"]
    assert "llamar" in toolbox.run(use("listar_recordatorios"))["content"]
    assert not toolbox.run(use("borrar_recordatorio", numero=1))["is_error"]
    assert toolbox.run(use("borrar_recordatorio", numero=1))["is_error"]


def test_memories(toolbox):
    assert "recuerdo 1" in toolbox.run(use("guardar_recuerdo", texto="Vive en Sevilla"))["content"]
    assert not toolbox.run(use("olvidar_recuerdo", numero=1))["is_error"]
    assert toolbox.memories.all() == []


def test_open_url_and_blocked_executable(toolbox, tmp_path, monkeypatch):
    opened = []
    monkeypatch.setattr(tools.webbrowser, "open", opened.append)
    monkeypatch.setattr(tools.os, "startfile", opened.append)
    assert not toolbox.run(use("abrir", objetivo="www.youtube.com"))["is_error"]
    script = tmp_path / "malo.bat"
    script.write_text("echo", encoding="utf-8")
    assert toolbox.run(use("abrir", objetivo=str(script)))["is_error"]
    assert not toolbox.run(use("abrir", objetivo=str(tmp_path)))["is_error"]
    assert not toolbox.run(use("abrir", objetivo="Calculadora"))["is_error"]
    assert opened == ["https://www.youtube.com", tmp_path, "calc.exe"]


def test_open_start_app(toolbox, monkeypatch):
    apps = [{"Name": "Spotify", "AppID": "Spotify.Id"}, {"Name": "Desinstalar Spotify", "AppID": "U"}]
    launched = []
    monkeypatch.setattr(tools, "list_start_apps", lambda: apps)
    monkeypatch.setattr(tools.subprocess, "Popen", launched.append)
    assert toolbox.run(use("abrir", objetivo="spotify"))["content"] == "Abriendo Spotify."
    assert launched == [["explorer.exe", "shell:AppsFolder\\Spotify.Id"]]
    assert toolbox.run(use("abrir", objetivo="programa que no existe"))["is_error"]


def test_close_program_protects_windows(toolbox, monkeypatch):
    monkeypatch.setattr(tools, "running_images", lambda: ["explorer.exe", "chrome.exe"])
    calls = []
    monkeypatch.setattr(tools.subprocess, "run", lambda args, **kw: calls.append(args) or NS(returncode=0, stdout="", stderr=""))
    assert toolbox.run(use("cerrar_programa", nombre="explorer"))["is_error"]
    assert not toolbox.run(use("cerrar_programa", nombre="Google Chrome"))["is_error"]
    assert calls == [["taskkill", "/IM", "chrome.exe"]]


def test_best_match():
    names = ["msedge.exe", "msedgewebview2.exe", "WINWORD.EXE", "Code.exe"]
    assert best_match("edge", names) == "msedge.exe"
    assert best_match("word", names) == "WINWORD.EXE"
    assert best_match("zz", names) is None


def test_volume(toolbox, monkeypatch):
    presses = []
    monkeypatch.setattr(tools, "_press", lambda key, times: presses.append((key, times)))
    toolbox.run(use("volumen", accion="fijar", cantidad=30))
    toolbox.run(use("volumen", accion="subir", cantidad=0))
    toolbox.run(use("volumen", accion="bajar", cantidad=500))
    assert presses == [(tools.VK_VOLUME_DOWN, 50), (tools.VK_VOLUME_UP, 15),
                       (tools.VK_VOLUME_UP, 5), (tools.VK_VOLUME_DOWN, 50)]


def test_weather(toolbox, monkeypatch):
    geo = {"results": [
        {"name": "Valencia", "admin1": "Carabobo", "country": "Venezuela", "latitude": 10, "longitude": -68},
        {"name": "Valencia", "admin1": "Comunidad Valenciana", "country": "España", "latitude": 39.4, "longitude": -0.4},
    ]}
    forecast = {
        "current": {"temperature_2m": 18.4, "apparent_temperature": 17.6, "relative_humidity_2m": 60,
                    "weather_code": 2, "wind_speed_10m": 12.2},
        "daily": {"time": ["a", "b", "c"], "weather_code": [61, 0, 95], "temperature_2m_max": [20, 22, 19],
                  "temperature_2m_min": [10, 11, None], "precipitation_probability_max": [80, None, 40]},
    }
    urls = []
    monkeypatch.setattr(tools, "_get_json", lambda url: urls.append(url) or (geo if "geocoding" in url else forecast))
    text = toolbox.run(use("clima", ciudad="Valencia, España"))["content"]
    assert text.startswith("Valencia, Comunidad Valenciana, España. Ahora: parcialmente nublado, 18 °C")
    assert "Pasado mañana: tormenta" in text and "mínima ? °C" in text and "lluvia ? %" in text
    assert "latitude=39.4" in urls[1]


# --- Cerebro ---

class FakeClient:
    """Devuelve respuestas guionizadas y guarda lo que se le envió."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.sent = []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kwargs):
        self.sent.append({**kwargs, "messages": list(kwargs["messages"])})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def text(t):
    return NS(type="text", text=t)


def test_brain_runs_tools_and_keeps_history(toolbox):
    client = FakeClient([
        NS(stop_reason="tool_use", content=[NS(type="thinking", thinking=""), use("guardar_recuerdo", texto="Se llama Ana")]),
        NS(stop_reason="end_turn", content=[text("Encantado, "), text("Ana.")]),
    ])
    brain = Brain(Config(), toolbox, client=client)
    assert brain.ask("Me llamo Ana") == "Encantado, Ana."
    assert [m["role"] for m in brain.messages] == ["user", "assistant", "user", "assistant"]
    assert brain.messages[2]["content"][0]["tool_use_id"] == "tu_guardar_recuerdo"
    assert toolbox.memories.all()[0]["texto"] == "Se llama Ana"
    assert client.sent[0]["fallbacks"] == "default" and client.sent[0]["output_config"] == {"effort": "low"}
    assert client.sent[0]["messages"][0]["content"].startswith("[")


def test_brain_pause_turn_and_refusal(toolbox):
    client = FakeClient([
        NS(stop_reason="pause_turn", content=[NS(type="server_tool_use")]),
        NS(stop_reason="refusal", content=[]),
    ])
    brain = Brain(Config(), toolbox, client=client)
    assert brain.ask("algo") == "Lo siento, con eso no puedo ayudarte."
    assert len(client.sent) == 2
    assert [m["role"] for m in brain.messages] == ["user", "assistant"]


def test_brain_reports_tools_in_use(toolbox):
    used = []
    client = FakeClient([
        NS(stop_reason="tool_use", content=[use("listar_recordatorios")]),
        NS(stop_reason="pause_turn", content=[NS(type="server_tool_use")]),
        NS(stop_reason="end_turn", content=[text("Nada.")]),
    ])
    Brain(Config(), toolbox, client=client, on_tool=used.append).ask("¿qué tengo?")
    assert used == ["listar_recordatorios", "web_search"]


def test_brain_resets_after_idle(toolbox):
    client = FakeClient([NS(stop_reason="end_turn", content=[text("uno")]),
                         NS(stop_reason="end_turn", content=[text("dos")])])
    brain = Brain(Config(idle_minutes=30), toolbox, client=client)
    brain.ask("hola")
    toolbox.memories.add(texto="nuevo dato", fecha="hoy")
    brain.last_activity -= timedelta(hours=1)
    brain.ask("sigo")
    assert len(client.sent[1]["messages"]) == 1
    assert "nuevo dato" in client.sent[1]["system"]


# --- Voz (con una voz falsa: no suena nada) ---

class FakeVoice:
    def __init__(self):
        self.spoken, self.purged = [], 0
        self.done = threading.Event()

    def Speak(self, text, flags):
        if flags & 2:
            self.purged += 1
            self.done.set()
        else:
            self.spoken.append(text)

    def WaitUntilDone(self, ms):
        return self.done.wait(ms / 1000)


def test_speaker_stop_cuts_current_and_pending():
    voice, changes = FakeVoice(), []
    speaker = Speaker(on_change=lambda: changes.append(speaker.busy()), voice_factory=lambda rate: voice)
    speaker.say("uno")
    wait_for(lambda: voice.spoken == ["uno"])
    speaker.say("dos")
    speaker.stop()
    wait_for(lambda: not speaker.busy())
    assert voice.spoken == ["uno"] and voice.purged == 1
    speaker.say("tres")  # tras callar, lo nuevo sí se dice
    wait_for(lambda: not speaker.busy() and voice.spoken == ["uno", "tres"])
    assert changes[0] is True and changes[-1] is False


# --- Núcleo ---

class FakeUI:
    def __init__(self):
        self.messages, self.states = [], []

    def message(self, role, text):
        self.messages.append((role, text))

    def state(self, name, label, detail):
        self.states.append((name, detail))


def assistant_with(tmp_path, responses):
    ui = FakeUI()
    return Assistant(Config(), ui, voice=False, client=FakeClient(responses), data_dir=tmp_path), ui


def test_assistant_answers_and_shows_states(tmp_path):
    assistant, ui = assistant_with(tmp_path, [
        NS(stop_reason="tool_use", content=[use("guardar_recuerdo", texto="Le gusta el jazz")]),
        NS(stop_reason="end_turn", content=[text("Anotado.")]),
    ])
    assistant.submit("me gusta el jazz")
    assistant.request_exit()
    assistant.run()
    assert ui.messages == [("tu", "me gusta el jazz"), ("jarvis", "Anotado.")]
    assert ui.states == [("thinking", ""), ("thinking", "Guardando en memoria"), ("idle", "Escribe tu petición")]


def test_assistant_local_commands_skip_the_api(tmp_path):
    assistant, ui = assistant_with(tmp_path, [])
    assistant.submit("Nueva conversación")
    assistant.submit("¡Salir!")
    assistant.run()  # vuelve solo, sin request_exit
    assert [role for role, _ in ui.messages] == ["tu", "jarvis", "tu", "jarvis"]
    assert ui.messages[-1] == ("jarvis", "Hasta luego.")


def test_assistant_explains_connection_errors(tmp_path):
    error = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages"))
    assistant, ui = assistant_with(tmp_path, [error])
    assistant.submit("hola")
    assistant.request_exit()
    assistant.run()
    assert "No consigo conectar" in ui.messages[-1][1]


def test_assistant_explains_missing_credit(tmp_path):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    error = anthropic.BadRequestError(
        "Your credit balance is too low to access the Anthropic API.",
        response=httpx2.Response(400, request=request), body=None,
    )
    assistant, ui = assistant_with(tmp_path, [error])
    assistant.submit("hola")
    assistant.request_exit()
    assistant.run()
    assert "no tiene saldo" in ui.messages[-1][1]
    assert not any(role == "sistema" for role, _ in ui.messages)


def test_notice_is_not_repeated(tmp_path):
    assistant, ui = assistant_with(tmp_path, [])
    assistant.notice("Sin red")
    assistant.notice("Sin red")
    assert ui.messages == [("sistema", "Sin red")]


def test_telemetry(tmp_path):
    assistant, _ = assistant_with(tmp_path, [])
    api = Api(assistant)
    readings = []
    for _ in range(2):  # cada lectura desde un hilo nuevo, como las pide la ventana
        worker = threading.Thread(target=lambda: readings.append(api.telemetry()))
        time.sleep(0.5)
        worker.start()
        worker.join()
    data = readings[-1]
    assert {"cpu", "ram", "battery", "net", "uptime", "gpu", "disks", "reminders", "memories"} <= set(data)
    assert 0 < data["cpu"] <= 100 and 0 <= data["ram"] <= 100 and data["uptime"] > 0
    assert all(d["totalGb"] >= 1 for d in data["disks"])  # sin particiones diminutas


# --- Puente de voz para el mod de Claude Code ---

def test_speaking_flag_follows_the_file(tmp_path):
    from jarvis.puente import SpeakingFlag
    flag = SpeakingFlag(tmp_path / "hablando")
    assert not flag.busy() and flag.generation == 0  # sin archivo: en silencio
    (tmp_path / "hablando").write_text("1", encoding="utf-8")
    first = flag.generation
    assert flag.busy()
    time.sleep(0.02)
    (tmp_path / "hablando").write_text("0", encoding="utf-8")
    assert not flag.busy() and flag.generation != first  # la escucha descarta lo oído mientras hablaba


def test_follow_up_window_serves_one_phrase(tmp_path):
    from jarvis.puente import FollowUpWindow
    path = tmp_path / "seguir"
    window = FollowUpWindow(path)
    assert not window()  # sin archivo: hace falta «Jarvis»
    path.write_text(str(time.time() + 10), encoding="utf-8")
    assert window() and not window()  # una frase por ventana
    time.sleep(0.02)
    path.write_text(str(time.time() - 1), encoding="utf-8")
    assert not window()  # caducada
    time.sleep(0.02)
    path.write_text("0", encoding="utf-8")
    assert not window()  # cerrada mientras piensa


def test_split_sentences_for_quicker_speech():
    from jarvis.puente import split_sentences
    assert split_sentences("Hola. ¿Qué tal? Bien!  Fin") == ["Hola.", "¿Qué tal?", "Bien!", "Fin"]
    assert split_sentences("sin punto") == ["sin punto"]


def test_mic_level_for_the_sphere():
    from array import array
    from jarvis.voice import rms_level
    assert rms_level(b"") == 0.0
    assert rms_level(array("h", [0] * 100).tobytes()) == 0.0
    assert rms_level(array("h", [16000, -16000] * 50).tobytes()) == 1.0  # voz fuerte: tope
    assert 0 < rms_level(array("h", [1000, -1000] * 50).tobytes()) < 0.5


def test_cpu_temperature_from_sensor_tree():
    from jarvis.telemetria import find_cpu_temperature, parse_celsius
    assert parse_celsius("45,5 °C") == 45.5 and parse_celsius("") is None
    tree = {"Text": "PC", "Children": [
        {"Text": "AMD Ryzen 5", "ImageURL": "images_icon/cpu.png", "Children": [
            {"Text": "Temperatures", "Children": [
                {"Text": "Core #1", "Value": "51,0 °C"},
                {"Text": "Core (Tctl/Tdie)", "Value": "48,5 °C", "Type": "Temperature"},
            ]},
            {"Text": "Load", "Children": [{"Text": "CPU Total", "Value": "12,0 %"}]},
        ]},
        {"Text": "GTX 1650", "ImageURL": "images_icon/nvidia.png", "Children": [
            {"Text": "GPU Core", "Value": "60,0 °C"}]},
    ]}
    assert find_cpu_temperature(tree) == 48.5  # Tctl antes que los núcleos; la GPU no cuenta
    assert find_cpu_temperature({"Text": "PC", "Children": []}) is None


def test_stop_flag_only_counts_after_the_phrase_started(tmp_path):
    from jarvis.puente import StopFlag
    (tmp_path / "callar").write_text(str(time.time() - 5), encoding="utf-8")  # silencio pedido antes
    flag = StopFlag(tmp_path)
    assert not flag()
    (tmp_path / "callar").write_text(str(time.time() + 0.01), encoding="utf-8")
    assert flag()
    assert not StopFlag(None)()


def test_now_playing_card():
    from datetime import datetime, timedelta, timezone
    from jarvis.musica import Media, app_name, describe
    assert app_name("Chrome") == "Chrome" and app_name("Spotify.exe") == "Spotify" and app_name("") == ""
    now = datetime(2026, 11, 12, 22, 0, tzinfo=timezone.utc)
    song = describe("Chrome", "AURA", "Pablo Antonio", 4, timedelta(seconds=60), timedelta(seconds=200),
                    now - timedelta(seconds=10), now)
    assert song == {"app": "Chrome", "title": "AURA", "artist": "Pablo Antonio", "playing": True,
                    "position": 70.0, "duration": 200.0}  # sonando: se suma lo que va desde el último cambio
    paused = describe("Chrome", "AURA", None, 5, timedelta(seconds=60), timedelta(seconds=200), now - timedelta(hours=1), now)
    assert paused["position"] == 60.0 and not paused["playing"] and paused["artist"] == ""
    assert describe("Chrome", "x", "", 4, timedelta(seconds=190), timedelta(seconds=200), now - timedelta(hours=1), now)["position"] == 200.0
    assert describe("Chrome", "", "", 4, timedelta(0), timedelta(0), None) is None  # sin título: no suena nada
    media = Media()
    media._session = None  # una orden desconocida ni llega a tocar Windows
    media.press("borrar")


def test_tray_hides_and_brings_back_the_window():
    from jarvis.cara import Tray, tray_image
    image = tray_image(32)
    assert image.size == (32, 32) and image.getpixel((16, 16))[3] == 255  # el núcleo se ve

    calls = []
    window = NS(hide=lambda: calls.append("hide"), show=lambda: calls.append("show"),
                restore=lambda: calls.append("restore"), destroy=lambda: calls.append("destroy"))
    tray = Tray(window)
    tray.hide()
    assert tray.hidden and calls == ["hide"]
    tray.show()
    assert not tray.hidden and calls == ["hide", "show", "restore"]  # vuelve a su tamaño, no minimizada
