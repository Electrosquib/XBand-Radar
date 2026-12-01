import numpy as np
from .config import C


def range_compress(raw_iq, cfg):
    """Return [chirp, RX, range], without destroying phase or combining RXs.

    Canonical model: exp(-j*2pi*(f0*tau + slope*tau*t - slope*tau²/2)).
    Demodulation uses the sample index relative to each triggered ramp.
    Cropping changes the phase carrier to f0+slope*crop_start/fs.
    Remove residual video phase exp(+j*pi*slope*tau²) after compression.
    raw_beat_sign=+1 conjugates positive-beat mixer output to this model.
    This mixer assumption must be checked against a known reflector displacement.
    """
    raw = np.asarray(raw_iq)
    if raw.ndim != 2 or raw.shape[0] != 2 or not np.iscomplexobj(raw):
        raise ValueError("Expected two complex receive channels")
    starts = np.arange(cfg.chirps_per_capture) * cfg.frame_samples + cfg.crop_start
    indices = starts[:, None] + np.arange(cfg.good_samples)
    if indices.max() >= raw.shape[1] or not np.isfinite(raw).all():
        raise ValueError("Incomplete or non-finite IQ capture")
    iq = raw[:, indices].transpose(1, 0, 2).astype(np.complex128)
    ramp_samples = cfg.crop_start + np.arange(cfg.good_samples)
    iq *= np.exp(-2j * np.pi * cfg.tone_hz * ramp_samples / cfg.sample_rate_hz)
    if cfg.raw_beat_sign == 1:
        iq = iq.conj()
    window = np.hanning(cfg.good_samples)
    profiles = np.fft.ifft(iq * window, n=cfg.nfft, axis=-1) * cfg.nfft / window.sum()
    bins = min(cfg.nfft // 2, int(cfg.max_range_m / cfg.range_spacing_m) + 2)
    ranges = np.arange(bins) * cfg.range_spacing_m
    profiles = profiles[..., :bins] * np.exp(-1j * np.pi * cfg.slope_hz_s * (2 * ranges / C)**2)
    return profiles.astype(np.complex64), ranges


def phase_metrics(values, limit_deg=15):
    z = np.asarray(values, dtype=np.complex128)
    if len(z) < 32 or not np.isfinite(z).all():
        raise ValueError("Need at least 32 finite reflector samples")
    phase = np.unwrap(np.angle(z))
    trend = np.polyfit(np.arange(len(z)), phase, 1)
    residual = phase - np.polyval(trend, np.arange(len(z)))
    # Qualification includes drift; removing drift can hide a coherence failure.
    rms = float(np.rad2deg(np.sqrt(np.mean((phase - phase.mean())**2))))
    return {"samples": len(z), "phase_rms_deg": rms,
            "detrended_rms_deg": float(np.rad2deg(np.std(residual))),
            "drift_deg": float(np.rad2deg(phase[-1] - phase[0])),
            "amplitude_cv": float(np.std(np.abs(z)) / max(np.mean(np.abs(z)), 1e-20)),
            "limit_deg": limit_deg, "passed_phase": rms <= limit_deg}
