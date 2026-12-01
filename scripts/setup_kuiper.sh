#!/usr/bin/env bash
set -euo pipefail
radar_root="$(cd "$(dirname "$0")/.." && pwd)"
radar_python="${RADAR_PYTHON:-python3}"
radar_venv="${RADAR_VENV:-$radar_root/.venv}"
"$radar_python" - <<'PY'
import platform, sys
if platform.system() != 'Linux':
    sys.exit('Run setup_kuiper.sh on the Kuiper Pi, not on the Mac.')
if sys.version_info < (3, 7):
    sys.exit('Python 3.7 or newer is required. Use a newer Kuiper image or set RADAR_PYTHON to a supported interpreter.')
PY
"$radar_python" -m venv --system-site-packages "$radar_venv"
# Pip resolves releases compatible with the Pi's actual Python version.
"$radar_venv/bin/python" -m pip install --upgrade pip
"$radar_venv/bin/python" -m pip install -r "$radar_root/requirements-kuiper.txt"
"$radar_venv/bin/python" - <<'PY'
import struct
import sys
try:
    import numpy
except ImportError as error:
    raise SystemExit('NumPy is unavailable: {}. Rerun the Kuiper dependency installation in this venv.'.format(error))
version = tuple(int(x) for x in numpy.__version__.split('.')[:2])
if version < (1, 17):
    raise SystemExit('NumPy >=1.17 is required; this image supplies {}. Update the image scientific packages before running.'.format(numpy.__version__))
if version >= (2, 0) and sys.version_info < (3, 13):
    raise SystemExit('Legacy Kuiper Matplotlib requires NumPy 1.x. In this venv run: python -m pip install --force-reinstall "numpy>=1.17,<2", then rerun setup.')
try:
    import matplotlib
except ImportError as error:
    raise SystemExit('Matplotlib cannot load with NumPy {} from {}: {}. On legacy Kuiper install "numpy<2" in the venv. Python 3.13+ requires a NumPy-2-compatible Matplotlib build.'.format(numpy.__version__, numpy.__file__, error))
try:
    import adi
except ImportError as error:
    raise SystemExit('Kuiper pyadi-iio is unavailable: {}. Install pyadi-iio in this venv; do not change the system installation.'.format(error))
missing = [x for x in ('CN0566', 'ad9361', 'one_bit_adc_dac', 'tddn') if not hasattr(adi, x)]
if missing:
    raise SystemExit('Kuiper pyadi-iio lacks {}. With this venv active, install pyadi-iio==0.0.16 (or a tested newer version), then rerun.'.format(', '.join(missing)))
print('Python userland: {} bit; NumPy {}; Matplotlib {}; pyadi-iio {}'.format(struct.calcsize('P')*8, numpy.__version__, matplotlib.__version__, getattr(adi, '__version__', 'unknown')))
print('No radio was opened. On 32-bit Python, backprojection defaults to NumPy CPU; TorchBP is not required.')
PY
printf '\nSetup complete. From the repository root run:\n  source "%s/bin/activate"\n  python "Web App/api.py"\n' "$radar_venv"
