"""Herramientas de Jarvis: controlar el PC, el tiempo, la memoria y los recordatorios."""
import csv
import ctypes
import difflib
import io
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import date, datetime
from pathlib import Path

from .store import JsonList
from .util import normalize, spoken_datetime


class ToolError(Exception):
    """Fallo que vuelve a Claude como resultado con is_error, para que lo explique o reintente."""


def _tool(name: str, description: str, properties: dict | None = None) -> dict:
    properties = properties or {}
    return {
        "name": name,
        "description": description,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        },
    }


DEFINITIONS = [
    _tool(
        "abrir",
        "Abre un programa instalado, una web o una carpeta del PC.",
        {"objetivo": {
            "type": "string",
            "description": "Nombre del programa ('spotify', 'calculadora'), URL completa con https://, "
                           "carpeta conocida (escritorio, descargas, documentos, imagenes, musica, videos) "
                           "o ruta absoluta.",
        }},
    ),
    _tool(
        "cerrar_programa",
        "Cierra un programa abierto de forma normal; si tiene algo sin guardar, el propio programa preguntará.",
        {"nombre": {"type": "string", "description": "Nombre del programa o de su proceso: 'chrome', 'winword'."}},
    ),
    _tool(
        "volumen",
        "Cambia el volumen general del PC.",
        {
            "accion": {
                "type": "string",
                "enum": ["subir", "bajar", "fijar", "silenciar"],
                "description": "'silenciar' alterna entre silencio y sonido.",
            },
            "cantidad": {
                "type": "integer",
                "description": "Porcentaje a subir o bajar, o nivel final con 'fijar' (0-100). "
                               "0 con 'silenciar', o si no dijeron cuánto.",
            },
        },
    ),
    _tool(
        "clima",
        "Tiempo actual y previsión de hoy y los dos días siguientes.",
        {"ciudad": {"type": "string", "description": "Ciudad, con el país tras una coma si es ambigua: 'Valencia, España'."}},
    ),
    _tool(
        "guardar_recuerdo",
        "Guarda un dato duradero sobre el usuario para tenerlo en futuras conversaciones.",
        {"texto": {"type": "string", "description": "El dato en una frase: 'Vive en Sevilla'."}},
    ),
    _tool(
        "olvidar_recuerdo",
        "Borra un recuerdo guardado.",
        {"numero": {"type": "integer", "description": "Número del recuerdo."}},
    ),
    _tool(
        "crear_recordatorio",
        "Programa un aviso hablado para una fecha y hora local.",
        {
            "mensaje": {"type": "string", "description": "Qué hay que recordar."},
            "fecha_hora": {"type": "string", "description": "Fecha y hora local absoluta: 'AAAA-MM-DD HH:MM' o 'AAAA-MM-DD HH:MM:SS'."},
        },
    ),
    _tool("listar_recordatorios", "Lista los recordatorios pendientes con su número."),
    _tool(
        "borrar_recordatorio",
        "Cancela un recordatorio pendiente.",
        {"numero": {"type": "integer", "description": "Número del recordatorio."}},
    ),
]

WEB_SEARCH = {"type": "web_search_20260209", "name": "web_search", "max_uses": 5}

# Por ruta solo se abren carpetas y documentos: un ejecutable podría venir de una página web maliciosa.
BLOCKED_SUFFIXES = {
    ".exe", ".bat", ".cmd", ".com", ".ps1", ".vbs", ".vbe", ".js", ".jse", ".wsf", ".wsh",
    ".msi", ".msc", ".scr", ".lnk", ".url", ".reg", ".hta", ".cpl", ".jar", ".pif",
}
KNOWN_FOLDERS = {
    "escritorio": "Desktop", "descargas": "Downloads", "documentos": "Documents",
    "imagenes": "Pictures", "musica": "Music", "videos": "Videos",
}
PROTECTED_PROCESSES = {
    "explorer.exe", "svchost.exe", "csrss.exe", "winlogon.exe", "lsass.exe", "services.exe",
    "smss.exe", "wininit.exe", "dwm.exe", "system", "python.exe", "pythonw.exe", "py.exe",
}
UNINSTALLER = re.compile(r"uninstall|desinstal", re.I)
NO_WINDOW = subprocess.CREATE_NO_WINDOW
VK_VOLUME_MUTE, VK_VOLUME_DOWN, VK_VOLUME_UP = 0xAD, 0xAE, 0xAF

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search?"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast?"
WEATHER_CODES = {
    0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado", 3: "nublado",
    45: "niebla", 48: "niebla con escarcha", 51: "llovizna débil", 53: "llovizna", 55: "llovizna intensa",
    56: "llovizna helada", 57: "llovizna helada intensa", 61: "lluvia débil", 63: "lluvia", 65: "lluvia fuerte",
    66: "lluvia helada", 67: "lluvia helada fuerte", 71: "nevada débil", 73: "nevada", 75: "nevada fuerte",
    77: "granizo fino", 80: "chubascos débiles", 81: "chubascos", 82: "chubascos fuertes",
    85: "chubascos de nieve", 86: "chubascos de nieve fuertes", 95: "tormenta",
    96: "tormenta con granizo", 99: "tormenta con granizo fuerte",
}


def best_match(query: str, names: list[str]) -> str | None:
    """El nombre que mejor encaja: igual, empieza igual, lo contiene (el más corto) o se parece."""
    key = normalize(query)
    pool = {normalize(name): name for name in names if name}
    if not key:
        return None
    if key in pool:
        return pool[key]
    for test in (lambda n: n.startswith(key), lambda n: len(key) >= 3 and key in n):
        hits = [n for n in pool if test(n)]
        if hits:
            return pool[min(hits, key=len)]
    close = difflib.get_close_matches(key, list(pool), n=1, cutoff=0.75)
    return pool[close[0]] if close else None


def list_start_apps() -> list[dict]:
    """Programas del menú Inicio (escritorio y de la Tienda), con el AppID para lanzarlos."""
    command = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
               "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress")
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, timeout=30, creationflags=NO_WINDOW,
        )
        data = json.loads(result.stdout.decode("utf-8-sig") or "[]")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return []
    return data if isinstance(data, list) else [data]


def running_images() -> list[str]:
    result = subprocess.run(
        ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, encoding="oem",
        errors="replace", timeout=15, creationflags=NO_WINDOW,
    )
    return sorted({row[0] for row in csv.reader(io.StringIO(result.stdout)) if row})


def _press(virtual_key: int, times: int) -> None:
    for _ in range(times):
        ctypes.windll.user32.keybd_event(virtual_key, 0, 0, 0)
        ctypes.windll.user32.keybd_event(virtual_key, 0, 2, 0)  # 2 = soltar tecla
        time.sleep(0.005)


def _get_json(url: str) -> dict:
    request = urllib.request.Request(url, headers={"User-Agent": "jarvis-asistente/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise ToolError(f"No pude consultar el servicio del tiempo: {e}") from e


def _number(value) -> str:
    return "?" if value is None else f"{value:.0f}"


class Toolbox:
    """Definiciones que se envían a Claude y la ejecución local de cada herramienta."""

    def __init__(self, cfg, memories: JsonList, reminders: JsonList):
        self.cfg = cfg
        self.memories = memories
        self.reminders = reminders
        self.definitions = [*DEFINITIONS, WEB_SEARCH]
        self._start_apps: list[dict] | None = None
        self._handlers = {
            "abrir": self.open_target,
            "cerrar_programa": self.close_program,
            "volumen": self.volume,
            "clima": self.weather,
            "guardar_recuerdo": self.save_memory,
            "olvidar_recuerdo": self.forget_memory,
            "crear_recordatorio": self.create_reminder,
            "listar_recordatorios": self.list_reminders,
            "borrar_recordatorio": self.delete_reminder,
        }

    def run(self, block) -> dict:
        """Ejecuta un tool_use y devuelve su tool_result; un fallo se le cuenta a Claude, no rompe el bucle."""
        handler = self._handlers.get(block.name)
        try:
            if handler is None:
                raise ToolError(f"Herramienta desconocida: {block.name}")
            content, is_error = handler(**block.input), False
        except ToolError as e:
            content, is_error = str(e), True
        except Exception as e:  # noqa: BLE001
            content, is_error = f"Fallo inesperado: {e}", True
        return {"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": is_error}

    # --- PC ---

    def open_target(self, objetivo: str) -> str:
        target = objetivo.strip().strip('"')
        if not target:
            raise ToolError("Falta decir qué abrir.")
        if re.match(r"^(https?://|www\.)", target, re.I):
            url = target if target.lower().startswith("http") else "https://" + target
            webbrowser.open(url)
            return f"Abierta la web {url}."
        folder = KNOWN_FOLDERS.get(normalize(target))
        path = Path.home() / folder if folder else Path(os.path.expandvars(target)).expanduser()
        if path.is_absolute() and path.exists():
            if path.is_file() and path.suffix.lower() in BLOCKED_SUFFIXES:
                raise ToolError("Por seguridad no abro ejecutables ni scripts por ruta; pídeme el programa por su nombre.")
            os.startfile(path)
            return f"Abierto {path}."
        if folder:
            raise ToolError(f"No existe la carpeta {path}.")
        return self._launch_app(target)

    def _launch_app(self, name: str) -> str:
        for alias, command in self.cfg.apps.items():
            if normalize(alias) == normalize(name):
                os.startfile(command)
                return f"Abriendo {alias}."
        app = self._find_start_app(name, refresh=False) or self._find_start_app(name, refresh=True)
        if app is None:
            raise ToolError(f"No encontré ningún programa instalado llamado '{name}'.")
        # Vía explorer: el programa arranca con el entorno del escritorio, no con el de Jarvis.
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app['AppID']}"])
        return f"Abriendo {app['Name']}."

    def _find_start_app(self, name: str, refresh: bool) -> dict | None:
        if self._start_apps is None or refresh:
            self._start_apps = list_start_apps()
        wants_uninstaller = bool(UNINSTALLER.search(name))
        apps = {a["Name"]: a for a in self._start_apps
                if a.get("Name") and a.get("AppID") and wants_uninstaller == bool(UNINSTALLER.search(a["Name"]))}
        match = best_match(name, list(apps))
        return apps[match] if match else None

    def close_program(self, nombre: str) -> str:
        images = running_images()
        words = nombre.split()
        # «Google Chrome» o «Microsoft Word»: si el nombre entero no encaja, se prueba la última palabra.
        image = best_match(nombre, images) or (best_match(words[-1], images) if len(words) > 1 else None)
        if image is None:
            raise ToolError(f"No hay ningún programa abierto que encaje con '{nombre}'. "
                            "Prueba con el nombre del proceso, como 'chrome' o 'winword'.")
        if image.lower() in PROTECTED_PROCESSES:
            raise ToolError(f"No cierro {image}: es parte de Windows o de mí mismo.")
        result = subprocess.run(
            ["taskkill", "/IM", image], capture_output=True, encoding="oem",
            errors="replace", timeout=15, creationflags=NO_WINDOW,
        )
        if result.returncode != 0:
            raise ToolError(f"Windows no pudo cerrar {image}: {(result.stderr or result.stdout).strip()}")
        return f"Pedido el cierre de {image}."

    def volume(self, accion: str, cantidad: int) -> str:
        # Cada pulsación de las teclas de volumen mueve un 2 %.
        steps = round(max(0, min(100, int(cantidad))) / 2)
        if accion == "silenciar":
            _press(VK_VOLUME_MUTE, 1)
            return "Silencio alternado."
        if accion == "fijar":
            _press(VK_VOLUME_DOWN, 50)
            _press(VK_VOLUME_UP, steps)
            return f"Volumen al {steps * 2} %."
        if accion in ("subir", "bajar"):
            steps = steps or 5
            _press(VK_VOLUME_UP if accion == "subir" else VK_VOLUME_DOWN, steps)
            return f"Volumen {'subido' if accion == 'subir' else 'bajado'} un {steps * 2} %."
        raise ToolError(f"Acción de volumen desconocida: {accion}")

    # --- Tiempo ---

    def weather(self, ciudad: str) -> str:
        place, latitude, longitude = self._geocode(ciudad)
        query = urllib.parse.urlencode({
            "latitude": latitude, "longitude": longitude, "timezone": "auto", "forecast_days": 3,
            "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        })
        data = _get_json(FORECAST_URL + query)
        now, daily = data["current"], data["daily"]
        lines = [
            f"{place}. Ahora: {WEATHER_CODES.get(now['weather_code'], 'cielo variable')}, "
            f"{_number(now['temperature_2m'])} °C (sensación {_number(now['apparent_temperature'])}), "
            f"viento {_number(now['wind_speed_10m'])} km/h, humedad {_number(now['relative_humidity_2m'])} %."
        ]
        for index, label in enumerate(("Hoy", "Mañana", "Pasado mañana")[: len(daily["time"])]):
            rain = daily["precipitation_probability_max"][index]
            lines.append(
                f"{label}: {WEATHER_CODES.get(daily['weather_code'][index], 'cielo variable')}, "
                f"máxima {_number(daily['temperature_2m_max'][index])} °C, "
                f"mínima {_number(daily['temperature_2m_min'][index])} °C, "
                f"probabilidad de lluvia {_number(rain)} %."
            )
        return "\n".join(lines)

    def _geocode(self, query: str) -> tuple[str, float, float]:
        name, _, hint = query.partition(",")
        params = urllib.parse.urlencode({"name": name.strip(), "count": 10, "language": "es", "format": "json"})
        results = _get_json(GEOCODING_URL + params).get("results") or []
        if not results:
            raise ToolError(f"No encontré la ciudad '{query}'.")
        hint = normalize(hint)
        chosen = next(
            (r for r in results if hint and hint in normalize(" ".join(str(r.get(k, "")) for k in ("country", "admin1", "admin2")))),
            results[0],
        )
        label = ", ".join(x for x in (chosen.get("name"), chosen.get("admin1"), chosen.get("country")) if x)
        return label, chosen["latitude"], chosen["longitude"]

    # --- Memoria ---

    def save_memory(self, texto: str) -> str:
        item = self.memories.add(texto=texto.strip(), fecha=date.today().isoformat())
        return f"Guardado como recuerdo {item['id']}."

    def forget_memory(self, numero: int) -> str:
        item = self.memories.remove(numero)
        if item is None:
            raise ToolError(f"No existe el recuerdo {numero}.")
        return f"Olvidado: {item['texto']}"

    # --- Recordatorios ---

    def create_reminder(self, mensaje: str, fecha_hora: str) -> str:
        text = fecha_hora.strip().replace("T", " ")
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                when = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        else:
            raise ToolError("Fecha no válida; usa 'AAAA-MM-DD HH:MM'.")
        if when <= datetime.now():
            raise ToolError(f"Esa hora ({spoken_datetime(when)}) ya pasó.")
        item = self.reminders.add(mensaje=mensaje.strip(), cuando=when.isoformat(timespec="seconds"))
        return f"Recordatorio {item['id']} para el {spoken_datetime(when)}."

    def list_reminders(self) -> str:
        items = sorted(self.reminders.all(), key=lambda i: i["cuando"])
        if not items:
            return "No hay recordatorios pendientes."
        return "\n".join(
            f"{i['id']}: {spoken_datetime(datetime.fromisoformat(i['cuando']))}: {i['mensaje']}" for i in items
        )

    def delete_reminder(self, numero: int) -> str:
        item = self.reminders.remove(numero)
        if item is None:
            raise ToolError(f"No existe el recordatorio {numero}.")
        return f"Cancelado: {item['mensaje']}"
