"""Sample hardware outside the window thread."""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
import traceback
from collections import deque
from pathlib import Path

import psutil

from .diagnostics import log

POLL_SECONDS = 1.25
HISTORY_LEN = 48


def clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


EXCLUDED_NET = (
    "loopback",
    "tun",
    "tap",
    "wintun",
    "vpn",
    "teredo",
    "isatap",
    "pseudo",
    "bluetooth",
    "virtual",
    "vmware",
    "hyper-v",
    "vethernet",
    "docker",
    "tailscale",
    "zerotier",
    "wireguard",
    "utun",
    "radmin",
    "hamachi",
    "openvpn",
    "npcap",
)


def pick_network() -> dict:
    """Byte counters for physical-ish interfaces (avoid loopback / VPN double-counting)."""
    try:
        per = psutil.net_io_counters(pernic=True) or {}
        stats = psutil.net_if_stats() or {}
    except Exception:
        per, stats = {}, {}
    recv = sent = 0
    chosen = False
    for name, io in per.items():
        low = name.lower()
        if any(token in low for token in EXCLUDED_NET):
            continue
        st = stats.get(name)
        if st is not None and not st.isup:
            continue
        recv += int(io.bytes_recv)
        sent += int(io.bytes_sent)
        chosen = True
    if not chosen:
        try:
            io = psutil.net_io_counters()
            return {"recv": int(io.bytes_recv), "sent": int(io.bytes_sent)}
        except Exception:
            return {"recv": 0, "sent": 0}
    return {"recv": recv, "sent": sent}


def _gpu_exe() -> str | None:
    root = os.environ.get("SystemRoot", r"C:\Windows")
    for candidate in (
        Path(root) / "System32" / "nvidia-smi.exe",
        Path(r"C:\Program Files\NVIDIA Corporation\NVSMI\nvidia-smi.exe"),
    ):
        if candidate.exists():
            return str(candidate)
    # Do not execute a file from the widget's directory on startup.
    cwd = Path.cwd()
    for entry in os.get_exec_path():
        directory = Path(entry)
        if directory.is_absolute() and directory != cwd:
            candidate = directory / "nvidia-smi.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def query_gpu() -> dict | None:
    exe = _gpu_exe()
    if not exe:
        return None
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    except Exception:
        si = None
    try:
        proc = subprocess.run(
            [
                exe,
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            startupinfo=si,
        )
    except Exception:
        return None
    if proc.returncode:
        return None
    line = next((x.strip() for x in (proc.stdout or "").splitlines() if x.strip()), "")
    if not line:
        return None
    parts = [p.strip() for p in line.split(",")]
    if len(parts) < 4:
        return None

    def num(text: str) -> float:
        try:
            return float(re.sub(r"[^\d.\-]", "", text))
        except Exception:
            return 0.0

    temp = num(parts[3])
    return {
        "percent": round(clamp(num(parts[0])), 1),
        "mem_used_mb": int(round(num(parts[1]))),
        "mem_total_mb": int(round(num(parts[2]))),
        "temp_c": int(round(temp)) if temp > 0 else None,
    }


class Collector:
    """Samples CPU / RAM / GPU / disk / network on a background thread."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.stop_event = threading.Event()
        self.cpu_history: deque[float] = deque([0.0] * HISTORY_LEN, maxlen=HISTORY_LEN)
        self._first_cpu = True
        self._net_prev: dict | None = None
        self._net_prev_t: float | None = None
        self._boot_time = None
        self._tick = 0
        self._gpu_last: dict | None = None
        self._gpu_probe_at = 0
        self._disk_last = {
            "drive": (os.environ.get("SystemDrive") or "C:").rstrip("\\/") or "C:",
            "percent": 0.0,
        }
        self._disk_path = self._disk_last["drive"] + "\\"
        self._version = 0
        self._snapshot = self._blank()
        self._thread = threading.Thread(target=self._run, name="collector", daemon=True)

    def _blank(self) -> dict:
        return {
            "version": 0,
            "ts": time.time(),
            "uptime": 0.0,
            "cpu": {"percent": 0.0, "history": [0.0] * HISTORY_LEN},
            "mem": {"percent": 0.0, "used_gb": 0.0, "total_gb": 0.0},
            "gpu": None,
            "disk": dict(self._disk_last),
            "net": {"down_bps": 0.0, "up_bps": 0.0},
        }

    def start(self) -> None:
        self._thread.start()

    def snapshot(self) -> dict:
        with self.lock:
            return self._snapshot

    def _run(self) -> None:
        try:
            psutil.cpu_percent(interval=None)
            self._net_prev = pick_network()
            self._net_prev_t = time.monotonic()
            self.stop_event.wait(0.4)
            while not self.stop_event.is_set():
                started = time.monotonic()
                try:
                    self._sample()
                except Exception:
                    log("sample error: " + traceback.format_exc())
                elapsed = time.monotonic() - started
                self.stop_event.wait(max(0.05, POLL_SECONDS - elapsed))
        except Exception:
            log("collector crashed: " + traceback.format_exc())

    def _sample(self) -> None:
        self._tick += 1
        now = time.time()
        mono = time.monotonic()

        try:
            cpu_percent = round(clamp(psutil.cpu_percent(interval=None)), 1)
        except Exception:
            cpu_percent = 0.0
        if self._first_cpu:
            self._first_cpu = False
            self.cpu_history = deque([cpu_percent] * HISTORY_LEN, maxlen=HISTORY_LEN)
        else:
            self.cpu_history.append(cpu_percent)

        try:
            vm = psutil.virtual_memory()
            mem = {
                "percent": round(clamp(float(vm.percent)), 1),
                "used_gb": round((vm.total - vm.available) / (1024**3), 1),
                "total_gb": round(vm.total / (1024**3), 1),
            }
        except Exception:
            mem = {"percent": 0.0, "used_gb": 0.0, "total_gb": 0.0}

        if self._tick == 1 or self._tick % 8 == 1:
            try:
                du = psutil.disk_usage(self._disk_path)
                self._disk_last = {
                    "drive": self._disk_last["drive"],
                    "percent": round(clamp(float(du.percent)), 1),
                }
            except Exception:
                pass

        net_now = pick_network()
        down = up = 0.0
        if self._net_prev is not None and self._net_prev_t is not None:
            dt = max(0.05, mono - self._net_prev_t)
            down = max(0.0, (net_now["recv"] - self._net_prev["recv"]) / dt)
            up = max(0.0, (net_now["sent"] - self._net_prev["sent"]) / dt)
        self._net_prev = net_now
        self._net_prev_t = mono

        # Query once per period, including startup. Discard stale data on failure.
        if self._tick >= self._gpu_probe_at:
            self._gpu_last = query_gpu()
            self._gpu_probe_at = self._tick + (4 if self._gpu_last else 8)

        try:
            if self._boot_time is None or self._tick % 48 == 0:
                self._boot_time = psutil.boot_time()
            uptime = max(0.0, now - self._boot_time)
        except Exception:
            uptime = 0.0

        self._version += 1
        snap = {
            "version": self._version,
            "ts": now,
            "uptime": round(uptime, 1),
            "cpu": {"percent": cpu_percent, "history": [round(v, 1) for v in self.cpu_history]},
            "mem": mem,
            "gpu": dict(self._gpu_last) if self._gpu_last else None,
            "disk": dict(self._disk_last),
            "net": {"down_bps": round(down, 1), "up_bps": round(up, 1)},
        }
        with self.lock:
            self._snapshot = snap
        self.ready.set()
