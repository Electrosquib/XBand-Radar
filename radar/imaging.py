"""Bounded-memory NumPy/TorchBP CPU jobs, isolated from acquisition."""
import json
import math
import multiprocessing
import os
import sys
from pathlib import Path
import threading
import uuid
import numpy as np
from .config import C, RadarConfig
from .navigation import interpolate
from .runtime import capabilities, select_engine
from . import runtime
from .storage import atomic_json, atomic_npz, load_navigation, safe_session, utc_now

TORCHBP_REVISION = "65e6c30b9b06c0cc16e337adc4b5360843f0951c"


def validate_settings(settings):
    pixels = 128 if runtime.pointer_bits() == 32 else 256
    defaults = {"engine": "auto", "x_min": -2., "x_max": 2., "y_min": 0., "y_max": 10.,
                "nx": pixels, "ny": pixels, "plane_height_m": 0., "channel": 0,
                "range_min_m": 0., "range_max_m": 10., "first_chirp": 0,
                "last_chirp": 1_000_000_000, "allow_unverified": False}
    if set(settings) - set(defaults):
        raise ValueError("Unknown reconstruction setting")
    s = {**defaults, **settings}
    select_engine(s["engine"])
    for k, v in s.items():
        if k == "engine":
            continue
        if k == "allow_unverified":
            if not isinstance(v, bool):
                raise ValueError("allow_unverified must be boolean")
        elif not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f"{k} must be finite")
    for k in ("nx", "ny", "channel", "first_chirp", "last_chirp"):
        if not isinstance(s[k], int) or isinstance(s[k], bool):
            raise ValueError(f"{k} must be an integer")
    maximum = 512 if runtime.pointer_bits() == 32 else 1024
    if not (16 <= s["nx"] <= maximum and 16 <= s["ny"] <= maximum):
        raise ValueError("Image dimensions must be 16–{} on this runtime".format(maximum))
    if s["x_min"] >= s["x_max"] or s["y_min"] >= s["y_max"] or s["range_min_m"] < 0 or s["range_min_m"] >= s["range_max_m"]:
        raise ValueError("Invalid image bounds or range gate")
    if s["channel"] not in (0, 1) or not 0 <= s["first_chirp"] < s["last_chirp"]:
        raise ValueError("Invalid channel or aperture selection")
    return s


def prepare_chunk(arrays, cfg, rows, origin, settings):
    """The stored complex convention already matches TorchBP's +j carrier."""
    pos = arrays["positions_m"].copy()
    simulated = cfg.mode == "simulator"
    if not simulated:
        pos, valid, uncertainty, origin = interpolate(rows, arrays["chirp_monotonic_ns"], cfg, origin)
    else:
        valid = np.isfinite(pos).all(axis=1)
        uncertainty = np.zeros(len(pos))
    valid &= np.isfinite(pos).all(axis=1)
    if not settings["allow_unverified"] and not simulated:
        # Bounds from trigger+navigation exclude unknown GNSS spatial error;
        # the session gate additionally requires independently verified geometry.
        budget_m = cfg.phase_limit_deg / 360 * C / cfg.phase_reference_hz / 2
        valid &= uncertainty <= budget_m
        valid &= bool(arrays["timing_verified"])
    rp = arrays["profiles"][:, settings["channel"], :].copy()
    ranges = arrays["ranges_m"]
    if rp.shape[1] != len(ranges) or not np.allclose(np.diff(ranges), cfg.range_spacing_m):
        raise ValueError("Range axis does not match the recorded DSP convention")
    rp[:, (ranges < settings["range_min_m"]) | (ranges > settings["range_max_m"])] = 0
    valid &= np.isfinite(rp).all(axis=1)
    pos[:, 2] -= settings["plane_height_m"]
    return rp, pos, valid, origin


def run_job(session_path, job_path, settings):
    path, job_path = Path(session_path), Path(job_path)
    state = {"id": job_path.name, "status": "running", "progress": 0.,
             "settings": settings, "started_utc": utc_now(), "runtime": capabilities()}
    def update(**changes):
        state.update(changes)
        atomic_json(job_path / "job.json", state)
    try:
        update()
        # Reuse a writable cache across jobs, including sandboxed local runs.
        cache = path.parent / ".cache"
        (cache / "matplotlib").mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("MPLCONFIGDIR", str((cache / "matplotlib").resolve()))
        os.environ.setdefault("XDG_CACHE_HOME", str(cache.resolve()))
        # Bundled fonts keep SAR previews consistent and avoid macOS font scans.
        os.environ.setdefault("MPL_IGNORE_SYSTEM_FONTS", "1")
        engine = select_engine(settings.get("engine", "auto"))
        update(engine=engine)
        if engine == "torchbp":
            import torch
            import torchbp
            torch.set_num_threads(2)
            update(torchbp_revision=TORCHBP_REVISION, torch_version=torch.__version__)
        else:
            from .numpy_bp import backproject
        meta = json.loads((path / "metadata.json").read_text())
        cfg = RadarConfig.from_dict({k: v for k, v in meta["config"].items() if k in RadarConfig.__dataclass_fields__})
        if meta["config"].get("convention") != "negative-beat-ifft-rvp-corrected-v1":
            raise ValueError("Unsupported phase convention")
        if cfg.mode != "simulator" and not settings["allow_unverified"]:
            if not ((meta.get("phase_qualification") or {}).get("passed") and meta.get("trajectory_accuracy_verified") and meta["config"].get("hardware_convention_verified")):
                raise ValueError("Hardware phase convention, timing, and trajectory are unverified. Use the explicit experimental option for diagnostic imaging.")
        grid = {"x": (settings["x_min"], settings["x_max"]), "y": (settings["y_min"], settings["y_max"]),
                "nx": settings["nx"], "ny": settings["ny"]}
        image = np.zeros((settings["nx"], settings["ny"]), dtype=np.complex128)
        rows, origin = load_navigation(path), meta.get("origin_lla")
        files = sorted(path.glob("chunk_*.npz"))
        if not files:
            raise ValueError("No committed data chunks")
        used = excluded = seen = 0
        trajectories = []
        for number, file in enumerate(files):
            with np.load(file, allow_pickle=False) as a:
                rp, pos, valid, origin = prepare_chunk(a, cfg, rows, origin, settings)
                indices = np.arange(seen, seen + len(rp))
                valid &= (indices >= settings["first_chirp"]) & (indices < settings["last_chirp"])
                seen += len(rp)
                count = int(valid.sum())
                excluded += len(valid) - count
                if count:
                    if engine == "torchbp":
                        with torch.no_grad():
                            contribution = torchbp.ops.backprojection_cart_2d(
                                torch.from_numpy(np.ascontiguousarray(rp[valid], dtype=np.complex64)),
                                grid, cfg.phase_reference_hz, cfg.range_spacing_m,
                                torch.from_numpy(np.ascontiguousarray(pos[valid], dtype=np.float32)),
                                beamwidth=2*math.pi)
                        image += contribution.squeeze().numpy()
                    else:
                        image += backproject(rp[valid], pos[valid], grid,
                                             cfg.phase_reference_hz, cfg.range_spacing_m)
                    used += count
                    trajectories.extend(pos[valid][::max(1, count//20)].tolist())
            update(progress=(number+1)/len(files), used_chirps=used, excluded_chirps=excluded)
        if not used:
            raise ValueError("No chirps have bracketed, valid positions in the selected aperture")
        result = (image / used).astype(np.complex64)
        if not np.isfinite(result).all():
            raise ValueError("Backprojection produced non-finite output")
        # TorchBP's grid uses half-open intervals (spacing = extent / count).
        x = np.linspace(*grid["x"], settings["nx"], endpoint=False)
        y = np.linspace(*grid["y"], settings["ny"], endpoint=False)
        atomic_npz(job_path / "image.npz", image=result, east_m=x, north_m=y,
                   plane_height_m=np.array(settings["plane_height_m"]))
        import matplotlib
        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
        peak = max(float(abs(result).max()), 1e-20)
        db = 20*np.log10(np.maximum(abs(result)/peak, 1e-6))
        fig, ax = plt.subplots(figsize=(7, 6))
        im = ax.imshow(db.T, origin="lower", extent=[*grid["x"], *grid["y"]], vmin=-50, vmax=0, cmap="viridis", aspect="equal")
        ax.set(xlabel="East (m)", ylabel="North (m)", title=meta["name"] + " · " + engine.upper() + (" · EXPERIMENTAL" if cfg.mode != "simulator" else " · SIMULATED"))
        fig.colorbar(im, ax=ax, label="Relative magnitude (dB)")
        fig.tight_layout()
        fig.savefig(job_path / "preview.png", dpi=150)
        plt.close(fig)
        update(status="complete", progress=1., ended_utc=utc_now(), origin_lla=origin,
               trajectory_preview=trajectories[-1000:],
               experimental=cfg.mode != "simulator", source_config=cfg.metadata())
    except ModuleNotFoundError as error:
        if error.name in ("torch", "torchbp"):
            dependency = "PyTorch" if error.name == "torch" else "TorchBP"
            message = (
                f"{dependency} is missing from {sys.executable}. "
                "Select NumPy CPU to reconstruct without PyTorch. "
                "Activate the project virtual environment and run: "
                "bash scripts/setup_torchbp.sh (64-bit Linux or macOS; "
                "macOS requires Homebrew libomp). "
                "To install PyTorch alone, run that environment's Python with "
                "-m pip install -r requirements-imaging.txt. Restart the server after installation."
            )
        else:
            message = f"{type(error).__name__}: {error}"
        update(status="failed", error=message, ended_utc=utc_now())
    except Exception as error:
        update(status="failed", error=f"{type(error).__name__}: {error}", ended_utc=utc_now())


class ImagingJobs:
    def __init__(self, root, service):
        self.root, self.service = Path(root), service
        self.process = None
        self.path = None
        self.lock = threading.RLock()

    @property
    def running(self):
        return self.process is not None and self.process.is_alive()

    def start(self, session_id, settings):
        settings = validate_settings(settings)
        with self.service.lock, self.lock:
            if self.running or self.service.state != "disconnected":
                raise ValueError("Disconnect the radar and finish or cancel the current job first")
            path = safe_session(self.root, session_id)
            meta = json.loads((path / "metadata.json").read_text())
            if meta["status"] == "recording":
                raise ValueError("Cannot reconstruct an active recording")
            if self.process:
                self.process.join(timeout=0)
            self.path = path / "reconstructions" / uuid.uuid4().hex[:12]
            self.path.mkdir(parents=True)
            atomic_json(self.path / "job.json", {"id": self.path.name, "status": "queued", "progress": 0, "settings": settings})
            self.process = multiprocessing.get_context("spawn").Process(target=run_job, args=(str(path), str(self.path), settings), daemon=True)
            self.process.start()
            return self.status()

    def status(self):
        with self.lock:
            if not self.path:
                return {"status": "idle"}
            state = json.loads((self.path / "job.json").read_text())
            if not self.running and state["status"] in ("running", "queued"):
                state.update(status="failed", error="Worker exited unexpectedly")
            state["session_id"] = self.path.parent.parent.name
            return state

    def cancel(self):
        with self.lock:
            if self.running:
                self.process.terminate()
                self.process.join(timeout=5)
                state = json.loads((self.path / "job.json").read_text())
                state.update(status="cancelled", ended_utc=utc_now())
                atomic_json(self.path / "job.json", state)
            return self.status()
