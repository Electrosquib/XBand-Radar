#!/usr/bin/env bash
set -euo pipefail
# Activate the project's virtual environment before running this helper.
python - <<'PY'
import platform, struct, sys
if struct.calcsize('P') != 8:
    sys.exit('This is 32-bit Python. Use bash scripts/setup_kuiper.sh; the Pi uses the NumPy CPU backprojection engine. TorchBP remains available on a 64-bit host.')
if platform.system() not in ('Linux', 'Darwin'):
    sys.exit('TorchBP CPU setup supports 64-bit Linux and macOS.')
print('Building CPU-only TorchBP for', platform.system(), platform.machine(), sys.version.split()[0])
PY
python -m pip install -r "$(dirname "$0")/../requirements-imaging.txt"
if [[ "$(uname -s)" == Darwin ]]; then
    # Apple Clang needs the explicit preprocessor flag and Homebrew's runtime.
    # Check dependencies without modifying the user's Homebrew installation.
    if ! command -v brew >/dev/null || ! torchbp_omp_prefix="$(brew --prefix libomp 2>/dev/null)" || [[ ! -f "$torchbp_omp_prefix/lib/libomp.dylib" ]]; then
        echo 'Install OpenMP first: brew install libomp' >&2
        exit 1
    fi
    torchbp_source_dir="$(mktemp -d "${TMPDIR:-/tmp}/xband-torchbp.XXXXXX")"
    trap 'rm -rf "$torchbp_source_dir"' EXIT
    git clone --filter=blob:none https://github.com/Ttl/torchbp.git "$torchbp_source_dir"
    git -C "$torchbp_source_dir" checkout --detach 65e6c30b9b06c0cc16e337adc4b5360843f0951c
    python - "$torchbp_source_dir/setup.py" "$torchbp_omp_prefix" <<'PY'
from pathlib import Path
import sys
path, omp = Path(sys.argv[1]), Path(sys.argv[2])
source = path.read_text()
anchor = '    this_dir = os.path.dirname(os.path.curdir)'
if source.count(anchor) != 1:
    raise SystemExit('Pinned TorchBP setup layout changed; refusing an ambiguous patch.')
patch = f'''    # Local macOS build adaptation; kernels and Python API are unchanged.
    extra_compile_args["cxx"] = [x for x in extra_compile_args["cxx"]
                                 if x not in ("-fopenmp", "-march=native")]
    extra_compile_args["cxx"] += ["-Xpreprocessor", "-fopenmp", {str('-I' + str(omp / 'include'))!r}]
    extra_link_args = [{str('-L' + str(omp / 'lib'))!r}, "-lomp", {str('-Wl,-rpath,' + str(omp / 'lib'))!r}]

'''
path.write_text(source.replace(anchor, patch + anchor))
PY
    CC=/usr/bin/clang CXX=/usr/bin/clang++ USE_CUDA=0 MAX_JOBS=1 \
        python -m pip install --no-build-isolation "$torchbp_source_dir"
else
    USE_CUDA=0 MAX_JOBS=1 python -m pip install --no-build-isolation 'torchbp @ git+https://github.com/Ttl/torchbp.git@65e6c30b9b06c0cc16e337adc4b5360843f0951c'
fi
python - <<'PY'
import torch, torchbp
p = torch.tensor([[0., 0., 1.]], dtype=torch.float32)
d = torch.ones((1, 128), dtype=torch.complex64)
g = dict(x=(1., 2.), y=(1., 2.), nx=16, ny=16)
a = torchbp.ops.backprojection_cart_2d(d, g, 9.9e9, .1, p, beamwidth=2*torch.pi)
assert torch.isfinite(a).all(), 'CPU backprojection produced invalid output'
print('TorchBP CPU smoke test passed:', tuple(a.shape))
PY
