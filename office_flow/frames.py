"""Bounded decoding of compressed OpenClaw transcript events."""

from pathlib import Path


def unpack(blob, size):
    """OpenClaw can store large events as Zstandard frames. Bound expansion before decoding."""
    if not isinstance(blob, bytes) or type(size) is not int or not 0 < size <= 16 * 1024 * 1024:
        raise ValueError('Invalid event size')
    import ctypes
    import sys

    if not sys.platform.startswith('linux'):
        # Node 24 is already required for the native OpenClaw installation. Pass only the frame on stdin.
        import shutil
        import subprocess

        bundled = Path(__file__).resolve().parents[1] / '.runtime/node/node_modules/node-win-x64/bin/node.exe'
        node = str(bundled) if sys.platform == 'win32' and bundled.is_file() else shutil.which('node')
        if not node:
            raise ValueError('Compressed events require Node 24 or the Linux test container')
        script = (
            "const src = require('node:fs').readFileSync(0);"
            "const raw = require('node:zlib').zstdDecompressSync(src, {maxOutputLength: +process.argv[1]});"
            'process.stdout.write(raw);'
        )
        try:
            raw = subprocess.run(
                [node, '-e', script, str(size)],
                input=blob,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            raise ValueError('Unable to decompress event with Node 24') from None
        if len(raw) != size:
            raise ValueError('Invalid compressed event')
        return raw.decode('utf8')
    decompress = ctypes.CDLL('libzstd.so.1').ZSTD_decompress
    decompress.argtypes = [
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
    ]
    decompress.restype = ctypes.c_size_t
    dest = ctypes.create_string_buffer(size)
    if decompress(dest, size, blob, len(blob)) != size:
        raise ValueError('Invalid compressed event')
    return dest.raw.decode('utf8')
