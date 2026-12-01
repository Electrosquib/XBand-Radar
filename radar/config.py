from dataclasses import asdict, dataclass
import math

C = 299792458.0
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class RadarConfig:
    mode: str = "simulator"
    phaser_uri: str = "ip:phaser.local"
    sdr_uri: str = "ip:192.168.2.1"
    sample_rate_hz: int = 4_000_000
    rx_lo_hz: float = 2.1e9
    rf_start_hz: float = 9.9e9
    bandwidth_hz: float = 500e6
    ramp_time_us: int = 300
    idle_time_us: int = 200
    chirps_per_capture: int = 32
    crop_start_fraction: float = 0.1
    crop_stop_fraction: float = 0.95
    tone_hz: float = 100_000.0
    raw_beat_sign: int = 1
    fft_oversample: int = 4
    rx_gain_db: int = 40
    tx_gain_db: int = -20
    max_range_m: float = 10.0
    heading_deg: float = 0.0
    tilt_deg: float = 0.0
    lever_arm_m: tuple = (0.0, 0.0, 0.0)
    max_nav_gap_s: float = 1.5
    nav_latency_s: float = 0.0
    nav_time_uncertainty_s: float = 0.1
    phase_limit_deg: float = 15.0
    simulator_speed_m_s: float = 0.15
    replay_session: str = ""

    @classmethod
    def from_dict(cls, value):
        if not isinstance(value, dict):
            raise ValueError("Configuration must be a JSON object")
        unknown = set(value) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValueError(f"Unknown configuration: {', '.join(sorted(unknown))}")
        try:
            cfg = cls(**value)
            cfg.validate()
        except (TypeError, OverflowError) as error:
            raise ValueError(f"Invalid configuration type: {error}") from error
        return cfg

    def validate(self):
        for key, value in asdict(self).items():
            if isinstance(value, (int, float)) and (isinstance(value, bool) or not math.isfinite(value)):
                raise ValueError(f"{key} must be finite")
        if self.mode not in ("hardware", "simulator", "replay"):
            raise ValueError("mode must be hardware, simulator or replay")
        if not all(isinstance(value, str) and value.strip() and len(value) <= 256 for value in (self.phaser_uri, self.sdr_uri)):
            raise ValueError("Phaser and Pluto URIs must be nonempty strings")
        for key in ("sample_rate_hz", "chirps_per_capture", "ramp_time_us", "idle_time_us", "fft_oversample", "raw_beat_sign", "rx_gain_db", "tx_gain_db"):
            if not isinstance(getattr(self, key), int):
                raise ValueError(f"{key} must be an integer")
        if not 520_834 <= self.sample_rate_hz <= 10_000_000:
            raise ValueError("sample_rate_hz must be between 520834 and 10000000")
        if not 1 <= self.chirps_per_capture <= 256 or not 50 <= self.ramp_time_us <= 5000:
            raise ValueError("Use 1–256 chirps and a 50–5000 us ramp")
        if not 100 <= self.idle_time_us <= 10000:
            raise ValueError("idle_time_us must be 100–10000")
        if not 0 <= self.crop_start_fraction < self.crop_stop_fraction <= 1:
            raise ValueError("Invalid ramp crop")
        if self.good_samples < 16 or self.fft_oversample not in (1, 2, 4, 8):
            raise ValueError("Crop needs 16 samples; oversampling must be 1, 2, 4 or 8")
        if not 0 < self.bandwidth_hz <= 500e6 or not 9e9 <= self.rf_start_hz <= 10.5e9:
            raise ValueError("RF start must be 9–10.5 GHz; bandwidth must be 0–500 MHz")
        if not 1e9 <= self.rx_lo_hz <= 6e9 or not 0 < self.tone_hz < self.sample_rate_hz / 4:
            raise ValueError("Invalid SDR LO or transmit tone")
        if self.raw_beat_sign not in (-1, 1) or not -3 <= self.rx_gain_db <= 70 or not -88 <= self.tx_gain_db <= 0:
            raise ValueError("Invalid beat sign or hardware gain")
        if not 0 < self.max_range_m <= self.unambiguous_range_m:
            raise ValueError("Range gate exceeds sampled beat bandwidth")
        if len(self.lever_arm_m) != 3 or any(not math.isfinite(float(x)) for x in self.lever_arm_m):
            raise ValueError("lever_arm_m needs three finite body-frame metre offsets")
        if not 0 < self.max_nav_gap_s <= 10 or not 0 <= self.nav_time_uncertainty_s <= 10:
            raise ValueError("Invalid navigation gap/uncertainty")
        if not 0 < self.phase_limit_deg <= 90 or not 0 <= self.simulator_speed_m_s <= 2:
            raise ValueError("Invalid phase threshold or simulated speed")
        if self.buffer_samples > 2**22:
            raise ValueError("Capture exceeds the supported Pluto TDD buffer limit")
        if self.mode == "hardware" and abs(self.frame_samples*self.tone_hz/self.sample_rate_hz - round(self.frame_samples*self.tone_hz/self.sample_rate_hz)) > 1e-8:
            raise ValueError("TDD frame must contain an integer number of transmit-tone cycles")

    @property
    def slope_hz_s(self):
        return self.bandwidth_hz / (self.ramp_time_us * 1e-6)

    @property
    def frame_samples(self):
        return round((self.ramp_time_us + self.idle_time_us) * 1e-6 * self.sample_rate_hz)

    @property
    def crop_start(self):
        return round(self.crop_start_fraction * self.ramp_time_us * 1e-6 * self.sample_rate_hz)

    @property
    def good_samples(self):
        return round(self.crop_stop_fraction * self.ramp_time_us * 1e-6 * self.sample_rate_hz) - self.crop_start

    @property
    def nfft(self):
        return 2 ** math.ceil(math.log2(self.good_samples)) * self.fft_oversample

    @property
    def buffer_samples(self):
        return 2 ** math.ceil(math.log2(self.frame_samples * self.chirps_per_capture))

    @property
    def phase_reference_hz(self):
        return self.rf_start_hz + self.slope_hz_s * self.crop_start / self.sample_rate_hz

    @property
    def range_spacing_m(self):
        return C * self.sample_rate_hz / (2 * self.slope_hz_s * self.nfft)

    @property
    def unambiguous_range_m(self):
        return C * (self.sample_rate_hz / 2 - self.tone_hz) / (2 * self.slope_hz_s)

    def metadata(self):
        return {**asdict(self), "schema_version": SCHEMA_VERSION,
                "frame_samples": self.frame_samples, "crop_start": self.crop_start,
                "good_samples": self.good_samples, "nfft": self.nfft,
                "range_spacing_m": self.range_spacing_m,
                "phase_reference_hz": self.phase_reference_hz,
                "convention": "negative-beat-ifft-rvp-corrected-v1",
                "geometry": "ENU metres, fixed body orientation; monostatic approximation",
                "hardware_convention_verified": False}
