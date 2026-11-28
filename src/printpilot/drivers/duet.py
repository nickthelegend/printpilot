"""Duet boards on RepRapFirmware 3 in standalone mode (Duet 2 / 3 / Mini 5+, many CoreXY and delta builds).

API: https://github.com/Duet3D/RepRapFirmware/wiki/HTTP-requests (rr_ requests)
Status: implemented from the published docs; not yet checked on hardware by this project.
"""
from __future__ import annotations

import os
import urllib.parse

from .base import Printer, PrinterError, Status

STATE = {"idle": "idle", "processing": "printing", "simulating": "printing", "paused": "paused", "pausing": "paused",
         "resuming": "printing", "busy": "busy", "halted": "error", "off": "offline", "starting": "busy",
         "updating": "busy", "changingTool": "printing", "cancelling": "busy"}


class Duet(Printer):
    kind = "duet"

    def __init__(self, name, host, password="", **opts):
        super().__init__(name, host, **opts)
        self.base = f"http://{host}"
        self.password = password

    def _connect(self):
        self.http_json("GET", f"{self.base}/rr_connect?password={urllib.parse.quote(self.password)}")

    def _gcode(self, code):
        self._connect()
        self.http_json("GET", f"{self.base}/rr_gcode?gcode={urllib.parse.quote(code)}")

    def status(self) -> Status:
        try:
            self._connect()
            st = self.http_json("GET", f"{self.base}/rr_model?key=state").get("result", {})
            job = self.http_json("GET", f"{self.base}/rr_model?key=job").get("result", {})
            heat = self.http_json("GET", f"{self.base}/rr_model?key=heat").get("result", {})
        except PrinterError as e:
            return Status("offline", message=str(e))
        hs = heat.get("heaters") or []
        bed_i = ((heat.get("bedHeaters") or [-1])[0])
        bed = hs[bed_i] if 0 <= bed_i < len(hs) else {}
        tool = hs[1] if len(hs) > 1 else {}
        f = (job.get("file") or {})
        size, pos = f.get("size"), job.get("filePosition")
        return Status(STATE.get(st.get("status"), st.get("status", "unknown")), file=(f.get("fileName") or "").split("/")[-1] or None,
                      progress=(pos / size) if size and pos is not None else None,
                      nozzle=tool.get("current"), nozzle_target=tool.get("active"), bed=bed.get("current"),
                      bed_target=bed.get("active"), time_left_s=(job.get("timesLeft") or {}).get("file"),
                      raw={"state": st, "job": job})

    def upload(self, path, remote_name=None) -> str:
        name = remote_name or os.path.basename(path)
        self._connect()
        with open(path, "rb") as fh:
            data = fh.read()
        raw = self.http("POST", f"{self.base}/rr_upload?name={urllib.parse.quote('0:/gcodes/' + name)}", data,
                        {"Content-Type": "application/octet-stream"}, timeout=max(self.timeout, 600))
        if b'"err":0' not in raw.replace(b" ", b""):
            raise PrinterError(f"{self.name}: upload refused: {raw[:200]!r}")
        return name

    def start(self, remote_name, slot=None) -> None:
        if slot is not None:
            raise PrinterError("Duet starts files as sliced; select tools in the slicer")
        self._gcode(f'M32 "0:/gcodes/{remote_name}"')

    def pause(self):
        self._gcode("M25")

    def resume(self):
        self._gcode("M24")

    def cancel(self):
        self._gcode("M25")
        self._gcode("M0")

    def files(self):
        self._connect()
        r = self.http_json("GET", f"{self.base}/rr_filelist?dir={urllib.parse.quote('0:/gcodes')}")
        return [f["name"] for f in r.get("files", []) if f.get("type") == "f"]
