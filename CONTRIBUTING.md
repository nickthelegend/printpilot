# Contributing

The most useful thing right now: **run PrintPilot on your printer and tell us what happened.** Open an issue with the
printer model, firmware version, the command you ran and its output (`--json` helps). Remove IPs, serials and keys.

## Adding a printer

1. Create `src/printpilot/drivers/<name>.py` with a class derived from `Printer` (`drivers/base.py`):
   - `status()` returns a `Status` (map the printer's states to idle / printing / paused / finished / cancelled / error / busy / offline)
   - `upload(path, remote_name)` copies the file and **must never start a print**
   - `start(remote_name, slot)`; raise `PrinterError` if the printer cannot pick a slot and one is given
   - `pause()`, `resume()`, `cancel()`, and `files()`, `slots()` if the printer can
2. Register it in `drivers/__init__.py` (`DRIVERS`) and add the type to `cli.py`'s `add --type` choices.
3. Add the bed sizes of its models to `config.BEDS`.
4. Add tests: a fake of the printer's API in `tests/` (see `fake_printers.py`), covering upload, start and status.
5. Document setup in `docs/printers.md` and the table in `README.md`, and say honestly what was checked on hardware.

## Rules that keep it safe

- Never start a print from `upload()`.
- Never remove the `--bed-clear` requirement or the busy check.
- For multi-material printers, refuse to start without an explicit slot.
- Keep the core dependency-free (stdlib); printer-specific libraries go in an optional extra.

Run the tests: `python -m unittest discover -s tests` (with `src` and `tests` on `PYTHONPATH`, or after `pip install -e .`).
