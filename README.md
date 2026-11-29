# PrintPilot

**Let Claude send your prints straight to the printer.** Slice the file, say "print it on the P1S", and PrintPilot
checks it, uploads it, starts it on the right filament slot and watches the first minutes. No clicking through a
slicer's send dialog.

It is a Claude Code skill and a plain command-line tool, so it works for agents, scripts and people alike.

```text
you    > print plate 3 on the i7 from the grey slot, the bed is clear
claude > printpilot send i7 plate3.gcode --start --bed-clear --slot B
         plate3.gcode: OK (8h 58m, 166 g, nozzle 250 C, bed 70 C, inside the 260 x 260 bed)
         uploaded to i7 as plate3.gcode (not started)
         started plate3.gcode on i7 from unit 1 slot B
           i7: printing, plate3.gcode, 0.8%, nozzle 251/250 C, bed 70/70 C
```

## Printers

| Printer | Driver | Upload | Start | Filament slot | Status / pause / cancel | Checked on hardware |
|---|---|---|---|---|---|---|
| **Creality K1 / K1C / K1 Max, K2 / K2 Plus / Pro, Hi, SPARKX i7, Ender-3 V3 (Creality OS)** | `creality` | ✅ | ✅ | ✅ CFS box + slot | ✅ | ✅ SPARKX i7 + CFS |
| **Any Klipper printer** with Moonraker: Voron, RatRig, Sovol SV06/07/08, Elegoo Neptune 4, Ender with Klipper, Kobra with Kobra-Klipper | `moonraker` | ✅ | ✅ | slice for the tool | ✅ | ✅ upload, status, files, cancel (Creality's Moonraker) |
| **Bambu Lab** X1 / X1C, P1P / P1S, P2S, A1 / A1 mini, H2D | `bambu` | ✅ FTPS | ✅ MQTT | ✅ AMS tray or external | ✅ | 🟡 P1S: discovery, status, AMS slots and upload ✅; start needs LAN Only + Developer Mode on 2025+ firmware ([why](docs/printers.md#bambu-lab-x1-p1-a1-h2d)) |
| **OctoPrint**: stock Ender 3 / 5, CR-10, Anycubic i3, Artillery, Prusa MK3 with a Pi | `octoprint` | ✅ | ✅ | slice for the tool | ✅ | 🟡 tested against a fake OctoPrint |
| **Prusa** MK4 / MK4S / MK3.9 / MK3.5, MINI, XL, CORE One (PrusaLink) | `prusalink` | ✅ | ✅ | slice for the tool | ✅ | 🟡 tested against a fake PrusaLink |
| **Duet** / RepRapFirmware 3 | `duet` | ✅ | ✅ | slice for the tool | ✅ | 🟡 tested against a fake Duet |
| **Marlin over USB** (an Ender plugged into this computer) | `marlin-serial` | streams | ✅ | – | temperatures | 🧪 experimental |

🟡 = implemented to the published API and covered by tests, waiting for someone with the printer to confirm. If you
have one, run `printpilot status` / `send` and open an issue or PR with what you saw: that is the most useful
contribution right now.

## Install

```bash
pip install "printpilot[all] @ git+https://github.com/nickthelegend/printpilot"
```

`[all]` brings `paho-mqtt` (Bambu), `websocket-client` (Creality) and `pyserial` (USB). Python 3.11+.

### As a Claude Code skill

```text
/plugin marketplace add nickthelegend/printpilot
/plugin install printpilot@printpilot
```

or copy `skills/printpilot/` into `~/.claude/skills/`. Claude then knows when and how to use it, including the
safety rules below.

## Quick start

```bash
printpilot discover                      # find printers on your network
printpilot add k1  --type creality  --host 192.168.1.51 --model creality-k1c
printpilot add p1s --type bambu     --host 192.168.1.60 --serial 01P00A123456789 --access-code env:P1S_CODE --model bambu-p1s
printpilot add e3  --type octoprint --host 192.168.1.70 --api-key env:OCTO_KEY --model creality-ender-3

printpilot status k1
printpilot slots k1                      # what is loaded in each CFS / AMS slot
printpilot check part.gcode --printer k1 --gaps
printpilot send k1 part.gcode                                  # upload only
printpilot send k1 part.gcode --start --bed-clear --slot B     # upload, start from slot B, watch 90 s
printpilot pause k1 / resume k1 / cancel k1
```

Every command takes `--json`. Printers live in `~/.config/printpilot/printers.toml` (see
[examples/printers.example.toml](examples/printers.example.toml)); secrets can be `env:VARIABLE`. Where to find each
printer's IP, keys and codes: [docs/printers.md](docs/printers.md).

## Safety, by design

A printer is a hot, moving machine, often in an empty room. PrintPilot is built so an agent cannot start one carelessly:

- **No start without `--bed-clear`.** It means "a person just confirmed the plate is empty". The skill tells Claude to
  ask every time, and never to carry it over from an earlier print.
- **No start on a busy printer.** Printing, paused or in error: it refuses.
- **No start on a multi-material printer without a slot.** Slot colours on the printer are whatever someone typed in,
  so the person picks the slot.
- **Files are checked first**: extrusion outside the bed, too tall for the printer, odd temperatures, multi-tool
  files, and (with `--gaps`) objects whose supports or brims would fuse together.
- **Uploads never start a print**, on any driver.
- **The start is watched**: a pause or error in the first 90 s is reported at once.

## Things we learned the hard way (and the tool handles)

- **Creality with a CFS:** starting a file through Moonraker pauses at once with *filament switch sensor runout*. The
  CFS pulls the filament back after every print, and only Creality's own websocket (port 9999) tells it which slot to
  load: `colorMatch` then `multiColorPrint`. The `creality` driver sends exactly that, then reads the mapping back.
- **Creality's progress counters** stay at 0 for files Creality Print did not slice; the driver reads Klipper's.
- **Two parts too close** make Bambu Studio and Creality Print warn "Conflicts of gcode paths": their supports fuse.
  `check --gaps` measures it on any slicer's G-code before the print starts.
- **Slicing from the command line:** Bambu Studio / OrcaSlicer do not always follow a system preset's `inherits`
  chain, so merge it into one JSON. Creality Print 7's `--cli` may refuse with "Filament nozzle mapping is incomplete";
  Bambu Studio / OrcaSlicer with the Creality machine profile slice for it fine.

## Develop

```bash
git clone https://github.com/nickthelegend/printpilot && cd printpilot
pip install -e ".[all]"
python -m unittest discover -s tests
```

A new printer is one file in `src/printpilot/drivers/` implementing `status`, `upload`, `start`, `pause`, `resume`,
`cancel` (and `files`, `slots` if it can), plus a line in `drivers/__init__.py`. See [CONTRIBUTING.md](CONTRIBUTING.md).
Wanted: Elegoo Centauri Carbon (SDCP), Flashforge Adventurer 5M, Anycubic Kobra S1 / ACE, Snapmaker, Bambu cloud.

## License

MIT. Not affiliated with Bambu Lab, Creality, Prusa, Duet3D, OctoPrint or Klipper; names are used to say what works.
