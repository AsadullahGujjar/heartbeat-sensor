"""Record raw radar targets to a CSV file for checking directions and speed.

Run on the Pi (stop the app first, it holds the serial port):
    python3 record_radar.py 180 data/walk_test.csv
"""
import csv
import sys
import time

from src.utils import LD2450Sensor, load_settings


def record(seconds, path):
    """Save every new radar reading (10 per second) for `seconds` seconds."""
    settings = load_settings("data/settings.json")
    sensor = LD2450Sensor(settings["port"], settings["baudrate"])
    end = time.monotonic() + seconds
    previous = None
    with open(path, "w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file)
        writer.writerow(["time", "slot", "x_mm", "y_mm", "speed_cm_s",
                         "distance_m", "angle_deg"])
        while time.monotonic() < end:
            targets = sensor.read()
            if targets != previous:  # only new frames
                now = time.strftime("%H:%M:%S") + f".{int(time.time() * 10) % 10}"
                for slot, t in enumerate(targets):
                    writer.writerow([now, slot, round(t.x_mm), round(t.y_mm),
                                     round(t.speed_cm_s),
                                     round(t.distance_m, 2),
                                     round(t.angle_deg, 1)])
                file.flush()
                previous = targets
            time.sleep(0.05)
    sensor.close()


if __name__ == "__main__":
    record(float(sys.argv[1]), sys.argv[2])
