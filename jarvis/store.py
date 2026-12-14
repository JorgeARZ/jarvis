"""Persistencia en JSON para recuerdos y recordatorios."""
import json
import os
import threading
from pathlib import Path


class JsonList:
    """Lista de dicts con id numérico, guardada en disco tras cada cambio."""

    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        self._items = self._load()

    def _load(self) -> list[dict]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except json.JSONDecodeError as e:
            raise RuntimeError(f"{self.path} está dañado; arréglalo o bórralo: {e}") from e

    def _save(self) -> None:
        # Escritura atómica: un corte a mitad no deja el archivo a medias.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._items, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def all(self) -> list[dict]:
        with self._lock:
            return [dict(item) for item in self._items]

    def add(self, **fields) -> dict:
        with self._lock:
            item = {"id": max((i["id"] for i in self._items), default=0) + 1, **fields}
            self._items.append(item)
            self._save()
            return dict(item)

    def remove(self, item_id: int) -> dict | None:
        with self._lock:
            for index, item in enumerate(self._items):
                if item["id"] == item_id:
                    self._items.pop(index)
                    self._save()
                    return item
        return None

    def pop_where(self, predicate) -> list[dict]:
        """Quita y devuelve los elementos que cumplen la condición."""
        with self._lock:
            matched = [item for item in self._items if predicate(item)]
            if matched:
                self._items = [item for item in self._items if not predicate(item)]
                self._save()
            return matched
