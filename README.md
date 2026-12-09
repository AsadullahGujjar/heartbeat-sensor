# Heartbeat Sensor: mmWave Radar People Detection on a Raspberry Pi

<p align="center"><img src="images/screen-2d.png" width="720" alt="Live radar screen showing two detected people with distance, angle and speed"></p>

A 24 GHz mmWave radar (Hi-Link HLK-LD2450) connected to a Raspberry Pi 4 over UART, with a Python/tkinter display that shows people in the room as pulsing blips, like the "heartbeat sensor" from video games. Final project for **Python for Industrial Control Systems (AE7PY)** at **Tomas Bata University in Zlín**, 2026.

| | |
|---|---|
| **Role** | Sole developer: hardware setup, frame parser, filtering, GUI, tests |
| **Hardware** | Raspberry Pi 4, HLK-LD2450 radar (3 targets, 6 m, ±60°, 10 Hz), HDMI monitor |
| **Software** | Python 3, tkinter, pyserial, unittest (14 tests) |
| **Demo** | [Video and write-up on my portfolio](https://asadullahgujjar.github.io/projects/heartbeat-sensor.html) |

<p align="center"><img src="images/screen-3d.png" width="720" alt="3D perspective view with two people drawn as standing figures"></p>

---


## 1. Overview
A radar screen that shows people near the sensor as pulsing blips, inspired by
the "heartbeat sensor" idea from video games. It reads an HLK-LD2450 24 GHz
mmWave radar connected to a Raspberry Pi over UART. According to the
manufacturer's manual (Hi-Link, V1.00, 2023-05-10) the radar tracks up to 3
people up to 6 m away, ±60° to the sides and ±35° up/down, 10 times per second.

The display (tkinter canvas) has two views, switched with **V**:
- **2D map** — radar fan with distance rings (every 1 m) and angle lines
  (every 15°), a sweep line and a "heartbeat" ring pulsing once per second,
  each person as a glowing blip in its own colour with a fading trail;
- **3D view** — the same floor seen in perspective from above and behind the
  sensor, people drawn as standing figures (the radar gives no height, so all
  figures are equally tall).

A side panel shows each person's distance, angle, speed (approaching / moving
away) and x/y position, plus a clock and the sensor status.

The radar is read 10 times per second without blocking the screen. Once per
heartbeat pulse every target is logged to `data/log.csv`
(time, kind, x_mm, y_mm, speed_cm_s; kind = `person` or `ignored`).
If no radar is connected, or it is unplugged while running, the program
switches to simulated people so it always runs.

**People vs. objects.** A radar cannot recognise a person, so a clutter
filter hides echoes that are probably objects (monitor, cupboard):
- anything that has not moved more than 1 cm for 5 s (people always move a
  little, if only from breathing),
- anything inside an *ignore zone*. Press **C** with the room empty: for 10 s
  every echo is recorded, grouped into zones (30 cm) and saved to
  `data/background.json`. **R** removes the zones.

Hidden objects are drawn as small grey rings and logged as `ignored`.
Limitation: a person standing completely frozen for 5 s, or inside an ignore
zone, is hidden too.

**Directions (tested with the real radar, 29.11.2026).** Left and right are
shown as seen from behind the sensor. Whether the radar's x axis matches
depends on how the board is mounted, so `"flip_left_right"` in
`data/settings.json` mirrors left and right without changing code: check with
the LEFT/RIGHT labels by walking to one side, and switch it if the blip
appears on the wrong side. Speed: negative = approaching, positive = moving
away (confirmed by walking).

Keys: **V** 2D / 3D view, **C** calibrate, **R** reset zones, **F** toggles
fullscreen, **Esc** quits. The same actions are clickable buttons in the
footer, so a mouse is enough.

## 2. Prerequisites & Dependencies
* **Python Version:** Python 3.10+ (tested with 3.13 on the Pi, 3.14 on Windows)
* **Python Libraries:** `pyserial` (serial port), `tkinter` (included with Python)
* **Hardware (optional):** Raspberry Pi 4, HLK-LD2450 radar with its cable
```bash
pip install -r requirements.txt
```

## 3. Project Structure
```text
├── data/
│   ├── settings.json    # serial port, range, filter and calibration settings
│   ├── icon.png         # icon for the Raspberry Pi launcher
│   ├── background.json  # ignore zones, created by calibration (C)
│   └── log.csv          # detections, created while running
├── src/
│   ├── __init__.py
│   ├── utils.py         # radar frames, Target, sensors, clutter filter,
│   │                    #   settings, zones and logging (no GUI code)
│   ├── views.py         # the radar picture: FlatView (2D), PerspectiveView (3D)
│   ├── gui.py           # window, target panel, buttons, keys, main loop
│   └── main.py          # entry point
├── tests/
│   └── test_utils.py    # 14 tests: parser, reader, filter, zones, log
├── start.sh             # Raspberry Pi launcher (starts the app only once)
├── requirements.txt
└── README.md
```

## 4. Running the Application
**On any computer (simulated people if no radar is found):**
1. `pip install -r requirements.txt`
2. From the project folder run:
   ```bash
   python -m src.main
   ```
   Without the radar, the header shows `SIMULATED`.
3. Run the tests: `python -m unittest`

**On the Raspberry Pi with the radar:**
1. Wire the radar (Pi switched off): 5V -> pin 2, GND -> pin 6,
   radar TX -> pin 10 (GPIO15, RXD), radar RX -> pin 8 (GPIO14, TXD).
2. `sudo raspi-config` -> Interface Options -> Serial Port
   (login shell: **No**, hardware: **Yes**). Add `dtoverlay=disable-bt` to
   `/boot/firmware/config.txt` so the radar gets the full UART (256000 baud).
   Reboot.
3. Install the library: `sudo apt install python3-serial`
4. In `data/settings.json`: `"port": "/dev/serial0"`, `"fullscreen": true`.
5. Start with `./start.sh`, from the Heartbeat Sensor icon in the taskbar or
   the menu, or automatically at login (`~/.config/autostart`).

## 5. Contributors
**Author:** Asad Ullah Tariq
**Course:** Python for Industrial Control Systems (AE7PY)
**Institution:** Tomas Bata University in Zlín
