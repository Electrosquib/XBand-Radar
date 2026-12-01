# XBand-Radar

A local acquisition and imaging console for ADALM-PHASER (CN0566) and PlutoSDR. The web app records **raw complex IQ from both receivers, individual complex chirp profiles, acquisition settings, and navigation** under `Data/`. It includes simulator/replay sources, a stationary-reflector phase test, session review/download, and CPU TorchBP backprojection.

The system works **without an IMU**. Keep the assembly orientation fixed, enter its heading/tilt, and measure the GNSS-to-radar phase-center offset. An optional future `attitude` object can be recorded, but this version deliberately uses the configured fixed orientation for geometry.

## Install and start

Use 64-bit Raspberry Pi OS, Python 3.11 or newer, the standard Phaser/Pluto connections, and Pluto firmware with the new `adi.tddn` engine (0.39 or later). Install the platform libiio library and the Phaser calibration files as described by Analog Devices. Do not replace working Phaser firmware merely to run this app; the connect step checks required capabilities.

```sh
python3 -m venv .venv --system-site-packages
source .venv/bin/activate
python -m pip install -r requirements.txt
export RADAR_GNSS_PORT=/dev/serial/by-id/your-rover-device
python 'Web App/api.py'
```

Open `http://<phaser-pi-address>:5000/` from your browser. For a local-only server, add `--host 127.0.0.1`. To select another port, add `--port 5050`. Use this hardware-control server on a trusted local network. All browser assets are local; internet access is not needed during collection.

The app initially selects **Simulator** and does not open a radio or start the BLE bridge on import/startup. Choose **Phaser + Pluto**, apply settings, and connect explicitly. Configuration is held for the server lifetime and copied completely into each saved session. Use the configuration JSON editor to copy/paste presets between server launches.

Use a single server process; the acquisition lock prevents two workers from controlling the same data directory. `RADAR_DATA_DIR` can override `Data/`. Keep adequate free disk space: default raw captures are roughly 1 MiB per 32-chirp burst, before profiles and metadata.

## Collection workflow

1. In **Collection**, select the source. Open **Connections and RF parameters** to set both IIO URIs, sample rate, RF start, bandwidth, ramp/idle timing, receive/transmit gains, tone, mixer beat sign, and FFT oversampling. **Apply settings** while disconnected.
2. Under **Fixed orientation and navigation**, set heading (clockwise from north), upward tilt, and the body-frame lever arm (forward, left, up). Enter measured navigation latency/uncertainty if available. No IMU is required.
3. In **Positioning**, start the existing BLE RTCM bridge. `RADAR_GNSS_PORT`, `RADAR_GNSS_BAUD`, and `RADAR_API_URI` also configure a separately launched `Positioning/Rover/RTCMBridge.py`. This integration preserves the base firmware and correction transport.
4. Connect and preview. Adjust gains to avoid clipping, then disconnect/apply/reconnect if changes are needed. Display dB limits affect plots only.
5. Hold the assembly stationary and run **Measure stationary phase** against a strong isolated reflector. Use a duration at least as long as the intended moving scan. For the simulator, set `simulator_speed_m_s` to `0` for this test.
6. Name the scene, **Start recording**, and move slowly with fixed orientation. **Stop & save** finalizes the session. Browser closure does not stop recording; use the controls or stop the server explicitly.
7. In **Data Review**, inspect saved profiles, metadata and files, download a streaming `.tar` archive, or load the session as a read-only replay source. Disconnect first before loading replay settings.

Acquisition is triggered in bursts. Each individual chirp is saved; there is no slow-time averaging or scene-based phase alignment. Disk/processing delays produce real gaps between bursts, represented by timestamps. The displayed λ/4 speed bound uses the largest recent recorded chirp gap, including gaps between bursts; navigation uncertainty can impose a lower limit. GNSS data is saved independently; last chirps without a subsequent valid fix are excluded from imaging.

## What phase qualification means

Raw complex samples are retained before summation, magnitude conversion, MTI filtering, or motion averaging. Compression uses a fixed Hann window, deterministic ramp crop, exact FFT bins, tone removal, an explicit mixer-sign convention, and residual video phase correction. Stored profiles have negative range/carrier phase and are passed to TorchBP with positive carrier compensation. The phase reference is **RF frequency at the first retained ADC sample**, not an assumed RF center. `radar/dsp.py` documents the signal model; tests verify crop/carrier phase, both mixer signs and synthetic aperture focus.

Software preservation is only one part of physical SAR coherence:

- The stationary test requires at least 32 samples, phase RMS ≤15° including drift, reflector-to-median-background contrast ≥20 dB, and no clipping. The contrast is a diagnostic SNR estimate, not a calibrated noise measurement. Test results are stored in `Data/phase_tests/` and attached to subsequent sessions on that connection.
- The standard kit has no dedicated reference in this design. No moving-scene phase normalization is applied. Reconnection, radio reconfiguration and separate recordings create separate coherence segments.
- Hardware chirp timestamps are **host GPIO-trigger estimates**, with the host call bracket recorded. They are not measured ADC/PPS timestamps or an upper bound on all trigger/transport delay. The app never marks this timing as verified automatically.
- GGA fractional seconds are preserved. GGA alone provides no date. Host UTC and monotonic reception time are retained separately; interpolation uses the host reception clock minus configured latency, with no extrapolation. Only bracketed RTK-fixed fixes with correction age ≤2 s and acceptable gaps are used. Host time is not automatically equated to GNSS time.
- RTK-fixed status does not establish submillimetre phase-center accuracy. At 9.9 GHz, 15° two-way phase corresponds to about **0.63 mm** of range error. A 0.1 s timing uncertainty at 0.15 m/s already corresponds to 15 mm of motion uncertainty, before GNSS spatial error.
- Hardware mixer sign, RF start/sideband, chirp onset delay and TX/RX phase-center geometry must be checked with a known reflector distance and controlled displacement. The current imaging model is monostatic; separated transmit/receive antennas require geometry qualification, particularly at short ranges.

The session therefore reports RF stability, hardware convention, timing and trajectory verification separately. Recording is always available for diagnostic work. Hardware imaging requires explicitly selecting **Experimental hardware imaging** until those quantities have independent evidence. Missing positions remain excluded even in experimental mode. There is no claim of measured hardware phase accuracy from simulation alone.

## CPU backprojection on the Pi or Mac

Install PyTorch and build the pinned TorchBP C++ extension **against the same installed PyTorch**. On 64-bit Linux, with the virtual environment active:

```sh
sudo apt-get install build-essential git libgomp1
bash scripts/setup_torchbp.sh
```

On macOS, install Homebrew's `libomp` if it is missing, then use the same helper with the virtual environment active:

```sh
brew install libomp
bash scripts/setup_torchbp.sh
```

The helper installs the CPU dependencies, builds with `USE_CUDA=0 MAX_JOBS=1`, and checks the actual CPU Cartesian operation. On macOS it adapts the pinned source's compiler/linker flags for Apple Clang and Homebrew OpenMP; radar kernels remain unchanged. A Pi needs enough RAM for compilation (upstream estimates around 2 GiB per C++ compile, plus OS/linker memory); use a suitable build environment if necessary. Rebuild TorchBP after changing PyTorch. Upstream: [installation](https://github.com/Ttl/torchbp), [phase-reference conventions](https://ttl.github.io/torchbp/examples/fc_choice.html).

In **Backprojection**, disconnect acquisition, choose a completed/interrupted session, select RX channel and aperture/range gates, and enter ENU image bounds and plane height. Start with 256×256 pixels. The job runs in a separate CPU process with two Torch threads, loads one input chunk at a time, and supports cancellation. Radio connection/recording are blocked during processing.

Outputs are saved in `Data/<session>/reconstructions/<job>/`: `image.npz` contains the complex image and half-open east/north axes; `preview.png` is a relative dB image; `job.json` stores settings, progress, exclusions, dependencies and errors. A missing extension produces an explicit job failure and does not disable acquisition. No substitute backprojection engine is silently used.

## Recording format and recovery

Each session contains:

- `metadata.json`: schema version, settings/derived DSP parameters, hardware readbacks, coherence segment, phase test, counts, quality flags, status and errors.
- `chunk_000000.npz`, etc.: `raw_iq[rx,buffer_sample]`, `profiles[chirp,rx,range]`, `ranges_m`, `chirp_monotonic_ns`, timing bracket estimates, capture ID/UTC, and positions when supplied by the simulator. Hardware positions are matched from the navigation log at reconstruction time.
- `navigation.jsonl`: full precision raw navigation records, host clock stamps, fix/correction quality, and optional attitude.

NPZ files use standard numeric arrays (`allow_pickle=False`); they are uncompressed to reduce capture CPU load. Each chunk and metadata update is flushed, fsynced and atomically renamed. A storage/hardware error stops acquisition, closes TX/TDD, and marks the session failed. On the next device operation, committed chunks from a recording interrupted by process termination are recovered and counted; partial files are ignored. Completed sessions can be imaged or replayed; interrupted acquisition is not resumed into the same coherence segment.

Existing top-level CSV/NPZ files remain untouched and can be inspected/downloaded. The legacy exporter is retained for manual use, but its default frequencies/position increments are not used by the new collector or automatic reconstruction.

## API and verification

The Flask app factory is `create_app()` in `Web App/api.py`; import it without starting hardware. Primary routes:

| Interface                                                            | Purpose                                          |
| -------------------------------------------------------------------- | ------------------------------------------------ |
| `GET /api/status`, `GET /api/events`                             | State/configuration and bounded SSE previews     |
| `POST /api/device/configure`, `/connect`, `/disconnect`        | Validated radio configuration and ownership      |
| `POST /api/acquisition/start`, `/stop`                           | Record/finalize a named session                  |
| `POST /api/phase-test`                                             | Stationary reflector range, duration, RX channel |
| `GET/POST /api/gnss`                                               | Compatible navigation feed; IMU fields optional  |
| `POST /api/gnss/bridge/start`, `/stop`                           | Explicit BLE bridge lifecycle                    |
| `GET /api/sessions`, `/api/sessions/<id>`                        | Saved session inventory                          |
| `GET /api/sessions/<id>/profile`, `/files/<path>`, `/download` | Review and downloads                             |
| `GET/POST /api/jobs`, `POST /api/jobs/cancel`                    | Reconstruction lifecycle                         |

Future navigation producers may supply `attitude: {roll_deg, pitch_deg, yaw_deg}`. It is stored with `attitude_applied: false`; per-sample attitude compensation is outside this fixed-orientation version. Missing IMU fields are accepted.

Run the hardware-independent checks:

```sh
python -m unittest discover -s tests -v
node --check 'Web App/static/dashboard.js'
```

Tests cover complex phase and range, synthetic focusing, GNSS gap/midnight behavior and missing IMU, committed-record recovery, read-only replay, disk-failure shutdown, API recording/review/download, worker errors, and conflicting operations. `tests/test_torchbp.py` adds a real-extension comparison when TorchBP is installed.

Before declaring a hardware installation qualified: verify readbacks and the actual RF sweep; measure reflector phase over scan-length durations; check known displacement against predicted phase; measure radar/GNSS timing latency; quantify phase-center trajectory error; then run a controlled moving-aperture reflector scan and check target location, focus and sidelobes. Those physical tests require the connected radar and are not replaced by passing software tests.

Acquisition register programming derives from the Analog Devices example retained in `Processing/collect_rp.py`; its notice is preserved in `radar/devices.py`. UI/workflow references: the `human-generated` branch of [Electrosquib/Radar](https://github.com/Electrosquib/Radar/tree/human-generated). Its custom SFCW firmware is not loaded onto the Phaser.
