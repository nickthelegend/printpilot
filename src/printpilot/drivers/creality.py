"""Creality printers on Creality OS: K1 / K1C / K1 Max / K1 SE, K2 / K2 Plus / K2 Pro, Hi, Ender-3 V3 (KE/SE with
Creality OS), SPARKX i7, with or without a CFS filament box.

Two services run on these printers:
- Moonraker on port 7125: used here for uploads, file lists and as a status fallback.
- Creality's own websocket on port 9999: what Creality Print and the Creality app use to start, pause, resume and stop
  prints, and to tell the CFS which slot feeds each tool.

Why not just Moonraker? With a CFS fitted, the box pulls the filament back out of the toolhead after every print. A plain
Moonraker start then pauses at once with "filament switch sensor runout", because nobody told the CFS which slot to
load. Creality Print does it in two messages, which this driver sends the same way:

    {"method": "set", "params": {"colorMatch": {"path": <gcode>, "list": [{"id": "T1A", "type": "PETG",
                                  "color": "#0b2b2b2", "boxId": 1, "materialId": 1}]}}}
    {"method": "set", "params": {"multiColorPrint": {"gcode": <gcode>, "enableSelfTest": 0}}}

"T1A" is the G-code's first tool (T0); boxId is the CFS unit (1 = first box), materialId the slot in it (0 = A ... 3 = D).
Without a CFS it sends {"opGcodeFile": "printprt:<gcode>"} instead. Verified on a SPARKX i7 with CFS (firmware 2026).
"""
from __future__ import annotations

import json
import time

from .base import PrinterError, Status
from .moonraker import Moonraker

# Creality websocket "state": seen on hardware (1, 4, 5, 7); the rest follow Creality's app.
WS_STATE = {0: "idle", 1: "printing", 2: "finished", 3: "error", 4: "cancelled", 5: "paused", 7: "busy"}


def _ws():
    try:
        import websocket  # websocket-client
    except ImportError as e:
        raise PrinterError("the creality driver needs websocket-client: pip install 'printpilot[creality]'") from e
    return websocket


class Creality(Moonraker):
    kind = "creality"
    uses_slots = True

    def __init__(self, name, host, ws_port=9999, gcode_dir=None, **opts):
        super().__init__(name, host, **opts)
        self.ws_url = f"ws://{host}:{ws_port}"
        self.gcode_dir = gcode_dir

    # --- websocket -----------------------------------------------------------------------------
    def _session(self, send: list[dict] | None = None, listen: float = 3.0, gap: float = 1.5) -> dict:
        """Open the websocket, send messages (gap seconds apart), collect every status key pushed back."""
        ws_mod = _ws()
        try:
            ws = ws_mod.create_connection(self.ws_url, timeout=self.timeout)
        except Exception as e:
            raise PrinterError(f"{self.name}: cannot open {self.ws_url} ({e})") from e
        seen: dict = {}
        try:
            for i, msg in enumerate(send or []):
                if i:
                    self._drain(ws, seen, gap)
                ws.send(json.dumps(msg))
            self._drain(ws, seen, listen)
        finally:
            ws.close()
        return seen

    @staticmethod
    def _drain(ws, seen, seconds):
        ws.settimeout(0.5)
        end = time.time() + seconds
        while time.time() < end:
            try:
                raw = ws.recv()
            except Exception:
                continue
            try:
                d = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if isinstance(d, dict):
                seen.update(d)

    def _info(self) -> dict:
        return self._session([{"method": "get", "params": {"boxsInfo": 1}}], listen=3.0)

    # --- status / slots ------------------------------------------------------------------------
    def status(self) -> Status:
        try:
            d = self._session(listen=3.0)
        except PrinterError:
            return super().status()
        if "state" not in d:
            return super().status()
        f = lambda k: float(d[k]) if d.get(k) not in (None, "") else None  # noqa: E731
        st = WS_STATE.get(int(d["state"]), f"state {d['state']}")
        err = d.get("err") or {}
        msg = f"error {err.get('errcode')} key {err.get('key')}" if err.get("errcode") else None
        prog = f("printProgress")
        progress = prog / 100 if prog is not None else None
        left = f("printLeftTime")
        if st in ("printing", "paused") and not prog:
            # Creality's counters stay at 0 for files Creality Print did not slice; Klipper's own progress is right
            try:
                k = super().status()
                if k.progress:
                    progress, left = k.progress, k.time_left_s
            except Exception:
                pass
        return Status(st, file=(d.get("printFileName") or "").split("/")[-1] or None,
                      progress=progress, nozzle=f("nozzleTemp"),
                      nozzle_target=f("targetNozzleTemp"), bed=f("bedTemp0"), bed_target=f("targetBedTemp0"),
                      time_left_s=left, message=msg, raw=d)

    def slots(self) -> list[dict]:
        box = (self._info().get("boxsInfo") or {})
        out = []
        for b in box.get("materialBoxs", []):
            if b.get("type") != 0:          # type 1 is the external spool holder
                continue
            for m in b.get("materials", []):
                out.append({"unit": b["id"], "slot": "ABCD"[m["id"]], "type": m.get("type"), "name": m.get("name"),
                            "color": m.get("color"), "selected": bool(m.get("selected")),
                            "note": "colour is what the printer was told, not measured"})
        return out

    # --- printing ------------------------------------------------------------------------------
    def _path(self, remote_name: str) -> str:
        if remote_name.startswith("/"):
            return remote_name
        d = self.gcode_dir
        if not d:
            cur = self._session(listen=2.0).get("printFileName") or ""
            d = cur.rsplit("/", 1)[0] if "/" in cur else "/mnt/UDISK/printer_data/gcodes"   # K1 series: /usr/data/printer_data/gcodes
        return f"{d}/{remote_name}"

    def start(self, remote_name, slot=None) -> None:
        path = self._path(remote_name)
        info = self._info()
        box = info.get("boxsInfo") or {}
        has_cfs = any(b.get("type") == 0 for b in box.get("materialBoxs", []))
        if has_cfs and slot is None:
            raise PrinterError(f"{self.name} has a CFS: say which slot feeds the print (--slot A..D, or 2:B for box 2). "
                               "Slots: " + ", ".join(f"{s['unit']}{s['slot']}={s['type']} {s['color']}" for s in self.slots()))
        if slot is not None and not slot.external:
            mats = {(b["id"], m["id"]): m for b in box.get("materialBoxs", []) if b.get("type") == 0 for m in b.get("materials", [])}
            m = mats.get((slot.unit, slot.index))
            if m is None:
                raise PrinterError(f"{self.name}: no CFS {slot.label()} (has: {sorted(mats)})")
            match = {"method": "set", "params": {"colorMatch": {"path": path, "list": [
                {"id": "T1A", "type": m.get("type") or "PLA", "color": m.get("color") or "#0ffffff",
                 "boxId": slot.unit, "materialId": slot.index}]}}}
            go = {"method": "set", "params": {"multiColorPrint": {"gcode": path, "enableSelfTest": 0}}}
            seen = self._session([match, go], listen=6.0, gap=2.0)
            cm = (seen.get("boxsInfo") or {}).get("colorMatch")
            if cm and not any(c.get("boxId") == slot.unit and c.get("materialId") == slot.index for c in cm):
                raise PrinterError(f"{self.name}: the printer reports slot mapping {cm}, not {slot.label()}; check it now")
        else:
            seen = self._session([{"method": "set", "params": {"opGcodeFile": "printprt:" + path, "enableSelfTest": 0}}], listen=6.0)
        if int(seen.get("state", 1)) not in (1, 7):
            raise PrinterError(f"{self.name}: start sent, but the printer reports state {seen.get('state')}")

    def pause(self):
        self._session([{"method": "set", "params": {"pause": 1}}])

    def resume(self):
        self._session([{"method": "set", "params": {"pause": 0}}])

    def cancel(self):
        self._session([{"method": "set", "params": {"stop": 1}}])
