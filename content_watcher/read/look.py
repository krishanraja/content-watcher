"""The colour grade and the motion energy of each shot, as numbers.

Ported to Python from HyperFrames (https://github.com/heygen-com/hyperframes), files
`packages/cli/src/measure/look.ts` and `packages/cli/src/measure/energy.ts` at commit 199c12c.

Copyright 2026 HeyGen, Inc. Licensed under the Apache License, Version 2.0 (the "License"); you may not use this
file except in compliance with the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations under
the License. A copy of the License is in this repository at `LICENSES/Apache-2.0.txt`, and this
file is listed in `THIRD_PARTY_NOTICES.md`.

Changes from the original: rewritten in Python on numpy, and both measures are taken once over the whole film and
then shared out among its shots, where the original measures one stretch at a time. The scales are the original's.

The grade of a shot (`look`): mean brightness and contrast on a 0 to 255 scale, mean colour saturation from 0 to 1,
the share of its frames that are black and white (under 2% of mid-tone pixels carry colour), and warmth (mean red
minus mean blue, so a negative number is a cool picture). Frames are sampled twice a second, 160 pixels wide.

The motion energy of a shot (`motion_energy`): the mean change in grey levels between consecutive frames on a
12 frames a second grid, 270 pixels wide, with the largest change and the share of the shot that stands still.
The frames either side of a cut are left out, so a cut is not counted as movement.
"""

from __future__ import annotations

from pathlib import Path

from . import frames as frame_reader

LOOK_FPS = 2.0
LOOK_WIDTH = 160
LOOK_MAX_FRAMES = 2400  # twenty minutes at two a second; a longer film is sampled less often
LOOK_FLOOR = {"luma": 1, "contrast": 1, "saturation": 0.01}
ENERGY_RATE = 12
ENERGY_WIDTH = 270
STILL_SHOT_GREY_LEVELS = 0.1
EXTRA_GRABS = 80  # shots too short to hold a sample each get one frame of their own, up to this many


def _numpy():
    return frame_reader._numpy()


def frame_looks(rgb) -> list[dict]:
    """The look of each frame of a frames x height x width x 3 array."""
    numpy = _numpy()
    out = []
    for frame in rgb:
        pixels = frame.reshape(-1, 3).astype(numpy.float64)
        r, g, b = pixels[:, 0], pixels[:, 1], pixels[:, 2]
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        highest, lowest = pixels.max(axis=1), pixels.min(axis=1)
        saturation = numpy.divide(highest - lowest, highest, out=numpy.zeros_like(highest), where=highest > 0)
        mid = (luma > 40) & (luma < 220)
        tinted = mid & (highest - lowest > 25)
        mean = float(luma.mean())
        out.append({
            "luma": mean,
            "contrast": float(numpy.sqrt(max(0.0, float((luma * luma).mean()) - mean * mean))),
            "sat": float(saturation.mean()),
            "warm": float((r - b).mean()),
            "bw": bool(tinted.sum() < 0.02 * max(1, int(mid.sum()))),
        })
    return out


def summarise(per: list[dict]) -> dict:
    """Several frames' looks as one."""
    count = len(per) or 1

    def mean(key: str) -> float:
        return sum(frame[key] for frame in per) / count

    return {
        "frames": len(per),
        "luma": round(mean("luma"), 1),
        "contrast": round(mean("contrast"), 1),
        "saturation": round(mean("sat"), 3),
        "bw_share": round(sum(1 for frame in per if frame["bw"]) / count, 2),
        "warmth": round(mean("warm"), 1),
    }


def _ratio(yours: float, ref: float, floor: float) -> float:
    return 1.0 if yours < floor and ref < floor else yours / (ref or 1e-9)


def compare_look(ref: dict, yours: dict) -> dict:
    """Yours over the reference's: ratios near 1 and differences near 0 are the same look."""
    return {
        "luma_ratio": round(_ratio(yours["luma"], ref["luma"], LOOK_FLOOR["luma"]), 2),
        "contrast_ratio": round(_ratio(yours["contrast"], ref["contrast"], LOOK_FLOOR["contrast"]), 2),
        "saturation_ratio": round(_ratio(yours["saturation"], ref["saturation"], LOOK_FLOOR["saturation"]), 2),
        "bw_share_diff": round(yours["bw_share"] - ref["bw_share"], 2),
        "warmth_diff": round(yours["warmth"] - ref["warmth"], 1),
    }


def same_look(comparison: dict) -> bool:
    """The same look within the original's tolerance, which its authors mark as still to be calibrated."""
    return (abs(comparison["luma_ratio"] - 1) <= 0.15 and abs(comparison["contrast_ratio"] - 1) <= 0.25
            and abs(comparison["saturation_ratio"] - 1) <= 0.25 and abs(comparison["warmth_diff"]) <= 12)


def shot_looks(path: Path, spans: list[tuple[float, float]], *, duration: float, width: int, height: int,
               timeout: float = 600) -> list[dict | None]:
    """The grade of each shot. A shot too short to hold one of the samples is given one frame from its middle."""
    numpy = _numpy()
    if numpy is None or width <= 0 or height <= 0 or duration <= 0:
        return [None] * len(spans)
    fps = LOOK_FPS if duration * LOOK_FPS <= LOOK_MAX_FRAMES else LOOK_MAX_FRAMES / duration
    out_h = frame_reader.scaled_height(width, height, LOOK_WIDTH)
    scale = [f"scale={LOOK_WIDTH}:{out_h}"]
    per: list[dict] = []
    for batch in frame_reader.stream(path, [f"fps={fps}", *scale], LOOK_WIDTH, out_h, channels=3, timeout=timeout):
        per += frame_looks(batch)
    results: list[dict | None] = []
    grabs = 0
    for start, end in spans:
        inside = [frame for index, frame in enumerate(per) if start <= index / fps < end]
        if not inside and grabs < EXTRA_GRABS:
            grabs += 1
            try:
                one = frame_reader.read(path, scale, LOOK_WIDTH, out_h, channels=3, start=(start + end) / 2,
                                        seconds=0.5, timeout=60)[:1]
                inside = frame_looks(one)
            except RuntimeError:
                inside = []
        results.append(summarise(inside) if inside else None)
    return results


def energy_curve(path: Path, *, width: int, height: int, start: float = 0.0, seconds: float | None = None,
                 timeout: float = 900) -> list[float]:
    """The mean change between consecutive frames on the 12 frames a second grid: entry k is the change from
    the frame at k/12 s to the one at (k+1)/12 s."""
    numpy = _numpy()
    out_h = frame_reader.scaled_height(width, height, ENERGY_WIDTH)
    curve: list[float] = []
    previous = None
    for batch in frame_reader.stream(path, [f"fps={ENERGY_RATE}", f"scale={ENERGY_WIDTH}:{out_h}"], ENERGY_WIDTH,
                                     out_h, start=start, seconds=seconds, timeout=timeout):
        frames = batch.astype(numpy.int16)
        if previous is not None:
            curve.append(float(numpy.abs(frames[0] - previous).mean()))
        if len(frames) > 1:
            curve += [float(value) for value in numpy.abs(frames[1:] - frames[:-1]).mean(axis=(1, 2))]
        previous = frames[-1]
    return curve


def shot_energy(curve: list[float], spans: list[tuple[float, float]]) -> list[dict | None]:
    """Each shot's share of the energy curve, leaving out the pair of frames a cut falls between."""
    import math

    half = 0.5 / ENERGY_RATE
    results: list[dict | None] = []
    for start, end in spans:
        # entry k runs from k/12 s to (k+1)/12 s: keep those that lie inside the shot, half a step clear of its ends
        first = max(0, math.ceil((start + half) * ENERGY_RATE - 1e-9))
        last = math.floor((end - half) * ENERGY_RATE + 1e-9) - 1
        inside = curve[first:last + 1] if last >= first else []
        if not inside:
            results.append(None)
            continue
        results.append({
            "mean": round(sum(inside) / len(inside), 2),
            "peak": round(max(inside), 2),
            "still_share": round(sum(1 for value in inside if value < STILL_SHOT_GREY_LEVELS) / len(inside), 2),
            "samples": len(inside),
        })
    return results


def _pearson(a: list[float], b: list[float]) -> float | None:
    count = min(len(a), len(b))
    if not count:
        return None
    mean_a, mean_b = sum(a[:count]) / count, sum(b[:count]) / count
    top = sum((x - mean_a) * (y - mean_b) for x, y in zip(a[:count], b[:count]))
    spread_a = sum((x - mean_a) ** 2 for x in a[:count])
    spread_b = sum((y - mean_b) ** 2 for y in b[:count])
    return top / (spread_a * spread_b) ** 0.5 if spread_a and spread_b else None


def compare_energy(ref: list[float], yours: list[float]) -> dict:
    """How alike two energy curves are: the best correlation within a second either way, the lag it is at, and
    yours over the reference's for the largest and the mean movement."""
    best = (-2.0, 0)
    for lag in range(-ENERGY_RATE, ENERGY_RATE + 1):
        a, b = (ref[:len(ref) - lag], yours[lag:]) if lag >= 0 else (ref[-lag:], yours[:len(yours) + lag])
        if min(len(a), len(b)) > 8:
            r = _pearson(a, b) or 0.0
            if r > best[0]:
                best = (r, lag)

    def mean(values: list[float]) -> float:
        return sum(values) / (len(values) or 1)

    return {
        "r": round(0.0 if best[0] == -2.0 else best[0], 3),
        "lag_s": round(best[1] / ENERGY_RATE, 2),
        "peak_ratio": round(_ratio(max([*yours, 0.0]), max([*ref, 0.0]), STILL_SHOT_GREY_LEVELS), 2),
        "mean_ratio": round(_ratio(mean(yours), mean(ref), STILL_SHOT_GREY_LEVELS), 2),
    }
