"""Where the sound hits, and its beat: onsets, beats and tempo from signal processing alone.

Ported to Python from HyperFrames (https://github.com/heygen-com/hyperframes), the `onsets` function of
`packages/core/src/audioAnalysis.ts` and the beat tracker of `packages/core/src/audioRhythm.ts`, at commit 199c12c.

Copyright 2026 HeyGen, Inc. Licensed under the Apache License, Version 2.0 (the "License"); you may not use this
file except in compliance with the License. You may obtain a copy of the License at
http://www.apache.org/licenses/LICENSE-2.0. Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the specific language governing permissions and limitations under
the License. A copy of the License is in this repository at `LICENSES/Apache-2.0.txt`, and this
file is listed in `THIRD_PARTY_NOTICES.md`.

Changes from the original: rewritten in Python on numpy. The sound is decoded by ffmpeg to one channel at
22,050 samples a second before either measure, where the original measures each channel at the file's own rate and
resamples in code. Downbeats and the bar's meter are not ported, because nothing here reads them.

An onset is a moment the spectrum's energy jumps: a drum hit, a clap, a hard consonant, a sound effect. Its
strength is relative to the strongest onset in the same sound, from 0 to 1. Beats come from the onset curve's
repeating period (autocorrelation with a preference for tempos near 120 beats a minute) and a dynamic-programming
placement (Ellis 2007). Speech with no music under it has no steady beat, and the answer then says so with an
empty list and a reason: it is never a guess.
"""

from __future__ import annotations

import math
from pathlib import Path

from .. import tools

ANALYSIS_RATE = 22_050
ONSET_HOP_MS = 5
ONSET_THRESHOLD = 0.1
ONSET_MIN_GAP_MS = 30
FRAME_SIZE = 1024
FRAMES_PER_SECOND = 100
SLOWEST_BPM = 40
FASTEST_BPM = 240
TIGHTNESS = 100
ONSET_LAG_SECONDS = 0.015  # the onset curve peaks this much ahead of where listeners place the beat
SHORTEST_SECONDS = 6  # two bars of 4/4 at 80 beats a minute: anything shorter has too few beats to call steady
STEADY_BEAT_CONFIDENCE = 0.15  # below this the beats are more likely the tracker's own grid than the music's
LOCAL_WINDOW_SECONDS = 8
START_GRID_TOLERANCE = 0.08
TEMPO_STEP_SECONDS = 4
STFT_BATCH = 2048


def _numpy():
    try:
        import numpy  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    return numpy


def _js_round(value: float) -> int:
    return math.floor(value + 0.5)


def decode(path: Path, *, start: float = 0.0, seconds: float | None = None, timeout: float = 600):
    """A file's sound as one channel of float samples at 22,050 a second."""
    numpy = _numpy()
    ffmpeg = tools.need("ffmpeg")
    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if start > 0:
        command += ["-ss", f"{start:.6f}"]
    command += ["-i", path]
    if seconds is not None:
        command += ["-t", f"{seconds:.6f}"]
    command += ["-vn", "-ac", "1", "-ar", str(ANALYSIS_RATE), "-f", "f32le", "-"]
    raw = tools.run_bytes(command, timeout=timeout)
    return numpy.frombuffer(raw[: len(raw) - len(raw) % 4], dtype=numpy.float32)


def _frames(numpy, samples, centres, window):
    """The windowed frames centred on each of `centres`, zero outside the signal."""
    size = len(window)
    index = centres[:, None] - size // 2 + numpy.arange(size)[None, :]
    inside = (index >= 0) & (index < len(samples))
    return numpy.where(inside, samples[numpy.clip(index, 0, len(samples) - 1)], 0.0) * window


def _hann(numpy, size: int):
    return 0.5 - 0.5 * numpy.cos(2 * numpy.pi * numpy.arange(size) / size)


def novelty(samples, rate: int = ANALYSIS_RATE, hop_ms: float = ONSET_HOP_MS):
    """Spectral flux: the rise of the log magnitude spectrum from each 5 ms frame to the next."""
    numpy = _numpy()
    size = 2 ** _js_round(math.log2(rate * 0.023))
    hop = max(1, _js_round(rate * hop_ms / 1000))
    window = _hann(numpy, size)
    centres = numpy.arange(0, len(samples), hop)
    # A frame cut off by the end of the signal splatters across the spectrum; that is the edge, not a hit.
    last_whole = (len(samples) - size // 2) // hop
    curve = numpy.zeros(len(centres))
    previous = None
    for begin in range(0, len(centres), STFT_BATCH):
        block = centres[begin:begin + STFT_BATCH]
        spectrum = numpy.abs(numpy.fft.rfft(_frames(numpy, samples, block, window), axis=1))[:, 1:size // 2]
        logged = numpy.log1p(100 * spectrum)
        stacked = logged if previous is None else numpy.vstack([previous[None, :], logged])
        rise = numpy.maximum(0.0, stacked[1:] - stacked[:-1]).sum(axis=1)
        curve[begin + (1 if previous is None else 0):begin + len(block)] = rise
        previous = logged[-1]
    curve[max(0, last_whole + 1):] = 0.0
    return curve, hop / rate


def onsets(samples, rate: int = ANALYSIS_RATE, *, threshold: float = ONSET_THRESHOLD,
           min_gap_ms: float = ONSET_MIN_GAP_MS, hop_ms: float = ONSET_HOP_MS) -> list[dict]:
    """Every onset: `t` in seconds and `strength` from 0 to 1, relative to the strongest in this sound."""
    numpy = _numpy()
    if not len(samples):
        return []
    curve, hop_seconds = novelty(samples, rate, hop_ms)
    top = float(curve.max()) if len(curve) else 0.0
    if top <= 0:
        return []
    gap = max(1, _js_round(min_gap_ms / hop_ms))
    context = max(gap, _js_round(100 / hop_ms))
    events: list[dict] = []
    for i in numpy.flatnonzero(curve / top >= threshold):
        i = int(i)
        value = float(curve[i])
        near = curve[max(0, i - gap):i + gap + 1]
        if float(near.max()) > value:
            continue
        around = curve[max(0, i - context):i + context + 1]
        if value < float(around.mean()) + 0.05 * top:
            continue
        onset = {"t": round(i * hop_seconds, 4), "strength": round(value / top, 4)}
        last = events[-1] if events else None
        if last is None or onset["t"] - last["t"] >= min_gap_ms / 1000:
            events.append(onset)
        elif onset["strength"] > last["strength"]:
            events[-1] = onset
    return events


def _band_edges() -> list[int]:
    bin_hz = ANALYSIS_RATE / FRAME_SIZE
    edges, hz = [], 30.0
    while hz < 9000:
        edges.append(max(1, _js_round(hz / bin_hz)))
        hz *= 2 ** (1 / 5)
    return edges


def _band_power(numpy, samples):
    """Log energy of each 10 ms frame in log-spaced bands from 30 Hz to 9 kHz."""
    window = _hann(numpy, FRAME_SIZE)
    edges = _band_edges()
    hop = ANALYSIS_RATE / FRAMES_PER_SECOND
    count = 0
    while _js_round(count * hop) < len(samples):
        count += 1
    centres = numpy.array([_js_round(f * hop) for f in range(count)], dtype=numpy.int64)
    bands = numpy.zeros((count, len(edges) - 1))
    for begin in range(0, count, STFT_BATCH):
        spectrum = numpy.fft.rfft(_frames(numpy, samples, centres[begin:begin + STFT_BATCH], window), axis=1)
        power = spectrum.real ** 2 + spectrum.imag ** 2
        for b in range(len(edges) - 1):
            end = max(edges[b] + 1, edges[b + 1])
            bands[begin:begin + len(power), b] = power[:, edges[b]:end].sum(axis=1) / (FRAME_SIZE * FRAME_SIZE * (end - edges[b]))
    return numpy.log1p(1e9 * bands)


def _above_local_mean(numpy, curve, radius: int):
    sums = numpy.concatenate([[0.0], numpy.cumsum(curve)])
    index = numpy.arange(len(curve))
    start, end = numpy.maximum(0, index - radius), numpy.minimum(len(curve), index + radius + 1)
    return numpy.maximum(0.0, curve - (sums[end] - sums[start]) / (end - start))


def _standardized(numpy, curve):
    spread = float(numpy.sqrt(((curve - curve.mean()) ** 2).mean())) if len(curve) else 0.0
    return curve / spread if spread > 0 else numpy.zeros_like(curve)


def onset_curve(samples):
    """The broad onset curve the beat is read from: each band's rise, summed, with slow swells taken out."""
    numpy = _numpy()
    bands = _band_power(numpy, samples)
    if not len(bands):
        return numpy.zeros(0)
    rise = numpy.maximum(0.0, bands - numpy.vstack([numpy.zeros((1, bands.shape[1])), bands[:-1]]))
    broad = rise.sum(axis=1)
    broad[0] = min(broad[0], float(broad[1:].max()) if len(broad) > 1 else 0.0)
    return _standardized(numpy, _above_local_mean(numpy, broad, _js_round(0.4 * FRAMES_PER_SECOND)))


def _autocorrelation(numpy, curve, max_lag: int):
    centred = curve - (curve.mean() if len(curve) else 0.0)
    ac = numpy.zeros(max_lag + 1)
    for lag in range(min(max_lag + 1, len(centred))):
        ac[lag] = float(numpy.dot(centred[lag:], centred[:len(centred) - lag]))
    return ac / (ac[0] or 1.0)


def _tempo_prior(lag: float, fps: float) -> float:
    if lag <= 0:
        return 0.0
    return math.exp(-0.5 * (math.log2(60 / (lag / fps) / 120) / 0.8) ** 2)


def _full_range(fps: float) -> tuple[int, int]:
    return max(1, math.floor(60 / FASTEST_BPM * fps)), math.ceil(60 / SLOWEST_BPM * fps)


def _beat_period(numpy, curve, fps: float, lags: tuple[int, int] | None = None) -> tuple[float, float]:
    """The beat period in frames and how clearly the curve repeats at it."""
    shortest, longest = lags or _full_range(fps)
    ac = _autocorrelation(numpy, curve, 2 * longest + 1)

    def at(lag: int) -> float:
        return float(ac[min(len(ac) - 1, max(0, lag))])

    def score(lag: int) -> float:
        return _tempo_prior(lag, fps) * (at(lag) + 0.5 * at(2 * lag) + 0.25 * (at(2 * lag - 1) + at(2 * lag + 1)))

    best = shortest
    for lag in range(shortest, longest + 1):
        if score(lag) > score(best):
            best = lag
    a, b, c = score(best - 1), score(best), score(best + 1)
    curvature = a - 2 * b + c
    shift = max(-0.5, min(0.5, 0.5 * (a - c) / curvature)) if curvature else 0.0
    return best + shift, max(0.0, min(1.0, at(best)))


def _smoothed(numpy, curve, period: float):
    half = max(1, _js_round(period / 8))
    kernel = numpy.exp(-0.5 * ((numpy.arange(2 * half + 1) - half) * 32 / period) ** 2)
    return numpy.convolve(curve, kernel, mode="same") if len(curve) >= len(kernel) else numpy.array([
        sum(kernel[j] * (curve[i + j - half] if 0 <= i + j - half < len(curve) else 0.0) for j in range(len(kernel)))
        for i in range(len(curve))])


def _local_periods(numpy, curve, fps: float, period: float):
    """The period through the piece: eight-second windows a second apart, held within 10% of the whole piece's."""
    window, hop = _js_round(LOCAL_WINDOW_SECONDS * fps), _js_round(fps)
    full = _full_range(fps)
    lags = (max(full[0], math.floor(period * 0.9)), min(full[1], math.ceil(period * 1.1)))
    centres, periods = [], []
    start = 0
    while start == 0 or start + window <= len(curve):
        end = min(len(curve), start + window)
        periods.append(_beat_period(numpy, curve[start:end], fps, lags)[0])
        centres.append((start + end) / 2)
        start += hop
    medians = []
    for i in range(len(periods)):
        near = sorted(periods[max(0, i - 2):i + 3])
        medians.append(near[len(near) >> 1])
    return lambda frame: float(numpy.interp(frame, centres, medians))


def _cumulative_score(numpy, local, period_at):
    """Ellis's recursion: each frame's best score from a frame about one period back."""
    score = numpy.zeros(len(local))
    back = numpy.full(len(local), -1, dtype=numpy.int64)
    for i in range(len(local)):
        period = period_at(i)
        first, last = max(0, _js_round(i - 2 * period)), i - _js_round(period / 2)
        best, source = -math.inf, -1
        if last >= first:
            j = numpy.arange(first, last + 1)
            candidates = score[first:last + 1] - TIGHTNESS * numpy.log((i - j) / period) ** 2
            pick = int(numpy.argmax(candidates))
            best, source = float(candidates[pick]), first + pick
        score[i] = local[i] + max(0.0, best)
        back[i] = source if best > 0 else -1
    return score, back


def _last_beat(score) -> int:
    maxima = [i for i in range(1, len(score) - 1) if score[i] > score[i - 1] and score[i] >= score[i + 1]]
    if not maxima:
        return len(score) - 1
    median = sorted(float(score[i]) for i in maxima)[len(maxima) >> 1]
    for i in reversed(maxima):
        if score[i] >= 0.5 * median:
            return i
    return maxima[-1]


def _trimmed(beats: list[int], local) -> list[int]:
    """Without the beats at either end whose onset strength is under half the beats' typical strength."""
    rms = math.sqrt(sum(float(local[b]) ** 2 for b in beats) / (len(beats) or 1))
    first, end = 0, len(beats)
    while first < end and local[beats[first]] < 0.5 * rms:
        first += 1
    while end > first and local[beats[end - 1]] < 0.5 * rms:
        end -= 1
    return beats[first:end]


def _no_beat(confidence: float, reason: str = "no steady beat") -> dict:
    return {"times": [], "confidence": confidence, "reason": reason}


def beats_from_curve(curve, fps: float = FRAMES_PER_SECOND) -> dict:
    """Beat times in seconds from an onset curve: `times` and `confidence` (0 to 1), or an empty list and a
    `reason` when the sound has no steady beat."""
    numpy = _numpy()
    if len(curve) < SHORTEST_SECONDS * fps:
        return _no_beat(0, "too short for a steady beat")
    period, clarity = _beat_period(numpy, curve, fps)
    if not (curve > 0).any() or len(curve) < 2 * period:
        return _no_beat(0)
    local = _smoothed(numpy, curve, period)
    period_at = _local_periods(numpy, curve, fps, period)
    score, back = _cumulative_score(numpy, local, period_at)
    found: list[int] = []
    i = _last_beat(score)
    while i >= 0:
        found.append(i)
        i = int(back[i])
    frames = _trimmed(found[::-1], local)
    if len(frames) >= 2 and frames[0] <= 1 and abs((frames[1] - frames[0]) / period_at(frames[0]) - 1) > START_GRID_TOLERANCE:
        frames = frames[1:]
    overall = float(local.mean()) if len(local) else 0.0
    on_beats = sum(float(local[f]) for f in frames) / (len(frames) or 1)
    lift = on_beats / overall - 1 if overall > 0 else 0.0
    confidence = round(max(0.0, min(1.0, clarity)) * max(0.0, min(1.0, lift / 3)), 3)
    if len(frames) < 4 or confidence < STEADY_BEAT_CONFIDENCE:
        return _no_beat(confidence)
    return {"times": [round(max(0.0, (f or -1) / fps + ONSET_LAG_SECONDS), 3) for f in frames], "confidence": confidence}


def beats(samples) -> dict:
    return beats_from_curve(onset_curve(samples))


def _steady_interval(times: list[float]) -> float | None:
    gaps = sorted(b - a for a, b in zip(times, times[1:]))
    if not gaps or not gaps[len(gaps) >> 1]:
        return None
    median = gaps[len(gaps) >> 1]
    near = [gap for gap in gaps if abs(gap - median) <= 0.1 * median]
    return sum(near) / len(near)


def tempo(times: list[float]) -> dict:
    """Beats a minute from beat times (`value`, or None without at least two beats), and how it moves through the
    piece (`curve`, one point every four seconds)."""
    interval = _steady_interval(times)
    if not interval:
        return {"value": None, "curve": []}

    def bpm(gap: float) -> float:
        return _js_round(600 / gap) / 10

    curve, t = [], times[0]
    while t <= times[-1]:
        gap = _steady_interval([beat for beat in times if abs(beat - t) <= TEMPO_STEP_SECONDS])
        if gap:
            curve.append({"t": round(t, 3), "bpm": bpm(gap)})
        t += TEMPO_STEP_SECONDS
    return {"value": bpm(interval), "curve": curve}


def sound_events(path: Path, *, start: float = 0.0, end: float | None = None, timeout: float = 600) -> dict | None:
    """The onsets, beats and tempo of a file's sound between `start` and `end` seconds, in the film's own time.
    The beat is read from the whole sound, since a short window misjudges it. None when numpy is missing."""
    numpy = _numpy()
    if numpy is None:
        return None
    samples = decode(path, timeout=timeout)
    last = len(samples) / ANALYSIS_RATE if end is None else end

    def inside(t: float) -> bool:
        return start <= t <= last

    found = beats(samples)
    pace = tempo(found["times"])
    return {
        "method": "spectral_flux_onsets, autocorrelation_beats",
        "bpm": pace["value"],
        "tempo_curve": [point for point in pace["curve"] if inside(point["t"])],
        "beats": [t for t in found["times"] if inside(t)],
        "beat_confidence": found.get("confidence"),
        **({"beat_reason": found["reason"]} if found.get("reason") else {}),
        "onsets": [{"t": round(o["t"], 3), "strength": round(o["strength"], 3)} for o in onsets(samples) if inside(o["t"])],
    }
