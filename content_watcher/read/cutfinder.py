"""Cuts from the change between consecutive frames, with flashes and fast moves told apart from new shots.

Ported to Python from HyperFrames (https://github.com/heygen-com/hyperframes), file
`packages/cli/src/measure/cuts.ts` at commit 199c12c.

Copyright 2026 HeyGen, Inc. Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations under
the License. A copy of the License is in this repository at `LICENSES/Apache-2.0.txt`, and this
file is listed in `THIRD_PARTY_NOTICES.md`.

Changes from the original: rewritten in Python on numpy arrays, the frame reader caps how many frames it keeps, and
`frame_cuts` returns one dictionary in this repository's style. The thresholds and the order of the tests are the
original's.

How it works: every frame is shrunk to 64 x 36 grey pixels, and the mean change from the frame before is compared
with the change in the twelve frames either side. A change that towers over its neighbours is a cut. A smaller
change that stands quite alone is a soft cut, which is how a punch-in at the same camera angle reads. A change the
picture comes back from within three frames is a flash, and a change inside a run of moving frames that a zoom or a
shift explains is a fast move; neither starts a new shot.
"""

from __future__ import annotations

import math
from pathlib import Path

from .. import tools

SIG_W = 64
SIG_H = 36
CUT_LEVEL = 12
CUT_RATIO = 4
SOFT_LEVEL = 10
SOFT_RATIO = 8
SOFT_ALONE = 4
CONFIRM_LEVEL = 6
CONFIRM_SHARE = 0.5
NEIGHBOURS = 12
HELD_CHANGE = 0.5
MIN_MOVING_BURSTS = 4
HELD_SHARE = 0.6
HELD_RATIO = 3
MAX_CUT_FRAMES = 3
FLASH_FRAMES = 4
RETURNED = 0.4
SAME_TONES = 0.8
IN_MOTION = 0.3  # a neighbour that changes this share of the peak: the picture was already moving
EXIT_LOOKBACK = 5
EXIT_PIXEL_CHANGE = 16
EXIT_EDGE_MARGIN = 1
EXIT_SIDE_TOLERANCE = 2
# The most frames ever held at once: two hours at 30 frames a second, one hour at 60. Each frame is held once, as
# 2,304 grey levels, so this many take 498 MB. A longer film is read at a lower frame rate, and so is any film on a
# machine without that much memory to spare (`frame_budget`).
MAX_FRAMES = 216_000
FRAME_BYTES = SIG_W * SIG_H
MEMORY_SHARE = 0.25  # the share of the memory free right now that the held frames may take
MIN_RATE = 1.0  # frames a second: a film that cannot be held even this thinly is left to the scene score
OVERRUN = 1.25  # a file that decodes this many times the frames its length and rate promise is not held at all


def _numpy():
    try:
        import numpy  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    return numpy


def _round_half_up(numpy, values):
    """JavaScript's Math.round: halves go up, where numpy's rint goes to the even number."""
    return numpy.floor(values + 0.5)


def as_frames(frames):
    """Any list of 64 x 36 grey frames (flat or two-dimensional) as one frames x pixels uint8 array."""
    numpy = _numpy()
    array = numpy.asarray(frames, dtype=numpy.uint8)
    return array.reshape(len(array), -1) if len(array) else array.reshape(0, SIG_W * SIG_H)


def mean_abs_diff(a, b) -> float:
    numpy = _numpy()
    return float(numpy.abs(a.astype(numpy.int16) - b.astype(numpy.int16)).mean()) if a.size else 0.0


def frame_changes(frames) -> list[float]:
    """Each frame's mean change in grey levels from the frame before; the first frame's is 0."""
    numpy = _numpy()
    frames = as_frames(frames)
    out = [0.0] * min(len(frames), 1)
    for begin in range(1, len(frames), 512):  # a block at a time, so a long film is never copied whole
        block = frames[begin - 1:begin + 512].astype(numpy.int16)
        out += [float(d) for d in numpy.abs(block[1:] - block[:-1]).mean(axis=1)]
    return out


def _median(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[len(ordered) // 2] if ordered else 0.0


def _neighbours(diffs: list[float], i: int, end: int | None = None) -> list[float]:
    end = i + 1 if end is None else end
    return diffs[max(1, i - NEIGHBOURS):i] + diffs[end:end + NEIGHBOURS]


def _moving(around: list[float]) -> list[float]:
    return [d for d in around if d >= HELD_CHANGE]


def _is_held(around: list[float]) -> bool:
    """Animation on twos: the picture moves and holds in turn, so the median reads as no motion at all."""
    bursts = sum(1 for k, d in enumerate(around) if d >= HELD_CHANGE and (around[k - 1] if k else 0.0) < HELD_CHANGE)
    return bursts >= MIN_MOVING_BURSTS and len(_moving(around)) <= HELD_SHARE * len(around)


def _typical(around: list[float]) -> float:
    return max(1.0, _median(_moving(around) if _is_held(around) else around))


def cuts_in(diffs: list[float]) -> list[dict]:
    """Runs of frames whose change reads as a cut: `frame`, `frames` (its length), `change`, and `soft` when it
    passed only the stands-alone test."""
    hits: list[tuple[int, float, bool]] = []
    for i, d in enumerate(diffs):
        if i == 0 or d < SOFT_LEVEL:
            continue
        around = _neighbours(diffs, i)
        ratio = HELD_RATIO if _is_held(around) else CUT_RATIO
        if d >= CUT_LEVEL and d >= ratio * _typical(around):
            hits.append((i, d, False))
            continue
        alone = d >= SOFT_ALONE * max([0.0, *around])
        if d >= SOFT_RATIO * max(1.0, _median(around)) and alone:
            hits.append((i, d, True))
    out: list[dict] = []
    for frame, change, soft in hits:
        last = out[-1] if out else None
        if last is not None and frame == last["frame"] + last["frames"]:
            last["frames"] += 1
            last["change"] = max(last["change"], change)
            if not soft:
                last.pop("soft", None)
        else:
            out.append({"frame": frame, "frames": 1, "change": change, **({"soft": True} if soft else {})})
    return out


def _shared_tones(numpy, a, b) -> float:
    """The share of pixels two pictures have in common by tone, wherever they sit in the frame."""
    before = numpy.bincount(a >> 4, minlength=16) / a.size
    after = numpy.bincount(b >> 4, minlength=16) / b.size
    return float(numpy.minimum(before, after).sum())


def _moved_change(numpy, before, after) -> float:
    """How far `after` stays from `before` zoomed (0.8 to 1.25 times) and shifted, at the closest of a small search."""
    picture = before.reshape(SIG_H, SIG_W)
    target = after.reshape(SIG_H, SIG_W).astype(numpy.int16)
    least = mean_abs_diff(before, after)
    cx, cy = (SIG_W - 1) / 2, (SIG_H - 1) / 2
    xs, ys = numpy.arange(SIG_W), numpy.arange(SIG_H)
    scale = 0.8
    while scale <= 1.25:
        columns = [numpy.clip(_round_half_up(numpy, (xs - cx - dx) / scale + cx), 0, SIG_W - 1).astype(int)
                   for dx in range(-6, 7)]
        for dy in range(-4, 5):
            rows = numpy.clip(_round_half_up(numpy, (ys - cy - dy) / scale + cy), 0, SIG_H - 1).astype(int)
            band = picture[rows]
            for column in columns:
                error = float(numpy.abs(band[:, column].astype(numpy.int16) - target).mean())
                if error < least:
                    least = error
        scale += 0.025
    return least


def _is_move(numpy, frames, diffs: list[float], cut: dict, end: int) -> bool:
    """A camera move peaking past a cut's level: the frames on both sides move too, and the frame before, zoomed or
    shifted, nearly gives the one after. A punch-in also zooms, but out of or into a still picture."""
    before = diffs[cut["frame"] - 1] if cut["frame"] - 1 < len(diffs) else 0.0
    after = diffs[end] if end < len(diffs) else 0.0
    if min(before, after) < IN_MOTION * cut["change"]:
        return False
    return _moved_change(numpy, frames[cut["frame"] - 1], frames[end - 1]) < RETURNED * cut["change"]


def _changed_margins(numpy, frame, settled) -> list[int] | None:
    """Margins (top, right, bottom, left) around the pixels that differ from the settled picture."""
    changed = numpy.abs(frame.astype(numpy.int16) - settled.astype(numpy.int16)).reshape(SIG_H, SIG_W) >= EXIT_PIXEL_CHANGE
    rows = numpy.flatnonzero(changed.any(axis=1))
    if not len(rows):
        return None
    columns = numpy.flatnonzero(changed.any(axis=0))
    return [int(rows[0]), SIG_W - 1 - int(columns[-1]), SIG_H - 1 - int(rows[-1]), int(columns[0])]


def _is_edge_exit(numpy, frames, diffs: list[float], cut: dict) -> bool:
    """Something leaving the picture through one edge: its changed region reaches that edge and shrinks."""
    end = cut["frame"] + cut["frames"]
    if cut["frame"] < EXIT_LOOKBACK or end + 1 >= len(frames):
        return False
    if (diffs[end + 2] if end + 2 < len(diffs) else math.inf) > HELD_CHANGE:
        return False
    settled = frames[end + 1]
    approach = _changed_margins(numpy, frames[cut["frame"] - EXIT_LOOKBACK], settled)
    before = _changed_margins(numpy, frames[cut["frame"] - 1], settled)
    first = _changed_margins(numpy, frames[cut["frame"]], settled)
    following = _changed_margins(numpy, frames[cut["frame"] + 1], settled)
    if approach is None or before is None or first is None or following is None:
        return False
    for edge in range(4):
        opposite = (edge + 2) % 4
        clipped = (approach[edge] > EXIT_EDGE_MARGIN and before[edge] <= EXIT_EDGE_MARGIN
                   and first[edge] <= EXIT_EDGE_MARGIN and following[edge] <= EXIT_EDGE_MARGIN)
        receding = approach[opposite] < before[opposite] < first[opposite] < following[opposite]
        stable = all(
            before[side] > EXIT_EDGE_MARGIN
            and all(abs(region[side] - before[side]) <= EXIT_SIDE_TOLERANCE for region in (approach, first, following))
            for side in ((edge + 1) % 4, (edge + 3) % 4)
        )
        if clipped and receding and stable:
            return True
    return False


def _cut_kind(numpy, frames, diffs: list[float], cut: dict) -> str | None:
    end = cut["frame"] + cut["frames"]
    count = len(frames)
    if cut["frames"] > MAX_CUT_FRAMES:
        before = frames[cut["frame"] - 1]
        keeps_tones = all(_shared_tones(numpy, before, frame) >= SAME_TONES for frame in frames[cut["frame"]:end + 1])
        return "fast" if _is_held(_neighbours(diffs, cut["frame"], end)) or keeps_tones else None

    def back(a: int, b: int) -> bool:
        if not (0 <= a < count and 0 <= b < count):
            return False
        return mean_abs_diff(frames[a], frames[b]) < RETURNED * cut["change"]

    if any(back(cut["frame"] - 1, end - 1 + k) or back(cut["frame"] - k, end) for k in range(1, FLASH_FRAMES + 1)):
        return "flash"
    return "fast" if _is_move(numpy, frames, diffs, cut, end) else None


def classified_cuts(frames) -> list[dict]:
    """Every change that reads as a cut, each marked `kind` `flash` or `fast` when it is not a new shot."""
    numpy = _numpy()
    frames = as_frames(frames)
    diffs = frame_changes(frames)
    classified: list[dict] = []
    for cut in cuts_in(diffs):
        kind = _cut_kind(numpy, frames, diffs, cut)
        if kind:
            classified.append({**cut, "kind": kind})
        elif _is_edge_exit(numpy, frames, diffs, cut):
            previous = classified[-1] if classified else None
            if previous and previous.get("kind") == "fast" and previous["frame"] + previous["frames"] >= cut["frame"] - 1:
                previous["frames"] = cut["frame"] + cut["frames"] - previous["frame"]
                previous["change"] = max(previous["change"], cut["change"])
                if not cut.get("soft"):
                    previous.pop("soft", None)
            else:
                classified.append({**cut, "kind": "fast"})
        else:
            classified.append(cut)
    return classified


def find_cuts(frames) -> list[dict]:
    """The frames where a new shot starts, each with its change and its length in frames."""
    return [cut for cut in classified_cuts(frames) if not cut.get("kind")]


def confirms_cut(diffs: list[float], cut: dict) -> bool:
    """Whether these changes show a clear change within a frame of the cut, though maybe under a cut's own
    thresholds: a soft cut found on the other side of a comparison counts as matched by it."""
    for i in (cut["frame"] - 1, cut["frame"], cut["frame"] + 1):
        if i < 1 or i >= len(diffs):
            continue
        d = diffs[i]
        if d >= max(CONFIRM_LEVEL, CONFIRM_SHARE * cut["change"]) and d >= CUT_RATIO * _typical(_neighbours(diffs, i)):
            return True
    return False


def free_memory() -> int | None:
    """The bytes of memory free right now, or None where the system does not say (Windows, macOS)."""
    import os

    try:
        return int(os.sysconf("SC_AVPHYS_PAGES")) * int(os.sysconf("SC_PAGE_SIZE"))
    except (AttributeError, OSError, ValueError):
        return None


def frame_budget() -> int:
    """How many frames may be held at once on this machine right now: `MAX_FRAMES`, or fewer when a quarter of the
    free memory holds fewer. The worker shares 8 GB with Whisper, so a long film there is read at a lower frame
    rate before it can be killed for memory."""
    free = free_memory()
    if free is None:
        return MAX_FRAMES
    return max(1, min(MAX_FRAMES, int(free * MEMORY_SHARE) // FRAME_BYTES))


def signatures(path: Path, *, fps: float | None = None, timeout: float = 900, expected: int | None = None,
               limit: int | None = None):
    """Every frame of a video (or `fps` frames a second) as 64 x 36 grey levels: a frames x 2304 uint8 array.

    The frames are read from ffmpeg a batch at a time straight into one array, so the film is held once and never
    twice. `expected` is how many frames the caller thinks there are, which sizes that array to begin with.
    `limit` is the most frames to hold: a file that yields more raises RuntimeError and holds nothing."""
    numpy = _numpy()
    if numpy is None:
        return None
    from . import frames as frame_reader

    chain = ([f"fps={fps}"] if fps else []) + [f"scale={SIG_W}:{SIG_H}:flags=area"]
    # Without a frame rate asked for, each frame the file holds comes out once (`picked`): ffmpeg would otherwise
    # repeat frames to even out a film whose frames are unevenly spaced, and the copies would read as a held picture.
    room = max(256, int((expected or 0) * 1.02) + 64)
    if limit is not None:
        room = min(room, limit)
    store = numpy.empty((room, FRAME_BYTES), dtype=numpy.uint8)  # untouched rows cost no memory until written
    count = 0
    for batch in frame_reader.stream(path, chain, SIG_W, SIG_H, timeout=timeout, picked=not fps):
        if limit is not None and count + len(batch) > limit:
            raise RuntimeError(f"the file holds more than the {limit} frames that may be held at once")
        if count + len(batch) > len(store):
            room = max(count + len(batch), len(store) * 2)
            grown = numpy.empty((min(room, limit) if limit is not None else room, FRAME_BYTES), dtype=numpy.uint8)
            grown[:count] = store[:count]
            store = grown
        store[count:count + len(batch)] = batch.reshape(len(batch), FRAME_BYTES)
        count += len(batch)
    return store[:count]


def frame_times(path: Path, timeout: float = 120) -> list[float] | None:
    """When each frame of the first video stream is shown, in seconds from the start of the file, read from the
    file's own timestamps without decoding a picture. None when they cannot be read. With these a cut in a film
    whose frames are unevenly spaced (most phone and screen recordings) is timed where it really is."""
    ffprobe = tools.which("ffprobe")
    if not ffprobe:
        return None
    # One short line a packet (`packet,0.033367`), not JSON: a two-hour film has 216,000 of them.
    ran = tools.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                     "packet=pts_time:format=start_time", "-of", "csv=p=1", path], timeout=timeout)
    if ran.returncode != 0:
        return None
    begins = 0.0
    times: list[float] = []
    try:
        for line in (ran.stdout or "").splitlines():
            kind, _, value = line.strip().partition(",")
            value = value.split(",")[0]
            if kind == "packet":
                times.append(float(value))
            elif kind == "format" and value not in ("", "N/A"):
                begins = float(value)
    except ValueError:
        return None
    times.sort()
    return [max(0.0, t - begins) for t in times] or None


def uneven(times: list[float] | None) -> bool:
    """Whether a film's frames are unevenly spaced: some gap between frames is over half as long again as the usual."""
    if not times or len(times) < 3:
        return False
    gaps = sorted(b - a for a, b in zip(times, times[1:]))
    usual = gaps[len(gaps) // 2]
    return usual > 0 and gaps[-1] > 1.5 * usual


def frame_cuts(path: Path, *, duration: float, fps: float, margin: float = 0.1, min_gap: float = 0.05,
               timeout: float = 900) -> dict | None:
    """The cuts of a whole video by frame, the changes that are not cuts, and the shots between the cuts, each
    naming the earlier shot whose camera setup it returns to. None when numpy is missing, when no frame decodes,
    or when the film cannot be held in the memory free at even one frame a second.

    A cut within `margin` seconds of either end of the film, or within `min_gap` seconds of the cut before it, is
    left out, as the reading has always done, so the shots here are the shots the reading lists."""
    from . import setups

    numpy = _numpy()
    if numpy is None or duration <= 0 or fps <= 0:
        return None
    budget = frame_budget()
    wanted = fps if duration * fps <= budget else budget / duration
    if wanted < min(fps, MIN_RATE):
        return None  # too long, or too little memory free, to hold even a frame a second: the scene score answers
    frames = signatures(path, fps=None if wanted == fps else round(wanted, 3), timeout=timeout,
                        expected=math.ceil(duration * wanted), limit=math.ceil(budget * OVERRUN))
    if frames is None or len(frames) < 2:
        return None
    # Each frame is timed by the file's own timestamp when there is one a frame. Failing that, by its number over
    # the frame rate; and when the film decodes a different number of frames than rate x length (an uneven frame
    # rate), by the share of the film it sits at.
    rate = wanted
    times = frame_times(path) if wanted == fps else None
    if times is not None and len(times) != len(frames):
        times = None
    if times is not None and len(times) > 1 and times[-1] > times[0]:
        rate = (len(times) - 1) / (times[-1] - times[0])
    elif abs(len(frames) / duration - wanted) > 0.02 * wanted:
        rate = len(frames) / duration

    def at(frame: int) -> float:
        return round(times[frame], 3) if times is not None else round(frame / rate, 3)

    classified = classified_cuts(frames)
    found: list[dict] = []
    for cut in classified:
        if cut.get("kind") or not margin < at(cut["frame"]) < duration - margin:
            continue
        if found and at(cut["frame"]) - at(found[-1]["frame"]) <= min_gap:
            continue
        found.append(cut)
    continues = setups.continued_shots(frames, found)
    cuts = [{"t": at(cut["frame"]), "frame": cut["frame"],
             **({"frames": cut["frames"]} if cut["frames"] > 1 else {}),
             "change": round(cut["change"], 1), **({"soft": True} if cut.get("soft") else {})} for cut in found]
    not_cuts = [{"t": at(cut["frame"]), "frame": cut["frame"], "frames": cut["frames"], "kind": cut["kind"],
                 "change": round(cut["change"], 1)} for cut in classified if cut.get("kind")]
    edges = [0.0, *(cut["t"] for cut in cuts), round(duration, 3)]
    shots = []
    for index in range(len(edges) - 1):
        shot = {"start": edges[index], "end": edges[index + 1], "seconds": round(edges[index + 1] - edges[index], 2)}
        if continues[index] is not None:
            shot["continues"] = continues[index]
        shots.append(shot)
    return {
        "method": "frame_difference",
        "fps": round(rate, 3),
        "frames": int(len(frames)),
        "every_frame": wanted == fps,
        "timed_by": "timestamps" if times is not None else "frame_rate",
        "uneven_frames": uneven(times),
        "cuts": cuts,
        "not_cuts": not_cuts,
        "shots": shots,
    }
