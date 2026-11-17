from pathlib import Path
import argparse
import csv
import re
import numpy as np

def load_ranges(path, n_bins):
    if not path.exists():
        return None
    with path.open(newline='') as f:
        rows = list(csv.reader(f))
    numeric_rows = []
    for row in rows:
        try:
            numeric_rows.append([float(v) for v in row])
        except ValueError:
            continue
    if not numeric_rows:
        return None
    a = np.array(numeric_rows, dtype=float)
    if a.size == n_bins:
        return a.reshape(-1)
    if a.ndim == 2 and a.shape[1] == n_bins:
        return a[0]
    if a.ndim == 2 and a.shape[0] == n_bins:
        return a[:, 0]
    return None

def export(csv_path, dx=0.005, fs=600000.0, bandwidth=500e6, ramp_time=0.0012):
    csv_path = Path(csv_path)
    with csv_path.open(newline='') as f:
        reader = csv.DictReader(f)
        names = reader.fieldnames or []
        rows = list(reader)
    bin_ids = sorted(int(m.group(1)) for name in names if (m := re.fullmatch(r'bin_(\d+)_real', name)))
    if not bin_ids or any(f'bin_{j}_imag' not in names for j in bin_ids):
        raise ValueError('CSV must have bin_N_real and bin_N_imag columns')
    if not rows:
        raise ValueError('CSV contains no saved profiles')
    real = np.array([[float(row[f'bin_{j}_real']) for j in bin_ids] for row in rows], dtype=np.float64)
    imag = np.array([[float(row[f'bin_{j}_imag']) for j in bin_ids] for row in rows], dtype=np.float64)
    indices = np.array([float(row.get('position_index', i)) for i, row in enumerate(rows)])
    positions = np.column_stack((indices * dx, np.zeros((len(rows), 2))))
    out = {
        'profiles': real + 1j * imag,
        'positions_m': positions,
        'position_index': indices,
        'sample_rate_hz': np.array(fs),
        'bandwidth_hz': np.array(bandwidth),
        'ramp_time_s': np.array(ramp_time),
        'position_step_m': np.array(dx)
    }
    range_path = csv_path.with_name(csv_path.stem + '_ranges_m.csv')
    ranges = load_ranges(range_path, len(bin_ids))
    if ranges is not None:
        out['ranges_m'] = ranges
    iq_dir = csv_path.with_name(csv_path.stem + '_iq')
    if iq_dir.is_dir():
        for i, path in enumerate(sorted(iq_dir.glob('*.npy'))):
            arr = np.load(path, allow_pickle=False)
            if arr.dtype.hasobject:
                continue
            out[f'iq_{i:04d}'] = arr
        out['iq_filenames'] = np.array([p.name for p in sorted(iq_dir.glob('*.npy'))])
    dest = csv_path.with_suffix('.npz')
    np.savez_compressed(dest, **out)
    print(f'Saved {dest} | {len(rows)} positions | {len(bin_ids)} bins | {sum(k.startswith("iq_") and k != "iq_filenames" for k in out)} IQ files')
    return dest

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('csv', nargs='?')
    parser.add_argument('--dx', type=float, default=0.005)
    parser.add_argument('--fs', type=float, default=600000.0)
    parser.add_argument('--bandwidth', type=float, default=500e6)
    parser.add_argument('--ramp-time', type=float, default=0.0012)
    args = parser.parse_args()
    source = Path(args.csv) if args.csv else max((p for p in Path('results').glob('manual_sar_*.csv') if not p.stem.endswith('_ranges_m')), key=lambda p: p.stat().st_mtime)
    if source.stem.endswith('_ranges_m'):
        raise ValueError('Pass the main profile CSV, not the ranges CSV')
    export(source, args.dx, args.fs, args.bandwidth, args.ramp_time)
