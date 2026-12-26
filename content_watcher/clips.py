"""Proposed clips: the stretches of a long recording that measure strongest, with where each starts and ends.

`content-watch clips <file>` reads a recording as `content-watch timeline` does and writes `clips.json` and
`clips.md` beside the timeline. A clip is a run of whole spoken sentences, so it never starts or stops inside one.
Its score is built only from what was measured in it, set against the same measure over the whole recording: how
fast the words come while someone is speaking, how much happens on screen, how many strong sound hits there are
and how much the picture moves. What happens on screen and the sound hits are counted over the clip together with
half of the pause on either side of it, so a clip never looks busier than the recording only because it was cut to
the edges of its sentences. A count within one event of the recording's own rate is taken as that rate, because
where a clip is cut can by itself move the count by one. No model reads the words or looks at a frame, nothing is uploaded, and nothing is made up: a recording with
no spoken sentences, no stretch of the asked length, or no stretch above its own average gets an empty list and a
sentence saying why.

`docs/READ_FORMAT.md`, "Proposed clips", is the contract for every field.
"""

from __future__ import annotations

from bisect import bisect_left
from pathlib import Path

from .read.render import _clock, _quote

CLIPS_FORMAT = "clips-1"
MIN_S = 15.0
MAX_S = 60.0
COUNT = 5
RATIO_CAP = 2.0  # a clip twice as busy as the whole recording scores the most a measure can give
AVERAGE = 0.5  # the score of a stretch that measures exactly as the whole recording does
CUT_NEAR_S = 0.3
EVENT_SLACK = 1  # events: how far a count may sit from the recording's rate and still be the average
LABEL_CHARS = 80
SCREEN_EVENTS = ("cut", "flash", "appear", "disappear", "change")
MEASURES = ("speech", "screen_events", "sound_hits", "motion")


def _count(times: list[float], start: float, end: float) -> int:
    """How many of a rising list of times fall at or after `start` and before `end`."""
    return bisect_left(times, end - 1e-9) - bisect_left(times, start - 1e-9)


def _motion(shots: list[dict], start: float, end: float, ends: list[float] | None = None) -> float | None:
    """The mean motion energy between two times: each shot's mean, weighted by how long the stretch spends in it.
    `ends` is every shot's end time in order, which lets a long recording skip straight to the first shot that
    reaches the stretch."""
    total = weight = 0.0
    for shot in shots[bisect_left(ends, start) if ends else 0:]:
        if shot["start"] >= end:
            break
        energy = shot.get("motion_energy")
        overlap = min(end, shot["end"]) - max(start, shot["start"])
        if energy and overlap > 0:
            total += energy["mean"] * overlap
            weight += overlap
    return total / weight if weight else None


def _reaches(sentences: list[dict], duration: float) -> list[float]:
    """Where each sentence's share of the recording starts, with the recording's end as the last entry: every pause
    is split down the middle between the sentences either side of it, and the first and last sentences take the
    silence before and after them. The shares cover the whole recording once, so events counted over a run of
    shares compare fairly with events counted over the whole recording."""
    if not sentences:
        return []
    edges = [0.0]
    for before, after in zip(sentences, sentences[1:]):
        edges.append(max(edges[-1], (before["end"] + after["start"]) / 2))
    edges.append(max(edges[-1], duration, sentences[-1]["end"]))
    return edges


def _event_rate(count: int, seconds: float, whole_rate: float) -> float:
    """Events for each second of a stretch. Where the stretch begins and ends can by itself move the count by one
    event either way, so a count within one event of what the recording's own rate gives for that many seconds is
    the recording's rate exactly: one event more or fewer is where the clip was cut, not something that happened."""
    if abs(count - whole_rate * seconds) <= EVENT_SLACK + 1e-9:
        return whole_rate
    return count / seconds


def baselines(data: dict) -> tuple[dict, list[str]]:
    """Each measure over the whole recording, and the names of the measures that could not be taken. A measure
    whose whole-recording value is zero cannot rank anything, so it is named as not taken too."""
    source = data.get("source") or {}
    duration = source.get("duration_s") or data.get("duration_s") or 0.0
    words = data.get("word_timings") or []
    sentences = data.get("sentences") or []
    event_map = data.get("event_map")
    sound = (event_map or {}).get("sound")
    spoken = len(words) if words else sum(len(sentence["text"].split()) for sentence in sentences)
    speaking = sum(sentence["end"] - sentence["start"] for sentence in sentences if sentence["end"] > sentence["start"])
    whole: dict = {}
    unmeasured: list[str] = []
    if duration <= 0:
        return whole, list(MEASURES)
    if spoken and speaking > 0:
        # Words for each second of speaking, pauses left out: a clip is cut to the edges of its sentences, so a
        # rate over its whole length would beat the recording's just by leaving the pauses either side behind.
        whole["speech"] = spoken / speaking
    else:
        unmeasured.append("speech")
    events = [event for event in (event_map or {}).get("events") or [] if event["type"] in SCREEN_EVENTS]
    if event_map and events:
        whole["screen_events"] = len(events) / duration
    else:
        unmeasured.append("screen_events")
    strong = (sound or {}).get("strong_onsets") or []
    if strong:
        whole["sound_hits"] = len(strong) / duration
    else:
        unmeasured.append("sound_hits")
    motion = _motion(data.get("shots") or [], 0.0, duration)
    if motion:
        whole["motion"] = motion
    else:
        unmeasured.append("motion")
    return whole, unmeasured


def propose(data: dict, *, min_s: float = MIN_S, max_s: float = MAX_S, count: int = COUNT) -> dict:
    """The proposed clips of one standalone timeline (the dictionary in `timeline.json`): at most `count` runs of
    whole sentences between `min_s` and `max_s` long that do not overlap, strongest first."""
    if min_s <= 0 or max_s < min_s:
        raise ValueError("the shortest clip must be longer than zero and no longer than the longest")
    if count < 1:
        raise ValueError("ask for at least one clip")
    source = data.get("source") or {}
    duration = source.get("duration_s") or data.get("duration_s") or 0.0
    sentences = sorted((s for s in data.get("sentences") or [] if s.get("text") and s["end"] > s["start"]),
                       key=lambda s: s["start"])
    words = data.get("word_timings") or []
    word_starts = [word["start"] for word in words]
    event_map = data.get("event_map")
    event_times = sorted(event["t"] for event in (event_map or {}).get("events") or [] if event["type"] in SCREEN_EVENTS)
    strong = sorted(((event_map or {}).get("sound") or {}).get("strong_onsets") or [])
    shots = sorted(data.get("shots") or [], key=lambda shot: shot["start"])
    shot_ends = [shot["end"] for shot in shots]
    cut_times = [shot["start"] for shot in shots[1:]]
    whole, unmeasured = baselines(data)
    result = {
        "format": CLIPS_FORMAT,
        "source": {key: source.get(key) for key in ("file", "sha256", "width", "height", "has_audio", "fps")} | {"duration_s": duration},
        "settings": {"min_s": min_s, "max_s": max_s, "count": count},
        "method": ("Every run of whole spoken sentences between the shortest and the longest length is a candidate. "
                   "Speech is words for each second of speaking, with the pauses between sentences left out. "
                   "Screen events and sound hits are counted for each second of the clip and half of the pause on "
                   "either side of it, because the recording's own rate includes its pauses. "
                   "A count within one event of what the recording's rate gives for that long is taken as the "
                   "recording's rate, because where a clip is cut can move the count by one. "
                   "Each measure is the candidate's rate divided by the whole recording's rate, capped at "
                   f"{RATIO_CAP:g} and halved, so {AVERAGE} is the recording's own average. The score is the mean "
                   "of the measures that could be taken. Only candidates above the average are kept, strongest "
                   "first, and no two overlap."),
        "recording": {"sentences": len(sentences), **{name: round(value, 4) for name, value in whole.items()}},
        "measured": [name for name in MEASURES if name in whole],
        "unmeasured": unmeasured,
        "candidates": 0,
        "clips": [],
    }

    def empty(reason: str) -> dict:
        result["reason"] = reason
        return result

    if not sentences:
        return empty("No spoken sentences were heard in this recording, so there is nothing to build a clip from.")
    if not whole:
        return empty("None of the four measures could be taken over the whole recording, so no stretch can be scored.")

    sentence_words = [len(sentence["text"].split()) for sentence in sentences]
    reaches = _reaches(sentences, duration)
    candidates = []
    for i, first in enumerate(sentences):
        spoken = 0
        speaking = 0.0
        for j in range(i, len(sentences)):
            last = sentences[j]
            length = last["end"] - first["start"]
            spoken += sentence_words[j]
            speaking += last["end"] - last["start"]
            if length > max_s + 1e-9:
                break
            if length < min_s - 1e-9:
                continue
            start, end = first["start"], last["end"]
            raw = {}
            if "speech" in whole:
                raw["speech"] = (_count(word_starts, start, end) if words else spoken) / speaking
            # A clip is cut to the edges of its sentences and so leaves the pauses either side behind. Counting
            # events over its own length would beat the recording's rate, which includes every pause, wherever
            # events sit near speech. They are counted over the clip's share of the recording instead.
            share_start, share_end = reaches[i], reaches[j + 1]
            share = share_end - share_start
            until = float("inf") if j == len(sentences) - 1 else share_end
            if "screen_events" in whole and share > 0:
                raw["screen_events"] = _event_rate(_count(event_times, share_start, until), share, whole["screen_events"])
            if "sound_hits" in whole and share > 0:
                raw["sound_hits"] = _event_rate(_count(strong, share_start, until), share, whole["sound_hits"])
            if "motion" in whole:
                moved = _motion(shots, start, end, shot_ends)
                if moved is not None:
                    raw["motion"] = moved
            if not raw:
                continue
            ratios = [raw[name] / whole[name] for name in raw]
            candidates.append({"i": i, "j": j, "start": start, "end": end, "raw": raw,
                               "score": sum(min(RATIO_CAP, ratio) / RATIO_CAP for ratio in ratios) / len(ratios),
                               "uncapped": sum(ratios) / len(ratios)})
    result["candidates"] = len(candidates)
    if not candidates:
        return empty(f"No run of whole sentences lasts between {min_s:g} and {max_s:g} seconds, so no clip is proposed.")
    # Two stretches at the cap score the same: the one that is further over the recording's average goes first.
    above = sorted((c for c in candidates if c["score"] > AVERAGE + 1e-9),
                   key=lambda c: (-round(c["score"], 6), -c["uncapped"], c["start"]))
    if not above:
        return empty("No stretch measures above the recording's own average, so no clip is proposed.")
    chosen: list[dict] = []
    for candidate in above:
        if len(chosen) >= count:
            break
        if all(candidate["end"] <= other["start"] or candidate["start"] >= other["end"] for other in chosen):
            chosen.append(candidate)
    for rank, candidate in enumerate(chosen, start=1):
        i, j, start, end = candidate["i"], candidate["j"], candidate["start"], candidate["end"]
        text = " ".join(sentence["text"] for sentence in sentences[i:j + 1])
        near = min(cut_times, key=lambda t: abs(t - start), default=None)
        result["clips"].append({
            "rank": rank,
            "start": round(start, 2),
            "end": round(end, 2),
            "seconds": round(end - start, 2),
            "label": _quote(sentences[i]["text"], LABEL_CHARS),
            "score": round(candidate["score"], 3),
            "measures": {name: {"clip": round(value, 4), "recording": round(whole[name], 4),
                                "ratio": round(value / whole[name], 2)} for name, value in candidate["raw"].items()},
            "sentences": j - i + 1,
            "said": text,
            "pause_before_s": round(start - sentences[i - 1]["end"], 2) if i else None,
            "pause_after_s": round(sentences[j + 1]["start"] - end, 2) if j + 1 < len(sentences) else None,
            "starts_on_cut": near is not None and abs(near - start) <= CUT_NEAR_S,
        })
    return result


WORDS = {"speech": "words for each second of speaking", "screen_events": "screen events a second", "sound_hits": "strong sound hits a second",
         "motion": "grey levels of movement a frame"}


def render_md(found: dict) -> str:
    """The proposals in plain words."""
    source, settings = found["source"], found["settings"]
    lines = [
        f"# Proposed clips: {source.get('file') or 'recording'}",
        "",
        "These are the stretches of the recording that measure strongest, each a run of whole spoken sentences "
        f"between {settings['min_s']:g} and {settings['max_s']:g} seconds long. The score runs from 0 to 1 and "
        f"{AVERAGE} is the recording's own average. It is built only from what was measured on this machine: no "
        "model read the words or looked at a frame, and nothing was uploaded. A high score says a stretch is busier "
        "than the rest of the recording. It does not say the stretch is good.",
        "",
        f"Recording: {_clock(source['duration_s'])} long, {found['recording']['sentences']} sentences. Measures used: "
        + (", ".join(name.replace("_", " ") for name in found["measured"]) or "none") + "."
        + (" Measures that could not be taken: " + ", ".join(name.replace("_", " ") for name in found["unmeasured"]) + "."
           if found["unmeasured"] else ""),
        "",
    ]
    if not found["clips"]:
        lines += ["No clip is proposed. " + found.get("reason", ""), ""]
        return "\n".join(lines)
    for clip in found["clips"]:
        lines += [f"## {clip['rank']}. {_clock(clip['start'])} to {_clock(clip['end'])} ({clip['seconds']} s), score {clip['score']}",
                  f"Starts: \"{clip['label']}\""]
        for name, measure in clip["measures"].items():
            lines.append(f"- {measure['clip']} {WORDS[name]}, against {measure['recording']} over the whole recording "
                         f"({measure['ratio']} times).")
        edges = []
        if clip["pause_before_s"] is not None:
            edges.append(f"a pause of {clip['pause_before_s']} s before it")
        if clip["pause_after_s"] is not None:
            edges.append(f"a pause of {clip['pause_after_s']} s after it")
        if clip["starts_on_cut"]:
            edges.append("it starts on a cut")
        if edges:
            lines.append("- Edges: " + "; ".join(edges) + ".")
        lines += [f"- Said: \"{_quote(clip['said'], 400)}\"", ""]
    return "\n".join(lines)


def build(path: Path, out: Path, *, min_s: float = MIN_S, max_s: float = MAX_S, count: int = COUNT,
          **options) -> tuple[Path, dict]:
    """`content-watch clips`: the proposals for a recording, or for a `timeline.json` already made, written beside
    the timeline as clips.json and clips.md. Returns the folder and the proposals."""
    from . import rebuild

    folder, data = rebuild.timeline_for(path, out, **options)
    found = propose(data, min_s=min_s, max_s=max_s, count=count)
    rebuild.write(folder, "clips", found, render_md(found))
    return folder, found
