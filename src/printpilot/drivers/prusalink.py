"""Prusa printers with PrusaLink / Prusa Connect local API: MK4 / MK4S, MK3.9, MK3.5, MINI / MINI+, XL, CORE One.
Needs the PrusaLink API key (printer: Settings > Network > PrusaLink) or the PrusaLink user/password.

API: https://github.com/prusa3d/Prusa-Link-Web/blob/master/spec/openapi.yaml (v1)
Status: implemented from the published spec; not yet checked on hardware by this project.
"""
from __future__ import annotations

import os
import urllib.parse
import urllib.request

from .base import Printer, PrinterError, Status

STATE = {"IDLE": "idle", "READY": "idle", "PRINTING": "printing", "PAUSED": "paused", "FINISHED": "finished",
         "STOPPED": "cancelled", "ERROR": "error", "BUSY": "busy", "ATTENTION": "error"}


class PrusaLink(Printer):
    kind = "prusalink"

    def __init__(self, name, host, api_key=None, user=None, password=None, storage="usb", port=80, **opts):
        super().__init__(name, host, **opts)
        self.base = f"http://{host}:{port}"
        self.storage = storage
        self.h = {}
        if api_key:
            self.h["X-Api-Key"] = api_key
        elif user and password:
            pm = urllib.request.HTTPPasswordMgrWithDefaultRealm()
            pm.add_password(None, self.base, user, password)
            urllib.request.install_opener(urllib.request.build_opener(urllib.request.HTTPDigestAuthHandler(pm)))
        else:
            raise PrinterError(f"{name}: prusalink needs 'api_key' or 'user' + 'password'")

    def _file_url(self, name):
        return f"{self.base}/api/v1/files/{self.storage}/{urllib.parse.quote(name)}"

    def status(self) -> Status:
        try:
            s = self.http_json("GET", self.base + "/api/v1/status", headers=self.h)
        except PrinterError as e:
            return Status("offline", message=str(e))
        p, j = s.get("printer", {}), s.get("job") or {}
        prog = j.get("progress")
        return Status(STATE.get(p.get("state"), str(p.get("state", "unknown")).lower()), file=None,
                      progress=prog / 100 if prog is not None else None, nozzle=p.get("temp_nozzle"),
                      nozzle_target=p.get("target_nozzle"), bed=p.get("temp_bed"), bed_target=p.get("target_bed"),
                      time_left_s=j.get("time_remaining"), raw=s)

    def upload(self, path, remote_name=None) -> str:
        name = remote_name or os.path.basename(path)
        with open(path, "rb") as fh:
            data = fh.read()
        self.http("PUT", self._file_url(name), data, {**self.h, "Content-Type": "application/octet-stream",
                                                       "Print-After-Upload": "?0", "Overwrite": "?1"},
                  timeout=max(self.timeout, 600))
        return name

    def start(self, remote_name, slot=None) -> None:
        if slot is not None:
            raise PrinterError("PrusaLink starts files as sliced; pick tools/MMU slots in the slicer")
        self.http("POST", self._file_url(remote_name), b"", self.h)

    def _job(self, action):
        s = self.http_json("GET", self.base + "/api/v1/status", headers=self.h)
        jid = (s.get("job") or {}).get("id")
        if jid is None:
            raise PrinterError(f"{self.name}: no job running")
        if action == "cancel":
            self.http("DELETE", f"{self.base}/api/v1/job/{jid}", None, self.h)
        else:
            self.http("PUT", f"{self.base}/api/v1/job/{jid}/{action}", b"", self.h)

    def pause(self):
        self._job("pause")

    def resume(self):
        self._job("resume")

    def cancel(self):
        self._job("cancel")

    def files(self):
        r = self.http_json("GET", f"{self.base}/api/v1/files/{self.storage}", headers=self.h)
        return [c.get("name") for c in r.get("children", []) if c.get("type") != "FOLDER"]
