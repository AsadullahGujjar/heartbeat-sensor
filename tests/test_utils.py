"""Tests for the sensor logic. Run with: python -m unittest"""
import csv
import math
import os
import tempfile
import unittest

from src.utils import (DEFAULT_SETTINGS, FIELD_OF_VIEW_DEG, LOG_HEADER,
                       ClutterFilter, LD2450Sensor, SimulatedSensor, Target,
                       decode_value, load_zones, log_targets, parse_frame,
                       save_zones)

# Example frame from the LD2450 datasheet:
# one target at x=-782 mm, y=1713 mm, speed -16 cm/s
EXAMPLE_FRAME = bytes.fromhex(
    "AAFF0300" "0E03B1861000" "4001" + "00" * 16 + "55CC")


class FakeSerial:
    """Stands in for serial.Serial: hands out prepared bytes."""

    def __init__(self, data):
        self.data = bytearray(data)

    @property
    def in_waiting(self):
        return len(self.data)

    def read(self, size):
        chunk = bytes(self.data[:size])
        del self.data[:size]
        return chunk


class TestParser(unittest.TestCase):

    def test_decode_value(self):
        self.assertEqual(decode_value(0x86B1), 1713)
        self.assertEqual(decode_value(0x030E), -782)

    def test_example_frame(self):
        self.assertEqual(parse_frame(EXAMPLE_FRAME),
                         [Target(-782, 1713, -16)])

    def test_damaged_frame_is_ignored(self):
        self.assertEqual(parse_frame(EXAMPLE_FRAME[:-1]), [])
        self.assertEqual(parse_frame(b"\x00" + EXAMPLE_FRAME[1:]), [])


class TestTarget(unittest.TestCase):

    def test_distance_and_angle(self):
        target = Target(1000, 1000, 0)
        self.assertAlmostEqual(target.distance_m, math.sqrt(2))
        self.assertAlmostEqual(target.angle_deg, 45)
        self.assertAlmostEqual(Target(0, 2000, 0).angle_deg, 0)
        self.assertAlmostEqual(Target(-500, 500, 0).angle_deg, -45)
        self.assertEqual(Target(1000, 1000, 0).side, "right")
        self.assertEqual(Target(-1000, 1000, 0).side, "left")
        self.assertEqual(Target(20, 2000, 0).side, "centre")


class TestLD2450Reader(unittest.TestCase):

    def make_sensor(self, data, flip=False):
        sensor = LD2450Sensor.__new__(LD2450Sensor)  # skip the real port
        sensor.connection = FakeSerial(data)
        sensor.buffer = bytearray()
        sensor.targets = []
        sensor.flip = flip
        return sensor

    def test_flip_mirrors_left_and_right(self):
        sensor = self.make_sensor(EXAMPLE_FRAME, flip=True)
        self.assertEqual(sensor.read(), [Target(782, 1713, -16)])

    def test_finds_newest_frame_in_stream(self):
        newer = bytearray(EXAMPLE_FRAME)
        newer[6:8] = (0x86B1 + 1000).to_bytes(2, "little")  # y = 2713
        sensor = self.make_sensor(b"\x12\x34" + EXAMPLE_FRAME + newer)
        self.assertEqual(sensor.read(), [Target(-782, 2713, -16)])

    def test_keeps_last_targets_until_frame_complete(self):
        sensor = self.make_sensor(EXAMPLE_FRAME + EXAMPLE_FRAME[:10])
        first = sensor.read()
        self.assertEqual(first, [Target(-782, 1713, -16)])
        self.assertEqual(sensor.read(), first)  # half frame: no change


class TestClutterFilter(unittest.TestCase):

    def test_object_that_never_moves_is_ignored_after_5_s(self):
        clutter = ClutterFilter(DEFAULT_SETTINGS)
        monitor = Target(-785, 1983, 0)
        for second in range(5):
            people, ignored = clutter.apply([monitor], now=second)
            self.assertEqual(people, [monitor])  # not still long enough yet
        people, ignored = clutter.apply([monitor], now=5)
        self.assertEqual((people, ignored), ([], [monitor]))

    def test_person_who_keeps_moving_is_kept(self):
        clutter = ClutterFilter(DEFAULT_SETTINGS)
        for second in range(20):
            person = Target(500 + 30 * (second % 2), 2000, 0)  # breathing
            people, ignored = clutter.apply([person], now=second)
        self.assertEqual((people, ignored), ([person], []))

    def test_target_inside_ignore_zone_is_ignored(self):
        clutter = ClutterFilter(DEFAULT_SETTINGS, zones=[(0, 1000)])
        near, far = Target(100, 1100, 0), Target(0, 3000, 0)
        self.assertEqual(clutter.apply([near, far], now=0), ([far], [near]))

    def test_calibration_groups_echoes_into_zones(self):
        clutter = ClutterFilter(DEFAULT_SETTINGS)
        clutter.start_calibration(now=0, seconds=10)
        self.assertEqual(clutter.calibration_left(4), 6)
        for wobble in (0, 20, -20):  # one object seen three times
            clutter.apply([Target(1000 + wobble, 2000, 0),
                           Target(-1500, 4000 + wobble, 0)], now=1)
        zones = clutter.finish_calibration()
        self.assertEqual(len(zones), 2)
        self.assertAlmostEqual(zones[0][0], 1000)
        self.assertIsNone(clutter.calibration_left(20))

    def test_zones_survive_saving_and_loading(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "background.json")
            self.assertEqual(load_zones(path), [])  # no file yet
            save_zones(path, [(1000.4, 2000.6)])
            self.assertEqual(load_zones(path), [(1000, 2001)])


class TestLog(unittest.TestCase):

    def test_log_has_header_once_and_marks_ignored_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "log.csv")
            log_targets(path, [Target(100, 2000, -12)], [Target(0, 480, 0)])
            log_targets(path, [], [Target(0, 480, 0)])
            with open(path, newline="", encoding="utf-8") as file:
                rows = list(csv.reader(file))
        self.assertEqual(rows[0], LOG_HEADER)
        self.assertEqual([row[1:] for row in rows[1:]],
                         [["person", "100", "2000", "-12"],
                          ["ignored", "0", "480", "0"],
                          ["ignored", "0", "480", "0"]])


class TestSimulator(unittest.TestCase):

    def test_people_stay_inside_the_cone(self):
        sensor = SimulatedSensor(range_mm=6000, people=3)
        half_angle = math.radians(FIELD_OF_VIEW_DEG / 2)
        for _ in range(500):
            for target in sensor.read():
                self.assertTrue(300 <= target.y_mm <= 5700)
                self.assertLessEqual(abs(target.x_mm),
                                     target.y_mm * math.tan(half_angle)
                                     + 1e-6)


if __name__ == "__main__":
    unittest.main()
