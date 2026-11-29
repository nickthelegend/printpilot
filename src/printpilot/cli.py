"""printpilot: send sliced files to 3D printers, check them first, and watch them start.

    printpilot add p1s --type bambu --host 192.168.1.60 --serial 01P... --access-code env:P1S_CODE --model bambu-p1s
    printpilot status p1s
    printpilot check part.gcode.3mf --printer p1s
    printpilot send p1s part.gcode.3mf                      # upload only
    printpilot send p1s part.gcode.3mf --start --bed-clear --slot B
    printpilot pause|resume|cancel p1s

Starting a print moves a hot nozzle onto the bed, so --start always needs --bed-clear: say it only after a person has
confirmed the plate is empty.
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import os
import socket
import sys
import time

from . import __version__, config, gcode
from .drivers import PrinterError, Slot, make

OK, BAD = 0, 1


def out(args, data, text):
    if getattr(args, "json", False):
        print(json.dumps(data, indent=1, default=str))
    else:
        print(text)


def fmt_status(name, s) -> str:
    parts = [f"{name}: {s.state}"]
    if s.file:
        parts.append(f"file {s.file}")
    if s.progress is not None:
        parts.append(f"{s.progress * 100:.1f}%")
    if s.time_left_s:
        parts.append(f"{s.time_left_s / 3600:.1f} h left")
    if s.nozzle is not None:
        parts.append(f"nozzle {s.nozzle:.0f}/{(s.nozzle_target or 0):.0f} C")
    if s.bed is not None:
        parts.append(f"bed {s.bed:.0f}/{(s.bed_target or 0):.0f} C")
    if s.message:
        parts.append(f"({s.message})")
    return ", ".join(parts)


def fmt_report(path, r) -> str:
    lines = [f"{os.path.basename(path)}: {'OK' if r.ok else 'NOT SAFE TO PRINT'}"]
    if r.slicer:
        lines.append(f"  sliced by   {r.slicer}")
    if r.est_time:
        lines.append(f"  time        {r.est_time}")
    if r.filament_g:
        lines.append(f"  filament    {r.filament_g:g} g")
    if r.nozzle_temps or r.bed_temps:
        lines.append(f"  temps       nozzle {r.nozzle_temps} C, bed {r.bed_temps} C")
    if r.tools:
        lines.append(f"  tools       {', '.join(r.tools)}")
    if r.xmin != float("inf"):
        lines.append(f"  extrusion   x {r.xmin:.1f}..{r.xmax:.1f}  y {r.ymin:.1f}..{r.ymax:.1f}  up to z {r.zmax:.1f} mm")
    if r.objects:
        lines.append(f"  objects     {len(r.objects)}")
    if r.closest_objects_mm is not None:
        lines.append(f"  closest     {r.closest_objects_mm} mm between {r.closest_pair[0]} and {r.closest_pair[1]} at z {r.closest_z}")
    lines += [f"  PROBLEM: {p}" for p in r.problems] + [f"  warning: {w}" for w in r.warnings]
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------- commands
def cmd_printers(args):
    ps = config.load()
    if not ps:
        out(args, {}, f"no printers yet; add one with 'printpilot add NAME --type ...' (config: {config.path()})")
        return OK
    rows = {n: {k: ("***" if k in ("access_code", "api_key", "password") and not str(v).startswith("env:") else v)
                for k, v in c.items()} for n, c in ps.items()}
    out(args, rows, "\n".join(f"{n}: {c.get('type')} at {c.get('host') or c.get('port')}"
                              + (f" ({c['model']})" if c.get("model") else "") for n, c in rows.items()))
    return OK


def cmd_add(args):
    cfg = {"type": args.type}
    for k in ("host", "port", "serial", "access_code", "api_key", "user", "password", "model", "baud", "gcode_dir"):
        v = getattr(args, k, None)
        if v not in (None, ""):
            cfg[k] = int(v) if k in ("port", "baud") else v
    if args.bed:
        cfg["bed"] = [float(x) for x in args.bed.lower().split("x")]
    p = config.save_printer(args.name, cfg)
    print(f"saved {args.name} ({args.type}) to {p}")
    if not args.no_test:
        return cmd_status(argparse.Namespace(printer=args.name, json=False))
    return OK


def cmd_status(args):
    pr = make(args.printer, config.get(args.printer))
    s = pr.status()
    out(args, {"printer": args.printer, **s.to_dict()}, fmt_status(args.printer, s))
    return OK if s.state != "offline" else BAD


def cmd_slots(args):
    pr = make(args.printer, config.get(args.printer))
    sl = pr.slots()
    out(args, sl, "\n".join(f"{s['unit']}{s['slot']}: {s.get('type')} {s.get('color')}"
                            + (" (selected)" if s.get("selected") else "") for s in sl) or "no filament slots reported")
    return OK


def cmd_files(args):
    pr = make(args.printer, config.get(args.printer))
    fs = pr.files()
    out(args, fs, "\n".join(fs) or "no files")
    return OK


def cmd_check(args):
    bed = None
    if args.printer:
        bed = config.bed_of(config.get(args.printer))
    if args.bed:
        bed = tuple(float(x) for x in args.bed.lower().split("x"))
    r = gcode.analyze(args.file, bed, gaps=args.gaps)
    if bed is None:
        r.warnings.append("no bed size known: give --bed WxDxH or a printer with a 'model' / 'bed' to check the edges")
    out(args, {"file": args.file, "bed": bed, **r.to_dict()}, fmt_report(args.file, r))
    return OK if r.ok else BAD


def _check_slots(pr, name, slot):
    """Multi-material printers: refuse to start without a slot when the printer reports loaded slots."""
    if not getattr(pr, "uses_slots", False) or slot is not None:
        return
    try:
        sl = pr.slots()
    except PrinterError:
        return
    if sl:
        listing = ", ".join(f"{s['unit']}{s['slot']}={s.get('type')} {s.get('color')}" for s in sl)
        raise PrinterError(f"{name} has a filament box; say which slot feeds this print with --slot (loaded: {listing}). "
                           "Colours are what the printer was told, so ask the person which slot holds the filament they want.")


def _start(args, pr, remote):
    if not args.bed_clear:
        raise PrinterError("not starting: --start needs --bed-clear, said only after a person confirmed the build plate is empty")
    s = pr.status()
    if s.state == "offline":
        raise PrinterError(f"{args.printer} is offline: {s.message}")
    if not s.idle:
        raise PrinterError(f"{args.printer} is {s.state}" + (f" ({s.file})" if s.file else "") + "; not starting another job")
    slot = Slot.parse(args.slot)
    _check_slots(pr, args.printer, slot)
    pr.start(remote, slot)
    print(f"started {remote} on {args.printer}" + (f" from {slot.label()}" if slot else ""))
    if args.watch:
        return watch(pr, args.printer, args.watch)
    return OK


def watch(pr, name, seconds) -> int:
    """After a start: follow the printer for a while and report trouble (paused at once, error, nothing happening)."""
    end = time.time() + seconds
    last, s = None, None
    while time.time() < end:
        time.sleep(min(15, max(1, end - time.time())))
        s = pr.status()
        line = fmt_status(name, s)
        if line != last:
            print("  " + line)
            last = line
        if s.state in ("paused", "error", "cancelled"):
            print(f"  ! {name} is {s.state} right after starting: check the printer screen" + (f" ({s.message})" if s.message else ""))
            return BAD
    if s is not None and s.idle:
        print(f"  ! {name} is still {s.state} {seconds} s after the start command: the job did not start; check the printer")
        return BAD
    return OK


def cmd_send(args):
    cfg = config.get(args.printer)
    pr = make(args.printer, cfg)
    r = gcode.analyze(args.file, config.bed_of(cfg), gaps=args.gaps)
    print(fmt_report(args.file, r))
    if not r.ok and not args.force:
        print("not sending (fix the problems above, or --force if you are sure)")
        return BAD
    if args.dry_run:
        print("dry run: nothing sent")
        return OK
    remote = pr.upload(args.file, args.name)
    print(f"uploaded to {args.printer} as {remote}" + ("" if args.start else " (not started)"))
    if args.start:
        return _start(args, pr, remote)
    return OK


def cmd_start(args):
    pr = make(args.printer, config.get(args.printer))
    return _start(args, pr, args.remote)


def cmd_control(args):
    pr = make(args.printer, config.get(args.printer))
    getattr(pr, args.cmd)()
    print(f"{args.cmd} sent to {args.printer}")
    time.sleep(2)
    print(fmt_status(args.printer, pr.status()))
    return OK


PORTS = {7125: "moonraker", 9999: "creality-ws", 8883: "bambu-mqtt", 990: "bambu-ftps", 80: "http", 4408: "fluidd"}


def _local_net() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))          # no packet is sent; picks the outgoing interface
        ip = s.getsockname()[0]
    return ip.rsplit(".", 1)[0]


def _probe(ip):
    open_ = []
    for p in PORTS:
        with socket.socket() as s:
            s.settimeout(0.35)
            if s.connect_ex((ip, p)) == 0:
                open_.append(p)
    return ip, open_


def cmd_discover(args):
    net = args.subnet or _local_net()
    hosts = [f"{net}.{i}" for i in range(1, 255)]
    found = []
    with cf.ThreadPoolExecutor(64) as ex:
        for ip, ports in ex.map(_probe, hosts):
            if not ports:
                continue
            if 9999 in ports and 7125 in ports:
                guess = "creality"
            elif 8883 in ports and 990 in ports:
                guess = "bambu"
            elif 7125 in ports:
                guess = "moonraker"
            elif 80 in ports:
                guess = "http (octoprint / prusalink / duet / router...)"
            else:
                continue
            found.append({"host": ip, "ports": ports, "type": guess})
    out(args, found, "\n".join(f"{f['host']:15s} {f['type']:12s} ports {f['ports']}" for f in found) or f"nothing found on {net}.0/24")
    return OK


def build() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="printpilot", description="Send sliced files to 3D printers, safely.")
    ap.add_argument("--version", action="version", version=f"printpilot {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def p(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        sp.set_defaults(fn=fn)
        return sp

    p("printers", cmd_printers, "list configured printers")
    a = p("add", cmd_add, "add or update a printer in printers.toml")
    a.add_argument("name")
    a.add_argument("--type", required=True, choices=["moonraker", "klipper", "creality", "bambu", "octoprint", "prusalink",
                                                    "prusa", "duet", "marlin-serial", "serial"])
    a.add_argument("--host")
    a.add_argument("--port")
    a.add_argument("--serial", help="bambu: printer serial number")
    a.add_argument("--access-code", dest="access_code", help="bambu: LAN access code (or env:VAR)")
    a.add_argument("--api-key", dest="api_key", help="octoprint / prusalink / moonraker API key (or env:VAR)")
    a.add_argument("--user")
    a.add_argument("--password")
    a.add_argument("--model", help=f"for the bed check, e.g. {', '.join(list(config.BEDS)[:6])}, ...")
    a.add_argument("--bed", help="build volume WxDxH mm, e.g. 256x256x256")
    a.add_argument("--baud")
    a.add_argument("--gcode-dir", dest="gcode_dir", help="creality: printer's G-code folder if not auto-detected")
    a.add_argument("--no-test", action="store_true", help="do not contact the printer after saving")
    for name, fn, h in (("status", cmd_status, "printer state, temperatures, progress"),
                        ("slots", cmd_slots, "filament loaded in each CFS / AMS slot"),
                        ("files", cmd_files, "files stored on the printer")):
        sp = p(name, fn, h)
        sp.add_argument("printer")
    c = p("check", cmd_check, "check a sliced file before printing")
    c.add_argument("file")
    c.add_argument("--printer", help="use this printer's bed size")
    c.add_argument("--bed", help="bed WxDxH mm")
    c.add_argument("--gaps", action="store_true", help="also measure how close objects come (slow on big files)")
    s = p("send", cmd_send, "check, upload and optionally start a file")
    s.add_argument("printer")
    s.add_argument("file")
    s.add_argument("--name", help="name on the printer (default: the file name)")
    s.add_argument("--start", action="store_true", help="start it after uploading (needs --bed-clear)")
    s.add_argument("--bed-clear", action="store_true", help="a person confirmed the build plate is empty")
    s.add_argument("--slot", help="filament slot for CFS / AMS: A-D or 1-4, 2:B for the second unit, 'ext'")
    s.add_argument("--watch", type=int, default=90, help="seconds to follow the printer after starting (0: don't)")
    s.add_argument("--gaps", action="store_true")
    s.add_argument("--force", action="store_true", help="send even if the check finds problems")
    s.add_argument("--dry-run", action="store_true")
    st = p("start", cmd_start, "start a file already on the printer")
    st.add_argument("printer")
    st.add_argument("remote")
    st.add_argument("--bed-clear", action="store_true")
    st.add_argument("--slot")
    st.add_argument("--watch", type=int, default=90)
    for name in ("pause", "resume", "cancel"):
        sp = p(name, cmd_control, f"{name} the current print")
        sp.add_argument("printer")
    d = p("discover", cmd_discover, "scan the local network for printers")
    d.add_argument("--subnet", help="e.g. 192.168.1 (default: this computer's /24)")
    return ap


def main(argv=None) -> int:
    args = build().parse_args(argv)
    try:
        return args.fn(args)
    except PrinterError as e:
        if getattr(args, "json", False):
            print(json.dumps({"error": str(e)}))
        else:
            print(f"error: {e}", file=sys.stderr)
        return BAD
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
