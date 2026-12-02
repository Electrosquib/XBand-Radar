"""Persistent rover connection settings, shared by the dashboard and bridge."""
import json
import os
from pathlib import Path


def load_gnss_config(data_root=None, environ=None):
    env = os.environ if environ is None else environ
    root = Path(data_root or env.get("RADAR_DATA_DIR") or Path(__file__).resolve().parents[1] / "Data")
    path = root / "gnss_settings.json"
    settings = {"port": "/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0",
                "baud": 115200, "gga_hz": 10, "base_address": ""}
    try:
        with path.open() as saved:
            values = json.load(saved)
        if not isinstance(values, dict) or set(values) - set(settings):
            raise ValueError("Expected an object containing port, baud, gga_hz and/or base_address")
        settings.update(values)
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as error:
        raise ValueError(f"Cannot load {path}: {error}") from error
    for name, variable in (("port", "RADAR_GNSS_PORT"), ("baud", "RADAR_GNSS_BAUD"),
                           ("gga_hz", "RADAR_GNSS_GGA_HZ"), ("base_address", "RADAR_GNSS_BASE_ADDRESS")):
        if variable in env:
            settings[name] = env[variable]
    if not isinstance(settings["port"], str) or not settings["port"].strip():
        raise ValueError("GNSS port must be a nonempty serial device path")
    if not isinstance(settings["base_address"], str) or len(settings["base_address"]) > 128:
        raise ValueError("GNSS base_address must be a Bluetooth address string (or empty for automatic discovery)")
    settings["base_address"] = settings["base_address"].strip()
    for name in ("baud", "gga_hz"):
        value = settings[name]
        try:
            integer = int(value)
            if isinstance(value, bool) or float(value) != integer:
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f"GNSS {name} must be an integer") from None
        settings[name] = integer
    if not 1200 <= settings["baud"] <= 4_000_000:
        raise ValueError("GNSS baud must be between 1200 and 4000000")
    if settings["gga_hz"] not in (1, 2, 5, 10, 20):
        raise ValueError("GNSS gga_hz must be 1, 2, 5, 10 or 20")
    return settings
