# %%
# Copyright (C) 2024 Analog Devices, Inc.
#
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without modification,
# are permitted provided that the following conditions are met:
#     - Redistributions of source code must retain the above copyright
#       notice, this list of conditions and the following disclaimer.
#     - Redistributions in binary form must reproduce the above copyright
#       notice, this list of conditions and the following disclaimer in
#       the documentation and/or other materials provided with the
#       distribution.
#     - Neither the name of Analog Devices, Inc. nor the names of its
#       contributors may be used to endorse or promote products derived
#       from this software without specific prior written permission.
#     - The use of this software may or may not infringe the patent rights
#       of one or more patent holders.  This license does not release you
#       from the requirement that you obtain separate licenses from these
#       patent holders to use this software.
#     - Use of the software either in source or binary form, must be run
#       on or directly connected to an Analog Devices Inc. component.
#
# THIS SOFTWARE IS PROVIDED BY ANALOG DEVICES "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES,
# INCLUDING, BUT NOT LIMITED TO, NON-INFRINGEMENT, MERCHANTABILITY AND FITNESS FOR A
# PARTICULAR PURPOSE ARE DISCLAIMED.
#
# IN NO EVENT SHALL ANALOG DEVICES BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL,
# EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, INTELLECTUAL PROPERTY
# RIGHTS, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR
# BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT,
# STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF
# THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

from dataclasses import asdict, dataclass, replace
import json
import time
import numpy as np
from .config import C, RadarConfig
from .storage import safe_session, utc_now


def validate_timing_readback(cfg, readback):
    """Allow integer-Hz readback rounding only while preserving the sample grid.

    Processing and cyclic TX keep the requested clock. Bound the resulting
    approximation over the entire DMA buffer and burst, not just one chirp.
    """
    rate = readback["sample_rate_hz"]
    ramp = readback["ramp_time_us"]
    frame = readback["frame_length_ms"] * rate / 1000
    clock_drift = abs(rate - cfg.sample_rate_hz) * cfg.buffer_samples / cfg.sample_rate_hz
    burst_drift = abs(frame - cfg.frame_samples) * cfg.chirps_per_capture
    if not np.isfinite([rate, ramp, frame]).all() or rate <= 0:
        raise RuntimeError("Invalid hardware timing readback")
    if abs(rate - cfg.sample_rate_hz) > 1 or abs(ramp - cfg.ramp_time_us) > .01:
        raise RuntimeError(
            "Hardware quantized sample rate/ramp: "
            f"sample rate requested {cfg.sample_rate_hz} Hz, readback {rate} Hz; "
            f"ramp requested {cfg.ramp_time_us} us, readback {ramp:.12g} us. "
            "Acquisition blocked because timing must match the range/phase processing.")
    if (clock_drift > .1 or burst_drift > .1 or
            round(cfg.crop_start_fraction * ramp * 1e-6 * rate) != cfg.crop_start or
            round(cfg.crop_stop_fraction * ramp * 1e-6 * rate) != cfg.crop_start + cfg.good_samples):
        raise RuntimeError(
            "TDD readback does not match chirp slicing: "
            f"clock drift {clock_drift:.6g} samples/buffer; "
            f"frame drift {burst_drift:.6g} samples/burst (limit 0.1).")
    return {"processing_sample_rate_hz": cfg.sample_rate_hz,
            "sample_rate_difference_hz": rate - cfg.sample_rate_hz,
            "clock_drift_samples_per_buffer": clock_drift,
            "frame_drift_samples_per_burst": burst_drift,
            "note": "Nominal sample grid retained; <=1 Hz readback difference and <=0.1 sample drift allowed."}


def config_from_rf_readback(cfg, readback):
    """Use quantized PLL values without accepting a different RF setup.

    The ADF4159 fractional divider has 25 bits and at most 110 MHz PFD:
    the external /4 yields <14 Hz RF quantization, plus integer-Hz readout.
    Deviation-step quantization accumulates over the sweep; use its readback
    for the slope rather than treating nominal bandwidth as exact.
    """
    requested_pll = cfg.rf_start_hz + cfg.rx_lo_hz + cfg.tone_hz
    pll = readback["frequency_div4_hz"] * 4
    bandwidth = readback["bandwidth_div4_hz"] * 4
    diagnostic = (f"PLL requested {requested_pll:.12g} Hz, readback {pll:.12g} Hz "
                  f"(ADF4159 attribute {readback['frequency_div4_hz']:.12g} Hz); "
                  f"RF bandwidth requested {cfg.bandwidth_hz:.12g} Hz, readback {bandwidth:.12g} Hz")
    if not np.isfinite([pll, bandwidth]).all() or pll <= 0 or bandwidth <= 0:
        raise RuntimeError("Invalid PLL readback: " + diagnostic)
    if abs(pll - requested_pll) > 20:
        raise RuntimeError("PLL frequency readback differs from requested RF: " + diagnostic)
    if abs(bandwidth - cfg.bandwidth_hz) > cfg.bandwidth_hz * .001:
        raise RuntimeError("PLL bandwidth readback differs by more than 0.1%: " + diagnostic)
    effective = replace(cfg, rf_start_hz=pll - cfg.rx_lo_hz - cfg.tone_hz, bandwidth_hz=bandwidth)
    effective.validate()
    return effective


@dataclass
class Capture:
    raw_iq: np.ndarray
    times_ns: np.ndarray
    timing_uncertainty_s: np.ndarray
    positions_m: np.ndarray
    capture_id: int
    utc: str
    timing_verified: bool = False


class Simulator:
    def __init__(self, cfg):
        self.cfg = cfg
        self.started = time.monotonic_ns()
        self.counter = 0
        self.rng = np.random.default_rng(2026)
        self.info = {"mode": "simulator", "label": "SIMULATED DATA", "timing_verified": True}

    def capture(self):
        cfg = self.cfg
        time.sleep(max(0.03, cfg.frame_samples * cfg.chirps_per_capture / cfg.sample_rate_hz))
        start = time.monotonic_ns()
        stamps = start + np.round(np.arange(cfg.chirps_per_capture) * cfg.frame_samples / cfg.sample_rate_hz * 1e9).astype(np.int64)
        pos = np.zeros((len(stamps), 3))
        pos[:, 0] = (stamps - self.started) / 1e9 * cfg.simulator_speed_m_s
        pos[:, 2] = 0.5
        raw = (self.rng.normal(size=(2, cfg.buffer_samples)) + 1j*self.rng.normal(size=(2, cfg.buffer_samples))) * 1.0
        t = np.arange(cfg.frame_samples) / cfg.sample_rate_hz
        for i in range(cfg.chirps_per_capture):
            signal = np.zeros(cfg.frame_samples, dtype=np.complex128)
            for target, amplitude in ((np.array([1., 4., 0.]), 700), (np.array([-1., 7., 0.]), 400)):
                tau = 2 * np.linalg.norm(target - pos[i]) / C
                canonical = np.exp(-2j*np.pi*(cfg.rf_start_hz*tau + cfg.slope_hz_s*tau*t - .5*cfg.slope_hz_s*tau**2))
                signal += amplitude * (canonical.conj() if cfg.raw_beat_sign == 1 else canonical)
            signal *= np.exp(2j*np.pi*cfg.tone_hz*t)
            j = i * cfg.frame_samples
            raw[0, j:j+cfg.frame_samples] += signal
            raw[1, j:j+cfg.frame_samples] += signal * np.exp(.2j)
        self.counter += 1
        return Capture(raw.astype(np.complex64), stamps, np.zeros(len(stamps)), pos, self.counter, utc_now(), True)

    def close(self):
        pass


class Replay:
    def __init__(self, cfg, root):
        self.path = safe_session(root, cfg.replay_session)
        self.metadata = json.loads((self.path / "metadata.json").read_text())
        self.source_cfg = RadarConfig.from_dict({k: v for k, v in self.metadata["config"].items() if k in RadarConfig.__dataclass_fields__})
        # DSP must use recorded parameters, never the current UI's defaults.
        for k in ("sample_rate_hz", "rf_start_hz", "bandwidth_hz", "ramp_time_us", "idle_time_us", "chirps_per_capture", "crop_start_fraction", "crop_stop_fraction", "tone_hz", "raw_beat_sign", "fft_oversample", "max_range_m"):
            if getattr(cfg, k) != getattr(self.source_cfg, k):
                raise ValueError("Replay parameters differ: load the source session configuration first")
        self.files = iter(sorted(self.path.glob("chunk_*.npz")))
        self.info = {"mode": "replay", "label": "REPLAY: " + cfg.replay_session}

    def capture(self):
        try:
            path = next(self.files)
        except StopIteration:
            raise EOFError("Replay complete")
        time.sleep(.05)
        with np.load(path, allow_pickle=False) as a:
            return Capture(a["raw_iq"], a["chirp_monotonic_ns"], a["timing_uncertainty_s"], a["positions_m"], int(a["capture_id"]), str(a["capture_utc"]), bool(a["timing_verified"]))

    def close(self):
        pass


class Phaser:
    """Standard CN0566/Pluto TDD wiring. Hardware is opened only on connect.

    Register programming derives from the ADI example in Processing/collect_rp.py;
    that file retains its original Analog Devices license and notice.
    """
    def __init__(self, cfg):
        import adi
        self.cfg, self.counter = cfg, 0
        self.sdr = self.phaser = self.tdd = None
        try:
            self.sdr = s = adi.ad9361(uri=cfg.sdr_uri)
            s._ctx.set_timeout(5000)
            self.phaser = p = adi.CN0566(uri=cfg.phaser_uri, sdr=s)
            p._ctx.set_timeout(5000)
            p.configure(device_mode="rx")
            p.load_gain_cal()
            p.load_phase_cal()
            for channel in range(8):
                p.set_chan_phase(channel, 0)
                p.set_chan_gain(channel, 127, apply_cal=True)
            p._gpios.gpio_tx_sw = 0
            p._gpios.gpio_vctrl_1 = 1
            p._gpios.gpio_vctrl_2 = 1
            s.sample_rate = cfg.sample_rate_hz
            s.rx_lo = s.tx_lo = int(cfg.rx_lo_hz)
            s.rx_rf_bandwidth = s.tx_rf_bandwidth = int(cfg.sample_rate_hz)
            s.rx_enabled_channels = s.tx_enabled_channels = [0, 1]
            s.gain_control_mode_chan0 = s.gain_control_mode_chan1 = "manual"
            s.rx_hardwaregain_chan0 = s.rx_hardwaregain_chan1 = cfg.rx_gain_db
            s.tx_hardwaregain_chan0 = -88
            s.tx_hardwaregain_chan1 = cfg.tx_gain_db
            s.tx_cyclic_buffer = True
            p.frequency = int((cfg.rf_start_hz + cfg.rx_lo_hz + cfg.tone_hz) / 4)
            p.freq_dev_range = int(cfg.bandwidth_hz / 4)
            p.freq_dev_step = int(cfg.bandwidth_hz / 4 / cfg.ramp_time_us)
            p.freq_dev_time = cfg.ramp_time_us
            p.delay_word, p.delay_clk = 4095, "PFD"
            p.delay_start_en = p.ramp_delay_en = p.trig_delay_en = 0
            p.ramp_mode = "single_sawtooth_burst"
            p.sing_ful_tri, p.tx_trig_en = 0, 1
            p.enable = 0
            pins = adi.one_bit_adc_dac(cfg.sdr_uri)
            pins.gpio_tdd_ext_sync = True
            pins.gpio_phaser_enable = True
            self.tdd = tdd = adi.tddn(cfg.sdr_uri)
            tdd.enable = False
            tdd.sync_external, tdd.startup_delay_ms = True, 0
            tdd.frame_length_ms = cfg.frame_samples / cfg.sample_rate_hz * 1000
            tdd.burst_count = cfg.chirps_per_capture
            for ch in tdd.channel[:3]:
                ch.enable, ch.polarity, ch.on_raw, ch.off_raw = True, False, 0, 10
            s.rx_buffer_size = cfg.buffer_samples
            s._rxadc.set_kernel_buffers_count(1)
            # Use an exact integer number of tone cycles per cyclic TX buffer.
            from fractions import Fraction
            period = Fraction(cfg.tone_hz / cfg.sample_rate_hz).limit_denominator(2**18).denominator
            if abs(round(cfg.tone_hz * period / cfg.sample_rate_hz) - cfg.tone_hz * period / cfg.sample_rate_hz) > 1e-9:
                raise ValueError("Tone must be exactly periodic in the TX buffer")
            n = period * max(1, 4096 // period)
            tone = (0.5 * 2**14 * np.exp(2j*np.pi*cfg.tone_hz*np.arange(n)/cfg.sample_rate_hz)).astype(np.complex64)
            s.tx([tone, tone])
            tdd.enable = True
            readback = {"sample_rate_hz": int(s.sample_rate), "ramp_time_us": float(p.freq_dev_time),
                        "frame_length_ms": float(tdd.frame_length_ms), "frequency_div4_hz": float(p.frequency),
                        "bandwidth_div4_hz": float(p.freq_dev_range), "step_div4_hz": float(p.freq_dev_step)}
            timing_readback = validate_timing_readback(cfg, readback)
            self.cfg = config_from_rf_readback(cfg, readback)
            self.info = {"mode": "hardware", "readback": readback, "pyadi_version": adi.__version__,
                         "requested_config": asdict(cfg),
                         "processing_config": self.cfg.metadata(),
                         "timing_readback": timing_readback,
                         "timing_verified": False, "phase_convention_verified": False,
                         "warning": "Host trigger bounds are not ADC/PPS timestamps. Reflector and motion validation required."}
        except Exception:
            self.close()
            raise

    def capture(self):
        s, p, cfg = self.sdr, self.phaser, self.cfg
        # Explicitly arm a fresh DMA buffer before the burst, avoiding stale data.
        s.rx_destroy_buffer()
        s._rx_init_channels()
        p._gpios.gpio_burst = 0
        before = time.monotonic_ns()
        p._gpios.gpio_burst = 1
        after = time.monotonic_ns()
        p._gpios.gpio_burst = 0
        raw = np.asarray(s.rx(), dtype=np.complex64)
        self.counter += 1
        times = (before + after)//2 + np.round(np.arange(cfg.chirps_per_capture)*cfg.frame_samples/cfg.sample_rate_hz*1e9).astype(np.int64)
        return Capture(raw, times, np.full(cfg.chirps_per_capture, (after-before)/2e9),
                       np.full((cfg.chirps_per_capture, 3), np.nan), self.counter, utc_now(), False)

    def close(self):
        errors = []
        for obj, operation in ((self.tdd, lambda x: setattr(x, "enable", False)),
                               (self.sdr, lambda x: x.tx_destroy_buffer()),
                               (self.sdr, lambda x: x.rx_destroy_buffer()),
                               (self.phaser, lambda x: setattr(x._gpios, "gpio_vctrl_2", 0))):
            if obj is not None:
                try:
                    operation(obj)
                except Exception as error:
                    errors.append(str(error))
        if errors:
            self.shutdown_errors = errors


def open_device(cfg, root):
    return {"hardware": lambda: Phaser(cfg), "simulator": lambda: Simulator(cfg),
            "replay": lambda: Replay(cfg, root)}[cfg.mode]()
