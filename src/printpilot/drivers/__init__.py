"""Printer drivers, by the 'type' used in printers.toml."""
from __future__ import annotations

from .base import NotSupported, Printer, PrinterError, Slot, Status

DRIVERS = {
    "moonraker": ("moonraker", "Moonraker"),
    "klipper": ("moonraker", "Moonraker"),
    "creality": ("creality", "Creality"),
    "bambu": ("bambu", "Bambu"),
    "octoprint": ("octoprint", "OctoPrint"),
    "prusalink": ("prusalink", "PrusaLink"),
    "prusa": ("prusalink", "PrusaLink"),
    "duet": ("duet", "Duet"),
    "marlin-serial": ("marlin_serial", "MarlinSerial"),
    "serial": ("marlin_serial", "MarlinSerial"),
}


def make(name: str, cfg: dict) -> Printer:
    kind = cfg.get("type")
    if kind not in DRIVERS:
        raise PrinterError(f"{name}: unknown type {kind!r}; use one of {', '.join(sorted(set(DRIVERS)))}")
    import importlib
    mod, cls = DRIVERS[kind]
    driver = getattr(importlib.import_module(f".{mod}", __name__), cls)
    opts = {k: v for k, v in cfg.items() if k not in ("type", "bed", "notes", "model")}
    host = opts.pop("host", None)
    return driver(name, host, **opts)


__all__ = ["DRIVERS", "make", "NotSupported", "Printer", "PrinterError", "Slot", "Status"]
