# XBand-Radar

A local acquisition and imaging console for ADALM-PHASER (CN0566) and PlutoSDR. The web app records **raw complex IQ from both receivers, individual complex chirp profiles, acquisition settings, and navigation** under `Data/`. It includes simulator/replay sources, a stationary-reflector phase test, session review/download, and coherent CPU backprojection (NumPy on 32-bit Kuiper, with TorchBP available on 64-bit hosts).

The system works **without an IMU**. Keep the assembly orientation fixed, enter its heading/tilt, and measure the GNSS-to-radar phase-center offset. An optional future `attitude` object can be recorded, but this version deliberately uses the configured fixed orientation for geometry.

## Install and start

The acquisition server supports **32-bit ADI Kuiper** and 64-bit Linux/macOS with Python 3.7 or newer. Keep the working Kuiper kernel, Phaser overlay, libiio installation, and calibration files. Pluto still needs two RX/TX channels and the new `adi.tddn` TDD engine (firmware 0.39 or later). OS bitness does not change that firmware requirement.

On the Kuiper Pi, copy this working tree without its Mac `.venv`, then run from the repository root:

```sh
sudo apt update
sudo apt install python3-venv python3-pip python3-numpy python3-matplotlib bluez build-essential python3-dev
bash scripts/setup_kuiper.sh
source .venv/bin/activate
python 'Web App/api.py'
```

The helper creates a `--system-site-packages` environment and installs the web/GNSS dependencies while retaining Kuiper's system Matplotlib and ADI IIO stack. For Python <3.13 it constrains NumPy to `>=1.17,<2`, installing a compatible version inside the venv if necessary: legacy Kuiper Matplotlib binaries cannot load with NumPy 2.x. Python 3.13+ requires a matching NumPy-2-compatible Matplotlib from the image. It checks the Python version, NumPy/Matplotlib imports and required `adi` classes without opening the radio. If the image's `pyadi-iio` lacks `tddn`, install a compatible version **inside the venv**, for example `python -m pip install pyadi-iio==0.0.16`, and rerun the helper. Do not run `sudo pip` against Kuiper's working system installation.

If an earlier installation reports `_ARRAY_API not found` or `numpy.core.multiarray failed to import` on the Python 3.9 Kuiper image, repair the venv and retry:

```sh
source .venv/bin/activate
python -m pip install --force-reinstall 'numpy>=1.17,<2'
python -c 'import numpy, matplotlib; print(numpy.__version__, matplotlib.__version__)'
bash scripts/setup_kuiper.sh
```

For persistent GNSS connection settings, create `Data/gnss_settings.json` once on the Pi (replace the port with your device from `ls -l /dev/serial/by-id/`):

```sh
cat > Data/gnss_settings.json <<'EOF'
{
  "port": "/dev/serial/by-id/your-rover-device",
  "baud": 115200,
  "gga_hz": 10,
  "base_address": ""
}
EOF
```

The dashboard and standalone bridge load this file on each bridge start, including after a Pi reboot. With a custom data directory, the file belongs in `RADAR_DATA_DIR`; the dashboard passes its data directory to the child bridge. `RADAR_GNSS_PORT`, `RADAR_GNSS_BAUD` and `RADAR_GNSS_GGA_HZ` override the file when set. The default GGA rate is 10 Hz (supported choices: 1, 2, 5, 10, 20). The baud must match the receiver's existing serial configuration; the bridge does not change the receiver's UART baud. Configure the UM980's rover mode and run `SAVECONFIG` once to retain its own settings. Startup remains manual: start the radar server, then the positioning bridge from the Positioning tab. Do not run a serial terminal and the bridge against the same device simultaneously.

Optionally set `base_address` to your confirmed BLE base address (for example `20:6E:F1:6A:58:F2`), or override it with `RADAR_GNSS_BASE_ADDRESS`. When set, discovery matches that exact device instead of requiring its service UUID in each advertisement; the RTCM notification characteristic is still required when connecting. An empty address retains automatic Nordic UART service discovery. Stop the positioning bridge before running `python Positioning/Rover/RTCMBridge.py --scan` for a 15-second diagnostic scan. It lists nearby addresses, names, RSSI and advertised UUIDs without opening the rover or connecting. Discovery failures report how many devices and Nordic UART advertisers were seen. This helps separate discovery/filtering issues from connection failures; selecting an address cannot repair an RF/controller connection failure.

For a fresh 64-bit host, install its platform libiio library, then use:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python 'Web App/api.py'
```

`requirements-analysis.txt` is optional for the older offline processing examples. Acquisition and NumPy imaging do not require SciPy, Numba, PyTorch, or TorchBP. The GNSS bridge works without an IMU and supports Python 3.7's executor API.

Open `http://<phaser-pi-address>:5000/` from your browser. For a local-only server, add `--host 127.0.0.1`. To select another port, add `--port 5050`. Use this hardware-control server on a trusted local network. All browser assets are local; internet access is not needed during collection.

On the first launch the app selects **Simulator**. **Apply settings** validates and atomically saves the full configuration, including both IIO URIs and RF parameters, to `Data/settings.json`. These settings load on subsequent server starts and Pi reboots, provided the server uses the same data directory. Startup remains disconnected: connect explicitly to start the radio. Phase qualification must be repeated after restarting. Invalid saved settings produce a status error and fall back to defaults. Configuration is also copied completely into each saved session. Use the configuration JSON editor to copy/paste presets between systems.

Use a single server process; the acquisition lock prevents two workers from controlling the same data directory. `RADAR_DATA_DIR` can override `Data/`. Keep adequate free disk space: default raw captures are roughly 1 MiB per 32-chirp burst, before profiles and metadata.

## Collection workflow

1. In **Collection**, select the source. Open **Connections and RF parameters** to set both IIO URIs, sample rate, RF start, bandwidth, ramp/idle timing, receive/transmit gains, tone, mixer beat sign, and FFT oversampling. **Apply settings** while disconnected.
2. Under **Fixed orientation and navigation**, set heading (clockwise from north), upward tilt, and the body-frame lever arm (forward, left, up). Enter measured navigation latency/uncertainty if available. No IMU is required.
3. In **Positioning**, start the existing BLE RTCM bridge. It uses the saved `Data/gnss_settings.json` connection settings; environment variables can override them. `RADAR_API_URI` configures the destination for a separately launched `Positioning/Rover/RTCMBridge.py`. This integration preserves the base firmware and correction transport.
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
- Integer sample-rate readback differences up to 1 Hz are accepted only when the retained crop indices are unchanged and accumulated clock/frame drift stays within 0.1 sample over the buffer/burst. DSP and cyclic TX retain the requested sample grid; actual readbacks and approximation bounds are saved in device metadata. Larger discrepancies block acquisition.
- The [ADF4159 driver](https://github.com/analogdevicesinc/linux/blob/master/drivers/iio/frequency/adf4159.c) reports quantized PLL frequency and sweep bandwidth. Frequency differences up to 20 Hz at the external VCO and bandwidth differences up to 0.1% are accepted; larger discrepancies block acquisition with requested/readback diagnostics. Accepted RF readbacks set the processing frequency, sweep slope, range axis and carrier phase reference, and are saved as the session configuration for replay/reconstruction. Device metadata retains both requested and processing configurations. The UI and saved startup settings retain the requested values. These register readbacks are not a physical RF measurement.
- GGA fractional seconds are preserved. GGA alone provides no date. Host UTC and monotonic reception time are retained separately; interpolation uses the host reception clock minus configured latency, with no extrapolation. Only bracketed RTK-fixed fixes with correction age ≤2 s and acceptable gaps are used. Host time is not automatically equated to GNSS time.
- RTK-fixed status does not establish submillimetre phase-center accuracy. At 9.9 GHz, 15° two-way phase corresponds to about **0.63 mm** of range error. A 0.1 s timing uncertainty at 0.15 m/s already corresponds to 15 mm of motion uncertainty, before GNSS spatial error.
- Hardware mixer sign, RF start/sideband, chirp onset delay and TX/RX phase-center geometry must be checked with a known reflector distance and controlled displacement. The current imaging model is monostatic; separated transmit/receive antennas require geometry qualification, particularly at short ranges.

The session therefore reports RF stability, hardware convention, timing and trajectory verification separately. Recording is always available for diagnostic work. Hardware imaging requires explicitly selecting **Experimental hardware imaging** until those quantities have independent evidence. Missing positions remain excluded even in experimental mode. There is no claim of measured hardware phase accuracy from simulation alone.

## Backprojection on 32-bit Kuiper and 64-bit hosts

The Backprojection tab exposes an explicit engine selector:

| Engine | Behavior |
| --- | --- |
| Auto | NumPy with 32-bit Python; TorchBP with 64-bit Python |
| NumPy CPU | Local coherent backprojection without PyTorch, on either architecture |
| TorchBP CPU | Compiled extension on a supported 64-bit host |

Architecture detection uses **Python pointer size**, so a 64-bit kernel with 32-bit userspace correctly selects NumPy. The selected engine and runtime are saved in session/job metadata and shown in the UI. A missing TorchBP installation on a 64-bit host remains an explicit error; select NumPy instead if desired. Range compression retains float64/complex128 intermediate calculations on either architecture; 32-bit Python does not imply 32-bit phase calculations.

On the 32-bit Pi, no Torch installation is needed. Start with **128×128** images (maximum 512×512). NumPy uses bounded pixel blocks, linear complex range interpolation, and the same positive carrier compensation/recorded phase reference as the TorchBP adapter. It is slower, particularly for large apertures; it preserves complex data and does not average magnitudes or change the acquisition pipeline. A separate process handles reconstruction, and acquisition must be disconnected first.

In Backprojection, select a completed/interrupted session, RX channel, aperture/range gates, ENU bounds, and plane height. Missing/unbracketed positions remain excluded. Hardware scans still need the explicit experimental option until their timing, phase convention and trajectory accuracy have independent evidence.

Outputs under `Data/<session>/reconstructions/<job>/` are identical for both engines: `image.npz` holds the complex image and half-open axes, `preview.png` is relative dB, and `job.json` records engine, settings, exclusions and runtime. Input chunks, raw IQ, int64 nanosecond timestamps and navigation records use the same portable format on both architectures. Transfer a saved session to the Mac to reconstruct it with TorchBP if preferred.

To install TorchBP on **64-bit** Linux/macOS, activate the corresponding host's virtual environment. On Linux install the compiler/runtime first:

```sh
sudo apt-get install build-essential git libgomp1
bash scripts/setup_torchbp.sh
```

On macOS, install Homebrew `libomp` if missing, then run the same helper. The helper rejects 32-bit Python before attempting a Torch install and directs the user to the Kuiper setup instead. It builds the pinned extension against the installed PyTorch using `USE_CUDA=0 MAX_JOBS=1`, adapts Apple Clang flags on macOS, and checks the actual CPU operation. Rebuild TorchBP after changing PyTorch. Upstream: [installation](https://github.com/Ttl/torchbp), [phase conventions](https://ttl.github.io/torchbp/examples/fc_choice.html).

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

Tests cover complex phase and range, synthetic focusing, GNSS gap/midnight behavior and missing IMU, committed-record recovery, read-only replay, disk-failure shutdown, API recording/review/download, worker errors, and conflicting operations. `tests/test_kuiper.py` checks 32-bit capability selection, Python 3.7 syntax, int64 timestamp preservation, and complete NumPy imaging with Torch imports blocked. `tests/test_torchbp.py` compares both engines against an independent complex sum when the extension is installed. These are host tests and architecture simulations, not a claim of on-Pi hardware validation.

Before declaring a hardware installation qualified: verify readbacks and the actual RF sweep; measure reflector phase over scan-length durations; check known displacement against predicted phase; measure radar/GNSS timing latency; quantify phase-center trajectory error; then run a controlled moving-aperture reflector scan and check target location, focus and sidelobes. Those physical tests require the connected radar and are not replaced by passing software tests.

Acquisition register programming derives from the Analog Devices example retained in `Processing/collect_rp.py`; its notice is preserved in `radar/devices.py`. UI/workflow references: the `human-generated` branch of [Electrosquib/Radar](https://github.com/Electrosquib/Radar/tree/human-generated). Its custom SFCW firmware is not loaded onto the Phaser.
