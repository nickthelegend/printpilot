"""Marlin (and most RepRap firmwares) over USB serial: a stock Ender 3 / Ender 3 V2 / CR-10, Anycubic, Artillery, ...
plugged into this computer. EXPERIMENTAL.

The print is streamed line by line from this computer (with line numbers and checksums, resending on request), so the
computer must stay on, awake and connected for the whole print, and this command keeps running until the print ends.
For anything long, OctoPrint or Klipper on a Raspberry Pi is far more reliable: use those drivers instead.
"""
from __future__ import annotations

import os
import re
import time

from .base import Printer, PrinterError, Status


def checksum_line(n: int, cmd: str) -> str:
    """'N<n> <cmd>*<checksum>' as Marlin expects (XOR of every byte before '*')."""
    body = f"N{n} {cmd}"
    cs = 0
    for ch in body.encode():
        cs ^= ch
    return f"{body}*{cs}"


def clean(line: str) -> str:
    return line.split(";", 1)[0].strip()


class MarlinSerial(Printer):
    kind = "marlin-serial"

    def __init__(self, name, host=None, port=None, baud=115200, **opts):
        super().__init__(name, host or port or "", **opts)
        self.port = port or host
        self.baud = int(baud)
        if not self.port:
            raise PrinterError(f"{name}: marlin-serial needs 'port' (COM3, /dev/ttyUSB0, ...)")

    def _open(self):
        try:
            import serial
        except ImportError as e:
            raise PrinterError("the marlin-serial driver needs pyserial: pip install 'printpilot[serial]'") from e
        try:
            s = serial.Serial(self.port, self.baud, timeout=2)
        except Exception as e:
            raise PrinterError(f"{self.name}: cannot open {self.port} ({e})") from e
        time.sleep(2)                       # most boards reset when the port opens
        s.reset_input_buffer()
        return s

    def status(self) -> Status:
        s = self._open()
        try:
            s.write(b"M105\n")
            end, txt = time.time() + 5, ""
            while time.time() < end and "ok" not in txt:
                txt += s.readline().decode("utf-8", "replace")
        finally:
            s.close()
        m = re.search(r"T:([\d.]+)\s*/([\d.]+).*?B:([\d.]+)\s*/([\d.]+)", txt)
        if not m:
            return Status("unknown", message=txt.strip()[:120] or "no answer to M105")
        t, tt, b, bt = map(float, m.groups())
        return Status("idle", nozzle=t, nozzle_target=tt, bed=b, bed_target=bt,
                      message="streaming printer: state is only known while printpilot is printing")

    def upload(self, path, remote_name=None) -> str:
        # nothing to upload: the file is streamed from this computer when it starts
        if not os.path.exists(path):
            raise PrinterError(f"{path} not found")
        return os.path.abspath(path)

    def start(self, remote_name, slot=None, progress=None) -> None:
        if slot is not None:
            raise PrinterError("marlin-serial streams the file as sliced; no slot selection")
        with open(remote_name, encoding="utf-8", errors="replace") as fh:
            lines = [c for c in (clean(l) for l in fh) if c]
        s = self._open()
        sent: dict[int, str] = {}
        try:
            s.write((checksum_line(0, "M110 N0") + "\n").encode())
            self._wait_ok(s, sent)
            n = 0
            for i, cmd in enumerate(lines):
                n += 1
                sent[n] = checksum_line(n, cmd)
                s.write((sent[n] + "\n").encode())
                self._wait_ok(s, sent)
                if progress and i % 200 == 0:
                    progress(i / len(lines))
        finally:
            s.close()

    @staticmethod
    def _wait_ok(s, sent, timeout=600):
        end = time.time() + timeout
        while time.time() < end:
            line = s.readline().decode("utf-8", "replace").strip()
            if not line:
                continue
            low = line.lower()
            if low.startswith("ok"):
                return
            m = re.match(r"(?:resend|rs)[: ]+n?:?(\d+)", low)
            if m and int(m.group(1)) in sent:
                s.write((sent[int(m.group(1))] + "\n").encode())
            elif low.startswith("error") and "resend" not in low and "checksum" not in low and "line number" not in low:
                raise PrinterError(f"printer error: {line}")
        raise PrinterError("no 'ok' from the printer for 10 minutes")
