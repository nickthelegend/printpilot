---
name: printpilot
description: Send sliced 3D prints straight to a printer on the network or USB, check them first, and start, pause, resume, cancel or watch them. Works with Bambu Lab (X1, P1, A1, H2D), Creality (K1, K2, Hi, SPARKX i7, with CFS slot selection), any Klipper/Moonraker printer (Voron, Sovol, Elegoo Neptune 4, Ender with Klipper), OctoPrint (stock Ender 3 and most Marlin printers), Prusa (MK4, MINI, XL, CORE One via PrusaLink), Duet/RepRapFirmware and Marlin over USB. Use when the user asks to print, send a file to a printer, start the next plate, check a printer, or why a print paused.
---

# PrintPilot: send prints to 3D printers

`printpilot` is a command-line tool (`pip install "printpilot[all]"`, or `python -m printpilot` from a checkout) that
uploads sliced files to printers, checks them first, and starts them. Use it instead of clicking through a slicer.

## Golden rules (read before every start)

1. **Never start a print unless a person has just confirmed the build plate is empty.** Starting drives a hot nozzle
   onto the bed; leftover parts from the last print get hit. A finished print does not mean the plate was cleared.
   Ask: "Is the bed clear?" Only then pass `--bed-clear`. Never infer it, never carry it over from an earlier print.
2. **Filament slot comes from the person, not from the printer's colour labels.** For a Creality CFS or Bambu AMS,
   run `printpilot slots <printer>`, show the list, and ask which slot holds the filament they want. Slot colours are
   whatever someone typed in; they are often wrong. Pass it with `--slot B` (or `2:B` for the second box).
3. **Check before sending.** `send` runs the check and refuses files whose extrusion leaves the bed. Do not use
   `--force` unless the person understands the problem it reports.
4. **Watch the start.** `send --start` follows the printer for 90 s and reports a pause or error right away (on a CFS
   printer a plain start pauses with "filament runout"; the driver avoids that by sending the slot mapping).
5. If the person is away, say what you can and cannot see: the tools read state and temperatures, not the camera.

## Setup (once per printer)

```bash
printpilot discover                                   # finds Creality, Bambu, Moonraker and web printers on the LAN
printpilot add voron   --type moonraker --host 192.168.1.50 --model voron-2.4-350
printpilot add k1      --type creality  --host 192.168.1.51 --model creality-k1c
printpilot add p1s     --type bambu     --host 192.168.1.60 --serial 01P00A123456789 --access-code env:P1S_CODE --model bambu-p1s
printpilot add ender   --type octoprint --host 192.168.1.70 --api-key env:OCTO_KEY --model creality-ender-3
printpilot add mk4     --type prusalink --host 192.168.1.80 --api-key env:PRUSA_KEY --model prusa-mk4
printpilot add duet    --type duet      --host 192.168.1.90 --bed 300x300x300
printpilot add usb     --type marlin-serial --port COM3 --model creality-ender-3      # experimental: streams from this PC
```

Secrets can be `env:VARIABLE` so they stay out of `printers.toml` (`~/.config/printpilot/printers.toml`).
Where each key lives: Bambu access code and serial on the printer (Settings > Network / Device, LAN mode on);
OctoPrint key in Settings > Application Keys; PrusaLink key on the printer (Settings > Network).

## Everyday use

```bash
printpilot printers                                   # what is configured
printpilot status p1s                                 # state, file, progress, temperatures, time left
printpilot check part.gcode.3mf --printer p1s --gaps  # bed edges, height, temps, tools, objects too close
printpilot send p1s part.gcode.3mf                    # upload only (safe any time)
printpilot slots k1                                   # filament per CFS / AMS slot
printpilot send k1 part.gcode --start --bed-clear --slot B
printpilot start k1 part.gcode --bed-clear --slot B   # a file already on the printer
printpilot pause k1 | resume k1 | cancel k1
printpilot files k1
```

Add `--json` to any command for machine-readable output.

## Which file to send

- Bambu: the sliced `.gcode.3mf` (Bambu Studio / OrcaSlicer: "Export plate sliced file"). It carries the plate and
  filament list the printer expects.
- Everything else: `.gcode` sliced for that printer (profile, bed size, start G-code). `check --printer` catches a file
  sliced for a bigger bed.
- Slicing from the command line: Bambu Studio and OrcaSlicer take `--slice 1 --load-settings "machine.json;process.json"
  --load-filaments filament.json --export-3mf out.gcode.3mf model.3mf`. System presets use `inherits`; the CLI does not
  always follow it, so merge the chain into one JSON first. Creality Print 7 has a `--cli` mode but may refuse with
  "Filament nozzle mapping is incomplete"; slicing with Bambu Studio / OrcaSlicer on the Creality machine profile works.

## When something goes wrong

| Symptom | Likely cause | Do |
|---|---|---|
| Creality pauses at once, "filament switch sensor runout" | started without the CFS slot mapping | `cancel`, then `start ... --slot X` |
| "has a filament box; say which slot" | multi-material printer, no `--slot` | `slots`, ask the person, pass `--slot` |
| "extrusion leaves the bed" | sliced for another printer / bed | re-slice with the right profile |
| "objects ... come 0.2 mm apart" | supports or brims of two parts touch | re-arrange with more space, re-slice |
| Bambu "no report from the printer" | wrong serial / access code, LAN mode off | check on the printer screen |
| Bambu "refused ... 84033543" | firmware blocks third-party commands (cloud mode) | file is uploaded: person starts it on the printer screen / Bambu Handy, or turns on LAN Only + Developer Mode |
| Printer busy | a print is running | wait, or ask before `cancel` |

`cancel` ends a print for good: confirm with the person first, naming the printer and the file.
