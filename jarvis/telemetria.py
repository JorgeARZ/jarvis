"""Telemetría del PC para las ventanas: CPU, RAM, GPU, discos, red y tiempo encendido."""
import json
import re
import subprocess
import threading
import time
import urllib.request

import psutil

GPU_QUERY = "name,temperature.gpu,utilization.gpu,memory.used,memory.total"


def gpu_stats() -> dict | None:
    """GPU NVIDIA vía nvidia-smi (viene con el driver): nombre, °C, uso y memoria en MB. None si no hay."""
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={GPU_QUERY}", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        name, temp, util, used, total = (part.strip() for part in result.stdout.splitlines()[0].split(","))
        return {"name": name, "temp": float(temp), "util": float(util), "memUsed": float(used), "memTotal": float(total)}
    except (OSError, subprocess.TimeoutExpired, IndexError, ValueError):
        return None


SENSORS_URL = "http://127.0.0.1:8085/data.json"  # servidor local de LibreHardwareMonitor


def parse_celsius(value) -> float | None:
    match = re.search(r"-?\d+(?:[.,]\d+)?", str(value or ""))
    return float(match.group().replace(",", ".")) if match else None


def find_cpu_temperature(tree: dict) -> float | None:
    """En el árbol de LibreHardwareMonitor, la temperatura de la CPU: paquete o Tctl antes que los núcleos."""
    found: list[tuple[int, float]] = []

    def walk(node: dict, in_cpu: bool) -> None:
        in_cpu = in_cpu or "cpu" in str(node.get("ImageURL", "")).lower()
        value = str(node.get("Value", ""))
        if in_cpu and (node.get("Type") == "Temperature" or value.endswith("°C")):
            celsius = parse_celsius(value)
            name = str(node.get("Text", "")).lower()
            rank = 0 if re.search(r"package|tctl|tdie", name) else 1 if "average" in name else 2
            if celsius is not None and celsius > 0:
                found.append((rank, celsius))
        for child in node.get("Children") or []:
            walk(child, in_cpu)

    walk(tree, False)
    if not found:
        return None
    best_rank = min(rank for rank, _ in found)
    return max(celsius for rank, celsius in found if rank == best_rank)


def cpu_temperature() -> float | None:
    """Windows solo da la temperatura de la CPU con privilegios: se lee de LibreHardwareMonitor si está abierto."""
    try:
        with urllib.request.urlopen(SENSORS_URL, timeout=1) as response:
            return find_cpu_temperature(json.load(response))
    except (OSError, ValueError):
        return None


def disk_stats() -> list[dict]:
    disks = []
    for partition in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except OSError:
            continue  # lector vacío o unidad desconectada
        if usage.total >= 1e9:  # fuera particiones de recuperación y unidades diminutas
            disks.append({"name": partition.device.rstrip("\\"), "percent": usage.percent,
                          "freeGb": usage.free / 1e9, "totalGb": usage.total / 1e9})
    return disks


class Telemetry:
    """Lecturas por diferencia entre llamadas; sirve desde cualquier hilo."""

    def __init__(self):
        self._lock = threading.Lock()
        self._last_cpu: tuple[float, float] | None = None
        self._last_net: tuple[int, float] | None = None
        self._has_gpu = True  # sin nvidia-smi se deja de preguntar
        self._cpu()  # primera muestra, para que la siguiente lectura tenga con qué comparar

    def _cpu(self) -> float:
        # psutil.cpu_percent lleva la cuenta por hilo, y cada llamada de una página llega en uno distinto.
        times = psutil.cpu_times()
        total = sum(times)
        busy = total - times.idle
        previous, self._last_cpu = self._last_cpu, (busy, total)
        if previous is None or total <= previous[1]:
            return 0.0
        return max(0.0, min(100.0, 100 * (busy - previous[0]) / (total - previous[1])))

    def read(self) -> dict:
        with self._lock:
            battery = psutil.sensors_battery()
            received, now = psutil.net_io_counters().bytes_recv, time.monotonic()
            rate = 0.0
            if self._last_net:
                rate = max(0.0, (received - self._last_net[0]) / max(now - self._last_net[1], 0.001))
            self._last_net = (received, now)
            memory = psutil.virtual_memory()
            gpu = gpu_stats() if self._has_gpu else None
            self._has_gpu = gpu is not None
            return {
                "cpu": self._cpu(),
                "cpuTemp": cpu_temperature(),
                "ram": memory.percent,
                "ramUsedGb": memory.used / 1e9,
                "ramTotalGb": memory.total / 1e9,
                "gpu": gpu,
                "disks": disk_stats(),
                "battery": None if battery is None else {"percent": battery.percent, "plugged": battery.power_plugged},
                "net": rate,
                "uptime": time.time() - psutil.boot_time(),
            }
