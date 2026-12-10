"""
Leitura do estado do PC com psutil (ja e dependencia da v5).

cpu_percent e o uso por processo precisam de duas leituras: a primeira
chamada "arma" o contador. Por isso os objetos Process ficam em cache entre
chamadas e startup() faz a primeira leitura.
"""
from __future__ import annotations

import os
import platform
import sys
import threading
import time
from typing import Any

import psutil

_lock = threading.Lock()
_procs: dict[int, psutil.Process] = {}
_net_prev: tuple[float, int, int] | None = None
_disk_io_prev: tuple[float, int, int] | None = None


def system_disk() -> str:
    if sys.platform == "win32":
        return os.environ.get("SystemDrive", "C:") + "\\"
    return "/"


def prime() -> None:
    psutil.cpu_percent(interval=None)
    top_processes()


def _rate(prev, now: float, a: int, b: int):
    if prev is None or now <= prev[0]:
        return None, None
    dt = now - prev[0]
    return max(0.0, (a - prev[1]) / dt), max(0.0, (b - prev[2]) / dt)


def _temperature() -> float | None:
    fn = getattr(psutil, "sensors_temperatures", None)
    if fn is None:
        return None
    try:
        temps = fn() or {}
    except Exception:
        return None
    best = None
    for name in ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "acpitz"):
        for t in temps.get(name, []):
            if t.current and (best is None or t.current > best):
                best = t.current
        if best is not None:
            return round(best, 1)
    return None


def _battery() -> dict | None:
    fn = getattr(psutil, "sensors_battery", None)
    try:
        b = fn() if fn else None
    except Exception:
        b = None
    if b is None:
        return None
    return {"percent": round(b.percent, 1), "plugged": bool(b.power_plugged),
            "secs_left": b.secsleft if isinstance(b.secsleft, int) and b.secsleft > 0 else None}


def disks() -> list[dict]:
    out, seen = [], set()
    for part in psutil.disk_partitions(all=False):
        if part.mountpoint in seen or "cdrom" in part.opts or part.fstype in ("squashfs", "", "tmpfs"):
            continue
        if part.mountpoint.startswith(("/snap/", "/boot/efi", "/var/snap")):
            continue
        seen.add(part.mountpoint)
        try:
            u = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        out.append({"mount": part.mountpoint, "device": part.device, "fstype": part.fstype,
                    "total": u.total, "used": u.used, "free": u.free, "percent": u.percent,
                    "system": os.path.normcase(part.mountpoint) == os.path.normcase(system_disk())})
    return out


def top_processes(limit: int = 10, sort: str = "cpu") -> list[dict]:
    """Processos com mais CPU ou memoria. Uso de CPU normalizado para 0-100."""
    ncpu = psutil.cpu_count() or 1
    rows = []
    with _lock:
        alive = set()
        for p in psutil.process_iter(["pid", "name", "username", "memory_info", "create_time"]):
            pid = p.info["pid"]
            alive.add(pid)
            cached = _procs.get(pid)
            if cached is None or cached.info.get("create_time") != p.info.get("create_time"):
                _procs[pid] = cached = p
                cached.info = p.info
            try:
                cpu = cached.cpu_percent(interval=None) / ncpu
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
            mem = p.info.get("memory_info")
            rows.append({"pid": pid, "name": p.info.get("name") or "?",
                         "user": p.info.get("username"), "cpu": round(cpu, 1),
                         "rss": mem.rss if mem else 0})
        for pid in list(_procs):
            if pid not in alive:
                del _procs[pid]
    key = "rss" if sort == "mem" else "cpu"
    rows.sort(key=lambda r: r[key], reverse=True)
    total = psutil.virtual_memory().total
    for r in rows:
        r["mem_percent"] = round(r["rss"] / total * 100, 1) if total else 0.0
    return rows[:limit]


def snapshot(top: int = 8) -> dict[str, Any]:
    global _net_prev, _disk_io_prev
    now = time.time()
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    freq = None
    try:
        f = psutil.cpu_freq()
        freq = round(f.current) if f else None
    except Exception:
        pass
    net = psutil.net_io_counters()
    up, down = _rate(_net_prev, now, net.bytes_sent, net.bytes_recv)
    _net_prev = (now, net.bytes_sent, net.bytes_recv)
    read = write = None
    try:
        io = psutil.disk_io_counters()
        if io:
            read, write = _rate(_disk_io_prev, now, io.read_bytes, io.write_bytes)
            _disk_io_prev = (now, io.read_bytes, io.write_bytes)
    except Exception:
        pass
    try:
        load = [round(x, 2) for x in psutil.getloadavg()]
    except (AttributeError, OSError):
        load = None
    return {
        "ts": now,
        "os": {"system": platform.system(), "release": platform.release(), "node": platform.node(),
               "boot_time": psutil.boot_time(), "uptime_s": int(now - psutil.boot_time())},
        "cpu": {"percent": psutil.cpu_percent(interval=None),
                "per_core": psutil.cpu_percent(interval=None, percpu=True),
                "cores": psutil.cpu_count(logical=False), "threads": psutil.cpu_count(),
                "freq_mhz": freq, "load": load, "temp_c": _temperature()},
        "ram": {"total": vm.total, "used": vm.total - vm.available, "available": vm.available,
                "percent": vm.percent},
        "swap": {"total": sw.total, "used": sw.used, "percent": sw.percent},
        "disks": disks(),
        "disk_io": {"read_bps": read, "write_bps": write},
        "net": {"up_bps": up, "down_bps": down},
        "battery": _battery(),
        "processes": {"count": len(psutil.pids()), "top": top_processes(top)},
    }
