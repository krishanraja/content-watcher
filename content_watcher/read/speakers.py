"""Who spoke when, measured on this machine.

A small speaker model (WeSpeaker ResNet34, ONNX, 26 MB) turns each 1.5 s stretch of speech into a voice print; the
prints are grouped into speakers and each word Whisper heard takes the speaker whose voice it sounds most like.
A voice enrolled once (`content-watch voice add`) is named in every later transcript it speaks in. Nothing is
uploaded and no language model is involved: onnxruntime and numpy come with faster-whisper.

Built from the 4 December 2026 session that transcribed a 24 minute GP appointment by hand-assembled scripts; the
numbers below (window, hop, coverage, smoothing, presence threshold) are the ones that reproduced that transcript.
"""

from __future__ import annotations

import hashlib
import json
import re
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from pathlib import Path

from ..config import state_dir

SAMPLE_RATE = 16_000
MODEL_NAME = "wespeaker-voxceleb-resnet34-LM"
MODEL_URL = "https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/main/voxceleb_resnet34_LM.onnx"
MODEL_SHA256 = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"

WINDOW = 1.5  # seconds of speech per voice print
HOP = 0.5
MIN_COVER = 0.6  # share of a window Whisper's words must cover for it to count as speech
LONG_WORD = 1.5  # a "word" longer than this is Whisper padding over silence or missed speech, not cover
PRESENT = 0.45  # a print this close or closer counts as the enrolled voice speaking
PRESENT_WINDOWS = 3  # an enrolled voice needs this many such windows to be named at all
SMOOTH_MARGIN = 0.08  # a word whose best speaker leads by less than this follows its neighbours
TURN_PAUSE = 1.5  # seconds of quiet that start a new turn even when the speaker stays
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _-]{0,39}$")


# --- features -----------------------------------------------------------------------------------------------------

@lru_cache(maxsize=1)
def _mel_banks(bins: int = 80, nfft: int = 512, rate: int = SAMPLE_RATE, low: float = 20.0):
    import numpy as np

    def mel(freq):
        return 1127.0 * np.log(1.0 + np.asarray(freq, dtype=np.float64) / 700.0)

    low_mel, high_mel = mel(low), mel(rate / 2)
    delta = (high_mel - low_mel) / (bins + 1)
    fft_mel = mel(np.arange(nfft // 2) * rate / nfft)
    left = low_mel + np.arange(bins) * delta
    center, right = left + delta, left + 2 * delta
    up = (fft_mel[None, :] - left[:, None]) / (center - left)[:, None]
    down = (right[:, None] - fft_mel[None, :]) / (right - center)[:, None]
    return np.maximum(0.0, np.minimum(up, down))


def fbank(samples, bins: int = 80):
    """Kaldi-style log mel filterbank (25 ms frames every 10 ms, Hamming window), mean-normalised: what the model
    was trained on. Takes float samples in [-1, 1] at 16 kHz; returns (frames, bins) float32."""
    import numpy as np

    signal = np.asarray(samples, dtype=np.float64) * 32768.0
    length, shift, nfft = 400, 160, 512
    if len(signal) < length:
        return np.zeros((0, bins), dtype=np.float32)
    count = 1 + (len(signal) - length) // shift
    frames = signal[np.arange(length)[None, :] + shift * np.arange(count)[:, None]]
    frames = frames - frames.mean(axis=1, keepdims=True)
    emphasised = np.empty_like(frames)
    emphasised[:, 1:] = frames[:, 1:] - 0.97 * frames[:, :-1]
    emphasised[:, 0] = frames[:, 0] * (1 - 0.97)
    window = 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(length) / (length - 1))
    power = np.abs(np.fft.rfft(emphasised * window, nfft)) ** 2
    energies = power[:, : nfft // 2] @ _mel_banks(bins, nfft).T
    feats = np.log(np.maximum(energies, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


# --- the model ----------------------------------------------------------------------------------------------------

def model_path() -> Path:
    return state_dir() / "models" / f"{MODEL_NAME}.onnx"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ensure_model(*, opener=urllib.request.urlopen, timeout: float = 120) -> Path:
    """The speaker model on this machine, fetched once (26 MB) and checked against its known digest."""
    target = model_path()
    if target.is_file() and _sha256(target) == MODEL_SHA256:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(".part")
    try:
        with opener(MODEL_URL, timeout=timeout) as response, partial.open("wb") as handle:
            while block := response.read(1 << 20):
                handle.write(block)
        if _sha256(partial) != MODEL_SHA256:
            raise RuntimeError("the downloaded speaker model does not match its known digest")
        partial.replace(target)
    except Exception as exc:  # noqa: BLE001 - every failure leaves no partial file and says why
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"could not fetch the speaker model from {MODEL_URL}: {exc}") from exc
    return target


class VoiceModel:
    """Voice prints (256 numbers, unit length) for equal-length stretches of speech."""

    def __init__(self, path: Path | None = None, threads: int | None = None):
        import onnxruntime  # type: ignore

        options = onnxruntime.SessionOptions()
        if threads:
            options.intra_op_num_threads = threads
        self.session = onnxruntime.InferenceSession(str(path or ensure_model()), options,
                                                    providers=["CPUExecutionProvider"])

    def embed(self, chunks: list, batch: int = 32):
        import numpy as np

        prints = []
        for first in range(0, len(chunks), batch):
            feats = np.stack([fbank(chunk) for chunk in chunks[first:first + batch]])
            prints.append(self.session.run(None, {"feats": feats})[0])
        if not prints:
            return np.zeros((0, 256), dtype=np.float32)
        out = np.concatenate(prints).astype(np.float32)
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)


# --- speech windows -----------------------------------------------------------------------------------------------

def speech_windows(words: list[dict], duration: float, *, window: float = WINDOW, hop: float = HOP,
                   min_cover: float = MIN_COVER) -> list[tuple[float, float]]:
    """Every window (start, end) that Whisper's words cover enough to be speech."""
    import numpy as np

    steps = int(duration * 100) + 1
    cover = np.zeros(steps, dtype=bool)
    for word in words:
        if word["end"] - word["start"] <= LONG_WORD:
            cover[int(word["start"] * 100): int(word["end"] * 100) + 1] = True
    spans, start = [], 0.0
    while start + window <= duration + 1e-6:
        part = cover[int(start * 100): int((start + window) * 100)]
        if part.size and part.mean() >= min_cover:
            spans.append((round(start, 2), round(start + window, 2)))
        start += hop
    return spans


def speech_windows_from_spans(speech: list[tuple[float, float]], duration: float, *, window: float = WINDOW,
                              hop: float = HOP, min_cover: float = MIN_COVER) -> list[tuple[float, float]]:
    """The same windows as speech_windows, with speech taken from a voice activity detector's spans (sherpa-onnx's
    Silero VAD, `--vad sherpa`) instead of from Whisper's word timings."""
    pieces = [{"start": a, "end": b} for start, end in speech for a, b in _pieces(start, end)]
    return speech_windows(pieces, duration, window=window, hop=hop, min_cover=min_cover)


def _pieces(start: float, end: float):
    """A long span as pieces no longer than LONG_WORD, so speech_windows does not drop it as padding."""
    while end - start > LONG_WORD:
        yield start, start + LONG_WORD
        start += LONG_WORD
    if end > start:
        yield start, end


def window_prints(model: VoiceModel, samples, spans: list[tuple[float, float]]):
    chunks = [samples[int(a * SAMPLE_RATE): int(a * SAMPLE_RATE) + int(WINDOW * SAMPLE_RATE)] for a, _ in spans]
    return model.embed(chunks)


# --- grouping -----------------------------------------------------------------------------------------------------

def _normalise(rows):
    import numpy as np

    return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)


def kmeans(prints, k: int, *, fixed=None, restarts: int = 4, iterations: int = 30, seed: int = 0):
    """Spherical k-means over unit prints. `fixed` rows (enrolled voices) stay where they are; k more centroids
    are learned. Returns (labels, centroids) with the fixed centroids first."""
    import numpy as np

    fixed = np.zeros((0, prints.shape[1]), dtype=prints.dtype) if fixed is None else _normalise(np.asarray(fixed))
    if k <= 0:
        return (prints @ fixed.T).argmax(axis=1), fixed
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(restarts):
        # k-means++ seeding, away from the fixed voices too
        chosen = list(fixed)
        if not chosen:
            chosen.append(prints[rng.integers(len(prints))])
        while len(chosen) < len(fixed) + k:
            distance = 1 - (prints @ np.stack(chosen).T).max(axis=1)
            weights = np.clip(distance, 0, None) ** 2
            pick = rng.choice(len(prints), p=weights / weights.sum()) if weights.sum() > 0 else rng.integers(len(prints))
            chosen.append(prints[pick])
        centroids = np.stack(chosen)
        for _ in range(iterations):
            labels = (prints @ centroids.T).argmax(axis=1)
            moved = centroids.copy()
            for index in range(len(fixed), len(centroids)):
                members = prints[labels == index]
                if len(members):
                    moved[index] = members.mean(axis=0)
            moved[len(fixed):] = _normalise(moved[len(fixed):])
            if np.allclose(moved, centroids):
                break
            centroids = moved
        labels = (prints @ centroids.T).argmax(axis=1)
        score = float((prints * centroids[labels]).sum())
        if best is None or score > best[0]:
            best = (score, labels, centroids)
    return best[1], best[2]


def silhouette(prints, labels, *, sample: int = 800, seed: int = 0) -> float:
    """Mean cosine silhouette on a sample: how cleanly the voices separate (-1 to 1)."""
    import numpy as np

    groups = np.unique(labels)
    if len(groups) < 2:
        return 0.0
    rng = np.random.default_rng(seed)
    index = rng.choice(len(prints), size=min(sample, len(prints)), replace=False)
    sub, lab = prints[index], labels[index]
    distance = 1 - sub @ sub.T
    scores = []
    for row in range(len(sub)):
        own = lab == lab[row]
        if own.sum() < 2:
            continue
        inside = distance[row, own].sum() / (own.sum() - 1)
        outside = min(distance[row, lab == other].mean() for other in groups if other != lab[row] and (lab == other).any())
        scores.append((outside - inside) / max(inside, outside, 1e-9))
    return float(np.mean(scores)) if scores else 0.0


@dataclass
class Speakers:
    names: list[str]  # one per centroid: an enrolled name, or a letter
    centroids: object
    enrolled: list[bool] = field(default_factory=list)


def find_speakers(prints, *, count: int | None = None, voices: dict | None = None, most: int = 6,
                  small_share: float = 0.02) -> Speakers:
    """Group window prints into speakers. Enrolled voices that are really present become named centroids; the rest
    are learned. With no count, the count with the cleanest separation wins."""
    import numpy as np

    voices = voices or {}
    if len(prints) == 0:  # too little speech for one window: one speaker, unnamed
        return Speakers(["A"], np.zeros((1, 256), dtype=np.float32), [False])
    present = {}
    for name, vector in voices.items():
        vector = _normalise(np.asarray(vector, dtype=np.float32)[None, :])[0]
        if int(((prints @ vector) >= PRESENT).sum()) >= PRESENT_WINDOWS:
            present[name] = vector
    fixed = np.stack(list(present.values())) if present else None
    if count is not None:
        free = max(count - len(present), 0)
        labels, centroids = kmeans(prints, free, fixed=fixed)
    else:
        best = None
        for free in range(0 if present else 1, most - len(present) + 1):
            labels, centroids = kmeans(prints, free, fixed=fixed)
            score = silhouette(prints, labels) if len(np.unique(labels)) > 1 else 0.05
            if best is None or score > best[0] + 0.01:
                best = (score, labels, centroids)
        _, labels, centroids = best
    # A learned speaker holding almost nothing is noise between voices: fold it into the nearest other speaker.
    keep = [index for index in range(len(centroids))
            if index < len(present) or (labels == index).mean() >= small_share]
    if len(keep) < len(centroids) and keep:
        centroids = centroids[keep]
    letters = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    names = list(present) + [next(letters) for _ in range(len(centroids) - len(present))]
    return Speakers(names, centroids, [True] * len(present) + [False] * (len(centroids) - len(present)))


# --- words to turns -----------------------------------------------------------------------------------------------

def label_words(words: list[dict], spans: list[tuple[float, float]], prints, speakers: Speakers) -> list[int]:
    """The speaker index of each word: the voice its covering windows sound most like, with unsure words following
    their neighbours."""
    import numpy as np

    if not words:
        return []
    if not spans:
        return [0] * len(words)
    starts = np.array([a for a, _ in spans])
    ends = np.array([b for _, b in spans])
    similarity = prints @ speakers.centroids.T
    scores = []
    for word in words:
        middle = (word["start"] + word["end"]) / 2
        cover = (starts <= middle) & (ends >= middle)
        if not cover.any():
            cover = np.zeros(len(spans), dtype=bool)
            cover[int(np.abs((starts + ends) / 2 - middle).argmin())] = True
        scores.append(similarity[cover].mean(axis=0))
    scores = np.array(scores)
    labels = scores.argmax(axis=1)
    ordered = np.sort(scores, axis=1)
    margin = ordered[:, -1] - (ordered[:, -2] if scores.shape[1] > 1 else 0)
    smoothed = labels.copy()
    for index in range(len(labels)):
        if margin[index] >= SMOOTH_MARGIN:
            continue
        around = labels[max(0, index - 2): index + 3]
        values, counts = np.unique(around, return_counts=True)
        if counts.max() >= 3:
            smoothed[index] = values[counts.argmax()]
    return [int(value) for value in smoothed]


def turns(words: list[dict], labels: list[int], names: list[str]) -> list[dict]:
    out: list[dict] = []
    for word, label in zip(words, labels):
        text = word["word"].strip()
        if not text:
            continue
        if out and out[-1]["speaker"] == names[label] and word["start"] - out[-1]["end"] < TURN_PAUSE:
            out[-1]["end"] = round(word["end"], 2)
            out[-1]["text"] += " " + text
        else:
            out.append({"speaker": names[label], "start": round(word["start"], 2), "end": round(word["end"], 2),
                        "text": text})
    return out


def label_words_by_segments(words: list[dict], segments: list[tuple[float, float, int]]) -> list[int]:
    """The speaker of each word from diarized segments (start, end, speaker): the speaker whose segments overlap
    the word most, or, for a word in no segment, the nearest segment's. Speakers are the segments' own indices."""
    if not words:
        return []
    if not segments:
        return [0] * len(words)
    labels = []
    for word in words:
        overlap: dict[int, float] = {}
        for start, end, speaker in segments:
            shared = min(end, word["end"]) - max(start, word["start"])
            if shared > 0:
                overlap[speaker] = overlap.get(speaker, 0.0) + shared
        if overlap:
            labels.append(max(sorted(overlap), key=lambda speaker: overlap[speaker]))
        else:
            middle = (word["start"] + word["end"]) / 2
            nearest = min(segments, key=lambda row: 0.0 if row[0] <= middle <= row[1]
                          else min(abs(row[0] - middle), abs(row[1] - middle)))
            labels.append(nearest[2])
    return labels


def name_segment_speakers(labels: list[int], spans: list[tuple[float, float]], prints, words: list[dict],
                          voices: dict | None = None) -> tuple[list[int], Speakers]:
    """Turn a diarizer's speaker indices into this module's Speakers: an enrolled voice really present names the
    diarized speaker whose windows sound most like it (one name per speaker, at PRESENT or closer); the rest are
    lettered in the order they first speak. Returns the labels renumbered to the Speakers' order."""
    import numpy as np

    order: list[int] = []
    for label in labels:
        if label not in order:
            order.append(label)
    if not order:
        return [], Speakers(["A"], np.zeros((1, 256), dtype=np.float32), [False])
    dims = prints.shape[1] if len(prints) else 256
    centroids = np.zeros((len(order), dims), dtype=np.float32)
    if len(prints) and spans:
        starts = np.array([a for a, _ in spans])
        ends = np.array([b for _, b in spans])
        middles = np.array([(word["start"] + word["end"]) / 2 for word in words])
        for slot, speaker in enumerate(order):
            mine = middles[np.array(labels) == speaker]
            inside = np.zeros(len(spans), dtype=bool)
            for middle in mine:
                inside |= (starts <= middle) & (ends >= middle)
            if inside.any():
                centroids[slot] = prints[inside].mean(axis=0)
        centroids = _normalise(centroids)
    names: list[str | None] = [None] * len(order)
    enrolled = [False] * len(order)
    for name, vector in (voices or {}).items():
        vector = _normalise(np.asarray(vector, dtype=np.float32)[None, :])[0]
        if len(prints) == 0 or int(((prints @ vector) >= PRESENT).sum()) < PRESENT_WINDOWS:
            continue
        similarity = centroids @ vector
        for slot in np.argsort(-similarity):
            if names[slot] is None and similarity[slot] >= PRESENT:
                names[slot], enrolled[slot] = name, True
                break
    letters = iter("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    names = [name if name is not None else next(letters) for name in names]
    # Enrolled voices first, as find_speakers orders them.
    ranked = sorted(range(len(order)), key=lambda slot: (not enrolled[slot], slot))
    position = {order[slot]: rank for rank, slot in enumerate(ranked)}
    return ([position[label] for label in labels],
            Speakers([names[slot] for slot in ranked], centroids[ranked], [enrolled[slot] for slot in ranked]))


def pitch_hz(samples, spans: list[tuple[float, float]], *, most: float = 90.0) -> float | None:
    """Median voice pitch over up to `most` seconds of the given spans (autocorrelation, 65 to 400 Hz)."""
    import numpy as np

    frame, hop = 800, 400
    lo, hi = SAMPLE_RATE // 400, SAMPLE_RATE // 65
    found, used = [], 0.0
    for a, b in spans:
        if used >= most:
            break
        piece = np.asarray(samples[int(a * SAMPLE_RATE): int(b * SAMPLE_RATE)], dtype=np.float64)
        used += b - a
        for first in range(0, len(piece) - frame, hop):
            chunk = piece[first:first + frame] - piece[first:first + frame].mean()
            energy = float((chunk ** 2).sum())
            if energy < 1e-4:
                continue
            spectrum = np.fft.rfft(chunk * np.hanning(frame), 2048)
            corr = np.fft.irfft(np.abs(spectrum) ** 2)[: hi + 1]
            corr = corr / max(corr[0], 1e-12)
            lag = lo + int(corr[lo:hi + 1].argmax())
            if corr[lag] > 0.5:
                found.append(SAMPLE_RATE / lag)
    return round(float(np.median(found))) if len(found) >= 20 else None


# --- enrolled voices ----------------------------------------------------------------------------------------------

def voices_dir() -> Path:
    return state_dir() / "voices"


def check_name(name: str) -> str:
    if not _NAME.match(name):
        raise ValueError(f"{name!r} is not a usable voice name: letters, digits, spaces, _ and - only, up to 40")
    return name


def load_voices(only: list[str] | None = None) -> dict[str, list[float]]:
    folder = voices_dir()
    voices = {}
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("model") != MODEL_NAME:
            continue
        if only is None or data["name"] in only:
            voices[data["name"]] = data["print"]
    missing = sorted(set(only or []) - set(voices))
    if missing:
        raise ValueError(f"no enrolled voice called {', '.join(missing)} (content-watch voice list)")
    return voices


def save_voice(name: str, vector, *, source: str, span: tuple[float, float], seconds: float) -> Path:
    import numpy as np

    folder = voices_dir()
    folder.mkdir(parents=True, exist_ok=True)
    vector = _normalise(np.asarray(vector, dtype=np.float32)[None, :])[0]
    target = folder / f"{check_name(name)}.json"
    target.write_text(json.dumps({
        "name": name, "model": MODEL_NAME, "print": [round(float(value), 6) for value in vector],
        "source": source, "span": [round(span[0], 2), round(span[1], 2)], "speech_seconds": round(seconds, 1),
        "enrolled": date.today().isoformat(),
    }, indent=1), encoding="utf-8")
    return target
