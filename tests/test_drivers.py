import json
import os
import tempfile
import unittest
import zipfile

from printpilot.drivers import PrinterError, Slot, make
from printpilot.drivers import bambu as bambu_mod
from printpilot.drivers.creality import Creality
from printpilot.drivers.marlin_serial import MarlinSerial, checksum_line

from fake_printers import Fake, moonraker


def gfile(text="G1 X10 Y10 E1\n", suffix=".gcode"):
    fd, p = tempfile.mkstemp(suffix=suffix)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    return p


class TestSlot(unittest.TestCase):
    def test_parse(self):
        self.assertEqual((Slot.parse("B").unit, Slot.parse("B").index), (1, 1))
        self.assertEqual((Slot.parse("3").unit, Slot.parse("3").index), (1, 2))
        self.assertEqual((Slot.parse("2:D").unit, Slot.parse("2:D").index), (2, 3))
        self.assertEqual((Slot.parse("2b").unit, Slot.parse("2b").index), (2, 1))
        self.assertTrue(Slot.parse("ext").external)
        self.assertIsNone(Slot.parse(None))
        with self.assertRaises(ValueError):
            Slot.parse("E")


class TestMoonraker(unittest.TestCase):
    def setUp(self):
        self.f = moonraker()
        self.p = make("v", {"type": "moonraker", "host": "127.0.0.1", "port": self.f.port})

    def tearDown(self):
        self.f.close()

    def test_flow(self):
        self.assertEqual(self.p.status().state, "idle")
        name = self.p.upload(gfile(), "part.gcode")
        self.assertEqual(name, "part.gcode")
        body = self.f.called("POST", "/server/files/upload")[0][3]
        self.assertIn(b'name="root"', body)
        self.assertIn(b"G1 X10 Y10 E1", body)
        self.p.start(name)
        self.assertEqual(self.f.called("POST", "/printer/print/start")[0][2], {"filename": "part.gcode"})
        s = self.p.status()
        self.assertEqual((s.state, s.progress), ("printing", 0.5))
        self.assertEqual(self.p.files(), ["part.gcode"])

    def test_no_slot_selection(self):
        with self.assertRaises(PrinterError):
            self.p.start("part.gcode", Slot.parse("A"))


class TestOctoPrint(unittest.TestCase):
    def test_flow(self):
        f = Fake({
            ("POST", "/api/files/local"): lambda h, q, b: (201, {"files": {"local": {"path": "part.gcode"}}}),
            ("POST", "/api/files/local/part.gcode"): lambda h, q, b: (204, b""),
            ("GET", "/api/job"): lambda h, q, b: (200, {"state": "Printing", "job": {"file": {"name": "part.gcode"}},
                                                        "progress": {"completion": 25.0, "printTimeLeft": 600}}),
            ("GET", "/api/printer"): lambda h, q, b: (200, {"temperature": {"tool0": {"actual": 200, "target": 200},
                                                                            "bed": {"actual": 60, "target": 60}}}),
            ("POST", "/api/job"): lambda h, q, b: (204, b"")})
        try:
            p = make("e3", {"type": "octoprint", "host": "127.0.0.1", "port": f.port, "api_key": "k"})
            self.assertEqual(p.upload(gfile()), "part.gcode")
            up = f.called("POST", "/api/files/local")[0]
            self.assertEqual(up[4].get("X-Api-Key"), "k")
            self.assertIn(b'name="print"\r\n\r\nfalse', up[3])                   # upload never prints
            p.start("part.gcode")
            self.assertEqual(json.loads(f.called("POST", "/api/files/local/part.gcode")[0][3]), {"command": "select", "print": True})
            s = p.status()
            self.assertEqual((s.state, s.progress, s.nozzle), ("printing", 0.25, 200))
            p.cancel()
            self.assertEqual(json.loads(f.called("POST", "/api/job")[0][3]), {"command": "cancel"})
        finally:
            f.close()

    def test_needs_key(self):
        with self.assertRaises(PrinterError):
            make("e3", {"type": "octoprint", "host": "x"})


class TestPrusaLink(unittest.TestCase):
    def test_flow(self):
        f = Fake({("PUT", "/api/v1/files/usb/*"): lambda h, q, b: (201, b""),
                  ("POST", "/api/v1/files/usb/*"): lambda h, q, b: (204, b""),
                  ("GET", "/api/v1/status"): lambda h, q, b: (200, {"printer": {"state": "PRINTING", "temp_nozzle": 215,
                                                                                "target_nozzle": 215, "temp_bed": 60, "target_bed": 60},
                                                                    "job": {"id": 7, "progress": 40, "time_remaining": 100}}),
                  ("DELETE", "/api/v1/job/7"): lambda h, q, b: (204, b"")})
        try:
            p = make("mk4", {"type": "prusalink", "host": "127.0.0.1", "port": f.port, "api_key": "k"})
            p.upload(gfile(), "a b.gcode")
            put = f.calls[0]
            self.assertEqual((put[0], put[1]), ("PUT", "/api/v1/files/usb/a%20b.gcode"))
            self.assertEqual(put[4].get("Print-After-Upload"), "?0")
            p.start("a b.gcode")
            self.assertEqual(p.status().state, "printing")
            p.cancel()
            self.assertTrue(f.called("DELETE", "/api/v1/job/7"))
        finally:
            f.close()


class TestDuet(unittest.TestCase):
    def test_flow(self):
        f = Fake({("GET", "/rr_connect"): lambda h, q, b: (200, {"err": 0}),
                  ("POST", "/rr_upload"): lambda h, q, b: (200, {"err": 0}),
                  ("GET", "/rr_gcode"): lambda h, q, b: (200, {"buff": 255}),
                  ("GET", "/rr_model"): lambda h, q, b: (200, {"result": {"status": "idle"}})})
        try:
            p = make("d", {"type": "duet", "host": f"127.0.0.1:{f.port}"})
            p.upload(gfile(), "x.gcode")
            self.assertEqual(f.called("POST", "/rr_upload")[0][2]["name"], "0:/gcodes/x.gcode")
            p.start("x.gcode")
            self.assertEqual(f.called("GET", "/rr_gcode")[0][2]["gcode"], 'M32 "0:/gcodes/x.gcode"')
            self.assertEqual(p.status().state, "idle")
        finally:
            f.close()


class FakeCreality(Creality):
    """Creality driver with the websocket replaced by canned answers."""

    def __init__(self, cfs=True, **kw):
        super().__init__("i7", "127.0.0.1", **kw)
        self.sent, self.cfs = [], cfs

    def _session(self, send=None, listen=3.0, gap=1.5):
        self.sent += send or []
        box = {"materialBoxs": [{"id": 0, "type": 1, "materials": [{"id": 0}]}]}
        if self.cfs:
            box["materialBoxs"].append({"id": 1, "type": 0, "materials": [
                {"id": 0, "type": "PETG", "color": "#0be1c1c"}, {"id": 1, "type": "PETG", "color": "#0b2b2b2"},
                {"id": 2, "type": "PLA", "color": "#0ff6e1a"}, {"id": 3, "type": "PLA", "color": "#0fd70a4"}]})
        d = {"state": 4, "printFileName": "/mnt/UDISK/printer_data/gcodes/old.gcode", "boxsInfo": box}
        for m in send or []:
            p = m["params"]
            if "colorMatch" in p:
                box["colorMatch"] = [{"id": i["id"], "boxId": i["boxId"], "materialId": i["materialId"]} for i in p["colorMatch"]["list"]]
            if "multiColorPrint" in p or "opGcodeFile" in p:
                d["state"] = 1
        return d


class TestCreality(unittest.TestCase):
    def test_cfs_start_maps_slot_then_starts(self):
        p = FakeCreality()
        p.start("part.gcode", Slot.parse("B"))
        cm, go = p.sent[-2]["params"], p.sent[-1]["params"]
        self.assertEqual(cm["colorMatch"]["path"], "/mnt/UDISK/printer_data/gcodes/part.gcode")
        self.assertEqual(cm["colorMatch"]["list"], [{"id": "T1A", "type": "PETG", "color": "#0b2b2b2", "boxId": 1, "materialId": 1}])
        self.assertEqual(go, {"multiColorPrint": {"gcode": "/mnt/UDISK/printer_data/gcodes/part.gcode", "enableSelfTest": 0}})

    def test_cfs_needs_slot(self):
        with self.assertRaisesRegex(PrinterError, "say which slot"):
            FakeCreality().start("part.gcode", None)

    def test_no_cfs_plain_start(self):
        p = FakeCreality(cfs=False, gcode_dir="/usr/data/printer_data/gcodes")
        p.start("part.gcode", None)
        self.assertEqual(p.sent[-1]["params"], {"opGcodeFile": "printprt:/usr/data/printer_data/gcodes/part.gcode", "enableSelfTest": 0})

    def test_slots(self):
        s = FakeCreality().slots()
        self.assertEqual([(x["unit"], x["slot"], x["type"]) for x in s],
                         [(1, "A", "PETG"), (1, "B", "PETG"), (1, "C", "PLA"), (1, "D", "PLA")])


class TestBambu(unittest.TestCase):
    def test_print_command(self):
        m = bambu_mod.print_command("part.gcode.3mf", "abc", "Metadata/plate_2.gcode", 5)["print"]
        self.assertEqual((m["command"], m["param"], m["url"], m["ams_mapping"], m["use_ams"]),
                         ("project_file", "Metadata/plate_2.gcode", "ftp://part.gcode.3mf", [5], True))
        self.assertEqual(m["subtask_name"], "part")
        ext = bambu_mod.print_command("p.gcode.3mf", "", "Metadata/plate_1.gcode", 254)["print"]
        self.assertFalse(ext["use_ams"])

    def test_plate_of(self):
        fd, p = tempfile.mkstemp(suffix=".gcode.3mf")
        os.close(fd)
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("Metadata/plate_3.gcode", "G1")
        self.assertEqual(bambu_mod.plate_of(p), "Metadata/plate_3.gcode")

    def test_slot_to_tray(self):
        b = bambu_mod.Bambu("p1s", "127.0.0.1", serial="S", access_code="C")
        sent = []
        b._mqtt = lambda send=None, **kw: sent.extend(send or []) or {"gcode_state": "PREPARE"}
        b.start("x.gcode.3mf", Slot.parse("2:C"))
        self.assertEqual(sent[0]["print"]["ams_mapping"], [6])                # unit 2, slot C -> tray 6

    def test_refused_start(self):
        b = bambu_mod.Bambu("p1s", "127.0.0.1", serial="S", access_code="C")
        b._mqtt = lambda send=None, **kw: {"gcode_state": "IDLE", "_replies": [
            {"command": "project_file", "sequence_id": "0", "err_code": 84033543}]}
        with self.assertRaises(PrinterError) as e:
            b.start("x.gcode.3mf", Slot.parse("2"))
        self.assertIn("Developer Mode", str(e.exception))

    def test_accepted_start(self):
        b = bambu_mod.Bambu("p1s", "127.0.0.1", serial="S", access_code="C")
        b._mqtt = lambda send=None, **kw: {"gcode_state": "PREPARE", "_replies": [
            {"command": "project_file", "result": "success", "err_code": 0}]}
        b.start("x.gcode.3mf", Slot.parse("2"))

    def test_needs_credentials(self):
        with self.assertRaises(PrinterError):
            make("p1s", {"type": "bambu", "host": "x"})


class FakeSerial:
    def __init__(self, resend_at=None):
        self.written, self.queue, self.resend_at = [], [], resend_at

    def write(self, data):
        line = data.decode().strip()
        self.written.append(line)
        n = int(line.split(" ")[0][1:])
        if n == self.resend_at:
            self.resend_at = None
            self.queue += [f"Resend: {n}".encode(), b"ok"]
        else:
            self.queue.append(b"ok")

    def readline(self):
        return self.queue.pop(0) if self.queue else b""

    def close(self):
        pass


class TestMarlinSerial(unittest.TestCase):
    def test_checksum(self):
        line = checksum_line(1, "G28")
        body, cs = line.split("*")
        x = 0
        for ch in body.encode():
            x ^= ch
        self.assertEqual(int(cs), x)

    def test_stream_with_resend(self):
        fake = FakeSerial(resend_at=2)
        p = MarlinSerial("e3", port="COMX")
        p._open = lambda: fake
        p.start(gfile("G28 ; home\n\nG1 X10 Y10 E1\nM104 S0\n"))
        cmds = [w.split("*")[0] for w in fake.written]
        self.assertEqual(cmds, ["N0 M110 N0", "N1 G28", "N2 G1 X10 Y10 E1", "N2 G1 X10 Y10 E1", "N3 M104 S0"])


if __name__ == "__main__":
    unittest.main()
