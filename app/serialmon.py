"""Flash firmware and talk to boards over USB serial (PlatformIO upload + pyserial monitor)."""
from __future__ import annotations

import re
import subprocess
import sys
import threading
from pathlib import Path

from .firmware import FW_DIR
from .cad import _slug

OPEN: dict[str, "serial.Serial"] = {}        # port -> open Serial (monitor); closed before flashing
_lock = threading.Lock()

BOARD_HINTS = [(r"CP210|Silicon Labs", "ESP32 / ESP8266 dev board (CP210x)"), (r"CH340|CH910|wch", "ESP32 / Arduino clone (CH340)"),
               (r"USB JTAG|Espressif|303A", "ESP32-S3 / C3 native USB"), (r"Arduino|2341", "Arduino"),
               (r"FTDI|0403", "FTDI USB-serial"), (r"RP2040|2E8A|Pico", "Raspberry Pi Pico"), (r"STM|0483", "STM32")]


def list_ports() -> list[dict]:
    import serial.tools.list_ports as lp
    out = []
    for p in lp.comports():
        text = f"{p.description} {p.hwid} {p.manufacturer or ''}"
        hint = next((h for pat, h in BOARD_HINTS if re.search(pat, text, re.I)), "")
        out.append({"port": p.device, "description": p.description, "hwid": p.hwid, "board_hint": hint})
    return out


def close(port: str) -> None:
    with _lock:
        s = OPEN.pop(port, None)
    if s:
        try:
            s.close()
        except Exception:
            pass


def open_port(port: str, baud: int):
    import serial
    close(port)
    s = serial.Serial(port, baudrate=int(baud), timeout=0.2)
    with _lock:
        OPEN[port] = s
    return s


def send(port: str, text: str, newline: str = "\n") -> None:
    with _lock:
        s = OPEN.get(port)
    if not s:
        raise ValueError(f"{port} is not open: start the monitor first")
    s.write((text + newline).encode("utf-8"))


def flash_process(project: str, port: str | None):
    """Start `pio run -t upload` for a FORGE firmware project; returns the Popen (stdout merged, line-buffered)."""
    root = FW_DIR / _slug(project)
    if not (root / "platformio.ini").exists():
        raise ValueError(f"no firmware project '{project}' (build it with firmware_project first)")
    if port:
        close(port)                                    # the monitor would block the upload
    cmd = [sys.executable, "-m", "platformio", "run", "-d", str(root), "-t", "upload"]
    if port:
        cmd += ["--upload-port", port]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                            encoding="utf-8", errors="replace")
