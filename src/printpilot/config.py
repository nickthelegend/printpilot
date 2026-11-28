"""printers.toml: where the printers live. Default ~/.config/printpilot/printers.toml (override: PRINTPILOT_CONFIG).

    [printers.voron]
    type = "moonraker"
    host = "192.168.1.50"
    model = "voron-2.4-350"

    [printers.p1s]
    type = "bambu"
    host = "192.168.1.60"
    serial = "01P00A000000000"
    access_code = "env:BAMBU_P1S_CODE"     # read from an environment variable instead of the file

Secrets can be written as "env:NAME" so they stay out of the file.
"""
from __future__ import annotations

import os
import tomllib

from .drivers.base import PrinterError

# Build volume (x, y, z mm) by model, for the off-the-bed check. 'bed = [x, y, z]' in printers.toml overrides.
BEDS = {
    "bambu-x1": (256, 256, 256), "bambu-x1c": (256, 256, 256), "bambu-p1s": (256, 256, 256), "bambu-p1p": (256, 256, 256),
    "bambu-p2s": (256, 256, 256), "bambu-a1": (256, 256, 256), "bambu-a1-mini": (180, 180, 180), "bambu-h2d": (325, 320, 325),
    "creality-k1": (220, 220, 250), "creality-k1c": (220, 220, 250), "creality-k1-max": (300, 300, 300),
    "creality-k2-plus": (350, 350, 350), "creality-k2": (260, 260, 260), "creality-k2-pro": (300, 300, 300),
    "creality-hi": (260, 260, 300), "creality-sparkx-i7": (260, 260, 255),
    "creality-ender-3": (220, 220, 250), "creality-ender-3-v2": (220, 220, 250), "creality-ender-3-v3": (220, 220, 250),
    "creality-ender-3-v3-se": (220, 220, 250), "creality-ender-3-v3-ke": (220, 220, 240), "creality-ender-5": (220, 220, 300),
    "creality-cr-10": (300, 300, 400),
    "prusa-mk4": (250, 210, 220), "prusa-mk4s": (250, 210, 220), "prusa-mk3s": (250, 210, 210), "prusa-mini": (180, 180, 180),
    "prusa-xl": (360, 360, 360), "prusa-core-one": (250, 220, 270),
    "elegoo-neptune-4": (225, 225, 265), "elegoo-neptune-4-pro": (225, 225, 265), "elegoo-neptune-4-max": (420, 420, 480),
    "sovol-sv06": (220, 220, 250), "sovol-sv07": (220, 220, 250), "sovol-sv08": (350, 350, 345),
    "voron-0.2": (120, 120, 120), "voron-2.4-250": (250, 250, 250), "voron-2.4-300": (300, 300, 300),
    "voron-2.4-350": (350, 350, 340), "voron-trident-300": (300, 300, 250),
    "anycubic-kobra-2": (220, 220, 250), "anycubic-kobra-3": (250, 250, 260),
    "flashforge-adventurer-5m": (220, 220, 220),
}


def path() -> str:
    return os.environ.get("PRINTPILOT_CONFIG") or os.path.join(os.path.expanduser("~"), ".config", "printpilot", "printers.toml")


def load() -> dict:
    p = path()
    if not os.path.exists(p):
        return {}
    with open(p, "rb") as f:
        data = tomllib.load(f)
    return data.get("printers", {})


def resolve(cfg: dict) -> dict:
    out = {}
    for k, v in cfg.items():
        if isinstance(v, str) and v.startswith("env:"):
            var = v[4:]
            if var not in os.environ:
                raise PrinterError(f"environment variable {var} (for '{k}') is not set")
            v = os.environ[var]
        out[k] = v
    return out


def get(name: str) -> dict:
    printers = load()
    if name not in printers:
        known = ", ".join(sorted(printers)) or "none yet"
        raise PrinterError(f"no printer called {name!r} in {path()} (known: {known}). Add one: printpilot add {name} --type ...")
    return resolve(printers[name])


def bed_of(cfg: dict) -> tuple | None:
    if cfg.get("bed"):
        b = cfg["bed"]
        return tuple(float(x) for x in (b if isinstance(b, (list, tuple)) else str(b).lower().split("x")))
    return BEDS.get(str(cfg.get("model", "")).lower())


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return '"' + str(v).replace("\\", "\\\\").replace('"', '\\"') + '"'


def save_printer(name: str, cfg: dict) -> str:
    printers = load()
    printers[name] = cfg
    p = path()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    lines = ["# printpilot printers. Secrets may be written as \"env:VARIABLE\".", ""]
    for n, c in printers.items():
        lines.append(f'[printers."{n}"]')
        lines += [f"{k} = {_toml_value(v)}" for k, v in c.items()]
        lines.append("")
    with open(p, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return p
