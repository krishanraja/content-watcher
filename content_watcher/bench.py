"""content-watch bench-speech: the two speech kernels on the same local recording, side by side.

Whisper hears the recording once (or its words are taken from a .transcript.json already made, so nothing is heard
again); then the default kernel (1.5 s window voice prints, k-means) and the sherpa-onnx kernel (pyannote
segmentation and clustering) each say who spoke each word. The report gives how often they agree, how many turns
and speakers each found, and how long each took, with its real-time factor, so Krish can keep one on his own
machine. Local only: it prints, and writes one JSON report beside his recording's other outputs. Nothing is filed,
reported or uploaded, and no enrolled voice is used (naming is the same step for both kernels).
"""

from __future__ import annotations

import json
import time
from datetime import date
from itertools import permutations
from pathlib import Path

from . import transcribe as tx
from .read import audio, sherpa, speakers

CHANGE_TOLERANCE = 1.0  # seconds: a speaker change one kernel puts this close to the other's counts as the same


def mapping(first: list[int], second: list[int], weights: list[float] | None = None) -> dict[int, int]:
    """The one-to-one renaming of `second`'s speakers onto `first`'s that makes them agree most (exhaustive for up
    to 7 speakers a side, greedy beyond). Speakers left over map to nothing."""
    weights = weights or [1.0] * len(first)
    joint: dict[tuple[int, int], float] = {}
    for a, b, weight in zip(first, second, weights):
        joint[(a, b)] = joint.get((a, b), 0.0) + weight
    left, right = sorted(set(first)), sorted(set(second))
    if not left or not right:
        return {}
    if max(len(left), len(right)) <= 7:
        best, best_score = {}, -1.0
        if len(right) <= len(left):
            for chosen in permutations(left, len(right)):
                score = sum(joint.get((a, b), 0.0) for b, a in zip(right, chosen))
                if score > best_score:
                    best, best_score = dict(zip(right, chosen)), score
        else:
            for chosen in permutations(right, len(left)):
                score = sum(joint.get((a, b), 0.0) for a, b in zip(left, chosen))
                if score > best_score:
                    best, best_score = {b: a for a, b in zip(left, chosen)}, score
        return best
    out, used = {}, set()
    for (a, b), _ in sorted(joint.items(), key=lambda item: -item[1]):
        if b not in out and a not in used:
            out[b] = a
            used.add(a)
    return out


def changes(words: list[dict], labels: list[int]) -> list[float]:
    """The times a new speaker starts: the start of each word whose speaker differs from the word before."""
    return [words[index]["start"] for index in range(1, len(words)) if labels[index] != labels[index - 1]]


def _matched(these: list[float], those: list[float], tolerance: float) -> int:
    """How many of `these` have one of `those` within `tolerance`, each of `those` used once."""
    used, hits = set(), 0
    for moment in these:
        best = None
        for index, other in enumerate(those):
            if index not in used and abs(other - moment) <= tolerance and (
                    best is None or abs(other - moment) < abs(those[best] - moment)):
                best = index
        if best is not None:
            used.add(best)
            hits += 1
    return hits


def agreement(words: list[dict], first: list[int], second: list[int], *,
              tolerance: float = CHANGE_TOLERANCE) -> dict:
    """How far two labellings of the same words agree: by words, by speech time, and on where speakers change."""
    if not words:
        return {"words": None, "speech_time": None, "changes_first": 0, "changes_second": 0, "changes_matched": 0,
                "change_agreement": None}
    seconds = [max(word["end"] - word["start"], 0.0) for word in words]
    by_word = mapping(first, second)
    by_time = mapping(first, second, seconds)
    same_word = sum(by_word.get(b) == a for a, b in zip(first, second))
    same_time = sum(weight for a, b, weight in zip(first, second, seconds) if by_time.get(b) == a)
    one, two = changes(words, first), changes(words, second)
    matched = _matched(one, two, tolerance)
    # F1 over change points: 1.0 when both kernels change speaker at the same moments, also 1.0 when neither does.
    f1 = 1.0 if not one and not two else round(2 * matched / (len(one) + len(two)), 3)
    return {
        "words": round(same_word / len(words), 3),
        "speech_time": round(same_time / sum(seconds), 3) if sum(seconds) else None,
        "changes_first": len(one), "changes_second": len(two), "changes_matched": matched,
        "change_agreement": f1, "change_tolerance_seconds": tolerance,
    }


def disagreements(words: list[dict], first: list[int], second: list[int], names_first: list[str],
                  names_second: list[str], *, most: int = 12) -> list[dict]:
    """The longest stretches where the kernels name different speakers (after the best renaming), to listen to."""
    rename = mapping(first, second)
    runs, current = [], None
    for index, word in enumerate(words):
        differs = rename.get(second[index]) != first[index]
        if differs and current is not None and word["start"] - current["end"] < speakers.TURN_PAUSE:
            current["end"], current["words"] = word["end"], current["words"] + 1
            current["text"] += " " + word["word"].strip()
        elif differs:
            current = {"start": word["start"], "end": word["end"], "words": 1, "text": word["word"].strip(),
                       "windows": names_first[first[index]], "sherpa": names_second[second[index]]}
            runs.append(current)
        else:
            current = None
    runs.sort(key=lambda run: run["end"] - run["start"], reverse=True)
    return [{**run, "text": run["text"][:160]} for run in runs[:most]]


def _side(words, labels, found, took: dict, duration: float) -> dict:
    spoken = speakers.turns(words, labels, found.names)
    total = round(sum(took.values()), 2)
    return {
        "speakers": len({found.names[label] for label in labels}) if labels else 0,
        "turns": len(spoken), "seconds": total, "steps": took,
        "rtf": round(total / max(duration, 1e-9), 4),
        "realtime": round(duration / max(total, 1e-9), 1),
    }


def _words_from(path: Path) -> tuple[list[dict], str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    words = data.get("words")
    if not words:
        raise ValueError(f"{path} holds no words (a .transcript.json from content-watch transcribe has them)")
    return words, data.get("model", "unknown")


def bench(path: Path, out: Path, *, count: int | None = None, words_from: Path | None = None,
          model: str = tx.DEFAULT_MODEL, language: str | None = None, say=print, clock=time.monotonic) -> tuple[Path, dict]:
    """Run both kernels over one recording and write <stem>.speech-bench.json into `out` (never overwritten)."""
    import numpy as np

    if not sherpa.available():
        raise ValueError(sherpa.missing_reason())
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{path.stem}.speech-bench.json"
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    if not audio.has_audio_stream(path):
        raise ValueError(f"{path} has no audio stream")
    samples = np.frombuffer(audio.decode_samples(path).tobytes(), dtype=np.float32)
    duration = len(samples) / audio.SAMPLE_RATE
    began = clock()
    if words_from:
        words, model = _words_from(words_from)
        heard_by = f"words from {words_from.name}"
    else:
        say(f"Hearing {tx._clock(duration)} of audio once with Whisper {model} on {audio.threads()} threads...")
        heard = audio.transcribe_samples(samples, model_size=model, language=language, beam_size=tx.DEFAULT_BEAM,
                                         batched=tx.DEFAULT_BATCHED)
        if heard.heard != "words":
            raise RuntimeError(f"Whisper heard no words ({heard.heard_class})")
        words, heard_by = heard.words, f"Whisper {model}"
    whisper_seconds = round(clock() - began, 2)
    say(f"  {len(words)} words. The 1.5 s window kernel...")
    # Each kernel's time includes loading its own models, as it would in a real run.
    first, found_first, took_first = tx.label_speakers(samples, words, duration, count=count, diarizer="windows",
                                                       vad="words", clock=clock)
    say("  The sherpa-onnx kernel...")
    second, found_second, took_second = tx.label_speakers(samples, words, duration, count=count, diarizer="sherpa",
                                                          vad="words", clock=clock)
    report = {
        "source": path.name, "duration": round(duration, 2), "made": date.today().isoformat(),
        "speakers_asked": count, "words": len(words), "heard_by": heard_by,
        "whisper_seconds": whisper_seconds if not words_from else None, "threads": audio.threads(),
        "sherpa_onnx": sherpa.version(),
        "windows": _side(words, first, found_first, took_first, duration),
        "sherpa": _side(words, second, found_second, took_second, duration),
        "agreement": agreement(words, first, second),
        "disagreements": disagreements(words, first, second, found_first.names, found_second.names),
    }
    target.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return target, report


def summary(report: dict) -> list[str]:
    """The report as a few lines for the terminal (numbers only, none of the recording's words)."""
    agree = report["agreement"]
    lines = [f"{report['source']}: {tx._clock(report['duration'])} long, {report['words']} words "
             f"({report['heard_by']}), {report['threads']} threads."]
    for key, title in (("windows", "1.5 s windows"), ("sherpa", "sherpa-onnx")):
        side = report[key]
        lines.append(f"  {title:<14} {side['speakers']} speakers, {side['turns']} turns, {side['seconds']}s "
                     f"(real-time factor {side['rtf']}, {side['realtime']}x real time)")
    if agree["words"] is not None:
        lines.append(f"  Agreement: {round(100 * agree['words'])}% of words, "
                     f"{round(100 * (agree['speech_time'] or 0))}% of speech time; speaker changes "
                     f"{agree['changes_first']} vs {agree['changes_second']}, {agree['changes_matched']} within "
                     f"{agree['change_tolerance_seconds']}s (agreement {agree['change_agreement']}).")
    lines.append(f"  {len(report['disagreements'])} stretches where they differ are in the report, longest first.")
    return lines
