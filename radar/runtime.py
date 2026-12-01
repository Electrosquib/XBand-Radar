"""Runtime capabilities without importing optional compiled imaging packages."""
import platform
import struct
import sys


def pointer_bits():
    # A 64-bit kernel can run a 32-bit userland: uname alone is insufficient.
    return struct.calcsize('P') * 8


def select_engine(requested='auto'):
    if requested not in ('auto', 'numpy', 'torchbp'):
        raise ValueError('Imaging engine must be auto, numpy or torchbp')
    bits = pointer_bits()
    if requested == 'auto':
        return 'numpy' if bits == 32 else 'torchbp'
    if requested == 'torchbp' and bits == 32:
        raise ValueError('TorchBP setup targets 64-bit Python. Select NumPy CPU on this 32-bit Pi, or process the saved session on a 64-bit host.')
    return requested


def capabilities():
    bits = pointer_bits()
    return {'python_bits': bits, 'python_version': platform.python_version(),
            'python_executable': sys.executable, 'machine': platform.machine(),
            'default_imaging_engine': select_engine(),
            'imaging_engines': ['numpy'] if bits == 32 else ['torchbp', 'numpy'],
            'recommended_image_pixels': 128 if bits == 32 else 256}
