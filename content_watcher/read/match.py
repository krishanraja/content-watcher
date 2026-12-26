"""Two videos compared frame by frame: how alike the whole picture is, and how alike its worst region is.

Ported to Python from HyperFrames (https://github.com/heygen-com/hyperframes), file
`packages/cli/src/measure/diff.ts` at commit 199c12c.

Copyright 2026 HeyGen, Inc. Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations under
the License. A copy of the License is in this repository at `LICENSES/Apache-2.0.txt`, and this
file is listed in `THIRD_PARTY_NOTICES.md`.

Changes from the original: rewritten in Python on numpy arrays. Only two video files are compared: the original's
project folders, segment files, generated-clip ledger, re-shot people, drawn elements and hidden layers are not
ported. Both sides are renumbered frame by frame with whole-number timestamps before they are compared (the
original's `setpts=N/(fps)/TB` can pair two frames one apart), the reference is read at a steady rate
when its own frames are unevenly spaced, the comparison can be made at a smaller width, the worst moments are
written as PNG pictures with no contact sheet, and the whole film's grade and motion are reported beside the
score. The thresholds, the 4x4 grid, the percentile, the worst-moment choice, the cut comparison, the missing
content test and the sound offset are the original's.

How it works: ffmpeg's SSIM filter scores every frame of the second video against the same frame of the first,
once for the whole picture and once for each cell of a 4x4 grid. A missing or misplaced element drags one cell
down while the whole picture still scores high, so the worst cell is reported beside the mean. SSIM runs from 0
to 1, and 1 is the same picture.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

from .. import tools
from . import cutfinder
from . import frames as frame_reader

MATCH_FORMAT = "match-1"
# The original calls all three provisional: they were set on a handful of rebuilds and synthetic wrong elements.
DEFAULT_MIN_MEAN = 0.92
DEFAULT_MIN_P05 = 0.85
DEFAULT_MIN_CELL = 0.75  # the worst cell of most frames
GRID = 4
WORST_GAP_S = 0.5
NEAR_PERFECT = 0.98  # a frame whose worst cell scores this is not listed among the worst moments
SHEET_W = 960
CUT_SLACK = 1  # frames either way for a cut on one side to be the cut on the other
OVER_MOTION = 1.5
MISSING_W = 192
MISSING_SAMPLES = 1800
MISSING_DETAIL = 8
MISSING_KEEP = 0.35
MISSING_FLAT = 4
MISSING_MAX_SHARE = 0.02
STRUCTURE_SCALE = 8
SOUND_SECONDS = 20
SOUND_RATE = 8000
SOUND_HOP = 80  # samples: 10 ms
SOUND_LAGS = 50  # hops either way: half a second
SOUND_MIN_MATCH = 0.3
SOUND_MIN_HOPS = 50  # the fewest 10 ms steps two sounds must share to be lined up


def _numpy():
    try:
        import numpy  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    return numpy


def percentile(ordered: list[float], share: float) -> float:
    """The value `share` of the way up a list already in rising order (0 for an empty one)."""
    return ordered[min(len(ordered) - 1, math.floor(share * len(ordered)))] if ordered else 0.0


def scores(frame: list[float], worst_cell: list[float]) -> dict:
    """The whole-picture scores of every compared frame as one line: how many, their mean, their 5th percentile
    and their lowest, and the 5th percentile and the lowest of each frame's worst cell."""
    ordered = sorted(frame)
    cells = sorted(worst_cell)
    count = len(ordered)
    return {
        "frames": count,
        "mean": round(sum(ordered) / count, 4) if count else 0.0,
        "p05": round(percentile(ordered, 0.05), 4),
        "min": round(ordered[0], 4) if count else 0.0,
        "cell_p05": round(percentile(cells, 0.05), 4),
        "cell_min": round(cells[0], 4) if cells else 0.0,
    }


def passes(found: dict, thresholds: dict) -> bool:
    return (found["frames"] > 0 and found["mean"] >= thresholds["mean"] and found["p05"] >= thresholds["p05"]
            and found["cell_p05"] >= thresholds["cell"])


def overlap_frames(frames: int, fps: float, offset: float, yours_frames: int | None = None) -> tuple[int, int]:
    """The reference's frames [first, end) that land inside the second video when it runs `offset` seconds behind."""
    shift = offset * fps
    first = min(frames, max(0, math.ceil(-shift - 1e-6)))
    end = frames if yours_frames is None else min(frames, math.floor(yours_frames - 1 - shift + 1e-6) + 1)
    return first, max(first, end)


def cell_size(width: int, height: int) -> tuple[int, int]:
    """Even cell sizes keep the colour samples aligned; the last row and column lose at most a pixel or two."""
    return (width // (2 * GRID)) * 2, (height // (2 * GRID)) * 2


def cell_name(cell: int) -> str:
    return f"r{cell // GRID}c{cell % GRID}"


def cell_roi(cell: int, width: int, height: int) -> list[int]:
    cw, ch = cell_size(width, height)
    return [(cell % GRID) * cw, (cell // GRID) * ch, cw, ch]


def rate_text(fps: float) -> str:
    """A frame rate as the fraction ffmpeg reads exactly: 29.97 is 30000/1001."""
    found = Fraction(fps).limit_denominator(1001)
    return f"{found.numerator}/{found.denominator}" if found.denominator != 1 else str(found.numerator)


def side_filters(rate: str, *, k0: int | None = None, k1: int | None = None, resample: bool = False,
                 offset: float = 0.0) -> list[str]:
    """The filters that turn one side into the frames compared, numbered from 0 at `rate` frames a second.
    `resample` reads the side at that steady rate first (always for the second video, and for a reference whose
    frames are unevenly spaced); `offset` is how many seconds the second video runs behind; `k0` and `k1` keep
    only frames k0 up to, not including, k1."""
    chain = []
    if resample:
        chain.append(f"fps={rate}:start_time={offset}" if offset else f"fps={rate}")
    if k0 is not None and k1 is not None:
        chain.append(f"select=between(n\\,{k0}\\,{k1 - 1})")
    # Each frame's timestamp becomes its own number, a whole number on both sides. Seconds worked out from the
    # number can round down by one tick on one side only, and the two sides would then be paired a frame apart.
    numerator, _, denominator = rate.partition("/")
    chain += [f"settb={denominator or 1}/{numerator}", "setpts=N"]
    return chain


def _run_ffmpeg(args: list[str], *, cwd: Path, timeout: float) -> str:
    command = [tools.need("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", *args]
    try:
        ran = subprocess.run(command, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                             check=False)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"ffmpeg ran past {timeout:.0f} s") from exc
    if ran.returncode != 0:
        tail = ran.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise RuntimeError(f"ffmpeg failed: {' '.join(tail)}")
    return ran.stdout.decode("utf-8", "replace")


def ssim_series(reference: Path, yours: Path, ref_filters: list[str], yours_filters: list[str], width: int,
                height: int, *, log: Path | None = None, timeout: float = 3600) -> dict:
    """SSIM of every frame of `yours` against the same frame of `reference` (ffmpeg's All: brightness and
    colour), for the whole picture and for each cell of the grid: `frame` is one score a frame, `cells` is
    sixteen scores a frame, row by row. Both sides are brought to `width` x `height` first."""
    count = GRID * GRID + 1
    cw, ch = cell_size(width, height)
    if cw < 8 or ch < 8:
        raise RuntimeError(f"a picture {width} x {height} is too small to split into a {GRID}x{GRID} grid")

    def tags(prefix: str) -> str:
        return "".join(f"[{prefix}{i}]" for i in range(count))

    def side(filters: list[str]) -> str:
        return ",".join([*filters, f"scale={width}:{height}:flags=bicubic", "setsar=1", "format=yuv420p"])

    graph = [f"[0:v]{side(ref_filters)},split={count}{tags('r')}",
             f"[1:v]{side(yours_filters)},split={count}{tags('o')}",
             "[o0][r0]ssim=stats_file=whole.log:shortest=1[s0]"]
    for cell in range(GRID * GRID):
        crop = f"crop={cw}:{ch}:{(cell % GRID) * cw}:{(cell // GRID) * ch}:exact=1"
        k = cell + 1
        graph.append(f"[r{k}]{crop}[rc{k}];[o{k}]{crop}[oc{k}];[oc{k}][rc{k}]ssim=stats_file=cell{cell}.log:shortest=1[s{k}]")
    maps = [part for i in range(count) for part in ("-map", f"[s{i}]")]

    def read(path: Path) -> list[float]:
        return [float(value) for value in re.findall(r"All:([\d.]+)", path.read_text(encoding="utf-8"))] if path.is_file() else []

    # The score files are written into ffmpeg's own working folder, so their names need no escaping in the graph.
    with tempfile.TemporaryDirectory(prefix="cw-match-") as work:
        folder = Path(work)
        _run_ffmpeg(["-i", str(Path(reference).resolve()), "-i", str(Path(yours).resolve()), "-filter_complex",
                     ";".join(graph), *maps, "-f", "null", "-"], cwd=folder, timeout=timeout)
        whole = read(folder / "whole.log")
        if log is not None and (folder / "whole.log").is_file():
            log.write_text((folder / "whole.log").read_text(encoding="utf-8"), encoding="utf-8")
        per_cell = [read(folder / f"cell{cell}.log") for cell in range(GRID * GRID)]
    return {"frame": whole,
            "cells": [[cell[i] if i < len(cell) else 1.0 for cell in per_cell] for i in range(len(whole))]}


def worst_indexes(worst_cell: list[float], ks: list[int], fps: float, count: int) -> list[int]:
    """The `count` compared frames with the lowest worst cell, at least half a second apart, in time order.
    Frames that are all but the same picture are left out, so two matching videos list none."""
    order = sorted((i for i in range(len(worst_cell)) if worst_cell[i] < NEAR_PERFECT), key=lambda i: worst_cell[i])
    out: list[int] = []
    for i in order:
        if len(out) >= count:
            break
        if all(abs(ks[i] - ks[j]) / fps >= WORST_GAP_S for j in out):
            out.append(i)
    return sorted(out, key=lambda i: ks[i])


def cell_spreads(grey):
    """The spread of brightness (standard deviation) in each grid cell of every frame: frames x 16, row by row."""
    numpy = _numpy()
    grey = numpy.asarray(grey, dtype=numpy.float64)
    count, height, width = grey.shape
    cw, ch = width // GRID, height // GRID
    cells = grey[:, :ch * GRID, :cw * GRID].reshape(count, GRID, ch, GRID, cw)
    return cells.std(axis=(2, 4)).reshape(count, GRID * GRID)


def _spans(on: list[bool], ks: list[int], stride: int, fps: float) -> list[list[float]]:
    spans: list[list[float]] = []
    for j, flag in enumerate(on):
        if not flag:
            continue
        start = round(ks[j * stride] / fps, 3)
        end = round((ks[min(len(ks) - 1, (j + 1) * stride - 1)] + 1) / fps, 3)
        if spans and on[j - 1]:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    longest = sorted(spans, key=lambda span: span[1] - span[0], reverse=True)[:8]
    return sorted(longest, key=lambda span: span[0])


def missing_from_spreads(ref, yours, coarse, ks: list[int], stride: int, fps: float) -> dict:
    """Where a cell the reference fills is flat in the second video, from each cell's spread of brightness (SSIM
    scores two near-blank patches alike). `coarse` is the reference read at an eighth of the width: a cell that
    still has detail there holds shapes, and one that does not holds only fine texture, which is reported and
    never failed."""
    count = min(len(ref), len(yours), len(coarse), math.ceil(len(ks) / stride))
    structure, texture = [], []
    for j in range(count):
        empty = [cell for cell in range(GRID * GRID)
                 if ref[j][cell] >= MISSING_DETAIL and yours[j][cell] < min(MISSING_FLAT, MISSING_KEEP * ref[j][cell])]
        shaped = any(coarse[j][cell] >= MISSING_DETAIL for cell in empty)
        structure.append(shaped)
        texture.append(bool(empty) and not shaped)
    share = sum(structure) / count if count else 0.0
    return {
        "share": round(share, 4),
        "spans": _spans(structure, ks, stride, fps),
        "pass": share <= MISSING_MAX_SHARE,
        "texture": {"share": round(sum(texture) / count, 4) if count else 0.0, "spans": _spans(texture, ks, stride, fps)},
    }


def missing_content(reference: Path, yours: Path, ref_filters: list[str], yours_filters: list[str], width: int,
                    height: int, ks: list[int], fps: float, *, timeout: float = 1800) -> dict:
    """`missing_from_spreads` on two video files, from at most 1,800 frames of each read 192 pixels wide."""
    numpy = _numpy()
    stride = max(1, math.ceil(len(ks) / MISSING_SAMPLES))
    w = MISSING_W
    h = max(GRID * 2, round(w * height / width / GRID) * GRID)
    cw, ch = w // STRUCTURE_SCALE, max(GRID, round(h / STRUCTURE_SCALE / GRID) * GRID)
    thin = [f"select=not(mod(n\\,{stride}))"] if stride > 1 else []

    def spreads(path: Path, filters: list[str], sw: int, sh: int):
        found = [cell_spreads(batch) for batch in frame_reader.stream(
            path, [*filters, *thin, f"scale={sw}:{sh}"], sw, sh, picked=True, timeout=timeout)]
        return numpy.concatenate(found) if found else numpy.zeros((0, GRID * GRID))

    return missing_from_spreads(spreads(reference, ref_filters, w, h), spreads(yours, yours_filters, w, h),
                                spreads(reference, ref_filters, cw, ch), ks, stride, fps)


def cuts_beyond_motion(unmatched: list[dict], diffs: list[float], original: list[dict], fps: float) -> dict:
    """A cut found only in the second video is an extra cut when its change stands over the reference's own
    movement at that moment; otherwise the reference was moving fast there too, and it is listed as a fast move."""
    radius = round(fps / 4)

    def at_cut(i: int) -> bool:
        return any(cut["frame"] - 1 <= i <= cut["frame"] + cut["frames"] for cut in original)

    def motion(frame: int) -> float:
        start = max(1, frame - radius)
        around = diffs[start:frame + radius + 1]
        return max([0.0, *(value for i, value in enumerate(around) if not at_cut(start + i))])

    extra = [cut for cut in unmatched if cut["change"] > OVER_MOTION * motion(cut["frame"])]
    return {"extra": extra, "fast": [cut for cut in unmatched if cut not in extra]}


def cut_report(ref_frames, yours_frames, k0: int, fps: float) -> dict:
    """The cuts on both sides, on the reference's clock: the reference's cuts the second video lacks, the cuts
    only the second video has, and the sudden changes that are not cuts."""
    ref_frames, yours_frames = cutfinder.as_frames(ref_frames), cutfinder.as_frames(yours_frames)
    ref_diffs, yours_diffs = cutfinder.frame_changes(ref_frames), cutfinder.frame_changes(yours_frames)
    classified = cutfinder.classified_cuts(ref_frames)
    ref_cuts = [cut for cut in classified if not cut.get("kind")]
    yours_cuts = [cut for cut in cutfinder.classified_cuts(yours_frames) if not cut.get("kind")]
    used: set[int] = set()
    missing: list[int] = []
    for cut in ref_cuts:
        hit = next((g for g in yours_cuts if g["frame"] not in used and abs(g["frame"] - cut["frame"]) <= CUT_SLACK), None)
        if hit:
            used.add(hit["frame"])
        elif not (cut.get("soft") and cutfinder.confirms_cut(yours_diffs, cut)):
            # A soft cut is near the line: a clear change on the other side matches it.
            missing.append(cut["frame"])
    unmatched = [g for g in yours_cuts if g["frame"] not in used
                 and not (g.get("soft") and cutfinder.confirms_cut(ref_diffs, g))]
    beyond = cuts_beyond_motion(unmatched, ref_diffs, ref_cuts, fps)

    def at(frame: int) -> float:
        return round((k0 + frame) / fps, 3)

    return {
        "reference": [at(cut["frame"]) for cut in ref_cuts],
        "yours": [at(cut["frame"]) for cut in yours_cuts],
        "missing": [at(frame) for frame in missing],
        "extra": [at(cut["frame"]) for cut in beyond["extra"]],
        "not_cuts": [*({"t": at(cut["frame"]), "kind": cut["kind"]} for cut in classified if cut.get("kind")),
                     *({"t": at(cut["frame"]), "kind": "fast"} for cut in beyond["fast"])],
        "pass": not missing and not beyond["extra"],
    }


def _signatures(path: Path, filters: list[str], limit: int, timeout: float):
    numpy = _numpy()
    found, count = [], 0
    chain = [*filters, f"scale={cutfinder.SIG_W}:{cutfinder.SIG_H}:flags=area"]
    for batch in frame_reader.stream(path, chain, cutfinder.SIG_W, cutfinder.SIG_H, picked=True, timeout=timeout):
        count += len(batch)
        if count > limit:
            raise RuntimeError(f"the film holds more than the {limit} frames that may be held at once")
        found.append(batch.reshape(len(batch), cutfinder.FRAME_BYTES).copy())
    return numpy.concatenate(found) if found else numpy.zeros((0, cutfinder.FRAME_BYTES), dtype=numpy.uint8)


def onset_curve(path: Path, timeout: float = 120, skip: float = 0.0):
    """Loudness every 10 ms of 20 s of sound as a rising-edge curve: where sounds start. `skip` leaves out that
    many seconds from the start of the file first, which is how an offset between two videos is taken off."""
    numpy = _numpy()
    chain = "aresample=async=1:first_pts=0"
    if skip > 0:
        chain += f",atrim=start={skip:.6f},asetpts=PTS-STARTPTS"
    raw = tools.run_bytes([tools.need("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error", "-i", path, "-vn",
                           "-af", chain, "-t", str(SOUND_SECONDS), "-ac", "1",
                           "-ar", str(SOUND_RATE), "-f", "f32le", "-"], timeout=timeout)
    samples = numpy.frombuffer(raw, dtype="<f4")
    return onset_curve_of(samples)


def onset_curve_of(samples):
    numpy = _numpy()
    hops = len(samples) // SOUND_HOP
    if not hops:
        return numpy.zeros(0)
    blocks = numpy.asarray(samples[:hops * SOUND_HOP], dtype=numpy.float64).reshape(hops, SOUND_HOP)
    rms = numpy.sqrt((blocks ** 2).mean(axis=1))
    return numpy.maximum(0.0, rms - numpy.concatenate([rms[:1], rms[:-1]]))


def _pearson(a, b) -> float | None:
    numpy = _numpy()
    a, b = a - a.mean(), b - b.mean()
    spread = float(numpy.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / spread) if spread else None


def sound_offset_of(ref_curve, yours_curve, fps: float) -> dict:
    """How far the second video's sound sits from the reference's, in milliseconds (above zero: it is late), from
    where sounds start. A steady sound has too few starts to line up, and that is said, not failed."""
    best = (-2.0, 0)
    for lag in range(-SOUND_LAGS, SOUND_LAGS + 1):
        count = min(len(ref_curve), len(yours_curve)) - abs(lag)
        if count < SOUND_MIN_HOPS:
            continue
        i, j = max(0, -lag), max(0, lag)
        r = _pearson(ref_curve[i:i + count], yours_curve[j:j + count])
        r = -2.0 if r is None else r
        if r > best[0]:
            best = (r, lag)
    if best[0] <= SOUND_MIN_MATCH:
        return {"offset_ms": None, "match": round(max(best[0], -1.0), 2), "pass": True,
                "note": "too few distinct sounds to line the two up"}
    offset = best[1] * 10
    return {"offset_ms": offset, "match": round(best[0], 2), "pass": abs(offset) <= 1000 / fps}


def sound_offset(reference: Path, yours: Path, ref_audio: bool, yours_audio: bool, fps: float,
                 offset: float = 0.0) -> dict:
    """The sound check of two whole videos. `offset` is how late the second video is known to run (below zero:
    early). It is taken off before the two sounds are lined up, exactly as it is for the picture, so the answer
    is how far the sound sits from where the offset says it should, never the offset itself."""
    if not ref_audio or not yours_audio:
        return {"reference_has_sound": ref_audio, "yours_has_sound": yours_audio, "pass": ref_audio == yours_audio}
    ref_curve = onset_curve(reference, skip=max(0.0, -offset))
    yours_curve = onset_curve(yours, skip=max(0.0, offset))
    if offset and min(len(ref_curve), len(yours_curve)) < SOUND_MIN_HOPS + SOUND_LAGS:
        return {"offset_ms": None, "match": None, "pass": True, "after_offset_s": offset,
                "note": "too little sound is left after the offset to line the two up"}
    result = sound_offset_of(ref_curve, yours_curve, fps)
    if offset:
        result["after_offset_s"] = offset
    return result


def _picked(path: Path, filters: list[str], indexes: list[int], width: int, height: int, timeout: float):
    select = "+".join(f"eq(n\\,{i})" for i in indexes)
    return frame_reader.read(path, [*filters, f"select={select}", f"scale={width}:{height}:flags=bicubic"], width,
                             height, channels=3, picked=True, timeout=timeout)


def _outline(numpy, picture, box: list[int], thick: int = 3) -> None:
    x, y, w, h = box
    red = numpy.array([255, 40, 40], dtype=numpy.uint8)
    picture[y:y + thick, x:x + w] = red
    picture[max(y, y + h - thick):y + h, x:x + w] = red
    picture[y:y + h, x:x + thick] = red
    picture[y:y + h, max(x, x + w - thick):x + w] = red


def worst_moments(reference: Path, yours: Path, ref_filters: list[str], yours_filters: list[str], picks: list[int],
                  series: dict, ks: list[int], fps: float, width: int, height: int, out: Path | None, *,
                  offset: float = 0.0, timeout: float = 600) -> list[dict]:
    """The worst moments with the worst cell of each. With `out`, three pictures a moment are written there: the
    reference and the second video with the cell boxed in red, and the cell from both at full size side by side."""
    numpy = _numpy()
    cw, ch = cell_size(width, height)
    moments = []
    for i in picks:
        cells = series["cells"][i]
        cell = cells.index(min(cells))
        moments.append({"t": round(ks[i] / fps, 3), "yours_t": round(ks[i] / fps + offset, 3), "frame": ks[i],
                        "ssim": round(series["frame"][i], 4),
                        "cell": {"name": cell_name(cell), "roi": cell_roi(cell, width, height), "ssim": round(cells[cell], 3)}})
    if out is None or not picks:
        return moments
    try:
        full = [_picked(path, filters, picks, width, height, timeout)
                for path, filters in ((reference, ref_filters), (yours, yours_filters))]
    except RuntimeError:
        return moments
    sw = min(SHEET_W, width)
    sh = frame_reader.scaled_height(width, height, sw)
    step_x, step_y = max(1, round(width / sw)), max(1, round(height / sh))
    for number, moment in enumerate(moments):
        if number >= len(full[0]) or number >= len(full[1]):
            break
        x, y, w, h = moment["cell"]["roi"]
        tag = f"worst-{number + 1:02d}"
        pair = numpy.full((ch, 2 * cw + 4, 3), 255, dtype=numpy.uint8)
        pair[:, :cw] = full[0][number][y:y + h, x:x + w]
        pair[:, cw + 4:] = full[1][number][y:y + h, x:x + w]
        moment["cell"]["picture"] = frame_reader.write_png(out / f"{tag}-cell.png", pair).name
        for side, name in ((0, "reference"), (1, "yours")):
            picture = full[side][number].copy()
            _outline(numpy, picture, moment["cell"]["roi"], thick=max(3, 3 * step_x))
            small = picture[::step_y, ::step_x] if (step_x > 1 or step_y > 1) else picture
            moment[name] = frame_reader.write_png(out / f"{tag}-{name}.png", small).name
    return moments


def side_by_side(reference: Path, yours: Path, target: Path, width: int, height: int, *, offset: float = 0.0,
                 timeout: float = 1800) -> Path:
    """Both videos next to each other in one file, the reference on the left with its sound."""
    def skip(seconds: float) -> list[str]:
        return ["-ss", f"{seconds:.6f}"] if seconds > 0 else []

    graph = (f"[0:v]scale={width}:{height},setsar=1[a];[1:v]scale={width}:{height},setsar=1[b];"
             "[a][b]hstack=inputs=2,pad=ceil(iw/2)*2:ceil(ih/2)*2[v]")
    _run_ffmpeg([*skip(-offset), "-i", str(Path(reference).resolve()), *skip(offset), "-i", str(Path(yours).resolve()),
                 "-filter_complex", graph, "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-crf", "20",
                 "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", "-n", str(target)], cwd=target.parent, timeout=timeout)
    return target


def _picture_seconds(path: Path, info) -> tuple[float, int, bool]:
    """How long the picture runs, how many frames it holds and whether they are unevenly spaced."""
    times = cutfinder.frame_times(path)
    if times and info.fps > 0:
        return round(times[-1] + 1 / info.fps, 3), len(times), cutfinder.uneven(times)
    return round(info.duration_seconds, 3), max(0, round(info.duration_seconds * info.fps)), False


def compare(reference: Path, yours: Path, out: Path | None = None, *, offset: float = 0.0,
            start: float | None = None, end: float | None = None, width: int | None = None,
            thresholds: dict | None = None, worst: int = 4, sbs: bool = False, timeout: float = 3600) -> dict:
    """The whole comparison of `yours` against `reference`. With `out` (a folder that already exists) it also
    writes `ssim.log`, `frames.tsv`, the worst moments' pictures and, when `sbs` is asked for, `side-by-side.mp4`.
    Raises ValueError for a comparison that cannot be made as asked, RuntimeError when ffmpeg fails."""
    from video_compression.ffmpeg import probe_media

    from . import look

    numpy = _numpy()
    if numpy is None:
        raise RuntimeError("numpy is not installed")
    reference, yours = Path(reference).resolve(), Path(yours).resolve()
    ref, mine = probe_media(reference), probe_media(yours)
    if not ref.width or not ref.height or ref.fps <= 0:
        raise ValueError(f"{reference.name} has no picture to compare")
    if not mine.width or not mine.height or mine.fps <= 0:
        raise ValueError(f"{yours.name} has no picture to compare")
    warnings: list[str] = []
    unmeasured: list[str] = []
    fps = ref.fps
    rate = rate_text(fps)
    ref_seconds, ref_count, ref_uneven = _picture_seconds(reference, ref)
    yours_seconds, _, _ = _picture_seconds(yours, mine)
    if ref_uneven:
        ref_count = max(1, round(ref_seconds * fps))
        warnings.append(f"The reference's frames are unevenly spaced, so it was read at a steady {round(fps, 3)} "
                        "frames a second and frame numbers count those.")
    if abs(mine.fps - fps) > 0.01:
        warnings.append(f"The second video runs at {round(mine.fps, 3)} frames a second and the reference at "
                        f"{round(fps, 3)}, so the second video was read at the reference's rate.")
    whole = start is None and end is None
    k0 = 0 if start is None else max(0, math.ceil(start * fps - 1e-6))
    k1 = ref_count if end is None else min(ref_count, math.ceil(end * fps - 1e-6))
    if k1 <= k0:
        raise ValueError(f"the reference has {ref_count} frames ({ref_seconds} s): choose a start and an end inside it")
    asked = k1 - k0
    if offset:
        first, last = overlap_frames(ref_count, fps, offset, round(yours_seconds * fps))
        k0, k1 = max(k0, first), min(k1, last)
        if k1 <= k0:
            raise ValueError(f"an offset of {offset} s leaves no part of the reference inside the second video")
        if k1 - k0 < asked:
            warnings.append(f"With an offset of {offset} s, {asked - (k1 - k0)} of {asked} frames fall outside the "
                            "second video and were not compared.")
    ranged = not (k0 == 0 and k1 == ref_count)
    ref_filters = side_filters(rate, k0=k0 if ranged else None, k1=k1 if ranged else None, resample=ref_uneven)
    yours_filters = side_filters(rate, k0=k0 if ranged else None, k1=k1 if ranged else None, resample=True, offset=offset)
    w = ref.width if not width or width >= ref.width else max(64, width // 2 * 2)
    h = ref.height if w == ref.width else frame_reader.scaled_height(ref.width, ref.height, w)
    limits = {"mean": DEFAULT_MIN_MEAN, "p05": DEFAULT_MIN_P05, "cell": DEFAULT_MIN_CELL, **(thresholds or {})}

    series = ssim_series(reference, yours, ref_filters, yours_filters, w, h,
                         log=out / "ssim.log" if out else None, timeout=timeout)
    compared = len(series["frame"])
    if not compared:
        raise RuntimeError("ffmpeg compared no frames: check that both videos play and overlap in time")
    ks = list(range(k0, k0 + compared))
    if compared < k1 - k0:
        warnings.append(f"The second video ends early: {compared} of {k1 - k0} frames were compared.")
    worst_cell = [min(cells) for cells in series["cells"]]
    overall = scores(series["frame"], worst_cell)
    if out:
        rows = ["t\tframe\tssim\tworst_cell\tcell"]
        for i, value in enumerate(series["frame"]):
            cell = series["cells"][i].index(worst_cell[i])
            rows.append(f"{round(ks[i] / fps, 3)}\t{ks[i]}\t{round(value, 4)}\t{round(worst_cell[i], 4)}\t{cell_name(cell)}")
        (out / "frames.tsv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    # The lowest cell over the whole comparison, by its mean: where the two videos differ most of the time.
    cell_means = [sum(cells[c] for cells in series["cells"]) / compared for c in range(GRID * GRID)]
    lowest = cell_means.index(min(cell_means))
    worst_region = {"cell": cell_name(lowest), "roi": cell_roi(lowest, w, h), "mean": round(cell_means[lowest], 4),
                    "min": round(min(cells[lowest] for cells in series["cells"]), 4)}

    try:
        missing = missing_content(reference, yours, ref_filters, yours_filters, w, h, ks, fps, timeout=timeout)
    except RuntimeError:
        missing = None
        unmeasured.append("missing_content")
    if missing and not missing["pass"]:
        warnings.append(f"{round(missing['share'] * 100)}% of frames leave empty a part of the picture the reference "
                        "fills: " + ", ".join(f"{a} to {b} s" for a, b in missing["spans"]) + ".")
    picks = worst_indexes(worst_cell, ks, fps, worst)
    moments = worst_moments(reference, yours, ref_filters, yours_filters, picks, series, ks, fps, w, h, out,
                            offset=offset, timeout=timeout)

    cuts = None
    budget = cutfinder.frame_budget() // 2
    if compared > budget:
        unmeasured.append("cuts")
        warnings.append("The cuts were not compared: the two films are too long to hold in the memory free now.")
    else:
        try:
            cuts = cut_report(_signatures(reference, ref_filters, budget, timeout),
                              _signatures(yours, yours_filters, budget, timeout), k0, fps)
        except RuntimeError:
            unmeasured.append("cuts")

    duration = None
    sound = None
    if whole:
        lengths = {"reference": ref_seconds, "yours": yours_seconds, "difference": round(yours_seconds - ref_seconds, 3)}
        if offset:
            duration = {**lengths, "pass": None,
                        "note": "Not judged: an offset shifts the second video against the reference, so the whole lengths do not compare."}
        else:
            duration = {**lengths, "pass": abs(ref_seconds - yours_seconds) <= 1.5 / fps}
        try:
            sound = sound_offset(reference, yours, ref.has_audio, mine.has_audio, fps, offset=offset or 0.0)
        except RuntimeError:
            unmeasured.append("sound")

    grade = None
    try:
        looks = [look.shot_looks(path, [(0.0, info.duration_seconds)], duration=info.duration_seconds,
                                 width=info.width, height=info.height)[0]
                 for path, info in ((reference, ref), (yours, mine))]
        if looks[0] and looks[1]:
            comparison = look.compare_look(looks[0], looks[1])
            grade = {"reference": looks[0], "yours": looks[1], "comparison": comparison, "same": look.same_look(comparison)}
    except Exception:  # noqa: BLE001 - the grade is reported beside the score and never decides it
        grade = None
    if grade is None:
        unmeasured.append("grade")
    motion = None
    try:
        motion = look.compare_energy(look.energy_curve(reference, width=ref.width, height=ref.height),
                                     look.energy_curve(yours, width=mine.width, height=mine.height))
    except Exception:  # noqa: BLE001
        unmeasured.append("motion")

    made_sbs = None
    if sbs and out:
        try:
            made_sbs = side_by_side(reference, yours, out / "side-by-side.mp4", w, h, offset=offset, timeout=timeout).name
        except RuntimeError as exc:
            warnings.append(f"The side-by-side video was not made: {exc}.")

    complete = compared == k1 - k0
    checks = {
        "ssim": passes(overall, limits),
        "complete": complete,
        "missing_content": missing["pass"] if missing else None,
        "cuts": cuts["pass"] if cuts else None,
        "duration": duration["pass"] if duration else None,
        "sound": sound["pass"] if sound else None,
    }
    return {
        "format": MATCH_FORMAT,
        "pass": all(value is not False for value in checks.values()),
        "checks": checks,
        "reference": {"file": reference.name, "sha256": tools.sha256_file(reference), "width": ref.width,
                      "height": ref.height, "fps": round(fps, 3), "seconds": ref_seconds, "frames": ref_count,
                      "uneven_frames": ref_uneven},
        "yours": {"file": yours.name, "sha256": tools.sha256_file(yours), "width": mine.width, "height": mine.height,
                  "fps": round(mine.fps, 3), "seconds": yours_seconds},
        "compared_at": {"width": w, "height": h, "fps": round(fps, 3), "grid": f"{GRID}x{GRID}"},
        "window": [round(ks[0] / fps, 3), round((ks[-1] + 1) / fps, 3)],
        "offset_s": offset,
        "thresholds": limits,
        "ssim": overall,
        "worst_region": worst_region,
        "worst": moments,
        "missing_content": missing,
        "cuts": cuts,
        "duration": duration,
        "sound": sound,
        "grade": grade,
        "motion": motion,
        "files": {"log": "ssim.log" if out else None, "frames": "frames.tsv" if out else None, "side_by_side": made_sbs},
        "unmeasured": sorted(set(unmeasured)),
        "warnings": warnings,
    }


def _yes(value: bool | None) -> str:
    return "not measured" if value is None else "passes" if value else "fails"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def render_md(result: dict) -> str:
    """The comparison in plain words."""
    ref, mine, found, limits = result["reference"], result["yours"], result["ssim"], result["thresholds"]
    at = result["compared_at"]
    lines = [
        f"# Match: {mine['file']} against {ref['file']}",
        "",
        f"Verdict: the second video {'matches' if result['pass'] else 'does not match'} the reference by the marks below.",
        "",
        "Every frame of the second video was compared with the same frame of the reference, on this machine, by "
        "ffmpeg's SSIM measure. SSIM runs from 0 to 1, and 1 is the same picture. No model looked at a frame and "
        "nothing was uploaded.",
        "",
        "## The score",
        f"- Frames compared: {found['frames']}, from {result['window'][0]} s to {result['window'][1]} s of the "
        f"reference, at {at['width']} x {at['height']} pixels and {at['fps']} frames a second.",
        f"- Mean over the whole picture: {found['mean']} (the mark is {limits['mean']} or more).",
        f"- 5th percentile over the whole picture: {found['p05']} (the mark is {limits['p05']} or more). Nineteen "
        "frames in twenty score higher than this.",
        f"- Lowest frame: {found['min']}.",
        f"- Worst cell of a {at['grid']} grid, 5th percentile: {found['cell_p05']} (the mark is {limits['cell']} or "
        f"more). The single lowest cell on any frame scored {found['cell_min']}.",
        f"- The region that differs most over the whole comparison is cell {result['worst_region']['cell']} "
        f"(rows and columns count from the top left, so r0c0 is the top left cell): its mean is "
        f"{result['worst_region']['mean']} and its lowest frame {result['worst_region']['min']}.",
        f"- The score {_yes(result['checks']['ssim'])}.",
    ]
    if result["offset_s"]:
        lines.append(f"- The second video was taken to run {result['offset_s']} s behind the reference.")
    lines += ["", "## The worst moments"]
    if not result["worst"]:
        lines.append("None: no frame's worst cell scored under 0.98.")
    for moment in result["worst"]:
        cell = moment["cell"]
        pictures = ""
        if moment.get("reference"):
            pictures = f" Pictures: {moment['reference']}, {moment['yours']} and {cell.get('picture')}."
        lines.append(f"- At {moment['t']} s (frame {moment['frame']}): whole picture {moment['ssim']}, worst cell "
                     f"{cell['name']} at {cell['ssim']}.{pictures}")
    cuts = result["cuts"]
    lines += ["", "## Cuts"]
    if cuts is None:
        lines.append("The cuts were not compared.")
    else:
        lines.append(f"The reference has {_count(len(cuts['reference']), 'cut')} and the second video has "
                     f"{_count(len(cuts['yours']), 'cut')}. The two sets of cuts {'agree' if cuts['pass'] else 'differ'}.")
        if cuts["missing"]:
            lines.append("Cuts of the reference that the second video lacks, in seconds: "
                         + ", ".join(str(t) for t in cuts["missing"]) + ".")
        if cuts["extra"]:
            lines.append("Cuts only the second video has, in seconds: " + ", ".join(str(t) for t in cuts["extra"]) + ".")
        if cuts["not_cuts"]:
            lines.append("Sudden changes that are not cuts: " + ", ".join(
                f"{'light flash' if n['kind'] == 'flash' else 'fast move'} at {n['t']} s" for n in cuts["not_cuts"][:40]) + ".")
    duration = result["duration"]
    lines += ["", "## Length"]
    if duration is None:
        lines.append("The lengths were not compared, because only a part of the reference was asked for.")
    else:
        lines.append(f"The reference runs {duration['reference']} s and the second video {duration['yours']} s, a "
                     f"difference of {duration['difference']} s. The length {_yes(duration['pass'])}."
                     + (f" {duration['note']}" if duration.get("note") else ""))
    missing = result["missing_content"]
    lines += ["", "## Parts of the picture left empty"]
    if missing is None:
        lines.append("Not measured.")
    else:
        lines.append(f"On {round(missing['share'] * 100, 1)}% of the frames looked at, a part of the picture that holds "
                     f"shapes in the reference is flat in the second video (the mark is {MISSING_MAX_SHARE * 100:.0f}% or "
                     f"less). This {_yes(missing['pass'])}."
                     + (" Where, in seconds: " + ", ".join(f"{a} to {b}" for a, b in missing["spans"]) + "." if missing["spans"] else ""))
        if missing["texture"]["share"]:
            lines.append(f"On {round(missing['texture']['share'] * 100, 1)}% of frames only fine texture is missing, "
                         "which is reported and never fails the match.")
    sound = result["sound"]
    lines += ["", "## Sound"]
    if sound is None:
        lines.append("The sound was not compared.")
    elif "offset_ms" not in sound:
        lines.append(f"The reference {'has' if sound['reference_has_sound'] else 'has no'} sound and the second video "
                     f"{'has' if sound['yours_has_sound'] else 'has none'}. This {_yes(sound['pass'])}.")
    elif sound["offset_ms"] is None and sound.get("match") is None:
        lines.append(f"After the offset of {sound['after_offset_s']} s is taken off, too little sound is left to line "
                     "the two up, so their timing was not judged.")
    elif sound["offset_ms"] is None:
        lines.append("The two sounds have too few distinct starts in their first 20 seconds to line up, so their "
                     "timing was not judged.")
    else:
        after = (f" once the offset of {sound['after_offset_s']} s you gave is taken off"
                 if sound.get("after_offset_s") else "")
        lines.append(f"Over the first 20 seconds the second video's sound sits {sound['offset_ms']} ms from the "
                     f"reference's{after} (above zero is late). This {_yes(sound['pass'])}.")
    lines += ["", "## Grade and motion, reported and not judged"]
    grade = result["grade"]
    if grade:
        lines.append(f"Reference: brightness {grade['reference']['luma']}, contrast {grade['reference']['contrast']}, "
                     f"saturation {grade['reference']['saturation']}, warmth {grade['reference']['warmth']}. Second "
                     f"video: brightness {grade['yours']['luma']}, contrast {grade['yours']['contrast']}, saturation "
                     f"{grade['yours']['saturation']}, warmth {grade['yours']['warmth']}. "
                     f"The two grades {'are alike' if grade['same'] else 'differ'}.")
    else:
        lines.append("The grade was not measured.")
    motion = result["motion"]
    if motion:
        lines.append(f"Motion: the two films' movement over time correlates at {motion['r']} (1 is the same), and the "
                     f"second video moves {motion['mean_ratio']} times as much as the reference on average.")
    else:
        lines.append("The motion was not measured.")
    if result["warnings"]:
        lines += ["", "## Notes", *(f"- {warning}" for warning in result["warnings"])]
    lines += ["", "The marks are the ones HyperFrames ships, which its authors call provisional. They have not been "
              "set on this project's own cuts.", ""]
    return "\n".join(lines)


def match(reference: Path, yours: Path, out: Path, **options) -> tuple[Path, dict]:
    """`compare` written into its own new folder under `out`: match.json, match.md, ssim.log, frames.tsv and the
    worst moments' pictures. It writes nowhere else and never over an earlier folder."""
    from ..timeline.build import _free_folder

    reference, yours = Path(reference).resolve(), Path(yours).resolve()
    for path in (reference, yours):
        if not path.is_file():
            raise ValueError(f"{path} is not a file")

    def stem(path: Path) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "-", path.stem).strip("-")[:40] or "video"

    folder = _free_folder(Path(out) / f"{stem(yours)}_against_{stem(reference)}")
    folder.mkdir(parents=True)
    try:
        result = compare(reference, yours, folder, **options)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)  # the folder is new and ours: a failed comparison leaves nothing
        raise
    (folder / "match.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (folder / "match.md").write_text(render_md(result), encoding="utf-8")
    return folder, result
