from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import uuid
import numpy as np
from .runtime import capabilities


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".partial")
    with tmp.open("w") as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    sync_directory(path.parent)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_npz(path, **arrays):
    path = Path(path)
    tmp = path.with_suffix(".partial")
    with tmp.open("wb") as f:
        np.savez(f, **arrays)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    sync_directory(path.parent)


def safe_session(root, session_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", session_id):
        raise ValueError("Invalid session ID")
    path = (Path(root) / session_id).resolve()
    if path.parent != Path(root).resolve() or not path.is_dir():
        raise ValueError("Session not found")
    return path


def recover_sessions(root):
    for path in Path(root).glob("*/metadata.json"):
        meta = json.loads(path.read_text())
        if meta.get("status") == "recording":
            meta.update(status="interrupted", ended_utc=utc_now(),
                        error="Previous process stopped before session finalization")
            # Committed files are authoritative even if metadata update failed.
            meta["chunks"] = len(list(path.parent.glob("chunk_*.npz")))
            chirps = 0
            for chunk in path.parent.glob("chunk_*.npz"):
                with np.load(chunk, allow_pickle=False) as arrays:
                    chirps += len(arrays["profiles"])
            meta["chirps"] = chirps
            atomic_json(path, meta)


class SessionWriter:
    def __init__(self, root, name, cfg, qualification, navigation):
        name = str(name).strip()
        if not name or len(name) > 100:
            raise ValueError("Session name must be 1–100 characters")
        self.path = Path(root) / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8])
        self.path.mkdir(parents=True)
        self.metadata = {"schema_version": 1, "name": name, "id": self.path.name,
                         "runtime": capabilities(),
                         "created_utc": utc_now(), "status": "recording", "chunks": 0,
                         "chirps": 0, "missing_captures": 0, "config": cfg.metadata(),
                         "phase_qualification": qualification, "coherence_segment": uuid.uuid4().hex,
                         "navigation_clock": "host_monotonic_receive_minus_configured_latency",
                         "trajectory_accuracy_verified": False, "origin_lla": None}
        self.nav_file = (self.path / "navigation.jsonl").open("a")
        self.last_nav_id = 0
        self.append_navigation(navigation)
        atomic_json(self.path / "metadata.json", self.metadata)

    def append_navigation(self, rows):
        for row in rows:
            if row["id"] > self.last_nav_id:
                self.nav_file.write(json.dumps(row, allow_nan=False) + "\n")
                self.last_nav_id = row["id"]
        self.nav_file.flush()
        os.fsync(self.nav_file.fileno())

    def append(self, capture, profiles, ranges):
        number = self.metadata["chunks"]
        atomic_npz(self.path / f"chunk_{number:06d}.npz",
                   raw_iq=capture.raw_iq, profiles=profiles, ranges_m=ranges,
                   chirp_monotonic_ns=capture.times_ns,
                   timing_uncertainty_s=capture.timing_uncertainty_s,
                   positions_m=capture.positions_m,
                   capture_id=np.array(capture.capture_id),
                   capture_utc=np.array(capture.utc),
                   timing_verified=np.array(capture.timing_verified))
        self.metadata["chunks"] += 1
        self.metadata["chirps"] += len(profiles)
        self.metadata["last_capture_utc"] = capture.utc
        atomic_json(self.path / "metadata.json", self.metadata)

    def close(self, status="complete", error=None):
        self.metadata.update(status=status, ended_utc=utc_now(), error=error)
        self.nav_file.close()
        atomic_json(self.path / "metadata.json", self.metadata)


def session_list(root):
    result = []
    for path in sorted(Path(root).glob("*/metadata.json"), reverse=True):
        try:
            result.append(json.loads(path.read_text()))
        except (ValueError, OSError):
            continue
    return result


def load_navigation(path):
    nav = Path(path) / "navigation.jsonl"
    return [json.loads(line) for line in nav.read_text().splitlines()] if nav.exists() else []
