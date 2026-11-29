"""Bambu Lab printers on the local network: X1 / X1C / X1E, P1P / P1S, P2S, A1 / A1 mini, H2D (single nozzle use).

Needs LAN access: on the printer, Settings > Network (WLAN) shows the IP and the 8-character Access Code; the serial
number is in Settings > Device (or on the Bambu Handy app). Newer firmware may also need "LAN Only Mode" or
"Developer Mode" switched on for third-party control.

How it works (the same as Bambu Studio's LAN print, documented by the community at
https://github.com/Doridian/OpenBambuAPI):
- upload: implicit FTPS on port 990, user "bblp", password = access code, file to the SD card / internal storage root
- start, pause, resume, stop, status: MQTT over TLS on port 8883, topic device/<serial>/request and .../report

Send sliced .gcode.3mf files (Bambu Studio / OrcaSlicer "Export plate sliced file"): they carry the plate and the
filament list the printer expects. Plain .gcode goes through the "gcode_file" command, which some firmware refuses.
Status: implemented from the protocol docs; the upload/start path has not yet been checked on hardware by this project.
"""
from __future__ import annotations

import ftplib
import hashlib
import json
import os
import socket
import ssl
import threading
import time
import zipfile

from .base import Printer, PrinterError, Status

STATE = {"IDLE": "idle", "RUNNING": "printing", "PREPARE": "printing", "SLICING": "busy", "PAUSE": "paused",
         "FINISH": "finished", "FAILED": "error"}


class _ImplicitFTPS(ftplib.FTP_TLS):
    """FTPS with TLS from the first byte (port 990), reusing the control channel's TLS session for data (Bambu needs it)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._sock = None

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value, server_hostname=self.host)
        self._sock = value

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def _tls_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE        # the printer's certificate is signed by Bambu's own CA, not a public one
    return ctx


def plate_of(path: str) -> str:
    """The plate G-code inside a sliced .gcode.3mf, e.g. 'Metadata/plate_1.gcode'."""
    with zipfile.ZipFile(path) as z:
        plates = sorted(n for n in z.namelist() if n.startswith("Metadata/plate_") and n.endswith(".gcode"))
    if not plates:
        raise PrinterError(f"{os.path.basename(path)} has no sliced plate inside: export it with 'Export plate sliced file'")
    return plates[0]


# err_code values the printer sends back for a refused command
ERR_CODES = {
    84033543: ("the printer's firmware refused a command from a third-party app (MQTT verification failed). "
               "Bambu firmware from 2025 on only takes print commands from Bambu Studio / Handy, unless the printer is "
               "in LAN-only mode with Developer Mode on (Settings > Network on the printer). The file is on the printer's "
               "storage: start it from the printer screen (Files) or Bambu Handy, or turn on Developer Mode and retry"),
}


def explain(err_code) -> str:
    return ERR_CODES.get(err_code, f"err_code {err_code}")


def print_command(remote_name: str, md5: str, plate: str, tray: int | None, bed_levelling=True, timelapse=False) -> dict:
    """The MQTT message Bambu Studio sends to start a sliced project from the printer's storage."""
    return {"print": {
        "sequence_id": "0", "command": "project_file", "param": plate,
        "project_id": "0", "profile_id": "0", "task_id": "0", "subtask_id": "0",
        "subtask_name": os.path.splitext(os.path.splitext(remote_name)[0])[0],
        "file": remote_name, "url": f"ftp://{remote_name}", "md5": md5,
        "timelapse": timelapse, "bed_type": "auto", "bed_levelling": bed_levelling,
        "flow_cali": False, "vibration_cali": False, "layer_inspect": False,
        "use_ams": tray is not None and tray != 254, "ams_mapping": [tray if tray is not None else -1]}}


def check_replies(name: str, report: dict) -> None:
    """Raise if the printer answered one of our commands with an error."""
    for r in report.get("_replies", []):
        if r.get("err_code"):
            raise PrinterError(f"{name}: printer refused '{r.get('command')}': {explain(r['err_code'])}")
        if str(r.get("result", "")).lower() == "fail":
            raise PrinterError(f"{name}: printer refused '{r.get('command')}': {r.get('reason') or 'no reason given'}")


class Bambu(Printer):
    """MQTT + FTPS."""
    kind = "bambu"
    uses_slots = True

    def __init__(self, name, host, serial=None, access_code=None, timeout=15, **opts):
        if not serial or not access_code:
            raise PrinterError(f"{name}: bambu needs 'serial' and 'access_code' (printer screen: Settings > Network / Device)")
        super().__init__(name, host, timeout=timeout, **opts)
        self.serial, self.code = serial, access_code
        self._md5, self._plates = {}, {}

    # --- MQTT ----------------------------------------------------------------------------------
    def _mqtt(self, send: list[dict] | None = None, wait_for_report=True, listen=4.0) -> dict:
        try:
            import paho.mqtt.client as mqtt
        except ImportError as e:
            raise PrinterError("the bambu driver needs paho-mqtt: pip install 'printpilot[bambu]'") from e
        report: dict = {}
        replies: list[dict] = []                                 # the printer's answers to our own commands
        sent = {m.get("print", {}).get("command") for m in send or []} - {None}
        got = threading.Event()
        try:
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        except AttributeError:                                   # paho-mqtt 1.x
            c = mqtt.Client()
        c.username_pw_set("bblp", self.code)
        c.tls_set_context(_tls_context())
        c.tls_insecure_set(True)

        def on_message(_c, _u, msg):
            try:
                d = json.loads(msg.payload)
            except ValueError:
                return
            p = d.get("print")
            if isinstance(p, dict):
                if p.get("command") in sent:
                    replies.append(dict(p))
                    return
                report.update(p)
                if "gcode_state" in p:
                    got.set()

        c.on_message = on_message
        try:
            c.connect(self.host, 8883, keepalive=30)
        except (OSError, socket.timeout) as e:
            raise PrinterError(f"{self.name}: cannot reach MQTT on {self.host}:8883 ({e})") from e
        c.loop_start()
        try:
            c.subscribe(f"device/{self.serial}/report")
            time.sleep(0.5)
            c.publish(f"device/{self.serial}/request", json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}))
            for m in send or []:
                c.publish(f"device/{self.serial}/request", json.dumps(m))
            if wait_for_report:
                got.wait(self.timeout)
            time.sleep(listen if send else 0.5)
        finally:
            c.loop_stop()
            c.disconnect()
        if wait_for_report and not report:
            raise PrinterError(f"{self.name}: no report from the printer (wrong serial or access code? LAN mode on?)")
        report["_replies"] = replies
        return report

    # --- interface -----------------------------------------------------------------------------
    def status(self) -> Status:
        try:
            p = self._mqtt()
        except PrinterError as e:
            return Status("offline", message=str(e))
        pct = p.get("mc_percent")
        left = p.get("mc_remaining_time")
        return Status(STATE.get(p.get("gcode_state"), str(p.get("gcode_state", "unknown")).lower()),
                      file=p.get("subtask_name") or p.get("gcode_file") or None,
                      progress=pct / 100 if isinstance(pct, (int, float)) else None,
                      nozzle=p.get("nozzle_temper"), nozzle_target=p.get("nozzle_target_temper"),
                      bed=p.get("bed_temper"), bed_target=p.get("bed_target_temper"),
                      time_left_s=left * 60 if isinstance(left, (int, float)) else None,
                      message=(f"print_error {p['print_error']}" if p.get("print_error") else None), raw=p)

    def slots(self) -> list[dict]:
        p = self._mqtt()
        out = []
        for unit in (p.get("ams") or {}).get("ams", []):
            for t in unit.get("tray", []):
                if t.get("tray_type"):
                    out.append({"unit": int(unit["id"]) + 1, "slot": "ABCD"[int(t["id"])], "type": t.get("tray_type"),
                                "color": "#" + (t.get("tray_color") or "")[:6], "remain_pct": t.get("remain")})
        return out

    def upload(self, path, remote_name=None) -> str:
        name = remote_name or os.path.basename(path)
        with open(path, "rb") as fh:
            data = fh.read()
        self._md5[name] = hashlib.md5(data).hexdigest()
        ftp = _ImplicitFTPS(context=_tls_context(), timeout=max(self.timeout, 60))
        try:
            ftp.connect(self.host, 990)
            ftp.login("bblp", self.code)
            ftp.prot_p()
            conn = ftp.transfercmd(f"STOR {name}")
            try:
                for i in range(0, len(data), 64 * 1024):
                    conn.sendall(data[i:i + 64 * 1024])
            finally:
                conn.close()                    # no TLS unwrap: the printer hangs on close_notify
            ftp.voidresp()
        except (OSError, ftplib.Error) as e:
            raise PrinterError(f"{self.name}: FTPS upload failed ({e})") from e
        finally:
            try:
                ftp.quit()
            except Exception:
                ftp.close()
        if name.endswith(".3mf"):
            self._plates[name] = plate_of(path)
        return name

    def start(self, remote_name, slot=None) -> None:
        if slot is None:
            tray = None
        elif slot.external:
            tray = 254
        else:
            tray = (slot.unit - 1) * 4 + slot.index
        if remote_name.endswith(".3mf"):
            plate = self._plates.get(remote_name, "Metadata/plate_1.gcode")
            md5 = self._md5.get(remote_name, "")
            msg = print_command(remote_name, md5, plate, tray,
                                bed_levelling=bool(self.opts.get("bed_levelling", True)))
        else:
            msg = {"print": {"sequence_id": "0", "command": "gcode_file", "param": remote_name}}
        rep = self._mqtt([msg], listen=6.0)
        check_replies(self.name, rep)
        if rep.get("gcode_state") in ("FAILED",):
            raise PrinterError(f"{self.name}: printer refused the job: {rep.get('reason') or rep.get('print_error')}")

    def _cmd(self, command):
        check_replies(self.name, self._mqtt([{"print": {"sequence_id": "0", "command": command, "param": ""}}], listen=3.0))

    def pause(self):
        self._cmd("pause")

    def resume(self):
        self._cmd("resume")

    def cancel(self):
        self._cmd("stop")

    def files(self):
        ftp = _ImplicitFTPS(context=_tls_context(), timeout=self.timeout)
        try:
            ftp.connect(self.host, 990)
            ftp.login("bblp", self.code)
            ftp.prot_p()
            return [n for n in ftp.nlst() if n.endswith((".3mf", ".gcode"))]
        except (OSError, ftplib.Error) as e:
            raise PrinterError(f"{self.name}: FTPS list failed ({e})") from e
        finally:
            ftp.close()
