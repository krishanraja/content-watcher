"""Frames from ffmpeg as numpy arrays, a batch at a time, so a long film never has to sit in memory whole."""

from __future__ import annotations

import struct
import subprocess
import threading
import zlib
from pathlib import Path

from .. import tools


def _numpy():
    try:
        import numpy  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    return numpy


def scaled_height(width: int, height: int, out_width: int) -> int:
    """The even height a picture has once it is `out_width` wide."""
    return max(2, int(round(height * out_width / width / 2)) * 2)


def stream(path: Path, filters: list[str], width: int, height: int, *, channels: int = 1, start: float = 0.0,
           seconds: float | None = None, batch: int = 256, timeout: float = 900, picked: bool = False):
    """Every frame ffmpeg yields after `filters` (which must end at `width` x `height`), as numpy batches shaped
    frames x height x width (grey) or frames x height x width x 3 (colour). Raises RuntimeError when ffmpeg fails
    or runs past `timeout`. `picked` is for filters that keep only some frames (select): it stops ffmpeg filling
    the gaps with copies of the frame before."""
    numpy = _numpy()
    if numpy is None:
        raise RuntimeError("numpy is not installed")
    ffmpeg = tools.need("ffmpeg")
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        command += ["-ss", f"{start:.6f}"]
    command += ["-i", str(path)]
    if seconds is not None:
        command += ["-t", f"{seconds:.6f}"]
    command += ["-an", "-vf", ",".join([*filters, f"format={'gray' if channels == 1 else 'rgb24'}"]),
                *(["-fps_mode", "passthrough"] if picked else []), "-f", "rawvideo", "-"]
    size = width * height * channels
    shape = (height, width) if channels == 1 else (height, width, 3)
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    timed_out = threading.Event()

    def stop() -> None:
        timed_out.set()
        process.kill()

    timer = threading.Timer(timeout, stop)
    timer.start()
    try:
        left = b""
        while True:
            chunk = process.stdout.read(size * batch)
            if not chunk:
                break
            data = left + chunk
            count = len(data) // size
            left = data[count * size:]
            if count:
                yield numpy.frombuffer(data[: count * size], dtype=numpy.uint8).reshape(count, *shape)
        process.wait()
        if timed_out.is_set():
            raise RuntimeError(f"ffmpeg ran past {timeout:.0f} s")
        if process.returncode != 0:
            raise RuntimeError(f"ffmpeg failed with code {process.returncode}")
    finally:
        timer.cancel()
        if process.poll() is None:
            process.kill()
        process.stdout.close()
        process.wait()


def read(path: Path, filters: list[str], width: int, height: int, **options):
    """All the frames of `stream` in one array (use it for a window short enough to hold)."""
    numpy = _numpy()
    batches = list(stream(path, filters, width, height, **options))
    channels = options.get("channels", 1)
    if not batches:
        return numpy.zeros((0, height, width) if channels == 1 else (0, height, width, 3), dtype=numpy.uint8)
    return numpy.concatenate(batches)


def write_png(target: Path, pixels) -> Path:
    """An RGB picture (height x width x 3, uint8) as a PNG file, with nothing but zlib."""
    numpy = _numpy()
    pixels = numpy.ascontiguousarray(pixels, dtype=numpy.uint8)
    height, width = pixels.shape[:2]
    rows = numpy.concatenate([numpy.zeros((height, 1), dtype=numpy.uint8), pixels.reshape(height, width * 3)], axis=1)

    def block(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    target = Path(target)
    target.write_bytes(b"\x89PNG\r\n\x1a\n" + block(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                       + block(b"IDAT", zlib.compress(rows.tobytes(), 6)) + block(b"IEND", b""))
    return target
