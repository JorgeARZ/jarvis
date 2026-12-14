"""Utilidades de texto y fechas compartidas."""
import unicodedata
from datetime import datetime

DAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def normalize(text: str) -> str:
    """Minúsculas y sin tildes, para comparar lo dicho o escrito con nombres."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c)).strip()


def spoken_datetime(moment: datetime) -> str:
    return f"{DAYS[moment.weekday()]} {moment:%d/%m} a las {moment:%H:%M}"
