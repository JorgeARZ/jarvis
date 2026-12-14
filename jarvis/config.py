"""Configuración de Jarvis: config.json y la clave de API en .env."""
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "datos"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
WINDOW_TITLE = "Jarvis · Asistente personal"  # también sirve para encontrar la ventana ya abierta


@dataclass
class Config:
    language: str = "es-ES"
    wake_words: list[str] = field(default_factory=lambda: ["jarvis"])
    effort: str = "low"
    voice_rate: int = 1
    idle_minutes: int = 30
    apps: dict[str, str] = field(default_factory=dict)
    headphones: bool = False  # con auriculares el micro no oye la voz: se escucha también mientras habla
    neural_voice: str = ""  # voz neuronal de Microsoft (edge-tts); vacía, la de Windows
    voice_pitch: str = "+0Hz"
    always_listening: bool = False  # modo conversación: toda frase es una orden, sin decir «Jarvis»
    end_silence: float = 2.5  # segundos callado que dan la orden por terminada


def load_config(path: Path = ROOT / "config.json") -> Config:
    raw = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    cfg = Config(
        language=raw.get("idioma", "es-ES"),
        wake_words=raw.get("palabras_activacion") or ["jarvis"],
        effort=raw.get("esfuerzo", "low"),
        voice_rate=int(raw.get("velocidad_voz", 1)),
        idle_minutes=int(raw.get("minutos_conversacion", 30)),
        apps=raw.get("aplicaciones", {}),
        headphones=bool(raw.get("auriculares", False)),
        neural_voice=raw.get("voz", ""),
        voice_pitch=raw.get("tono_voz", "+0Hz"),
        always_listening=bool(raw.get("conversacion_continua", False)),
        end_silence=float(raw.get("silencio_para_terminar", 2.5)),
    )
    if cfg.effort not in EFFORTS:
        raise ValueError(f"config.json: 'esfuerzo' debe ser uno de: {', '.join(EFFORTS)}")
    return cfg


def load_env(path: Path = ROOT / ".env") -> None:
    """Carga las líneas CLAVE=valor de .env sin pisar variables ya definidas."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, value = line.strip().partition("=")
        key = key.strip()
        if sep and key and not key.startswith("#") and not os.environ.get(key):
            os.environ[key] = value.strip().strip("\"'")
