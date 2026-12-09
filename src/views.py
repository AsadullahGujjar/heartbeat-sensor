"""The radar picture: a flat 2D map or a 3D perspective view.

Both views offer the same two methods, so the window can switch between them:
    draw(zones)  - draw the background and create every moving shape once
    update(...)  - move and recolour those shapes for the current frame
Shapes are never deleted per frame, because that is slow on the Pi.
"""
import math

from .utils import FIELD_OF_VIEW_DEG

SWEEP_S = 2.5             # one sweep from left edge to right edge
SWEEP_TAIL = 8            # fading lines behind the sweep line
TRAIL_LENGTH = 25         # remembered positions per target (2.5 s)
GLOW = ((26, 0.15), (18, 0.35), (11, 0.7), (6, 1))  # (radius px, strength)
# curves in 3D are chains of straight pieces; each piece costs paint time
# on the Pi, so use as few as still look smooth
ARC_STEPS = 8
CIRCLE_STEPS = 8

BACKGROUND = "#050b07"
GRID = "#16402a"
GRID_TEXT = "#4f9a68"
ACCENT = "#39ff7a"
TEXT = "#d4f7dc"
DIM_TEXT = "#6f9e7c"
PANEL = "#09160e"
WARNING = "#ffb347"
IGNORED = "#5a6b60"       # objects hidden by the clutter filter
TARGET_COLORS = ["#ff5252", "#ffd23f", "#4dd2ff"]


def blend(color, strength):
    """Mix a hex colour with the background; strength 1 = pure colour."""
    strength = min(max(strength, 0), 1)
    rgb = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
    back = [int(BACKGROUND[i:i + 2], 16) for i in (1, 3, 5)]
    mixed = [round(b + (c - b) * strength) for c, b in zip(rgb, back)]
    return "#{:02x}{:02x}{:02x}".format(*mixed)


def floor_point(angle_deg, radius_mm):
    """Floor position (x_mm, y_mm) at an angle (0 = straight ahead)."""
    angle = math.radians(angle_deg)
    return radius_mm * math.sin(angle), radius_mm * math.cos(angle)


def fan_arc(radius_mm, steps=ARC_STEPS):
    """Floor points along the fan's curved edge at one distance."""
    half = FIELD_OF_VIEW_DEG / 2
    return [floor_point(-half + FIELD_OF_VIEW_DEG * i / steps, radius_mm)
            for i in range(steps + 1)]


def circle(x_mm, y_mm, radius_mm, steps=CIRCLE_STEPS):
    """Floor points of a circle around (x_mm, y_mm)."""
    return [(x_mm + radius_mm * math.cos(2 * math.pi * i / steps),
             y_mm + radius_mm * math.sin(2 * math.pi * i / steps))
            for i in range(steps + 1)]


class RadarView:
    """What both views share: sizes, sweep timing and pulse brightness."""

    def __init__(self, canvas, settings, box):
        self.canvas = canvas
        self.range_mm = settings["range_mm"]
        self.zone_radius_mm = settings["zone_radius_mm"]
        self.left, self.top, self.right, self.bottom = box

    @staticmethod
    def sweep_angle(now, step):
        """Sweep angle now, or `step` tail positions ago (back and forth)."""
        phase = ((now - step * 0.04) % (2 * SWEEP_S)) / SWEEP_S
        sweep = phase if phase <= 1 else 2 - phase
        return -FIELD_OF_VIEW_DEG / 2 + sweep * FIELD_OF_VIEW_DEG

    @staticmethod
    def glow(now, pulse_start):
        """Brightness of the blips: 1 at a heartbeat, then fading."""
        return 0.35 + 0.65 * math.exp(-3 * (now - pulse_start))

    def draw_sides(self, left_xy, right_xy, sensor_xy):
        """LEFT / RIGHT labels, as seen standing behind the sensor."""
        font = ("Helvetica", 13, "bold")
        self.canvas.create_text(*left_xy, text="◀  LEFT", fill=GRID_TEXT,
                                font=font)
        self.canvas.create_text(*right_xy, text="RIGHT  ▶", fill=GRID_TEXT,
                                font=font)
        self.canvas.create_text(sensor_xy[0], sensor_xy[1] + 32,
                                text="(seen from behind the sensor)",
                                fill=GRID_TEXT, font=("Helvetica", 9))

    def hide(self, shapes):
        """Hide a list of shapes."""
        for shape in shapes:
            self.canvas.itemconfigure(shape, state="hidden")

    def place_trail(self, ovals, trail, to_screen, growth):
        """Show a target's past positions as dots; oldest = smallest."""
        points = list(trail)[:-1]  # last point = the target itself
        for index, oval in enumerate(ovals):
            point = len(points) - len(ovals) + index  # oldest = dimmest oval
            if point < 0:
                self.canvas.itemconfigure(oval, state="hidden")
                continue
            x, y = to_screen(*points[point])
            size = 1.5 + growth * index / len(ovals)
            self.canvas.coords(oval, x - size, y - size, x + size, y + size)
            self.canvas.itemconfigure(oval, state="normal")


class FlatView(RadarView):
    """Radar seen from straight above: the classic 2D fan."""

    name = "2D map"

    def __init__(self, canvas, settings, box):
        super().__init__(canvas, settings, box)
        radar_w, radar_h = self.right - self.left, self.bottom - self.top
        half_width = math.sin(math.radians(FIELD_OF_VIEW_DEG / 2))
        self.radius = max(50, min((radar_w - 140) / (2 * half_width),
                                  radar_h - 90))
        self.origin_x = self.left + radar_w / 2
        self.origin_y = self.top + (radar_h + self.radius) / 2 + 20
        self.scale = self.radius / self.range_mm  # px per mm

    def to_screen(self, x_mm, y_mm):
        """Convert floor millimetres to canvas pixels."""
        return (self.origin_x + x_mm * self.scale,
                self.origin_y - y_mm * self.scale)

    def fan_box(self, radius):
        """Bounding box (pixels) of a circle around the sensor, for arcs."""
        return (self.origin_x - radius, self.origin_y - radius,
                self.origin_x + radius, self.origin_y + radius)

    def draw(self, zones):
        """Draw the fan, rings, spokes and zones; create moving shapes."""
        canvas = self.canvas
        half = FIELD_OF_VIEW_DEG / 2
        # no fill and no dashed lines: both repaint very slowly on the Pi
        canvas.create_arc(*self.fan_box(self.radius), start=90 - half,
                          extent=FIELD_OF_VIEW_DEG, style="pieslice",
                          outline=GRID, width=2)
        metres = int(self.range_mm // 1000)
        for ring in range(1, metres + 1):
            r = ring * 1000 * self.scale
            canvas.create_arc(*self.fan_box(r), start=90 - half,
                              extent=FIELD_OF_VIEW_DEG, style="arc",
                              outline=GRID)
            if ring == metres:  # outer edge: the -60 degree label sits here
                continue
            label_x, label_y = self.to_screen(*floor_point(-half,
                                                           ring * 1000))
            canvas.create_text(label_x - 8, label_y, text=f"{ring} m",
                               anchor="e", fill=GRID_TEXT,
                               font=("Helvetica", 11))
        for angle in range(-60, 61, 15):
            end = self.to_screen(*floor_point(angle, self.range_mm))
            canvas.create_line(self.origin_x, self.origin_y, *end, fill=GRID)
            if angle % 30 == 0:
                label = self.to_screen(*floor_point(
                    angle, self.range_mm + 22 / self.scale))
                canvas.create_text(*label, text=f"{angle:+d}°",
                                   fill=GRID_TEXT, font=("Helvetica", 11))
        zone_r = self.zone_radius_mm * self.scale
        for x_mm, y_mm in zones:
            x, y = self.to_screen(x_mm, y_mm)
            canvas.create_oval(x - zone_r, y - zone_r, x + zone_r,
                               y + zone_r, outline=IGNORED)
            canvas.create_text(x, y + zone_r + 10, text="ignored zone",
                               fill=IGNORED, font=("Helvetica", 9))
        canvas.create_oval(self.origin_x - 6, self.origin_y - 6,
                           self.origin_x + 6, self.origin_y + 6,
                           fill=ACCENT, outline="")
        canvas.create_text(self.origin_x, self.origin_y + 18, text="SENSOR",
                           fill=GRID_TEXT, font=("Helvetica", 9, "bold"))
        side_offset = self.radius * 0.45
        self.draw_sides((self.origin_x - side_offset, self.origin_y),
                        (self.origin_x + side_offset, self.origin_y),
                        (self.origin_x, self.origin_y))
        self.create_moving_shapes()

    def create_moving_shapes(self):
        """Create sweep, pulse ring, grey object rings and target blips."""
        canvas = self.canvas
        half = FIELD_OF_VIEW_DEG / 2
        self.sweep_lines = [
            canvas.create_line(0, 0, 0, 0, width=3 if step == 0 else 2,
                               fill=blend(ACCENT, 0.7 - step * 0.08))
            for step in range(SWEEP_TAIL)]
        self.pulse_arc = canvas.create_arc(0, 0, 0, 0, start=90 - half,
                                           extent=FIELD_OF_VIEW_DEG,
                                           style="arc", width=3,
                                           state="hidden")
        self.ignored_marks = [
            canvas.create_oval(0, 0, 0, 0, outline=IGNORED, width=2,
                               state="hidden")
            for _ in TARGET_COLORS]
        self.blips = []
        for color in TARGET_COLORS:
            trail = [canvas.create_oval(0, 0, 0, 0, outline="",
                                        state="hidden",
                                        fill=blend(color, 0.15 + 0.4 * index
                                                   / TRAIL_LENGTH))
                     for index in range(TRAIL_LENGTH - 1)]
            glow = [canvas.create_oval(0, 0, 0, 0, outline="",
                                       state="hidden")
                    for _ in GLOW]
            label = canvas.create_text(0, 0, fill=color, state="hidden",
                                       font=("Helvetica", 12, "bold"))
            self.blips.append({"trail": trail, "glow": glow,
                               "label": label})

    def update(self, now, people, ignored, trails, pulse_start):
        """Move the sweep, pulse ring, blips and grey object rings."""
        for step, line in enumerate(self.sweep_lines):
            end = self.to_screen(*floor_point(self.sweep_angle(now, step),
                                              self.range_mm))
            self.canvas.coords(line, self.origin_x, self.origin_y, *end)
        age = now - pulse_start
        if age > 0.9:
            self.canvas.itemconfigure(self.pulse_arc, state="hidden")
        else:
            self.canvas.coords(self.pulse_arc,
                               *self.fan_box(max(1, self.radius * age / 0.9)))
            self.canvas.itemconfigure(
                self.pulse_arc, state="normal",
                outline=blend(ACCENT, 0.8 * (1 - age / 0.9)))
        glow = self.glow(now, pulse_start)
        for slot, blip in enumerate(self.blips):
            target = people[slot] if slot < len(people) else None
            self.update_blip(slot, blip, target, trails[slot], glow)
        for slot, mark in enumerate(self.ignored_marks):
            if slot < len(ignored):
                x, y = self.to_screen(ignored[slot].x_mm, ignored[slot].y_mm)
                self.canvas.coords(mark, x - 9, y - 9, x + 9, y + 9)
                self.canvas.itemconfigure(mark, state="normal")
            else:
                self.canvas.itemconfigure(mark, state="hidden")

    def update_blip(self, slot, blip, target, trail, glow):
        """Trail, glowing blip and label for one target slot."""
        if target is None or target.y_mm > self.range_mm:
            self.hide(blip["trail"] + blip["glow"] + [blip["label"]])
            return
        self.place_trail(blip["trail"], trail, self.to_screen, growth=3.5)
        x, y = self.to_screen(target.x_mm, target.y_mm)
        color = TARGET_COLORS[slot]
        for oval, (size, strength) in zip(blip["glow"], GLOW):
            self.canvas.coords(oval, x - size, y - size, x + size, y + size)
            self.canvas.itemconfigure(oval, state="normal",
                                      fill=blend(color, strength * glow))
        # each target labels on its own side so close blips stay readable
        dx, dy, anchor = ((30, -14, "w"), (30, 16, "w"), (-30, -14, "e"))[slot]
        self.canvas.coords(blip["label"], x + dx, y + dy)
        self.canvas.itemconfigure(
            blip["label"], state="normal", anchor=anchor,
            text=f"T{slot + 1}  {target.distance_m:.2f} m")


class PerspectiveView(RadarView):
    """Radar floor seen from a camera above and behind the sensor.

    People are drawn as glowing figures standing on the floor. The radar
    does not measure height, so every figure has the same height.
    """

    name = "3D view"
    CAMERA_BACK_MM = 2500     # camera stands this far behind the sensor
    CAMERA_HEIGHT_MM = 5000   # ... and this high above the floor
    PITCH_DEG = 50            # ... looking down by this angle
    BODY_HEIGHT_MM = 1350
    BODY_WIDTH_MM = 420
    HEAD_MM = 130             # head radius
    SHADOW_MM = 300           # floor ring around each person

    def __init__(self, canvas, settings, box):
        super().__init__(canvas, settings, box)
        self.pitch = math.radians(self.PITCH_DEG)
        # fit the far edge of the fan and a person standing there on screen
        corners = [self.raw_project(x, y, z)
                   for x, y in fan_arc(self.range_mm, 12) + [(0, 0)]
                   for z in (0, self.BODY_HEIGHT_MM)]
        us, vs = [u for u, _ in corners], [v for _, v in corners]
        self.focal = min((self.right - self.left - 160) / (max(us) - min(us)),
                         (self.bottom - self.top - 90) / (max(vs) - min(vs)))
        self.mid_u = (max(us) + min(us)) / 2
        self.mid_v = (max(vs) + min(vs)) / 2
        self.centre_x = (self.left + self.right) / 2
        self.centre_y = (self.top + self.bottom) / 2 + 10

    def raw_project(self, x_mm, y_mm, z_mm):
        """Perspective projection: room point -> (u, v) before scaling."""
        forward = y_mm + self.CAMERA_BACK_MM   # seen from the camera
        up = z_mm - self.CAMERA_HEIGHT_MM
        depth = forward * math.cos(self.pitch) - up * math.sin(self.pitch)
        height = forward * math.sin(self.pitch) + up * math.cos(self.pitch)
        return x_mm / depth, height / depth  # far away = closer to centre

    def project(self, x_mm, y_mm, z_mm=0):
        """Room point (mm) -> canvas pixel."""
        u, v = self.raw_project(x_mm, y_mm, z_mm)
        return (self.centre_x + self.focal * (u - self.mid_u),
                self.centre_y - self.focal * (v - self.mid_v))

    def flat(self, floor_points, z_mm=0):
        """Project floor points and flatten them into x1, y1, x2, y2 ..."""
        return [value for x, y in floor_points
                for value in self.project(x, y, z_mm)]

    def draw(self, zones):
        """Draw the floor fan, rings, spokes and zones; create shapes."""
        canvas = self.canvas
        half = FIELD_OF_VIEW_DEG / 2
        canvas.create_polygon(*self.flat([(0, 0)] + fan_arc(self.range_mm)),
                              fill="", outline=GRID, width=2)
        metres = int(self.range_mm // 1000)
        for ring in range(1, metres):
            canvas.create_line(*self.flat(fan_arc(ring * 1000)), fill=GRID)
            label = self.project(*floor_point(-half, ring * 1000))
            canvas.create_text(label[0] - 8, label[1], text=f"{ring} m",
                               anchor="e", fill=GRID_TEXT,
                               font=("Helvetica", 11))
        for angle in range(-60, 61, 15):
            canvas.create_line(*self.project(0, 0),
                               *self.project(*floor_point(angle,
                                                          self.range_mm)),
                               fill=GRID)
            if angle % 30 == 0:
                label = self.project(*floor_point(angle,
                                                  self.range_mm + 350))
                canvas.create_text(*label, text=f"{angle:+d}°",
                                   fill=GRID_TEXT, font=("Helvetica", 11))
        for x_mm, y_mm in zones:
            canvas.create_line(*self.flat(circle(x_mm, y_mm,
                                                 self.zone_radius_mm)),
                               fill=IGNORED)
            label = self.project(x_mm, y_mm - self.zone_radius_mm - 150)
            canvas.create_text(*label, text="ignored zone", fill=IGNORED,
                               font=("Helvetica", 9))
        canvas.create_line(*self.project(0, 0), *self.project(0, 0, 300),
                           fill=ACCENT, width=3)
        top_x, top_y = self.project(0, 0, 300)
        canvas.create_oval(top_x - 6, top_y - 6, top_x + 6, top_y + 6,
                           fill=ACCENT, outline="")
        base_x, base_y = self.project(0, 0)
        canvas.create_text(base_x, base_y + 16, text="SENSOR",
                           fill=GRID_TEXT, font=("Helvetica", 9, "bold"))
        self.draw_sides(self.project(-0.45 * self.range_mm, 0),
                        self.project(0.45 * self.range_mm, 0),
                        (base_x, base_y))
        self.create_moving_shapes()

    def create_moving_shapes(self):
        """Create sweep, pulse ring, grey object rings and figures."""
        canvas = self.canvas
        self.sweep_lines = [
            canvas.create_line(0, 0, 0, 0, width=3 if step == 0 else 2,
                               fill=blend(ACCENT, 0.7 - step * 0.08))
            for step in range(SWEEP_TAIL)]
        self.pulse_line = canvas.create_line(0, 0, 0, 0, width=3,
                                             state="hidden")
        self.ignored_marks = [
            canvas.create_line(0, 0, 0, 0, fill=IGNORED, width=2,
                               state="hidden")
            for _ in TARGET_COLORS]
        self.figures = []
        self.order = []   # current front-to-back drawing order of figures
        for slot, color in enumerate(TARGET_COLORS):
            tag = f"figure{slot}"
            trail = [canvas.create_oval(0, 0, 0, 0, outline="",
                                        state="hidden", tags=tag,
                                        fill=blend(color, 0.15 + 0.4 * index
                                                   / TRAIL_LENGTH))
                     for index in range(TRAIL_LENGTH - 1)]
            figure = {
                "tag": tag, "trail": trail,
                "shadow": canvas.create_line(0, 0, 0, 0, fill=color,
                                             width=2, tags=tag,
                                             state="hidden"),
                "body": canvas.create_polygon(0, 0, 0, 0, 0, 0, outline=color,
                                              width=2, tags=tag,
                                              state="hidden"),
                "head": canvas.create_oval(0, 0, 0, 0, outline=color,
                                           width=2, tags=tag,
                                           state="hidden"),
                "label": canvas.create_text(0, 0, fill=color, tags=tag,
                                            state="hidden",
                                            font=("Helvetica", 12, "bold"))}
            self.figures.append(figure)

    def update(self, now, people, ignored, trails, pulse_start):
        """Move the sweep, pulse ring, figures and grey object rings."""
        origin = self.project(0, 0)
        for step, line in enumerate(self.sweep_lines):
            end = self.project(*floor_point(self.sweep_angle(now, step),
                                            self.range_mm))
            self.canvas.coords(line, *origin, *end)
        age = now - pulse_start
        if age > 0.9:
            self.canvas.itemconfigure(self.pulse_line, state="hidden")
        else:
            radius = max(10, self.range_mm * age / 0.9)
            self.canvas.coords(self.pulse_line, *self.flat(fan_arc(radius)))
            self.canvas.itemconfigure(
                self.pulse_line, state="normal",
                fill=blend(ACCENT, 0.8 * (1 - age / 0.9)))
        for slot, mark in enumerate(self.ignored_marks):
            if slot < len(ignored):
                self.canvas.coords(mark, *self.flat(circle(
                    ignored[slot].x_mm, ignored[slot].y_mm, 150)))
                self.canvas.itemconfigure(mark, state="normal")
            else:
                self.canvas.itemconfigure(mark, state="hidden")
        glow = self.glow(now, pulse_start)
        for slot, figure in enumerate(self.figures):
            target = people[slot] if slot < len(people) else None
            self.update_figure(slot, figure, target, trails[slot], glow)
        # far figures first, near ones on top, so overlaps look right;
        # restacking forces a full repaint, so only do it when order changes
        order = sorted(range(min(len(people), len(self.figures))),
                       key=lambda s: -people[s].y_mm)
        if order != self.order:
            self.order = order
            for slot in order:
                self.canvas.tag_raise(self.figures[slot]["tag"])

    def update_figure(self, slot, figure, target, trail, glow):
        """Floor trail, shadow ring, body, head and label of one person."""
        shapes = [figure[key] for key in ("shadow", "body", "head", "label")]
        if target is None or target.y_mm > self.range_mm:
            self.hide(figure["trail"] + shapes)
            return
        self.place_trail(figure["trail"], trail, self.project, growth=2.5)
        x_mm, y_mm = target.x_mm, target.y_mm
        color = TARGET_COLORS[slot]
        half = self.BODY_WIDTH_MM / 2
        self.canvas.coords(figure["shadow"], *self.flat(
            circle(x_mm, y_mm, self.SHADOW_MM)))
        self.canvas.coords(figure["body"], *self.flat(
            [(x_mm - half, y_mm), (x_mm + half, y_mm)]),
            *self.flat([(x_mm + half * 0.7, y_mm), (x_mm - half * 0.7, y_mm)],
                       self.BODY_HEIGHT_MM))
        head_z = self.BODY_HEIGHT_MM + self.HEAD_MM * 1.6
        head_x, head_y = self.project(x_mm, y_mm, head_z)
        edge_x, _ = self.project(x_mm + self.HEAD_MM, y_mm, head_z)
        head_r = abs(edge_x - head_x)
        self.canvas.coords(figure["head"], head_x - head_r, head_y - head_r,
                           head_x + head_r, head_y + head_r)
        self.canvas.coords(figure["label"], head_x, head_y - head_r - 14)
        self.canvas.itemconfigure(figure["shadow"],
                                  fill=blend(color, 0.3 + 0.5 * glow))
        self.canvas.itemconfigure(figure["body"],
                                  fill=blend(color, 0.15 + 0.45 * glow))
        self.canvas.itemconfigure(figure["head"],
                                  fill=blend(color, 0.4 + 0.6 * glow))
        self.canvas.itemconfigure(
            figure["label"], text=f"T{slot + 1}  {target.distance_m:.2f} m")
        for shape in shapes:
            self.canvas.itemconfigure(shape, state="normal")
