"""Which shots return to an earlier camera setup, told by the scene's edges: a person moves, walls do not.

Ported to Python from HyperFrames (https://github.com/heygen-com/hyperframes), file
`packages/cli/src/measure/continues.ts` at commit 199c12c.

Copyright 2026 HeyGen, Inc. Licensed under the Apache License, Version 2.0 (the "License"); you may not use this
file except in compliance with the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations under
the License. A copy of the License is in this repository at `LICENSES/Apache-2.0.txt`, and this
file is listed in `THIRD_PARTY_NOTICES.md`.

Changes from the original: rewritten in Python, with each grid cell's sums taken in one numpy step instead of a
loop over pixels. The thresholds are the original's.

How it works: the first and last three frames of each shot are reduced to one still picture, and its edges are
compared cell by cell (eight across, six down) with the pictures of earlier shots. A shot that shares three
quarters of its textured cells with an earlier shot, after at least one other shot in between, returns to that
setup. A match with the shot right before is a jump cut, which the cut already tells.
"""

from __future__ import annotations

from .cutfinder import SIG_H, SIG_W, _numpy, as_frames

COLS = 8
ROWS = 6
CELL_W = SIG_W // COLS
CELL_H = SIG_H // ROWS
PLATE_FRAMES = 3  # frames from each end of a shot, a median a pixel: one blended frame at a cut drops out
TEXTURED = 15  # mean squared gradient a pixel for a cell to say anything: under it a wall or a sky is flat
BOTH_TEXTURED = 0.25  # the weaker picture's share of the stronger one's edges in a cell
CELL_AGREES = 0.75  # gradient correlation for a cell to be the same piece of scene
MIN_TEXTURED = 0.35  # textured cells out of all: with fewer, two setups cannot be told apart
MIN_AGREEING = 0.75  # agreeing cells out of the textured ones
DRIFT = 1  # pixels (of 64 x 36) the picture may have slid: a hand-held take never returns exactly
WORTH_SLIDING = MIN_AGREEING / 2


def _plate(numpy, frames):
    """The edges (left-to-right and top-to-bottom gradients) of a few frames' median picture, lightly blurred."""
    gx = numpy.zeros((SIG_H, SIG_W), dtype=numpy.float32)
    gy = numpy.zeros((SIG_H, SIG_W), dtype=numpy.float32)
    if not len(frames):
        return gx, gy
    a = frames[0]
    b = frames[1] if len(frames) > 1 else a
    c = frames[2] if len(frames) > 2 else b
    still = numpy.median(numpy.stack([a, b, c]).astype(numpy.float32), axis=0).reshape(SIG_H, SIG_W)
    padded = numpy.pad(still, 1)
    counted = numpy.pad(numpy.ones_like(still), 1)
    total = numpy.zeros_like(still)
    count = numpy.zeros_like(still)
    for dy in range(3):
        for dx in range(3):
            total += padded[dy:dy + SIG_H, dx:dx + SIG_W]
            count += counted[dy:dy + SIG_H, dx:dx + SIG_W]
    soft = (total / count).astype(numpy.float32)
    gx[1:-1, 1:-1] = soft[1:-1, 2:] - soft[1:-1, :-2]
    gy[1:-1, 1:-1] = soft[2:, 1:-1] - soft[:-2, 1:-1]
    return gx, gy


def _cells(numpy, values):
    """Sums of a 36 x 64 picture over the 6 x 8 grid of cells."""
    return values.reshape(ROWS, CELL_H, COLS, CELL_W).sum(axis=(1, 3))


def _likeness_at(numpy, a, b, dx: int, dy: int) -> dict:
    """Textured and agreeing cells with picture b slid by dx, dy against picture a."""
    agx, agy = (plane.astype(numpy.float64) for plane in a)
    bgx = numpy.zeros((SIG_H, SIG_W))
    bgy = numpy.zeros((SIG_H, SIG_W))
    inside = numpy.zeros((SIG_H, SIG_W))
    y0, y1 = max(0, -dy), min(SIG_H, SIG_H - dy)
    x0, x1 = max(0, -dx), min(SIG_W, SIG_W - dx)
    bgx[y0:y1, x0:x1] = b[0][y0 + dy:y1 + dy, x0 + dx:x1 + dx]
    bgy[y0:y1, x0:x1] = b[1][y0 + dy:y1 + dy, x0 + dx:x1 + dx]
    inside[y0:y1, x0:x1] = 1.0
    aa = _cells(numpy, (agx ** 2 + agy ** 2) * inside)
    bb = _cells(numpy, bgx ** 2 + bgy ** 2)
    ab = _cells(numpy, (agx * bgx + agy * bgy) * inside)
    pixels = _cells(numpy, inside)
    strongest = numpy.maximum(aa, bb)
    textured = strongest > TEXTURED * pixels
    agrees = textured & (numpy.minimum(aa, bb) >= BOTH_TEXTURED * strongest) & (ab >= CELL_AGREES * numpy.sqrt(aa * bb))
    return {"textured": int(textured.sum()), "agreeing": int(agrees.sum())}


def _likeness(numpy, a, b) -> dict:
    best = _likeness_at(numpy, a, b, 0, 0)
    if best["agreeing"] < WORTH_SLIDING * best["textured"]:
        return best
    for dy in range(-DRIFT, DRIFT + 1):
        for dx in range(-DRIFT, DRIFT + 1):
            if not (dx or dy):
                continue
            at = _likeness_at(numpy, a, b, dx, dy)
            if at["agreeing"] > best["agreeing"]:
                best = at
    return best


def _is_same(likeness: dict) -> bool:
    return likeness["textured"] >= MIN_TEXTURED * COLS * ROWS and likeness["agreeing"] >= MIN_AGREEING * likeness["textured"]


def setup_likeness(a, b) -> dict:
    """How many grid cells of two runs of frames carry edges, and how many of those agree."""
    numpy = _numpy()
    return _likeness(numpy, _plate(numpy, as_frames(a)), _plate(numpy, as_frames(b)))


def same_setup(a, b) -> bool:
    return _is_same(setup_likeness(a, b))


def continued_shots(frames, cuts: list[dict]) -> list[int | None]:
    """For each shot between `cuts`, the index of the earlier shot whose camera setup it returns to after at least
    one other shot, or None. The most recent matching shot wins."""
    numpy = _numpy()
    frames = as_frames(frames)
    starts = [0, *(cut["frame"] + cut["frames"] - 1 for cut in cuts)]
    ends = [*(cut["frame"] for cut in cuts), len(frames)]
    heads = [_plate(numpy, frames[start:min(start + PLATE_FRAMES, ends[i])]) for i, start in enumerate(starts)]
    tails = [_plate(numpy, frames[max(starts[i], end - PLATE_FRAMES):end]) for i, end in enumerate(ends)]
    out: list[int | None] = []
    for i, head in enumerate(heads):
        found = None
        if i >= 2 and not _is_same(_likeness(numpy, tails[i - 1], head)):
            for j in range(i - 2, -1, -1):
                if _is_same(_likeness(numpy, tails[j], head)):
                    found = j
                    break
        out.append(found)
    return out
