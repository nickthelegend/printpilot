"""The interface every printer driver implements, and the common status shape."""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field


class PrinterError(Exception):
    """Something the printer refused or we could not do. The message is meant for a person."""


class NotSupported(PrinterError):
    pass


@dataclass
class Status:
    state: str                      # idle | printing | paused | finished | cancelled | error | busy | offline | unknown
    file: str | None = None
    progress: float | None = None   # 0..1
    nozzle: float | None = None
    nozzle_target: float | None = None
    bed: float | None = None
    bed_target: float | None = None
    time_left_s: float | None = None
    message: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def idle(self) -> bool:
        return self.state in ("idle", "finished", "cancelled")

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("raw")
        return d


@dataclass
class Slot:
    """A filament slot for multi-material units (Creality CFS, Bambu AMS). unit is 1-based, index is 0-based."""
    unit: int = 1
    index: int = 0
    external: bool = False

    @classmethod
    def parse(cls, text: str | None) -> "Slot | None":
        """'B', '2', '1B', '2:3', 'ext'. Letters A-D and numbers 1-4 name the slot within a unit."""
        if text in (None, ""):
            return None
        t = str(text).strip().upper()
        if t in ("EXT", "EXTERNAL", "SPOOL"):
            return cls(external=True)
        unit = 1
        if ":" in t:
            u, t = t.split(":", 1)
            unit = int(u)
        elif len(t) == 2 and t[0].isdigit() and t[1].isalpha():
            unit, t = int(t[0]), t[1]
        if t.isalpha() and len(t) == 1 and "A" <= t <= "D":
            idx = ord(t) - ord("A")
        elif t.isdigit() and 1 <= int(t) <= 4:
            idx = int(t) - 1
        else:
            raise ValueError(f"bad slot {text!r}: use A-D or 1-4, optionally with a unit like 2:B, or 'ext'")
        return cls(unit=unit, index=idx)

    def label(self) -> str:
        return "external spool" if self.external else f"unit {self.unit} slot {'ABCD'[self.index]}"


class Printer:
    """Base class. Drivers override what their printer can do; the rest raise NotSupported."""

    kind = "base"
    #: does start() need a filament slot to be told explicitly (multi-material units)?
    uses_slots = False

    def __init__(self, name: str, host: str, **opts):
        self.name, self.host, self.opts = name, host, opts
        self.timeout = float(opts.get("timeout", 10))

    # --- what a driver implements -------------------------------------------------------------
    def status(self) -> Status:
        raise NotSupported(f"{self.kind}: status")

    def upload(self, path: str, remote_name: str | None = None) -> str:
        """Copy a file to the printer; returns the name to start it by. Must never start a print."""
        raise NotSupported(f"{self.kind}: upload")

    def start(self, remote_name: str, slot: Slot | None = None) -> None:
        raise NotSupported(f"{self.kind}: start")

    def pause(self) -> None:
        raise NotSupported(f"{self.kind}: pause")

    def resume(self) -> None:
        raise NotSupported(f"{self.kind}: resume")

    def cancel(self) -> None:
        raise NotSupported(f"{self.kind}: cancel")

    def files(self) -> list[str]:
        raise NotSupported(f"{self.kind}: list files")

    def slots(self) -> list[dict]:
        """Loaded filament per slot, if the printer reports it."""
        raise NotSupported(f"{self.kind}: slots")

    # --- helpers ------------------------------------------------------------------------------
    def http(self, method: str, url: str, data: bytes | None = None, headers: dict | None = None,
             timeout: float | None = None) -> bytes:
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            body = e.read()[:300].decode("utf-8", "replace")
            raise PrinterError(f"{self.name}: {method} {urllib.parse.urlsplit(url).path} -> HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise PrinterError(f"{self.name}: cannot reach {self.host} ({e.reason})") from e

    def http_json(self, method: str, url: str, payload=None, headers: dict | None = None, timeout=None):
        h = dict(headers or {})
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            h.setdefault("Content-Type", "application/json")
        body = self.http(method, url, data, h, timeout)
        return json.loads(body) if body.strip() else {}


def multipart(fields: dict, file_field: str, filename: str, content: bytes) -> tuple[bytes, str]:
    """A multipart/form-data body (stdlib only). Returns (body, content-type header)."""
    boundary = "----printpilot7c2f9e41"
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
                 f"Content-Type: application/octet-stream\r\n\r\n".encode())
    parts.append(content)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"
