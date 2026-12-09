"""Main window: header, target panel, keys and the main loop.

The radar picture itself is drawn by a view from views.py (2D map or 3D),
so a new kind of view can be added without touching this file.
"""
import signal
import time
import tkinter as tk
from collections import deque

import serial

from .utils import (ClutterFilter, SimulatedSensor, load_zones, log_targets,
                    save_zones)
from .views import (ACCENT, BACKGROUND, DIM_TEXT, GRID, PANEL, TARGET_COLORS,
                    TEXT, TRAIL_LENGTH, WARNING, FlatView, PerspectiveView)

FRAME_MS = 50             # redraw 20 times per second
READ_S = 0.1              # ask the sensor for new targets every 0.1 s
HEADER_H, FOOTER_H = 70, 40


def movement_text(speed_cm_s):
    """Describe the radial speed in words."""
    # negative = approaching: measured with the real radar on 29.11.2026
    # (walking towards it gave -16 to -39 cm/s, walking away +16 to +68)
    if speed_cm_s < -5:
        return "approaching"
    if speed_cm_s > 5:
        return "moving away"
    return "still"


class RadarWindow(tk.Tk):
    """Radar display: 2D or 3D view on the left, target cards on the right."""

    def __init__(self, sensor, settings):
        super().__init__()
        self.title("Heartbeat Sensor")
        self.configure(bg=BACKGROUND)
        self.geometry("1280x720")
        self.attributes("-fullscreen", bool(settings["fullscreen"]))
        self.sensor = sensor
        self.settings = settings
        self.targets = []             # people, after the clutter filter
        self.ignored = []             # echoes the filter decided are objects
        self.clutter = ClutterFilter(
            settings, load_zones(settings["background_file"]))
        self.trails = [deque(maxlen=TRAIL_LENGTH) for _ in TARGET_COLORS]
        self.view_class = FlatView
        self.message = ""
        self.last_read = 0.0
        self.last_clock = ""
        self.pulse_start = time.monotonic()
        self.canvas = tk.Canvas(self, bg=BACKGROUND, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self.layout)
        self.bind("<Escape>", lambda event: self.on_close())
        self.bind("f", lambda event: self.toggle_fullscreen())
        self.bind("v", lambda event: self.toggle_view())
        self.bind("c", lambda event: self.start_calibration())
        self.bind("r", lambda event: self.reset_zones())
        self.calibrate_requested = False
        self.toggle_requested = False
        if hasattr(signal, "SIGUSR1"):  # Linux only: control over SSH
            signal.signal(signal.SIGUSR1, self.request_calibration)
            signal.signal(signal.SIGUSR2, self.request_toggle)
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(FRAME_MS, self.tick)

    # ---------- building the screen ----------

    def layout(self, event=None):
        """Work out sizes, draw the frame and let the view draw the radar."""
        self.width = self.canvas.winfo_width()
        self.height = self.canvas.winfo_height()
        self.panel_w = max(320, int(self.width * 0.26))
        self.canvas.delete("all")
        self.draw_frame()
        radar_box = (0, HEADER_H, self.width - self.panel_w,
                     self.height - FOOTER_H)
        self.view = self.view_class(self.canvas, self.settings, radar_box)
        self.view.draw(self.clutter.zones)
        self.create_panel()
        self.create_status()
        self.last_clock = ""
        self.update_panel()

    def draw_frame(self):
        """Header, panel background and footer (they never move)."""
        canvas = self.canvas
        canvas.create_line(0, HEADER_H, self.width, HEADER_H, fill=GRID)
        canvas.create_text(24, HEADER_H / 2 - 9, text="HEARTBEAT SENSOR",
                           anchor="w", fill=ACCENT,
                           font=("Helvetica", 22, "bold"))
        canvas.create_text(26, HEADER_H / 2 + 17,
                           text="24 GHz mmWave radar · HLK-LD2450 · range "
                                f"{self.settings['range_mm'] // 1000} m "
                                "(maximum under favourable conditions: "
                                "moving person, radar wall-mounted at "
                                "1.5–2 m) · "
                                f"{self.view_class.name}",
                           anchor="w", fill=DIM_TEXT, font=("Helvetica", 10))
        panel_x = self.width - self.panel_w
        canvas.create_rectangle(panel_x, HEADER_H, self.width,
                                self.height - FOOTER_H, fill=PANEL,
                                outline=GRID)
        canvas.create_text(panel_x + 24, HEADER_H + 30, text="TARGETS",
                           anchor="w", fill=ACCENT,
                           font=("Helvetica", 16, "bold"))
        canvas.create_line(0, self.height - FOOTER_H, self.width,
                           self.height - FOOTER_H, fill=GRID)
        self.draw_buttons()

    def draw_buttons(self):
        """Clickable buttons in the footer, for use with only a mouse."""
        buttons = (("Exit  [Esc]", self.on_close),
                   ("Fullscreen  [F]", self.toggle_fullscreen),
                   ("Reset zones  [R]", self.reset_zones),
                   ("Calibrate  [C]", self.start_calibration),
                   ("2D / 3D  [V]", self.toggle_view))
        right = self.width - 16
        middle = self.height - FOOTER_H / 2
        for number, (label, action) in enumerate(buttons):
            tag = f"button{number}"
            text = self.canvas.create_text(right - 12, middle, text=label,
                                           anchor="e", fill=TEXT, tags=tag,
                                           font=("Helvetica", 10, "bold"))
            left = self.canvas.bbox(text)[0] - 12
            box = self.canvas.create_rectangle(left, middle - 13, right,
                                               middle + 13, outline=GRID,
                                               fill=PANEL, tags=tag)
            self.canvas.tag_lower(box, text)
            self.canvas.tag_bind(tag, "<Button-1>",
                                 lambda event, act=action: act())
            self.canvas.tag_bind(tag, "<Enter>", lambda event, b=box:
                                 self.canvas.itemconfigure(b, outline=ACCENT))
            self.canvas.tag_bind(tag, "<Leave>", lambda event, b=box:
                                 self.canvas.itemconfigure(b, outline=GRID))
            right = left - 10

    def create_panel(self):
        """One hidden card per target slot, filled in by update_panel."""
        canvas = self.canvas
        left = self.width - self.panel_w + 20
        top = HEADER_H + 60
        card_h = 150
        self.no_targets_text = canvas.create_text(
            left + 4, top + 10, anchor="nw", text="No targets in range",
            fill=DIM_TEXT, font=("Helvetica", 13))
        self.cards = []
        for slot, color in enumerate(TARGET_COLORS):
            y = top + slot * (card_h + 14)
            shapes = [
                canvas.create_rectangle(left, y, self.width - 20, y + card_h,
                                        outline=GRID, fill=BACKGROUND),
                canvas.create_rectangle(left, y, left + 6, y + card_h,
                                        fill=color, outline=""),
                canvas.create_text(left + 20, y + 22, anchor="w",
                                   text=f"TARGET {slot + 1}", fill=color,
                                   font=("Helvetica", 14, "bold"))]
            values = []
            for row, name in enumerate(("Distance", "Angle", "Speed",
                                        "Position")):
                row_y = y + 52 + row * 24
                shapes.append(canvas.create_text(
                    left + 20, row_y, anchor="w", text=name, fill=DIM_TEXT,
                    font=("Helvetica", 11)))
                values.append(canvas.create_text(
                    left + 110, row_y, anchor="w", fill=TEXT,
                    font=("Helvetica", 12, "bold")))
            self.cards.append({"shapes": shapes + values, "values": values})

    def create_status(self):
        """Clock and sensor line in the header, message line in the footer."""
        canvas = self.canvas
        self.clock_text = canvas.create_text(
            self.width - 24, HEADER_H / 2 - 9, anchor="e", fill=TEXT,
            font=("Helvetica", 18, "bold"))
        self.sensor_text = canvas.create_text(
            self.width - 24, HEADER_H / 2 + 17, anchor="e", fill=DIM_TEXT,
            font=("Helvetica", 10))
        self.message_text = canvas.create_text(
            24, self.height - FOOTER_H / 2, anchor="w", fill=WARNING,
            font=("Helvetica", 11))

    # ---------- main loop ----------

    def tick(self):
        """Read the sensor, handle requests and update the picture."""
        now = time.monotonic()
        if now - self.last_read >= READ_S:
            self.last_read = now
            self.read_sensor()
            if hasattr(self, "cards"):
                self.update_panel()
        if now - self.pulse_start >= self.settings["pulse_ms"] / 1000:
            self.pulse_start = now
            self.save_log()
        if self.calibrate_requested:
            self.calibrate_requested = False
            self.start_calibration()
        if self.toggle_requested:
            self.toggle_requested = False
            self.toggle_view()
        if self.clutter.calibration_left(now) == 0:
            self.finish_calibration()
        if hasattr(self, "view"):  # layout has run
            self.view.update(now, self.targets, self.ignored, self.trails,
                             self.pulse_start)
            self.update_status(now)
        self.after(FRAME_MS, self.tick)

    def read_sensor(self):
        """Get new targets; switch to the simulator if the radar is lost."""
        try:
            raw = self.sensor.read()
        except (serial.SerialException, OSError):
            self.sensor.close()
            self.sensor = SimulatedSensor(self.settings["range_mm"])
            self.message = "Radar lost! Switched to SIMULATED"
            return
        self.targets, self.ignored = self.clutter.apply(raw,
                                                        time.monotonic())
        for slot, trail in enumerate(self.trails):
            if slot < len(self.targets):
                target = self.targets[slot]
                trail.append((target.x_mm, target.y_mm))
            else:
                trail.clear()

    def save_log(self):
        """Log people and hidden objects once per heartbeat pulse."""
        try:
            log_targets(self.settings["log_file"], self.targets,
                        self.ignored)
        except OSError as error:
            self.message = f"Log error: {error}"

    # ---------- keys and remote requests ----------

    def toggle_fullscreen(self):
        """Switch between fullscreen and a normal window."""
        self.attributes("-fullscreen", not self.attributes("-fullscreen"))

    def toggle_view(self):
        """Switch between the 2D map and the 3D view."""
        self.view_class = (PerspectiveView if self.view_class is FlatView
                           else FlatView)
        self.layout()

    def request_calibration(self, signum, frame):
        """Signal handler: only set a flag, tick() starts the calibration."""
        self.calibrate_requested = True

    def request_toggle(self, signum, frame):
        """Signal handler: only set a flag, tick() switches the view."""
        self.toggle_requested = True

    def start_calibration(self):
        """Record the empty room so its objects can be ignored."""
        self.clutter.start_calibration(time.monotonic(),
                                       self.settings["calibration_seconds"])

    def finish_calibration(self):
        """Save the recorded objects as ignore zones and redraw them."""
        zones = self.clutter.finish_calibration()
        self.store_zones(zones, f"Calibrated: {len(zones)} ignore zone(s)")

    def reset_zones(self):
        """Forget all ignore zones."""
        self.clutter.zones = []
        self.store_zones([], "Ignore zones cleared")

    def store_zones(self, zones, message):
        """Write zones to the background file and show them on screen."""
        try:
            save_zones(self.settings["background_file"], zones)
            self.message = message
        except OSError as error:
            self.message = f"Zones not saved: {error}"
        self.layout()  # the zones are part of the static background

    # ---------- panel and status ----------

    def update_panel(self):
        """Fill the target cards; called when new radar data arrives."""
        shown = min(len(self.targets), len(self.cards))
        self.canvas.itemconfigure(self.no_targets_text,
                                  state="hidden" if shown else "normal")
        for slot, card in enumerate(self.cards):
            state = "normal" if slot < shown else "hidden"
            for shape in card["shapes"]:
                self.canvas.itemconfigure(shape, state=state)
            if slot >= shown:
                continue
            target = self.targets[slot]
            texts = (f"{target.distance_m:.2f} m",
                     f"{target.angle_deg:+.1f}°  {target.side}",
                     f"{target.speed_cm_s:+.0f} cm/s  "
                     f"{movement_text(target.speed_cm_s)}",
                     f"x {target.x_mm / 1000:+.2f} m   "
                     f"y {target.y_mm / 1000:.2f} m")
            for value, text in zip(card["values"], texts):
                self.canvas.itemconfigure(value, text=text)

    def update_status(self, now):
        """Clock and sensor state in the header, messages in the footer."""
        clock = time.strftime("%H:%M:%S")
        if clock == self.last_clock:  # text only changes once per second
            return
        self.last_clock = clock
        self.canvas.itemconfigure(self.clock_text, text=clock)
        self.canvas.itemconfigure(
            self.sensor_text,
            text=f"{self.sensor.name}  ·  {len(self.targets)} person(s)  ·  "
                 f"{len(self.ignored)} ignored")
        left = self.clutter.calibration_left(now)
        message = self.message
        if left is not None:
            message = (f"CALIBRATING: leave the radar's view  "
                       f"({left:.0f} s left)")
        self.canvas.itemconfigure(self.message_text, text=message)

    def on_close(self):
        """Release the sensor before the window closes."""
        self.sensor.close()
        self.destroy()
