"""OctoPrint (any Marlin/RepRap printer behind a Raspberry Pi: Ender 3 / 5, CR-10, Prusa MK3 with OctoPrint, Anycubic
i3 Mega, Artillery, ...). Needs an API key: OctoPrint > Settings > Application Keys (or the global API key).

API: https://docs.octoprint.org/en/master/api/
"""
from __future__ import annotations

import json
import os
import urllib.parse

from .base import Printer, PrinterError, Status, multipart

STATE = {"Operational": "idle", "Printing": "printing", "Pausing": "paused", "Paused": "paused", "Cancelling": "busy",
         "Finishing": "printing", "Error": "error", "Offline": "offline", "Offline after error": "error"}


class OctoPrint(Printer):
    kind = "octoprint"

    def __init__(self, name, host, api_key=None, port=80, https=False, **opts):
        super().__init__(name, host, **opts)
        if not api_key:
            raise PrinterError(f"{name}: octoprint needs 'api_key' (OctoPrint > Settings > Application Keys)")
        self.base = f"{'https' if https else 'http'}://{host}:{port}"
        self.h = {"X-Api-Key": api_key}

    def status(self) -> Status:
        try:
            job = self.http_json("GET", self.base + "/api/job", headers=self.h)
        except PrinterError as e:
            return Status("offline", message=str(e))
        try:
            pr = self.http_json("GET", self.base + "/api/printer", headers=self.h)
        except PrinterError:
            pr = {}
        t = pr.get("temperature", {})
        prog = (job.get("progress") or {})
        state = job.get("state", "unknown")
        return Status(STATE.get(state, "busy" if state.startswith(("Printing", "Starting")) else state.lower()),
                      file=((job.get("job") or {}).get("file") or {}).get("name"),
                      progress=prog.get("completion") / 100 if prog.get("completion") is not None else None,
                      nozzle=(t.get("tool0") or {}).get("actual"), nozzle_target=(t.get("tool0") or {}).get("target"),
                      bed=(t.get("bed") or {}).get("actual"), bed_target=(t.get("bed") or {}).get("target"),
                      time_left_s=prog.get("printTimeLeft"), raw={"job": job, "printer": pr})

    def upload(self, path, remote_name=None) -> str:
        name = remote_name or os.path.basename(path)
        with open(path, "rb") as f:
            body, ctype = multipart({"select": "false", "print": "false"}, "file", name, f.read())
        raw = self.http("POST", self.base + "/api/files/local", body, {**self.h, "Content-Type": ctype}, timeout=max(self.timeout, 600))
        r = json.loads(raw)
        return ((r.get("files") or {}).get("local") or {}).get("path", name)

    def start(self, remote_name, slot=None) -> None:
        if slot is not None:
            raise PrinterError("OctoPrint has no filament-slot selection; slice for the tool you want")
        self.http_json("POST", self.base + "/api/files/local/" + urllib.parse.quote(remote_name),
                       payload={"command": "select", "print": True}, headers=self.h)

    def pause(self):
        self.http_json("POST", self.base + "/api/job", payload={"command": "pause", "action": "pause"}, headers=self.h)

    def resume(self):
        self.http_json("POST", self.base + "/api/job", payload={"command": "pause", "action": "resume"}, headers=self.h)

    def cancel(self):
        self.http_json("POST", self.base + "/api/job", payload={"command": "cancel"}, headers=self.h)

    def files(self):
        r = self.http_json("GET", self.base + "/api/files/local?recursive=true", headers=self.h)
        out = []

        def walk(items):
            for it in items:
                if it.get("type") == "folder":
                    walk(it.get("children", []))
                else:
                    out.append(it.get("path") or it.get("name"))
        walk(r.get("files", []))
        return out
