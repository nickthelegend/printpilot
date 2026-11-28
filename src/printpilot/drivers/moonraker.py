"""Klipper printers through Moonraker's HTTP API (Voron, RatRig, Sovol SV06/SV07/SV08, Elegoo Neptune 4,
Ender 3 V3 / Ender with Klipper, Anycubic Kobra with Kobra-Klipper, Creality K1 rooted, ...).

API: https://moonraker.readthedocs.io/en/latest/web_api/
"""
from __future__ import annotations

import json
import os
import urllib.parse

from .base import Printer, PrinterError, Status, multipart

STATE = {"standby": "idle", "printing": "printing", "paused": "paused", "complete": "finished",
         "cancelled": "cancelled", "error": "error"}


class Moonraker(Printer):
    kind = "moonraker"

    def __init__(self, name, host, port=7125, api_key=None, **opts):
        super().__init__(name, host, **opts)
        self.base = f"http://{host}:{port}"
        self.headers = {"X-Api-Key": api_key} if api_key else {}

    def _get(self, path):
        return self.http_json("GET", self.base + path, headers=self.headers)["result"]

    def _post(self, path):
        return self.http_json("POST", self.base + path, payload={}, headers=self.headers)

    def status(self) -> Status:
        q = "/printer/objects/query?print_stats&virtual_sdcard&extruder&heater_bed&display_status"
        try:
            s = self._get(q)["status"]
        except PrinterError as e:
            return Status("offline", message=str(e))
        ps, sd = s.get("print_stats", {}), s.get("virtual_sdcard", {})
        ex, bed = s.get("extruder", {}), s.get("heater_bed", {})
        progress = sd.get("progress")
        dur = ps.get("print_duration") or 0
        left = (dur / progress - dur) if progress and progress > 0.01 else None
        return Status(STATE.get(ps.get("state"), ps.get("state", "unknown")), file=ps.get("filename") or None,
                      progress=progress, nozzle=ex.get("temperature"), nozzle_target=ex.get("target"),
                      bed=bed.get("temperature"), bed_target=bed.get("target"), time_left_s=left,
                      message=ps.get("message") or None, raw=s)

    def upload(self, path, remote_name=None) -> str:
        name = remote_name or os.path.basename(path)
        with open(path, "rb") as f:
            body, ctype = multipart({"root": "gcodes"}, "file", name, f.read())
        raw = self.http("POST", self.base + "/server/files/upload", body, {**self.headers, "Content-Type": ctype},
                        timeout=max(self.timeout, 600))
        r = json.loads(raw)
        if r.get("print_started"):
            raise PrinterError("the printer started the file on upload; that should never happen here")
        return r.get("item", {}).get("path", name)

    def start(self, remote_name, slot=None) -> None:
        if slot is not None:
            raise PrinterError("Moonraker has no standard filament-slot selection; slice the file for the right tool instead "
                               "(or use the 'creality' driver for Creality CFS printers)")
        self._post("/printer/print/start?filename=" + urllib.parse.quote(remote_name))

    def pause(self):
        self._post("/printer/print/pause")

    def resume(self):
        self._post("/printer/print/resume")

    def cancel(self):
        self._post("/printer/print/cancel")

    def files(self):
        return [f["path"] for f in self._get("/server/files/list?root=gcodes")
                if not f["path"].startswith(".") and "/." not in f["path"]]

    def delete(self, remote_name):
        self.http_json("DELETE", self.base + "/server/files/gcodes/" + urllib.parse.quote(remote_name), headers=self.headers)
