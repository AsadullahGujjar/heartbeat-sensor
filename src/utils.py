"""Sensor logic: HLK-LD2450 radar, simulated targets, settings and logging.

No GUI code here, so everything can be used from the console or from tests.
"""
import csv
import json
import math
import os
import random
import time
from dataclasses import dataclass

import serial

DEFAULT_SETTINGS = {
    "port": "/dev/serial0",
    "baudrate": 256000,
    "range_mm": 6000,
    "pulse_ms": 1000,
    "log_file": "data/log.csv",
    "fullscreen": False,
    "still_seconds": 5,           # no movement this long = object, not person
    "still_tolerance_mm": 10,     # movement smaller than this counts as none
    "zone_radius_mm": 300,        # size of each calibrated ignore zone
    "calibration_seconds": 10,
    "background_file": "data/background.json",
    "flip_left_right": False,     # mirror x if left and right appear swapped
}

FRAME_HEADER = b"\xaa\xff\x03\x00"
FRAME_TAIL = b"\x55\xcc"
FRAME_LENGTH = 30         # header 4 + 3 targets x 8 bytes + tail 2
FIELD_OF_VIEW_DEG = 120   # the LD2450 sees 60 degrees to each side


@dataclass
class Target:
    """One detected person: position in mm, speed in cm/s."""

    x_mm: float          # left/right of the sensor
    y_mm: float          # distance in front of the sensor
    speed_cm_s: float    # radial speed reported by the radar

    @property
    def distance_m(self):
        """Straight-line distance from the sensor in metres."""
        return math.hypot(self.x_mm, self.y_mm) / 1000

    @property
    def angle_deg(self):
        """Angle from the sensor's centre line, 0 = straight ahead."""
        return math.degrees(math.atan2(self.x_mm, self.y_mm))

    @property
    def side(self):
        """'left', 'right' or 'centre', seen from behind the sensor."""
        if self.angle_deg > 3:
            return "right"
        if self.angle_deg < -3:
            return "left"
        return "centre"


def load_settings(path):
    """Return settings from a JSON file; missing or broken file -> defaults."""
    settings = dict(DEFAULT_SETTINGS)
    try:
        with open(path, encoding="utf-8") as file:
            settings.update(json.load(file))
    except (OSError, json.JSONDecodeError) as error:
        print(f"Settings not loaded ({error}), using defaults.")
    return settings


def decode_value(raw):
    """Decode an LD2450 16-bit number: top bit 1 = positive, 0 = negative."""
    if raw & 0x8000:
        return raw - 0x8000
    return -raw


def parse_frame(frame):
    """Return a list of Targets from one 30-byte LD2450 frame.

    A damaged frame returns an empty list.
    """
    if (len(frame) != FRAME_LENGTH or not frame.startswith(FRAME_HEADER)
            or not frame.endswith(FRAME_TAIL)):
        return []
    targets = []
    for slot in range(3):
        start = 4 + slot * 8
        chunk = frame[start:start + 8]
        if chunk == bytes(8):  # all zeros = no person in this slot
            continue
        x = decode_value(int.from_bytes(chunk[0:2], "little"))
        y = decode_value(int.from_bytes(chunk[2:4], "little"))
        speed = decode_value(int.from_bytes(chunk[4:6], "little"))
        targets.append(Target(x, y, speed))
    return targets


def load_zones(path):
    """Return the saved ignore zones as (x_mm, y_mm) tuples; none -> []."""
    try:
        with open(path, encoding="utf-8") as file:
            return [tuple(zone) for zone in json.load(file)["zones"]]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"Ignore zones not loaded ({error}), starting without them.")
        return []


def save_zones(path, zones):
    """Save the ignore zones to a JSON file."""
    with open(path, "w", encoding="utf-8") as file:
        json.dump({"zones": [[round(x), round(y)] for x, y in zones]},
                  file, indent=4)


class ClutterFilter:
    """Separates people from objects such as monitors or cupboards.

    Two rules hide an echo:
    - it sits inside an ignore zone recorded while the room was empty,
    - it has not moved at all for a few seconds (people always move a
      little, if only from breathing).
    """

    def __init__(self, settings, zones=()):
        self.still_seconds = settings["still_seconds"]
        self.tolerance_mm = settings["still_tolerance_mm"]
        self.zone_radius_mm = settings["zone_radius_mm"]
        self.zones = list(zones)
        self.anchors = {}             # slot -> (x_mm, y_mm, still since)
        self.calibration_end = None   # time when calibration finishes
        self.samples = []             # echoes seen during calibration

    def apply(self, targets, now):
        """Split targets into (people, ignored). now = time in seconds."""
        if self.calibration_end is not None:
            self.samples.extend((t.x_mm, t.y_mm) for t in targets)
        people, ignored = [], []
        for slot, target in enumerate(targets):
            if self.in_zone(target) or self.is_still(slot, target, now):
                ignored.append(target)
            else:
                people.append(target)
        for slot in list(self.anchors):  # forget slots that are now empty
            if slot >= len(targets):
                del self.anchors[slot]
        return people, ignored

    def in_zone(self, target):
        """True if the target lies inside a calibrated ignore zone."""
        return any(math.hypot(target.x_mm - x, target.y_mm - y)
                   <= self.zone_radius_mm for x, y in self.zones)

    def is_still(self, slot, target, now):
        """True if this slot's target has not moved for still_seconds."""
        x, y, since = self.anchors.get(slot, (target.x_mm, target.y_mm, now))
        if math.hypot(target.x_mm - x, target.y_mm - y) > self.tolerance_mm:
            x, y, since = target.x_mm, target.y_mm, now  # it moved
        self.anchors[slot] = (x, y, since)
        return now - since >= self.still_seconds

    def start_calibration(self, now, seconds):
        """Record every echo for a while; the room must be empty."""
        self.samples = []
        self.calibration_end = now + seconds

    def calibration_left(self, now):
        """Seconds of calibration left, or None when not calibrating."""
        if self.calibration_end is None:
            return None
        return max(0.0, self.calibration_end - now)

    def finish_calibration(self):
        """Group the recorded echoes into ignore zones and return them."""
        groups = []  # [sum_x, sum_y, count] per zone
        for x, y in self.samples:
            for group in groups:
                centre_x, centre_y = group[0] / group[2], group[1] / group[2]
                distance = math.hypot(x - centre_x, y - centre_y)
                if distance <= self.zone_radius_mm:
                    group[0] += x
                    group[1] += y
                    group[2] += 1
                    break
            else:
                groups.append([x, y, 1])
        self.zones = [(sx / n, sy / n) for sx, sy, n in groups]
        self.calibration_end = None
        self.samples = []
        return self.zones


LOG_HEADER = ["time", "kind", "x_mm", "y_mm", "speed_cm_s"]


def log_targets(path, people, ignored=()):
    """Append one CSV row per target; kind is 'person' or 'ignored'.

    'ignored' rows are echoes the clutter filter hid, so the log shows what
    the radar saw as well as what the filter decided.
    """
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    new_file = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        if new_file:
            writer.writerow(LOG_HEADER)
        for kind, targets in (("person", people), ("ignored", ignored)):
            for target in targets:
                writer.writerow([now, kind, round(target.x_mm),
                                 round(target.y_mm),
                                 round(target.speed_cm_s)])


class SimulatedSensor:
    """Fake radar: people walking around inside the field of view."""

    name = "SIMULATED"

    def __init__(self, range_mm, people=2):
        self.range_mm = range_mm
        self.people = [[random.uniform(-1000, 1000),
                        random.uniform(1000, range_mm - 1000)]
                       for _ in range(people)]

    def read(self):
        """Move every person a little and return them as Targets.

        Meant to be called about 10 times per second.
        """
        half_angle = math.radians(FIELD_OF_VIEW_DEG / 2)
        targets = []
        for person in self.people:
            step_y = random.uniform(-40, 40)
            person[0] += random.uniform(-40, 40)
            person[1] = min(max(person[1] + step_y, 300), self.range_mm - 300)
            limit = person[1] * math.tan(half_angle)  # stay inside the cone
            person[0] = min(max(person[0], -limit), limit)
            # step_y mm per 0.1 s = step_y cm/s
            targets.append(Target(person[0], person[1], step_y))
        return targets

    def close(self):
        """Nothing to close; exists so both sensors work the same way."""


class LD2450Sensor:
    """Real HLK-LD2450 radar on a serial port."""

    def __init__(self, port, baudrate, flip_left_right=False):
        self.name = f"LD2450 on {port}"
        self.flip = flip_left_right
        # exclusive: a second program opening the port is refused, instead
        # of both silently getting half of the frames each
        self.connection = serial.Serial(port, baudrate, timeout=0,
                                        exclusive=True)
        self.buffer = bytearray()
        self.targets = []

    def read(self):
        """Return targets from the newest complete frame, without waiting.

        Keeps the previous targets when no new frame has arrived yet.
        Raises serial.SerialException or OSError if the radar is unplugged.
        """
        self.buffer += self.connection.read(self.connection.in_waiting)
        last_start = len(self.buffer) - FRAME_LENGTH
        start = -1
        if last_start >= 0:  # a negative end would count from the back
            start = self.buffer.rfind(FRAME_HEADER, 0,
                                      last_start + len(FRAME_HEADER))
        if start >= 0:
            frame = bytes(self.buffer[start:start + FRAME_LENGTH])
            if frame.endswith(FRAME_TAIL):
                self.targets = parse_frame(frame)
                if self.flip:  # mirror: left <-> right
                    self.targets = [Target(-t.x_mm, t.y_mm, t.speed_cm_s)
                                    for t in self.targets]
            del self.buffer[:start + FRAME_LENGTH]
        del self.buffer[:-2 * FRAME_LENGTH]  # never let the buffer grow
        return self.targets

    def close(self):
        """Release the serial port."""
        self.connection.close()


def open_sensor(settings):
    """Open the real radar, or fall back to the simulator if it is missing."""
    try:
        return LD2450Sensor(settings["port"], settings["baudrate"],
                            settings["flip_left_right"])
    except serial.SerialException as error:
        print(f"Radar not found ({error}), using simulated targets.")
        return SimulatedSensor(settings["range_mm"])
