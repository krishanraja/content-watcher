"""The event map of a video: what appears, changes, flashes and holds in each part of the frame, and when.

Ported to Python from HyperFrames (https://github.com/heygen-com/hyperframes), files
`packages/cli/src/measure/events.ts` and the map part of `packages/cli/src/commands/measure/events.ts`, at commit
199c12c.

Copyright 2026 HeyGen, Inc. Licensed under the Apache License, Version 2.0 (the "License"); you may not use this
file except in compliance with the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations under
the License.

Changes from the original: rewritten in Python on numpy; the frames are decoded in grey only, and the colour
frames a strip picture shows are fetched afterwards; the cuts that confirm a whole-frame change are read from real
64 x 36 frames (`cutfinder.py`), where the original hands its 160-pixel frames to code written for 64 x 36 ones;
a long film is read a stretch at a time (`event_map`). The thresholds are the original's.

How it works: the frame is read 160 pixels wide in grey and split into a grid of cells (four by four unless asked
otherwise). Each cell's change from frame to frame gives runs of activity. A run that joins two looks that each
last is an `appear` or a `disappear`; one that lights up for a frame or two and returns is a `flash`; other
activity is a `change`. Most cells changing at once on one frame is a `cut`. A stretch of 0.3 s or more with
nothing moving is a `hold`. The map adds the sound's onsets and beats and groups the events into the windows worth
looking at frame by frame.
"""

from __future__ import annotations

import math
from pathlib import Path

from . import cutfinder
from . import frames as frame_reader

EVENT_W = 160  # the width motion is read at, so the still threshold carries over
CUT_SHARE = 0.7
CUT_GRID = 4
HOLD_S = 0.3
STEP_MAX_S = 0.5
FLASH_FRAMES = 2
STRIP_MAX = 24
STRIP_W = 1200
# Events closer than this share one window to look at, up to WINDOW_MAX_S: a talking head changes somewhere all
# the time, and one 20 s window shows nothing frame by frame.
WINDOW_GAP_S = 0.25
WINDOW_MAX_S = 1.5
EVENT_TYPES = ("cut", "flash", "appear", "disappear", "change", "hold")
STRETCH_S = 40.0  # a long film is read this many seconds at a time
LEAD_S = 1.0  # each stretch after the first is decoded from this much early, so its first events have a before
TAIL_S = 0.5  # and an event in the last half second of a stretch is left to the next one, which sees its after
MAP_MAX_S = 1200.0  # the longest film the timeline maps whole: twenty minutes


def _numpy():
    return frame_reader._numpy()


def _js_round(value: float) -> int:
    return math.floor(value + 0.5)


def grid_cells(cols: int, rows: int, width: int, height: int) -> list[dict]:
    """The cells of a grid, named r<row>c<column>; `rect` is x0, y0, x1, y1 in working pixels, end exclusive."""
    return [{"name": f"r{r}c{c}", "rect": [c * width // cols, r * height // rows, (c + 1) * width // cols,
                                           (r + 1) * height // rows]}
            for r in range(rows) for c in range(cols)]


def _diff(numpy, a, b, rect) -> float:
    """Mean absolute difference of two frames inside `rect`."""
    x0, y0, x1, y1 = rect
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return float(numpy.abs(a[y0:y1, x0:x1].astype(numpy.int16) - b[y0:y1, x0:x1].astype(numpy.int16)).mean())


def _level(numpy, frame, rect) -> tuple[float, float]:
    """Mean and standard deviation of grey inside `rect`."""
    x0, y0, x1, y1 = rect
    region = frame[y0:y1, x0:x1].astype(numpy.float64)
    return (float(region.mean()), float(region.std())) if region.size else (0.0, 0.0)


def _deltas(numpy, grey):
    """Every pixel's change from the frame before, for the whole run: frames x height x width, the first all 0.
    Built a block at a time, so the run is held twice over and no more."""
    delta = numpy.zeros(grey.shape, dtype=numpy.uint8)
    for begin in range(1, len(grey), 256):
        block = grey[begin - 1:begin + 256].astype(numpy.int16)
        delta[begin:begin + len(block) - 1] = numpy.abs(block[1:] - block[:-1])
    return delta


def _changes(numpy, delta, rect) -> list[float]:
    """Each frame's mean change from the one before inside `rect` (frame 0: 0), from `_deltas`."""
    x0, y0, x1, y1 = rect
    if x1 <= x0 or y1 <= y0:
        return [0.0] * len(delta)
    return [float(v) for v in delta[:, y0:y1, x0:x1].mean(axis=(1, 2))]


def _bursts(d: list[float]) -> list[list[int]]:
    """Runs of frames changing by over twice the series' 25th percentile and 2 grey levels; one quiet frame bridged."""
    ordered = sorted(d[1:])
    active = max(2.0, 2 * (ordered[len(ordered) // 4] if ordered else 0.0))
    out: list[list[int]] = []
    for i in range(1, len(d)):
        if d[i] <= active:
            continue
        if out and i - out[-1][1] <= 2:
            out[-1][1] = i
        else:
            out.append([i, i])
    return out


def _stills(d: list[float], fps: float) -> list[tuple[int, int]]:
    """Still runs of 0.3 s or more: the first frame of the held picture, and how many frames it holds."""
    ordered = sorted(d[1:])
    floor = min(1.5, max(0.5, 2 * (ordered[len(ordered) // 10] if ordered else 0.0)))
    out, run = [], 0
    for i in range(1, len(d) + 1):
        if i < len(d) and d[i] <= floor:
            run += 1
        else:
            if run + 1 >= HOLD_S * fps:
                out.append((i - run - 1, run + 1))
            run = 0
    return out


def _groups(items: list, near) -> list[list]:
    """Joins items whose `near(a, b)` holds, through any chain of them."""
    root = list(range(len(items)))

    def find(i: int) -> int:
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if near(items[i], items[j]):
                root[find(i)] = find(j)
    out: dict[int, list] = {}
    for i, item in enumerate(items):
        out.setdefault(find(i), []).append(item)
    return list(out.values())


def _cut_frames(numpy, grey, delta, cut_cells: list[dict], thr: float):
    """Frames where 70% of the cells change by `thr` or more at once. Two such frames a frame or two apart whose
    second returns to the picture before the first are a flash, not two cuts."""
    d = [_changes(numpy, delta, cell["rect"]) for cell in cut_cells]
    whole = [0, 0, grey.shape[2], grey.shape[1]]
    hits = [i for i in range(1, len(grey)) if sum(1 for series in d if series[i] >= thr) >= CUT_SHARE * len(cut_cells)]
    cuts: list[list[int]] = []
    flashes: list[list[int]] = []
    k = 0
    while k < len(hits):
        i = hits[k]
        j = hits[k + 1] if k + 1 < len(hits) else None
        if j is not None and j - i <= FLASH_FRAMES and _diff(numpy, grey[j], grey[i - 1], whole) < thr:
            flashes.append([i, j - 1])
            k += 1
        elif cuts and i == cuts[-1][1] + 1:
            cuts[-1][1] = i  # a whip or a short dissolve: one cut over several frames
        else:
            cuts.append([i, i])
        k += 1
    return cuts, flashes, d


def _bursting(numpy, grey, delta, regions: list[dict], skip, thr: float, fps: float):
    """Each region's bursts outside the cuts and flashes, split into steps, local flashes and other motion."""
    settle = _js_round(HOLD_S * fps)
    steps, flashes, moves = [], [], []
    count = len(grey)
    for ci, cell in enumerate(regions):
        rect = cell["rect"]
        d = _changes(numpy, delta, rect)
        for a, b in _bursts(d):
            if skip(a, b):
                continue
            burst = {"ci": ci, "cell": cell, "a": a, "b": b, "net": _diff(numpy, grey[b], grey[a - 1], rect),
                     "peak": max(d[a:b + 1])}
            # a flash lights up for a frame or two and the region returns to how it was
            if (b - a + 1 <= FLASH_FRAMES and burst["peak"] >= 2 * thr and b + 1 < count
                    and _diff(numpy, grey[b + 1], grey[a - 1], rect) < thr):
                flashes.append(burst)
                continue
            # a step joins two looks that each last: the region moves under a third as much in the 0.3 s either side
            was = _diff(numpy, grey[a - 1], grey[max(0, a - 1 - settle)], rect)
            now = _diff(numpy, grey[b], grey[min(count - 1, b + settle)], rect)
            step = burst["net"] >= thr and b - a + 1 <= STEP_MAX_S * fps and max(was, now) <= burst["net"] / 3
            (steps if step else moves).append(burst)
    return steps, flashes, moves


def detect(grey, *, fps: float, first_frame: int = 0, grid: tuple[int, int] | None = (CUT_GRID, CUT_GRID),
           roi: list[int] | None = None, whole=None, real_cuts: set[int] | None = None, thr: float = 5.0) -> dict:
    """Every cut, flash, appear, disappear, change and hold in a run of grey frames.

    `grey` is frames x height x width, 160 wide, of the region measured. `grid` is (columns, rows), or None to
    measure the region as one piece. `roi` is that region in the film's own pixels (x, y, width, height), used to
    report where an event is. `whole` is the whole frame in grey when the region is only part of it. `real_cuts`
    is the set of frames the 64 x 36 cut finder calls a cut; without it a whole-frame change must stand alone in
    time to count. Returns `events`, and `shown`: the events a strip picture should show, each with the frames
    either side of it and its box."""
    numpy = _numpy()
    grey = numpy.asarray(grey)
    count = len(grey)
    if count < 3:
        return {"fps": fps, "frames": count, "events": [], "shown": []}
    height, width = grey.shape[1], grey.shape[2]
    delta = _deltas(numpy, grey)
    whole_delta = delta if whole is None else _deltas(numpy, numpy.asarray(whole))
    whole = grey if whole is None else numpy.asarray(whole)
    whole_h = whole.shape[1]
    roi = roi or [0, 0, width, height]

    def at(i: int) -> dict:
        return {"frame": first_frame + i, "t": round((first_frame + i) / fps, 3)}

    # Cuts are read on the whole frame: the grid's own cells, or with one region a 4 x 4 grid of the whole frame.
    cols, rows = grid or (CUT_GRID, CUT_GRID)
    cut_cells = grid_cells(cols, rows, EVENT_W, whole_h)
    cuts, cut_flashes, cut_d = _cut_frames(numpy, whole, whole_delta, cut_cells, thr)
    # A fast handheld move or whip changes most cells on frame after frame: motion, not a run of cuts. A cut is one
    # the frame-difference finder also finds, or a change that stands alone in time.
    real = real_cuts or set()

    def alone(span: list[int]) -> bool:
        i, j = span
        return j == i and all((a == i and b == j) or b < i - 3 or a > j + 3 for a, b in cuts)

    cuts = [span for span in cuts if span[0] in real or alone(span)]
    regions = grid_cells(grid[0], grid[1], width, height) if grid else [{"name": "roi", "rect": [0, 0, width, height]}]

    def covered(a: int, b: int) -> bool:
        return any(x <= b and a <= y for x, y in [*cuts, *cut_flashes])

    steps, flashes, moves = _bursting(numpy, grey, delta, regions, covered, thr, fps)
    columns = grid[0] if grid else 1

    def touching(s: dict, o: dict) -> bool:
        return abs(s["ci"] // columns - o["ci"] // columns) <= 1 and abs(s["ci"] % columns - o["ci"] % columns) <= 1

    def overlap(s: dict, o: dict) -> bool:
        return s["a"] <= o["b"] + 2 and o["a"] <= s["b"] + 2

    kx, ky = roi[2] / width, roi[3] / height

    def event(group: list[dict], kind: str, size: float) -> dict:
        a, b = min(s["a"] for s in group), max(s["b"] for s in group)
        rect = [min(s["cell"]["rect"][0] for s in group), min(s["cell"]["rect"][1] for s in group),
                max(s["cell"]["rect"][2] for s in group), max(s["cell"]["rect"][3] for s in group)]
        where = {}
        if grid:
            where = {"cells": sorted({s["cell"]["name"] for s in group}),
                     "roi": [_js_round(rect[0] * kx + roi[0]), _js_round(rect[1] * ky + roi[1]),
                             _js_round((rect[2] - rect[0]) * kx), _js_round((rect[3] - rect[1]) * ky)]}
        return {"type": kind, **at(a), "frames": b - a + 1, **where, "magnitude": round(size, 1),
                "before": a - 1, "after": b, "rect": rect if grid else None}

    step_events = []
    for group in _groups(steps, lambda s, o: overlap(s, o) and touching(s, o)):
        found = event(group, "change", sum(s["net"] for s in group) / len(group))
        box = found["rect"] or [0, 0, width, height]
        was_mean, was_std = _level(numpy, grey[found["before"]], box)
        now_mean, now_std = _level(numpy, grey[found["after"]], box)
        up = now_std > was_std if abs(now_std - was_std) >= 2 else now_mean > was_mean
        step_events.append({**found, "type": "appear" if up else "disappear"})

    def cells_mean(i: int) -> float:
        return round(sum(series[i] for series in cut_d) / len(cut_d), 1)

    flash_events = [event(group, "flash", max(s["peak"] for s in group))
                    for group in _groups(flashes, lambda s, o: overlap(s, o) and touching(s, o))]
    flash_events += [{"type": "flash", **at(i), "frames": j - i + 1, "magnitude": cells_mean(i),
                      "before": i - 1, "after": i, "rect": None} for i, j in cut_flashes]
    move_events = [event(group, "change", max(s["peak"] for s in group)) for group in _groups(moves, overlap)]
    cut_events = [{"type": "cut", **at(i), **({"frames": j - i + 1} if j > i else {}), "magnitude": cells_mean(i),
                   "before": i - 1, "after": j, "rect": None} for i, j in cuts]
    still = _changes(numpy, whole_delta if grid else delta, [0, 0, EVENT_W, whole_h if grid else height])
    held = holds(still, fps, first_frame)

    # The strip keeps the biggest: cuts and flashes, then steps by cells x magnitude, then changes by magnitude.
    def weight(found: dict) -> float:
        return len(found.get("cells") or [0]) * found.get("magnitude", 0)

    shown = [*cut_events, *flash_events, *sorted(step_events, key=weight, reverse=True),
             *sorted(move_events, key=lambda e: e.get("magnitude", 0), reverse=True)][:STRIP_MAX]
    shown.sort(key=lambda e: e["frame"])

    def plain(found: dict) -> dict:
        return {key: value for key, value in found.items() if key not in ("before", "after", "rect")}

    events = [plain(found) for found in [*cut_events, *flash_events, *step_events, *move_events]] + held
    events.sort(key=lambda e: e["frame"])
    return {"fps": fps, "frames": count, "events": events, "shown": shown, "width": width, "height": height,
            "still_series": still}


def holds(still: list[float], fps: float, first_frame: int = 0) -> list[dict]:
    """The holds in a series of whole-picture changes, one value a frame: each stretch of 0.3 s or more with
    nothing moving, with the frame it starts on and how long it lasts."""
    return [{"type": "hold", "frame": first_frame + i, "t": round((first_frame + i) / fps, 3),
             "seconds": round(n / fps, 2)} for i, n in _stills(still, fps)]


def look_windows(events: list[dict], fps: float, onsets: list[float] | None = None) -> list[dict]:
    """Every event but holds, merged into the windows worth looking at frame by frame, two frames padded either
    side. `what` says what happens in each; `onsets` are the sound onsets inside it; `onset_frames` are the frames
    its events start on."""
    pad = 2 / fps
    spans = []
    for found in events:
        if found["type"] == "hold":
            continue
        where = f" {','.join(found['cells'])}" if found.get("cells") else ""
        length = f" {found.get('frames')}f" if found["type"] == "flash" else ""
        spans.append({"a": found["t"] - pad, "b": found["t"] + (found.get("frames", 1) - 1) / fps + pad,
                      "what": f"{found['type']}{where}{length}", "frame": found["frame"]})
    spans.sort(key=lambda s: s["a"])
    out: list[dict] = []
    for span in spans:
        last = out[-1] if out else None
        if last and span["a"] - last["end"] <= WINDOW_GAP_S and span["b"] - last["start"] <= WINDOW_MAX_S:
            last["end"] = max(last["end"], span["b"])
            last["what"].append(span["what"])
            last["onset_frames"].append(span["frame"])
        else:
            out.append({"start": span["a"], "end": span["b"], "what": [span["what"]], "onset_frames": [span["frame"]]})
    windows = []
    for window in out:
        hits = [t for t in (onsets or []) if window["start"] <= t <= window["end"]]
        windows.append({"start": round(max(0.0, window["start"]), 3), "end": round(window["end"], 3),
                        "what": window["what"], **({"onsets": [round(t, 3) for t in hits]} if hits else {}),
                        "onset_frames": sorted(set(window["onset_frames"]))})
    return windows


def count_events(events: list[dict]) -> dict:
    return {kind: sum(1 for found in events if found["type"] == kind) for kind in EVENT_TYPES}


def _crop(roi: list[int] | None, width: int, height: int) -> tuple[list[str], int, int]:
    """The ffmpeg filters that cut a region out and make it 160 wide, with the height that gives."""
    if roi and roi != [0, 0, width, height]:
        x, y, w, h = roi
        out_h = frame_reader.scaled_height(w, h, EVENT_W)
        return [f"crop={w}:{h}:{x}:{y}", f"scale={EVENT_W}:{out_h}"], out_h, 1
    out_h = frame_reader.scaled_height(width, height, EVENT_W)
    return [f"scale={EVENT_W}:{out_h}"], out_h, 0


def detect_in_video(path: Path, *, fps: float, width: int, height: int, start: float, end: float,
                    grid: tuple[int, int] | None = (CUT_GRID, CUT_GRID), roi: list[int] | None = None,
                    thr: float = 5.0, timeout: float = 600, known_cuts: set[int] | None = None,
                    even_out: bool = False) -> dict:
    """`detect` on the frames of one stretch of a video file. `known_cuts` are the frames of the whole film the
    cut finder already called cuts; without them this stretch is read once more at 64 x 36 to find them.
    `even_out` is for a film whose frames are unevenly spaced: it is read at a steady `fps` frames a second, so
    that a frame's number gives its time."""
    numpy = _numpy()
    seconds = max(0.0, end - start)
    first = math.ceil(start * fps - 1e-6)
    filters, out_h, cropped = _crop(roi, width, height)
    steady = [f"fps={fps}"] if even_out else []
    filters = [*steady, *filters]
    if even_out:
        known_cuts = None  # they were numbered on the file's own frames, not on the evened-out ones
    grey = frame_reader.read(path, filters, EVENT_W, out_h, start=start, seconds=seconds, timeout=timeout)
    whole = None
    if cropped:
        whole_h = frame_reader.scaled_height(width, height, EVENT_W)
        whole = frame_reader.read(path, [*steady, f"scale={EVENT_W}:{whole_h}"], EVENT_W, whole_h, start=start,
                                  seconds=seconds, timeout=timeout)
        if len(whole) != len(grey):
            whole = None
    if known_cuts is not None:
        real = {frame - first for frame in known_cuts}
    else:
        real = None
        try:
            signatures = frame_reader.read(path, [*steady, f"scale={cutfinder.SIG_W}:{cutfinder.SIG_H}:flags=area"],
                                           cutfinder.SIG_W, cutfinder.SIG_H, start=start, seconds=seconds,
                                           timeout=timeout)
            if len(signatures) == len(grey):
                real = {cut["frame"] + k for cut in cutfinder.find_cuts(signatures.reshape(len(signatures), -1))
                        for k in range(cut["frames"])}
        except RuntimeError:
            real = None
    found = detect(grey, fps=fps, first_frame=first, grid=grid, roi=roi or [0, 0, width, height], whole=whole,
                   real_cuts=real, thr=thr)
    found["first_frame"] = first
    return found


def draw_strip(path: Path, found: dict, target: Path, *, fps: float, width: int, height: int,
               roi: list[int] | None = None, timeout: float = 300) -> Path | None:
    """One picture of each shown event's frame before and frame after, side by side, its region boxed in red.
    None when there is nothing to show."""
    numpy = _numpy()
    shown = found.get("shown") or []
    if not shown:
        return None
    filters, out_h, _ = _crop(roi, width, height)
    first = found.get("first_frame", 0)
    wanted = sorted({first + event[side] for event in shown for side in ("before", "after")})
    picks = "+".join(f"eq(n\\,{n})" for n in wanted)
    frames = frame_reader.read(path, [f"select='{picks}'", *filters], EVENT_W, out_h, channels=3, timeout=timeout,
                               picked=True)
    by_frame = {n: frames[i] for i, n in enumerate(wanted) if i < len(frames)}
    w, h = EVENT_W, out_h
    per = max(1, STRIP_W // (2 * w + 12))
    sheet = numpy.full((math.ceil(len(shown) / per) * (h + 8), per * (2 * w + 12), 3), 255, dtype=numpy.uint8)
    for k, event in enumerate(shown):
        ox, oy = (k % per) * (2 * w + 12), (k // per) * (h + 8)
        for side, key in enumerate(("before", "after")):
            picture = by_frame.get(first + event[key])
            if picture is None:
                continue
            picture = picture.copy()
            if event.get("rect"):
                x0, y0, x1, y1 = event["rect"]
                picture[y0:y1, [x0, x1 - 1]] = (255, 0, 0)
                picture[[y0, y1 - 1], x0:x1] = (255, 0, 0)
            sheet[oy:oy + h, ox + side * (w + 2):ox + side * (w + 2) + w] = picture
    return frame_reader.write_png(target, sheet)


def event_map(path: Path, *, duration: float, fps: float, width: int, height: int, has_audio: bool,
              start: float = 0.0, end: float | None = None, grid: tuple[int, int] = (CUT_GRID, CUT_GRID),
              thr: float = 5.0, timeout: float = 900, known_cuts: set[int] | None = None,
              even_out: bool | None = None) -> dict:
    """The whole map of a video, or of the part between `start` and `end`: the events on a grid, the shots between
    its cuts, the holds of half a second or more, the sound's onsets, beats and tempo, and the windows worth
    looking at frame by frame. A film longer than 40 s is read 40 s at a time."""
    from . import rhythm

    end = duration if end is None else min(end, duration)
    if even_out is None:
        even_out = cutfinder.uneven(cutfinder.frame_times(path))
    first = math.ceil(start * fps - 1e-6)
    events: list[dict] = []
    still: list[float] = []  # the whole picture's change on every frame, across all the stretches
    at = start
    while at < end - 1e-6:
        stop = min(end, at + STRETCH_S)
        opening, closing = at <= start, stop >= end - 1e-6
        found = detect_in_video(path, fps=fps, width=width, height=height, start=at if opening else at - LEAD_S,
                                end=stop, grid=grid, thr=thr, timeout=timeout, known_cuts=known_cuts,
                                even_out=even_out)
        # Each stretch answers for the events that start in it, less its last half second, which the next one
        # reads with the frames that follow.
        keep_from = first if opening else math.ceil((at - TAIL_S) * fps - 1e-6)
        keep_to = math.inf if closing else math.ceil((stop - TAIL_S) * fps - 1e-6)
        events += [event for event in found["events"]
                   if event["type"] != "hold" and keep_from <= event["frame"] < keep_to]
        offset = first + len(still) - found.get("first_frame", first)
        still += found.get("still_series", [])[max(0, offset):]
        at = stop
    events += holds(still, fps, first)
    events.sort(key=lambda e: e["frame"])
    frames = len(still)
    sound = None
    if has_audio:
        try:
            sound = rhythm.sound_events(path, start=start, end=end)
        except Exception:  # noqa: BLE001 - the picture's events stand without the sound's
            sound = None
    cut_times = [event["t"] for event in events if event["type"] == "cut"]
    edges = [start, *cut_times, end]
    onsets = [onset["t"] for onset in (sound or {}).get("onsets", [])]
    result = {
        "method": "grid_frame_difference",
        "grid": f"{grid[0]}x{grid[1]}",
        "start": round(start, 3),
        "end": round(end, 3),
        "fps": round(fps, 3),
        "frames": frames,
        "evened_out": bool(even_out),
        "thr": thr,
        "counts": count_events(events),
        "shots": [{"start": round(edges[i], 3), "end": round(edges[i + 1], 3)} for i in range(len(edges) - 1)],
        "holds": [{"t": e["t"], "seconds": e["seconds"]} for e in events if e["type"] == "hold" and e["seconds"] >= 0.5],
        "sound": None,
        "windows": look_windows(events, fps, onsets),
        "events": events,
    }
    if sound is not None:
        result["sound"] = {**sound, "strong_onsets": [o["t"] for o in sound["onsets"] if o["strength"] >= 0.5]}
    return result
