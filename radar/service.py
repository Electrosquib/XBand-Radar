from collections import deque
from dataclasses import asdict
import fcntl
import json
from pathlib import Path
import queue
import shutil
import threading
import time
import traceback
import numpy as np
from .config import C, RadarConfig
from .devices import open_device
from .dsp import phase_metrics, range_compress
from .navigation import Navigation, enu, interpolate, lever_arm
from .storage import SessionWriter, atomic_json, recover_sessions, utc_now
from . import runtime


class RadarService:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.cfg = RadarConfig(phaser_uri="ip:127.0.0.1") if runtime.pointer_bits() == 32 else RadarConfig()
        self.nav = Navigation()
        self.lock = threading.RLock()
        self.commands = queue.Queue(maxsize=16)
        self.state = "disconnected"
        self.error = None
        self.device = None
        self.device_info = {}
        self.writer = None
        self.last_session = None
        self.preview = None
        self.sequence = 0
        self.qualification = None
        self.test = None
        self.thread = None
        self.exit_event = threading.Event()
        self.owner_file = None
        self.capture_times = deque(maxlen=100)
        self.chirp_gaps = deque(maxlen=1024)
        self.last_capture = None
        self.last_positions = []
        self.origin = None
        self.jobs = None
        self.settings_path = self.root / "settings.json"
        try:
            with self.settings_path.open() as saved:
                self.cfg = RadarConfig.from_dict(json.load(saved))
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as error:
            self.error = f"Could not load saved settings; using defaults: {error}"

    @property
    def processing_cfg(self):
        # Hardware carries its validated RF readbacks. Keep requested settings
        # separate so reconnects and persisted presets never accumulate rounding.
        return getattr(self.device, "cfg", self.cfg)

    def start_worker(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            handle = (self.root / ".acquisition.lock").open("a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                handle.close()
                raise RuntimeError("Another radar server owns this data directory")
            self.owner_file = handle
            recover_sessions(self.root)
            self.thread = threading.Thread(target=self._loop, name="radar-acquisition", daemon=True)
            self.thread.start()

    def command(self, action, **arguments):
        self.start_worker()
        event, result = threading.Event(), {}
        self.commands.put_nowait((action, arguments, event, result))
        if not event.wait(15):
            # Do not claim failure: a hardware operation can still finish later.
            raise TimeoutError("Command is still pending; inspect device status before retrying")
        if "error" in result:
            raise ValueError(result["error"])
        return self.status()

    def _handle(self, action, args):
        if action in ("configure", "connect", "record", "qualify") and self.jobs and self.jobs.running:
            raise ValueError("Wait for reconstruction to finish or cancel it first")
        if action == "configure":
            if self.state not in ("disconnected", "error"):
                raise ValueError("Disconnect before changing configuration")
            configured = RadarConfig.from_dict(args["config"])
            atomic_json(self.settings_path, asdict(configured))
            self.cfg = configured
            self.qualification = None
            self.error = None
        elif action == "connect":
            if self.state not in ("disconnected", "error"):
                raise ValueError("Already connected")
            self.error = None
            self.qualification = None
            self.capture_times.clear()
            self.chirp_gaps.clear()
            self.last_capture = None
            self.last_positions.clear()
            self.origin = None
            self.device = open_device(self.cfg, self.root)
            self.device_info = self.device.info
            self.state = "preview"
        elif action == "disconnect":
            self._stop_recording()
            self.test = None
            self._close_device()
            self.state = "disconnected"
        elif action == "record":
            if self.state != "preview" or self.test:
                raise ValueError("Connect and finish the phase test before recording")
            if self.cfg.mode == "replay":
                raise ValueError("Replay is read-only")
            if shutil.disk_usage(self.root).free < 256 * 1024**2:
                raise ValueError("Less than 256 MiB of free disk space")
            self.writer = SessionWriter(self.root, args["name"], self.processing_cfg, self.qualification, self.nav.snapshot(limit=36000))
            self.writer.metadata["device"] = self.device_info
            self.writer.metadata["origin_lla"] = self.origin
            self.last_session = self.writer.path.name
            self.state = "recording"
        elif action == "stop":
            self._stop_recording()
            self.test = None
            if self.device:
                self.state = "preview"
        elif action == "qualify":
            if self.state != "preview" or self.test or self.cfg.mode == "replay":
                raise ValueError("Phase qualification requires an idle live preview")
            duration = float(args.get("duration_s", 30))
            target_range = float(args["range_m"])
            channel = int(args.get("channel", 0))
            if not np.isfinite(duration) or not 5 <= duration <= 300 or not 0 < target_range < self.cfg.max_range_m or channel not in (0, 1):
                raise ValueError("Use a 5–300 second test, valid reflector range, and RX 0 or 1")
            self.qualification = None
            self.test = {"started": time.monotonic(), "duration_s": duration,
                         "range_m": target_range, "channel": channel,
                         "values": [], "snr": [], "clipped": False, "times": []}
        else:
            raise ValueError("Unknown command")

    def _stop_recording(self):
        if self.writer:
            self.writer.append_navigation(self.nav.snapshot(after=self.writer.last_nav_id, limit=36000))
            self.writer.close()
            self.writer = None
        if self.state == "recording":
            self.state = "preview"

    def _close_device(self):
        if self.device:
            self.device.close()
            if getattr(self.device, "shutdown_errors", None):
                self.error = "Shutdown: " + "; ".join(self.device.shutdown_errors)
            self.device = None

    def _loop(self):
        try:
            while not self.exit_event.is_set():
                try:
                    command = self.commands.get(timeout=.02 if self.device else .2)
                except queue.Empty:
                    command = None
                if command:
                    action, args, event, result = command
                    try:
                        with self.lock:
                            self._handle(action, args)
                    except Exception as error:
                        result["error"] = str(error)
                    finally:
                        event.set()
                if not self.device:
                    continue
                try:
                    capture = self.device.capture()
                    profiles, ranges = range_compress(capture.raw_iq, self.processing_cfg)
                    with self.lock:
                        self._consume(capture, profiles, ranges)
                except EOFError:
                    with self.lock:
                        self._close_device()
                        self.state = "disconnected"
                except Exception as error:
                    traceback.print_exc()
                    with self.lock:
                        self.error = str(error)
                        if self.writer:
                            try:
                                self.writer.metadata["missing_captures"] += 1
                                self.writer.close("failed", self.error)
                            except Exception:
                                traceback.print_exc()
                            self.writer = None
                        self.test = None
                        self._close_device()
                        self.state = "error"
        finally:
            with self.lock:
                self._stop_recording()
                self._close_device()

    def _consume(self, capture, profiles, ranges):
        cfg = self.processing_cfg
        stamps = capture.times_ns
        if self.last_capture is not None:
            stamps = np.r_[self.last_capture.times_ns[-1], stamps]
        if len(stamps) > 1:
            gaps = np.diff(stamps) / 1e9
            if np.any(gaps <= 0):
                raise ValueError("Capture timestamps are not strictly increasing")
            self.chirp_gaps.extend(gaps.tolist())
        self.last_capture = capture
        self.capture_times.append((time.monotonic(), len(profiles)))
        clipped = bool(np.any(np.maximum(abs(capture.raw_iq.real), abs(capture.raw_iq.imag)) >= 2047)) if cfg.mode == "hardware" else False
        if self.writer:
            if shutil.disk_usage(self.root).free < max(64*1024**2, capture.raw_iq.nbytes*4):
                raise OSError("Disk reserve reached; capture stopped")
            self.writer.append_navigation(self.nav.snapshot(after=self.writer.last_nav_id, limit=36000))
            self.writer.metadata["adc_clipping_observed"] = self.writer.metadata.get("adc_clipping_observed", False) or clipped
            self.writer.append(capture, profiles, ranges)
        if self.test:
            t = self.test
            index = int(np.argmin(abs(ranges - t["range_m"])))
            z = profiles[:, t["channel"], index]
            noise_bins = np.abs(profiles[:, t["channel"], :]).copy()
            lo, hi = max(0, index-8), min(len(ranges), index+9)
            noise_bins[:, lo:hi] = np.nan
            floor = np.nanmedian(noise_bins)
            snr = 20*np.log10(max(float(np.median(abs(z))), 1e-20) / max(float(floor), 1e-20))
            t["values"].extend(z.tolist())
            t["times"].extend(capture.times_ns.tolist())
            t["snr"].append(float(snr))
            t["clipped"] |= clipped
            if time.monotonic() - t["started"] >= t["duration_s"]:
                metrics = phase_metrics(t["values"], cfg.phase_limit_deg)
                metrics.update(range_m=t["range_m"], channel=t["channel"], duration_s=t["duration_s"],
                               median_snr_db=float(np.median(t["snr"])), clipped=t["clipped"],
                               tested_utc=utc_now(), mode=cfg.mode, kind="stationary-reflector-stability",
                               phase_convention_verified=False, trajectory_accuracy_verified=False)
                metrics["passed"] = metrics["passed_phase"] and metrics["median_snr_db"] >= 20 and not t["clipped"]
                self.qualification = metrics
                directory = self.root / "phase_tests"
                directory.mkdir(exist_ok=True)
                atomic_json(directory / (str(time.time_ns()) + ".json"), metrics)
                self.test = None
        positions = capture.positions_m
        if not np.isfinite(positions).all():
            positions, valid, uncertainty, self.origin = interpolate(self.nav.snapshot(limit=500), capture.times_ns, cfg, self.origin)
            trajectory_valid = int(valid.sum())
            if self.writer:
                self.writer.metadata["origin_lla"] = self.origin
        else:
            trajectory_valid = len(positions)
        if np.isfinite(positions[-1]).all():
            self.last_positions.append(positions[-1].tolist())
            self.last_positions = self.last_positions[-500:]
        elif self.origin:
            # Live fixes trail the newest chirps. Show the latest measured GNSS
            # point, without claiming an extrapolated chirp position.
            latest = self.nav.snapshot(limit=1)
            if latest and latest[0].get("gps_qual") == 4 and all(latest[0].get(k) is not None for k in ("lat", "lon", "alt")):
                row = latest[0]
                point = (enu(row["lat"], row["lon"], row["alt"] + (row.get("geo_sep") or 0), self.origin) + lever_arm(cfg)).tolist()
                if not self.last_positions or point != self.last_positions[-1]:
                    self.last_positions.append(point)
                    self.last_positions = self.last_positions[-500:]
        # Only the browser preview is decimated; full complex profiles are on disk.
        stride = max(1, len(ranges)//512)
        self.sequence += 1
        self.preview = {"sequence": self.sequence, "capture_id": capture.capture_id,
                        "ranges_m": ranges[::stride].tolist(),
                        "db": (20*np.log10(np.maximum(abs(profiles[-1, :, ::stride]), 1e-12))).tolist(),
                        "phase_rad": np.angle(profiles[-1, :, ::stride]).tolist(),
                        "trajectory": self.last_positions, "clipped": clipped,
                        "positioned_chirps": trajectory_valid, "chirps": len(profiles),
                        "mode": cfg.mode}

    def status(self):
        with self.lock:
            rate = 0
            if len(self.capture_times) > 1:
                dt = self.capture_times[-1][0] - self.capture_times[0][0]
                rate = sum(x[1] for x in list(self.capture_times)[1:]) / max(dt, 1e-9)
            rows = self.nav.snapshot(limit=1)
            age = (time.monotonic_ns() - rows[-1]["host_monotonic_ns"])/1e9 if rows else None
            return {"state": self.state, "error": self.error, "config": asdict(self.cfg),
                    "derived": self.processing_cfg.metadata(), "device": self.device_info,
                    "session_id": self.writer.path.name if self.writer else self.last_session,
                    "saved_chirps": self.writer.metadata["chirps"] if self.writer else None,
                    "chirps_per_second": rate, "free_bytes": shutil.disk_usage(self.root).free,
                    "maximum_chirp_gap_s": max(self.chirp_gaps, default=0),
                    "qualification": self.qualification,
                    "phase_test": {"remaining_s": max(0, self.test["duration_s"] - (time.monotonic()-self.test["started"]))} if self.test else None,
                    "gnss_age_s": age, "gnss": rows[-1] if rows else None,
                    "conservative_speed_limit_m_s": C/self.cfg.rf_start_hz/4/max(self.chirp_gaps) if self.chirp_gaps else 0,
                    "navigation_timing_verified": False}

    def shutdown(self):
        self.exit_event.set()
        if self.thread:
            self.thread.join(timeout=10)
        if self.owner_file and (not self.thread or not self.thread.is_alive()):
            self.owner_file.close()
            self.owner_file = None
