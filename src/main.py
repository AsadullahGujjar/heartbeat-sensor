"""Entry point: load settings, connect the radar, open the window.

Run from the project folder with: python -m src.main
"""
from .gui import RadarWindow
from .utils import load_settings, open_sensor


def main():
    """Start the heartbeat sensor application."""
    settings = load_settings("data/settings.json")
    sensor = open_sensor(settings)
    RadarWindow(sensor, settings).mainloop()


if __name__ == "__main__":
    main()
