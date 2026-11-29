# Setting up each printer

Find printers on your network first: `printpilot discover`. Give every printer a `--model` (or `--bed WxDxH`) so the
file check knows the bed. Models known: see `BEDS` in `src/printpilot/config.py`.

## Creality (Creality OS: K1 family, K2 family, Hi, SPARKX i7, Ender-3 V3 KE/SE on Creality OS)

```bash
printpilot add k1 --type creality --host 192.168.1.51 --model creality-k1c
```

- Nothing to enable: Creality OS runs Moonraker (port 7125) and Creality's websocket (9999) out of the box.
- With a CFS: `printpilot slots k1`, then `--slot A..D` (or `2:B` for the second box) when starting.
- G-code folder is detected; if a start fails with a path error, set it: K1 family `--gcode-dir /usr/data/printer_data/gcodes`,
  K2 / i7 `/mnt/UDISK/printer_data/gcodes`.
- Slice with Creality Print, OrcaSlicer or Bambu Studio using the printer's profile; plain `.gcode`.

## Klipper / Moonraker (Voron, Sovol, Elegoo Neptune 4, RatRig, Ender + Klipper, ...)

```bash
printpilot add voron --type moonraker --host 192.168.1.50 --model voron-2.4-350
```

- Port 7125 by default (`--port` otherwise). If Moonraker has `[authorization]` with API keys, add `--api-key`.

## Bambu Lab (X1, P1, A1, H2D)

```bash
printpilot add p1s --type bambu --host 192.168.1.60 --serial 01P00A123456789 --access-code env:P1S_CODE --model bambu-p1s
export P1S_CODE=12345678
```

- **IP and access code**: printer screen > Settings > WLAN / Network.
- **Serial**: printer screen > Settings > Device, or Bambu Handy > printer > settings.
- **Firmware from 2025 on** (P1/X1/A1 with Bambu's "authorization" update): upload, status and AMS work with the access
  code, but the printer refuses third-party *commands* (start, pause, stop) with `err_code 84033543` ("MQTT verification
  failed"). Either turn on **LAN Only Mode** and **Developer Mode** (Settings > Network; this disconnects Bambu Handy and
  cloud printing), or `send` without `--start` and start the uploaded file from the printer screen (Files / SD card) or
  Bambu Handy. Checked on a P1S.
- Send the sliced **`.gcode.3mf`** ("Export plate sliced file" in Bambu Studio / OrcaSlicer).
- AMS: `--slot A..D` for the first AMS, `2:B` for the second, `ext` for the external spool.

## OctoPrint (stock Ender 3 / 5, CR-10, most Marlin printers with a Raspberry Pi)

```bash
printpilot add e3 --type octoprint --host octopi.local --api-key env:OCTO_KEY --model creality-ender-3
```

- API key: OctoPrint > Settings > Application Keys (generate one for "printpilot").

## Prusa (PrusaLink: MK4 / MK4S / MK3.9 / MK3.5, MINI, XL, CORE One)

```bash
printpilot add mk4 --type prusalink --host 192.168.1.80 --api-key env:PRUSA_KEY --model prusa-mk4
```

- API key on the printer: Settings > Network > PrusaLink (or use `--user` / `--password` for digest auth).
- Files go to the USB drive (`storage = "usb"`); set `storage = "local"` in printers.toml for printers with internal storage.

## Duet / RepRapFirmware 3

```bash
printpilot add duet --type duet --host 192.168.1.90 --bed 300x300x300
```

- Standalone mode (no SBC). Add `--password` if you set one with M551.

## Marlin over USB (experimental)

```bash
printpilot add usb --type marlin-serial --port COM3 --model creality-ender-3     # /dev/ttyUSB0 on Linux
```

- The print is streamed from this computer; it must stay awake and connected for the whole print, and the command
  runs until the print ends. For anything long, put OctoPrint or Klipper on a Raspberry Pi.
