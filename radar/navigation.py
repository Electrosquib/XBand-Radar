from collections import deque
from datetime import datetime, timezone
import math
import json
import threading
import time
import numpy as np


def ecef(lat, lon, alt):
    lat, lon = np.deg2rad([lat, lon])
    a, e2 = 6378137., 6.69437999014e-3
    n = a / np.sqrt(1 - e2 * np.sin(lat)**2)
    return np.array([(n + alt) * np.cos(lat) * np.cos(lon),
                     (n + alt) * np.cos(lat) * np.sin(lon),
                     (n * (1 - e2) + alt) * np.sin(lat)])


def enu(lat, lon, alt, origin):
    p, l = np.deg2rad(origin[:2])
    rotation = np.array([[-np.sin(l), np.cos(l), 0],
                         [-np.sin(p)*np.cos(l), -np.sin(p)*np.sin(l), np.cos(p)],
                         [np.cos(p)*np.cos(l), np.cos(p)*np.sin(l), np.sin(p)]])
    return rotation @ (ecef(lat, lon, alt) - ecef(*origin))


def lever_arm(cfg):
    # Body axes: forward, left, up. Heading clockwise from north; tilt up.
    h, t = np.deg2rad([cfg.heading_deg, cfg.tilt_deg])
    forward = np.array([np.sin(h)*np.cos(t), np.cos(h)*np.cos(t), np.sin(t)])
    left = np.array([-np.cos(h), np.sin(h), 0])
    up = np.cross(forward, left)
    return np.column_stack([forward, left, up]) @ np.array(cfg.lever_arm_m)


class Navigation:
    def __init__(self):
        self.rows = deque(maxlen=36000)
        self.lock = threading.RLock()
        self.sequence = 0

    def add(self, data):
        if not isinstance(data, dict):
            raise ValueError("Navigation must be a JSON object")
        row = dict(data)
        for key in ("lat", "lon", "alt", "geo_sep", "hdop", "data_age", "gps_qual", "num_sats"):
            value = row.get(key)
            row[key] = None if value is None or value == "" else float(value)
            if row[key] is not None and not math.isfinite(row[key]):
                raise ValueError(f"Invalid GNSS {key}")
        if row["lat"] is not None and not -90 <= row["lat"] <= 90:
            raise ValueError("Invalid latitude")
        if row["lon"] is not None and not -180 <= row["lon"] <= 180:
            raise ValueError("Invalid longitude")
        row["host_monotonic_ns"] = time.monotonic_ns()
        row["received_utc"] = datetime.now(timezone.utc).isoformat()
        # Never trust a monotonic timestamp from a different machine/process clock.
        attitude = row.get("attitude")
        if attitude is not None:
            if not isinstance(attitude, dict) or not all(k in attitude for k in ("roll_deg", "pitch_deg", "yaw_deg")):
                raise ValueError("Optional attitude requires roll_deg, pitch_deg, yaw_deg")
            attitude = {k: float(attitude[k]) for k in ("roll_deg", "pitch_deg", "yaw_deg")}
            if not all(math.isfinite(x) for x in attitude.values()):
                raise ValueError("Invalid attitude")
        row["attitude"] = attitude
        row["attitude_applied"] = False  # Current geometry uses configured fixed orientation.
        row["u"] = row["v"] = row["w"] = None
        json.dumps(row, allow_nan=False)
        with self.lock:
            self.sequence += 1
            row["id"] = self.sequence
            self.rows.append(row)
        return row

    def snapshot(self, after=0, limit=500):
        with self.lock:
            return [dict(x) for x in self.rows if x["id"] > after][-limit:]


def interpolate(rows, times_ns, cfg, origin=None):
    """Use host reception time minus measured/configured latency, never extrapolate.

    Absolute GNSS UTC is retained for audit, but without PPS clock mapping it
    cannot be assumed synchronous with Pluto. Return conservative quality flags.
    """
    good = [r for r in rows if r.get("gps_qual") == 4 and
            all(r.get(k) is not None for k in ("lat", "lon", "alt")) and
            r.get("data_age") is not None and 0 <= r["data_age"] <= 2]
    times_ns = np.asarray(times_ns, dtype=np.int64)
    positions = np.full((len(times_ns), 3), np.nan)
    valid = np.zeros(len(times_ns), dtype=bool)
    uncertainty = np.full(len(times_ns), np.inf)
    if not good:
        return positions, valid, uncertainty, origin
    if origin is None:
        r = good[0]
        origin = [r["lat"], r["lon"], r["alt"] + (r.get("geo_sep") or 0)]
    stamps = np.array([r["host_monotonic_ns"] for r in good], dtype=np.int64) - round(cfg.nav_latency_s * 1e9)
    points = np.array([enu(r["lat"], r["lon"], r["alt"] + (r.get("geo_sep") or 0), origin) for r in good]) + lever_arm(cfg)
    for i, stamp in enumerate(times_ns):
        j = np.searchsorted(stamps, stamp, side="right")
        if j == 0 or j == len(stamps):
            continue
        gap = (stamps[j] - stamps[j-1]) / 1e9
        if not 0 < gap <= cfg.max_nav_gap_s:
            continue
        alpha = (stamp - stamps[j-1]) / (stamps[j] - stamps[j-1])
        positions[i] = (1-alpha)*points[j-1] + alpha*points[j]
        valid[i] = True
        speed = np.linalg.norm(points[j] - points[j-1]) / gap
        uncertainty[i] = speed * cfg.nav_time_uncertainty_s
    return positions, valid, uncertainty, origin
