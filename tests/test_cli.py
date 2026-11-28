import contextlib
import io
import os
import tempfile
import unittest

from printpilot import cli, config

from fake_printers import moonraker


def run(*argv):
    buf, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(err):
        code = cli.main(list(argv))
    return code, buf.getvalue() + err.getvalue()


class TestCli(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.environ["PRINTPILOT_CONFIG"] = os.path.join(self.dir, "printers.toml")
        self.f = moonraker()
        run("add", "v", "--type", "moonraker", "--host", "127.0.0.1", "--port", str(self.f.port), "--bed", "220x220x250", "--no-test")
        self.g = os.path.join(self.dir, "part.gcode")
        with open(self.g, "w") as fh:
            fh.write("M104 S210\nG90\nM83\nG1 X10 Y10 Z0.2 E1\nG1 X100 Y100 E5\n")

    def tearDown(self):
        self.f.close()
        os.environ.pop("PRINTPILOT_CONFIG", None)

    def test_config_roundtrip(self):
        c = config.get("v")
        self.assertEqual((c["type"], c["bed"]), ("moonraker", [220.0, 220.0, 250.0]))
        code, text = run("printers")
        self.assertIn("v: moonraker", text)

    def test_env_secret(self):
        run("add", "o", "--type", "octoprint", "--host", "h", "--api-key", "env:PP_TEST_KEY", "--no-test")
        with self.assertRaises(Exception):
            config.get("o")
        os.environ["PP_TEST_KEY"] = "secret"
        self.assertEqual(config.get("o")["api_key"], "secret")
        _, text = run("printers", "--json")
        self.assertIn("env:PP_TEST_KEY", text)

    def test_upload_only_by_default(self):
        code, text = run("send", "v", self.g)
        self.assertEqual(code, 0, text)
        self.assertIn("not started", text)
        self.assertFalse(self.f.called("POST", "/printer/print/start"))

    def test_start_needs_bed_clear(self):
        code, text = run("send", "v", self.g, "--start")
        self.assertEqual(code, 1)
        self.assertIn("--bed-clear", text)
        self.assertFalse(self.f.called("POST", "/printer/print/start"))

    def test_start_with_bed_clear(self):
        code, text = run("send", "v", self.g, "--start", "--bed-clear", "--watch", "0")
        self.assertEqual(code, 0, text)
        self.assertTrue(self.f.called("POST", "/printer/print/start"))

    def test_refuses_when_busy(self):
        self.f.state["state"] = "printing"
        code, text = run("start", "v", "part.gcode", "--bed-clear", "--watch", "0")
        self.assertEqual(code, 1)
        self.assertIn("is printing", text)

    def test_refuses_off_the_bed(self):
        with open(self.g, "a") as fh:
            fh.write("G1 X300 Y10 E1\n")
        code, text = run("send", "v", self.g)
        self.assertEqual(code, 1)
        self.assertIn("leaves the 220 x 220 bed", text)
        self.assertFalse(self.f.called("POST", "/server/files/upload"))

    def test_check_json(self):
        code, text = run("check", self.g, "--printer", "v", "--json")
        self.assertEqual(code, 0)
        self.assertIn('"ok": true', text)

    def test_unknown_printer(self):
        code, text = run("status", "nope")
        self.assertEqual(code, 1)
        self.assertIn("no printer called", text)


if __name__ == "__main__":
    unittest.main()
