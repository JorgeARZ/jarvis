"""Lo que suena en el PC (YouTube en el navegador, Spotify…), por los controles multimedia de Windows."""
import asyncio
import threading
from datetime import datetime, timedelta, timezone

PLAYING = 4  # GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
APPS = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "spotify": "Spotify", "opera": "Opera", "brave": "Brave"}
ACTIONS = ("anterior", "pausa", "siguiente")


def app_name(app_id: str) -> str:
    """'Chrome', 'Spotify.exe' o un AppUserModelID largo → un nombre corto."""
    low = (app_id or "").lower()
    for key, name in APPS.items():
        if key in low:
            return name
    return (app_id or "").split("!")[-1].removesuffix(".exe")[:20]


def describe(app_id: str, title: str, artist: str, status: int, position: timedelta, end: timedelta,
             updated: datetime | None, now: datetime | None = None) -> dict | None:
    """Lo que enseña la tarjeta. None si no hay título: no suena nada."""
    if not title:
        return None
    playing = int(status) == PLAYING
    pos, duration = position.total_seconds(), end.total_seconds()
    if playing and updated is not None and duration > 0:
        # Windows da la posición del último cambio (play, salto…): se le suma lo que lleva sonando desde entonces.
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=timezone.utc)
        pos += max(0.0, ((now or datetime.now(timezone.utc)) - updated).total_seconds())
    if duration > 0:
        pos = min(pos, duration)
    return {"app": app_name(app_id), "title": title, "artist": artist or "", "playing": playing,
            "position": round(pos, 1), "duration": round(duration, 1)}


class Media:
    """Lee y maneja la sesión multimedia actual desde cualquier hilo: la API de Windows es asíncrona."""

    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._manager = None
        threading.Thread(target=self._loop.run_forever, daemon=True, name="musica").start()

    def _call(self, make_coro):
        try:
            return asyncio.run_coroutine_threadsafe(make_coro(), self._loop).result(timeout=3)
        except Exception:  # noqa: BLE001 — sin winrt, sin sesión o Windows ocupado: la tarjeta se oculta
            return None

    async def _session(self):
        if self._manager is None:
            from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
            self._manager = await Manager.request_async()
        return self._manager.get_current_session()

    async def _read(self) -> dict | None:
        session = await self._session()
        if session is None:
            return None
        props = await session.try_get_media_properties_async()
        timeline = session.get_timeline_properties()
        return describe(session.source_app_user_model_id, props.title, props.artist,
                        session.get_playback_info().playback_status, timeline.position, timeline.end_time,
                        timeline.last_updated_time)

    def read(self) -> dict | None:
        return self._call(self._read)

    def press(self, action: str) -> None:
        if action not in ACTIONS:
            return

        async def run() -> None:
            session = await self._session()
            if session is None:
                return
            if action == "pausa":
                await session.try_toggle_play_pause_async()
            elif action == "siguiente":
                await session.try_skip_next_async()
            else:
                await session.try_skip_previous_async()

        self._call(run)
