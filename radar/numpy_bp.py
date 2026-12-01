"""Memory-bounded coherent Cartesian backprojection for 32-bit Kuiper.

Implements the same linear range interpolation and positive carrier compensation
as the TorchBP Cartesian adapter. No autofocus, magnitude averaging, or position
smoothing is applied. This is an explicitly selected CPU engine, not TorchBP.
"""
import numpy as np
from .config import C


def backproject(profiles, positions, grid, phase_reference_hz, range_spacing_m,
                pixel_block_size=8192):
    profiles = np.asarray(profiles)
    positions = np.asarray(positions, dtype=np.float64)
    if profiles.ndim != 2 or positions.shape != (len(profiles), 3):
        raise ValueError('Need complex profiles [chirp,range] and positions [chirp,3]')
    if not np.iscomplexobj(profiles) or profiles.shape[1] < 2:
        raise ValueError('Backprojection requires complex range profiles')
    if not np.isfinite(profiles).all() or not np.isfinite(positions).all():
        raise ValueError('Non-finite backprojection input')
    nx, ny = grid['nx'], grid['ny']
    image = np.zeros(nx * ny, dtype=np.complex128)
    dx = (grid['x'][1] - grid['x'][0]) / nx
    dy = (grid['y'][1] - grid['y'][0]) / ny
    carrier = 4 * np.pi * phase_reference_hz / C
    for start in range(0, image.size, pixel_block_size):
        stop = min(image.size, start + pixel_block_size)
        pixels = np.arange(start, stop, dtype=np.int64)
        east = grid['x'][0] + (pixels // ny) * dx
        north = grid['y'][0] + (pixels % ny) * dy
        block = image[start:stop]
        for profile, pos in zip(profiles, positions):
            distance = np.sqrt((east-pos[0])**2 + (north-pos[1])**2 + pos[2]**2)
            index = distance / range_spacing_m
            lo = np.floor(index).astype(np.int64)
            valid = (lo >= 0) & (lo < profiles.shape[1]-1)
            j = lo[valid]
            alpha = index[valid] - j
            sample = (1-alpha)*profile[j] + alpha*profile[j+1]
            block[valid] += sample * np.exp(1j * carrier * distance[valid])
    return image.reshape(nx, ny)
