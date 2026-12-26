"""The rebuild sheet: one video as a shot-by-shot skeleton another engine can lay a new cut over.

`content-watch rebuild <file>` reads a video as `content-watch timeline` does and writes `rebuild.json` and
`rebuild.md` beside the timeline. The sheet holds nothing the timeline did not measure: it arranges the same
numbers by shot, so each shot says when it runs, which camera setup it is, what text sits where, how fast it moves
and talks, what its colour grade is and which sound hits land in it. No model looks at a frame, nothing is
uploaded, and a measure the timeline could not take is named in `unmeasured` and left empty here.

`docs/READ_FORMAT.md`, "The rebuild sheet", is the contract for every field.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from pathlib import Path

from .read.render import _clock, _quote
from .timeline import tags

REBUILD_FORMAT = "rebuild-1"
HIT_WINDOW_S = 0.1  # a cut this close to a sound onset or a beat lands on it: three frames at 30 a second
SCREEN_EVENTS = ("appear", "disappear", "change", "flash")


class NotASheet(ValueError):
    """The timeline given cannot be turned into a rebuild sheet; the message says why."""


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2


def _inside(times: list[float], start: float, end: float) -> tuple[int, int]:
    """The slice of a rising list of times that falls at or after `start` and before `end`."""
    return bisect_left(times, start - 1e-9), bisect_left(times, end - 1e-9)


def _nearest(times: list[float], t: float) -> int | None:
    if not times:
        return None
    at = bisect_left(times, t)
    near = [i for i in (at - 1, at) if 0 <= i < len(times)]
    return min(near, key=lambda i: abs(times[i] - t))


def setups(shots: list[dict]) -> list[int | None]:
    """A camera setup number for each shot, counted from 1 in the order the setups first appear. A shot that
    returns to an earlier shot's setup takes that shot's number. None for every shot when the cut finder that
    names setups did not run."""
    if not shots or any("continues" not in shot for shot in shots):
        return [None] * len(shots)
    numbers: list[int] = []
    for shot in shots:
        earlier = shot["continues"]
        if earlier is not None and 0 <= earlier < len(numbers):
            numbers.append(numbers[earlier])
        else:
            numbers.append(max(numbers, default=0) + 1)
    return numbers


def _face(samples: list[dict], start: float, end: float) -> dict | None:
    inside = [sample for sample in samples if start <= sample["t"] < end]
    if not inside:
        return None
    found = [sample for sample in inside if sample.get("height_share") is not None]
    height = _median([sample["height_share"] for sample in found])
    centre = _median([sample["centre_x"] for sample in found if sample.get("centre_x") is not None])
    eyes = _median([sample["eye_line"] for sample in found if sample.get("eye_line") is not None])
    return {
        "samples": len(inside),
        "on_share": round(len(found) / len(inside), 2),
        "framing": tags.framing(height),
        "height_share": round(height, 3) if height is not None else None,
        "centre_x": round(centre, 3) if centre is not None else None,
        "eye_line": round(eyes, 3) if eyes is not None else None,
    }


def _text_boxes(data: dict, start: float, end: float, last: bool) -> list[dict]:
    """The text layouts on screen during a shot, each with the part of the shot it was seen in and its line boxes."""
    duration = (data.get("source") or {}).get("duration_s") or data.get("duration_s") or end
    found = []
    for layout in data.get("screen_text_track") or []:
        first = layout["t"]
        if "until" in layout:
            shown_to = duration if layout["until"] is None else layout["until"]
            if not (first < end and shown_to > start):
                continue
        else:
            # A timeline written before `until` was kept knows only when the layout was first read.
            shown_to = first
            if not start <= first < end:
                continue
        found.append({"from": round(max(start, first), 2), "to": round(min(end, max(shown_to, first)), 2),
                      "first_read_at": first, "carried_in": first < start, "text": layout["text"],
                      "page": layout.get("page"), "lines": layout.get("lines") or [],
                      "words": len(layout.get("words") or [])})
    if data.get("screen_text_track"):
        return found
    # The `ux` profile keeps no track: its stills carry the words they show.
    for entry in data.get("entries") or []:
        boxes = entry.get("text_boxes")
        if boxes and (start <= entry["t"] < end or (last and entry["t"] == end)):
            found.append({"from": entry["t"], "to": entry["t"], "first_read_at": boxes.get("t", entry["t"]),
                          "carried_in": False, "text": entry.get("screen_text", ""), "page": boxes.get("page"),
                          "lines": boxes.get("lines") or [], "words": len(boxes.get("words") or []),
                          "still": entry["index"]})
    return found


def sheet(data: dict) -> dict:
    """The rebuild sheet of one standalone timeline (the dictionary in `timeline.json`). Raises NotASheet for a
    timeline made without the shot measures, which is what `--lean` and a reading's own timeline are."""
    shots = data.get("shots")
    if shots is None:
        raise NotASheet("this timeline holds no shots: it was made with --lean or inside a reading, so make it again "
                        "with `content-watch timeline <file>` or give `content-watch rebuild` the video itself")
    source = data.get("source") or {}
    duration = source.get("duration_s") or data.get("duration_s") or (shots[-1]["end"] if shots else 0.0)
    unmeasured = set(data.get("unmeasured") or [])
    numbers = setups(shots)
    if shots and numbers[0] is None:
        unmeasured.add("camera_setups")
    words = data.get("word_timings") or []
    word_starts = [word["start"] for word in words]
    faces = data.get("face_samples") or []
    event_map = data.get("event_map")
    events = sorted((event_map or {}).get("events") or [], key=lambda event: event["t"])
    event_times = [event["t"] for event in events]
    sound = (event_map or {}).get("sound")
    onsets = (sound or {}).get("onsets") or []
    onset_times = [onset["t"] for onset in onsets]
    beats = (sound or {}).get("beats") or []
    entries = data.get("entries") or []

    rows = []
    cuts_on_hit = cuts_on_beat = 0
    for position, shot in enumerate(shots):
        start, end, seconds = shot["start"], shot["end"], shot["seconds"]
        last = position == len(shots) - 1
        a, b = _inside(word_starts, start, end if not last else end + 1e-6)
        said = [word["word"].strip() for word in words[a:b]]
        a, b = _inside(event_times, start, end if not last else end + 1e-6)
        inside = events[a:b]
        screen = [{key: event[key] for key in ("type", "t", "frame", "frames", "cells", "roi", "magnitude") if key in event}
                  for event in inside if event["type"] in SCREEN_EVENTS]
        holds = [{"t": event["t"], "seconds": event["seconds"]} for event in inside if event["type"] == "hold"]
        a, b = _inside(onset_times, start, end if not last else end + 1e-6)
        onsets_inside = b - a
        hits = [{"t": onset["t"], "into_shot_s": round(onset["t"] - start, 3), "strength": onset["strength"]}
                for onset in onsets[a:b] if onset["strength"] >= 0.5]
        a, b = _inside(beats, start, end if not last else end + 1e-6)
        row_sound = None
        if sound is not None:
            row_sound = {"onsets": onsets_inside, "strong_hits": hits, "beats": [round(t, 3) for t in beats[a:b]]}
            if position:
                near = _nearest(onset_times, start)
                on_hit = near is not None and abs(onset_times[near] - start) <= HIT_WINDOW_S
                row_sound["cut_on_hit"] = ({"t": onsets[near]["t"], "offset_s": round(onsets[near]["t"] - start, 3),
                                            "strength": onsets[near]["strength"]} if on_hit else None)
                cuts_on_hit += on_hit
                near = _nearest(beats, start)
                on_beat = near is not None and abs(beats[near] - start) <= HIT_WINDOW_S
                row_sound["cut_on_beat"] = ({"t": round(beats[near], 3), "offset_s": round(beats[near] - start, 3)}
                                            if on_beat else None)
                cuts_on_beat += on_beat
        row = {
            "index": shot["index"],
            "timing": {"start": start, "end": end, "seconds": seconds,
                       "share_of_film": round(seconds / duration, 4) if duration else None,
                       "cut_in": shot.get("cut_in")},
            "camera": {"setup": numbers[position], "returns_to_shot": shot.get("continues"),
                       "move": shot.get("move"), "face": _face(faces, start, end) if faces else None},
            "text_boxes": _text_boxes(data, start, end, last),
            "said": {"text": " ".join(said), "words": len(said),
                     "first_word_into_shot_s": round(word_starts[_inside(word_starts, start, end)[0]] - start, 3) if said else None},
            "pace": {"seconds": seconds,
                     "words_per_second": round(len(said) / seconds, 2) if seconds > 0 else None,
                     "screen_events": len(screen),
                     "screen_events_per_second": round(len(screen) / seconds, 2) if seconds > 0 and event_map else None,
                     "held_still_s": round(sum(hold["seconds"] for hold in holds), 2) if event_map else None,
                     "motion_energy": shot.get("motion_energy")},
            "grade": shot.get("look"),
            "sound": row_sound,
            "screen_events": screen if event_map else None,
            "holds": holds if event_map else None,
            "stills": [{"index": entry["index"], "t": entry["t"], "file": entry.get("file")}
                       for entry in entries if start <= entry["t"] < end or (last and entry["t"] == end)],
        }
        rows.append(row)

    lengths = [shot["seconds"] for shot in shots]
    minutes = duration / 60 if duration else 0
    cuts = data.get("cuts") or {}
    by_setup: dict[int, list[int]] = {}
    for position, number in enumerate(numbers):
        if number is not None:
            by_setup.setdefault(number, []).append(shots[position]["index"])
    median = _median(lengths)
    summary = {
        "shots": len(shots),
        "cuts": max(0, len(shots) - 1),
        "soft_cuts": sum(1 for shot in shots if (shot.get("cut_in") or {}).get("soft")),
        "camera_setups": len(by_setup) if by_setup else None,
        "median_shot_s": round(median, 2) if median is not None else None,
        "mean_shot_s": round(sum(lengths) / len(lengths), 2) if lengths else None,
        "shortest_shot_s": min(lengths) if lengths else None,
        "longest_shot_s": max(lengths) if lengths else None,
        "cuts_per_minute": round(max(0, len(shots) - 1) / minutes, 1) if minutes else None,
        "words": len(words),
        "words_per_minute": round(len(words) / minutes, 1) if minutes and words else None,
        "text_layouts": len(data.get("screen_text_track") or []),
        "bpm": (sound or {}).get("bpm"),
        "beat_confidence": (sound or {}).get("beat_confidence"),
        "strong_sound_hits": len((sound or {}).get("strong_onsets") or []) if sound is not None else None,
        "cuts_on_a_sound_hit": cuts_on_hit if sound is not None else None,
        "cuts_on_a_beat": cuts_on_beat if sound is not None and beats else None,
    }
    return {
        "format": REBUILD_FORMAT,
        "made_from": {"timeline_format": data.get("format"), "profile": data.get("profile")},
        "source": {key: source.get(key) for key in ("file", "sha256", "bytes", "width", "height", "has_audio", "fps")}
        | {"duration_s": duration},
        "cut_finder": cuts.get("finder"),
        "summary": summary,
        "camera_setups": [{"setup": number, "shots": found, "seconds": round(sum(
            shot["seconds"] for shot in shots if shot["index"] in set(found)), 2)} for number, found in sorted(by_setup.items())],
        "not_cuts": cuts.get("not_cuts"),
        "sound": None if sound is None else {key: sound.get(key) for key in ("bpm", "beat_confidence", "beat_reason", "beats",
                                                                              "strong_onsets") if key in sound},
        "shots": rows,
        "unmeasured": sorted(unmeasured),
    }


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


def _percent(share: float | None) -> str:
    return "?" if share is None else f"{round(share * 100)}%"


def render_md(found: dict) -> str:
    """The sheet in plain words: what the film is, then one block a shot."""
    source, summary = found["source"], found["summary"]
    lines = [
        f"# Rebuild sheet: {source.get('file') or 'video'}",
        "",
        "This sheet is the skeleton of one video, shot by shot, for laying a new cut over the same shape. Every "
        "number was measured on this machine from the file. No model looked at a frame and nothing was uploaded. "
        "Times are minutes and seconds from the start of the film. Positions are shares of the picture: how far "
        "from the left edge, then how far down from the top. A camera setup is one camera position, so two shots "
        "with the same setup number were filmed from the same place.",
        "",
        "## The whole film",
        f"- Length: {_clock(source['duration_s'])} ({source['duration_s']} s), {source.get('width')} x "
        f"{source.get('height')} pixels, {source.get('fps')} frames a second.",
        f"- Shots: {summary['shots']}, with {_count(summary['cuts'], 'cut')} between them ({summary['soft_cuts']} soft, "
        "which is how a punch-in at the same angle reads)."
        + (f" Camera setups: {summary['camera_setups']}." if summary["camera_setups"] is not None else ""),
    ]
    if summary["median_shot_s"] is not None:
        lines.append(f"- Shot length: median {summary['median_shot_s']} s, shortest {summary['shortest_shot_s']} s, "
                     f"longest {summary['longest_shot_s']} s."
                     + (f" That is {summary['cuts_per_minute']} cuts a minute." if summary["cuts_per_minute"] is not None else ""))
    if summary["words_per_minute"] is not None:
        lines.append(f"- Speech: {summary['words']} words, {summary['words_per_minute']} a minute.")
    if summary["strong_sound_hits"] is not None:
        beat = (f"a steady beat at {summary['bpm']} beats a minute (confidence {summary['beat_confidence']} out of 1)"
                if summary["bpm"] else "no steady beat")
        lines.append(f"- Sound: {beat}, {_count(summary['strong_sound_hits'], 'strong hit')}. Cuts that land within "
                     f"{HIT_WINDOW_S} s of a sound onset: {summary['cuts_on_a_sound_hit']} of {summary['cuts']}"
                     + (f". Cuts on a beat: {summary['cuts_on_a_beat']}." if summary["cuts_on_a_beat"] is not None else "."))
    if found["camera_setups"]:
        lines.append("- Setups: " + "; ".join(
            f"setup {row['setup']} is {'shot' if len(row['shots']) == 1 else 'shots'} "
            f"{', '.join(str(index + 1) for index in row['shots'][:20])} ({row['seconds']} s)"
            for row in found["camera_setups"][:20]) + ".")
    if found.get("not_cuts"):
        lines.append("- Sudden changes that are not cuts: " + ", ".join(
            f"{'light flash' if n['kind'] == 'flash' else 'fast move'} at {_clock(n['t'])}" for n in found["not_cuts"][:40]) + ".")
    if found["unmeasured"]:
        lines.append("- Not measured for this film: " + ", ".join(found["unmeasured"]) + ".")
    lines += ["", "## Shot by shot"]
    for row in found["shots"]:
        timing, camera, pace = row["timing"], row["camera"], row["pace"]
        lines += ["", f"### Shot {row['index'] + 1}: {_clock(timing['start'])} to {_clock(timing['end'])} ({timing['seconds']} s)"]
        bits = []
        if camera["setup"] is not None:
            bits.append(f"setup {camera['setup']}"
                        + (f", back to the setup of shot {camera['returns_to_shot'] + 1}" if camera["returns_to_shot"] is not None else ""))
        if (timing.get("cut_in") or {}).get("soft"):
            bits.append("a soft cut in")
        if camera.get("move"):
            bits.append(camera["move"].replace("_", " "))
        face = camera.get("face")
        if face and face["framing"]:
            bits.append(f"a face in {_percent(face['on_share'])} of the frames checked, {face['framing']} framing, "
                        f"{_percent(face['height_share'])} of the picture's height, centred {_percent(face['centre_x'])} "
                        f"from the left, eyes {_percent(face['eye_line'])} down")
        elif face:
            bits.append("no face found")
        if bits:
            lines.append("- Camera: " + "; ".join(bits) + ".")
        for box in row["text_boxes"][:8]:
            where = "; ".join(f"\"{_quote(line['text'], 60)}\" {_percent(line['x'])} from the left, {_percent(line['y'])} down, "
                              f"{round(line['size'] * 100, 1)}% tall" for line in box["lines"][:6])
            lines.append(f"- Text from {_clock(box['from'])} to {_clock(box['to'])}"
                         + (" (already on screen when the shot starts)" if box["carried_in"] else "") + f": {where}")
        if len(row["text_boxes"]) > 8:
            lines.append(f"- … {len(row['text_boxes']) - 8} more text layouts in rebuild.json")
        said = row["said"]
        if said["words"]:
            lines.append(f"- Said ({said['words']} words, {pace['words_per_second']} a second): \"{_quote(said['text'], 300)}\"")
        energy = pace.get("motion_energy")
        pace_bits = []
        if energy:
            pace_bits.append(f"motion {energy['mean']} grey levels a frame on average (peak {energy['peak']}), still "
                             f"{_percent(energy['still_share'])} of the time")
        if pace["screen_events_per_second"] is not None:
            pace_bits.append(_count(pace["screen_events"], "screen event"))
        if pace["held_still_s"]:
            pace_bits.append(f"held still for {pace['held_still_s']} s")
        if pace_bits:
            lines.append("- Pace: " + "; ".join(pace_bits) + ".")
        grade = row.get("grade")
        if grade:
            lines.append(f"- Grade: brightness {grade['luma']}, contrast {grade['contrast']} (both 0 to 255), saturation "
                         f"{grade['saturation']} (0 to 1), warmth {grade['warmth']} (red minus blue)"
                         + (", black and white" if grade["bw_share"] >= 0.5 else "") + ".")
        sound = row.get("sound")
        if sound:
            sound_bits = []
            if sound.get("cut_on_hit"):
                sound_bits.append(f"the cut in lands {abs(sound['cut_on_hit']['offset_s'])} s "
                                  f"{'before' if sound['cut_on_hit']['offset_s'] > 0 else 'after'} a sound onset"
                                  if sound["cut_on_hit"]["offset_s"] else "the cut in lands on a sound onset")
            if sound.get("cut_on_beat"):
                sound_bits.append("the cut in is on a beat")
            if sound["strong_hits"]:
                sound_bits.append("strong hits at " + ", ".join(_clock(hit["t"]) for hit in sound["strong_hits"][:12]))
            if sound["beats"]:
                sound_bits.append(_count(len(sound["beats"]), "beat"))
            if sound_bits:
                lines.append("- Sound: " + "; ".join(sound_bits) + ".")
        for event in (row.get("screen_events") or [])[:10]:
            where = f" in {', '.join(event['cells'])}" if event.get("cells") else ""
            lines.append(f"- {_clock(event['t'])}: {event['type']}{where}")
        if len(row.get("screen_events") or []) > 10:
            lines.append(f"- … {len(row['screen_events']) - 10} more screen events in rebuild.json")
        if row["stills"]:
            lines.append("- Stills: " + ", ".join(f"{still['index']:02d}" for still in row["stills"][:20]) + ".")
    lines.append("")
    return "\n".join(lines)


def load_timeline(path: Path) -> dict:
    """A `timeline.json` already written, read back."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise NotASheet(f"{path} could not be read as a timeline: {exc}") from exc
    if not isinstance(data, dict) or "entries" not in data:
        raise NotASheet(f"{path} is not a timeline.json written by content-watch timeline")
    return data


def write(folder: Path, name: str, data: dict, text: str) -> tuple[Path, Path]:
    """`<name>.json` and `<name>.md` into `folder`, never over a file that is already there."""
    json_path, md_path = Path(folder) / f"{name}.json", Path(folder) / f"{name}.md"
    for path in (json_path, md_path):
        if path.exists():
            raise FileExistsError(f"{path} already exists")
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    md_path.write_text(text, encoding="utf-8")
    return json_path, md_path


def timeline_for(path: Path, out: Path, **options) -> tuple[Path, dict]:
    """The folder and the timeline to work from: a `timeline.json` given is read where it is, and a video is read
    into its own new folder under `out`, as `content-watch timeline` reads it."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        return path.parent, load_timeline(path)
    from .timeline import build_standalone

    folder, built = build_standalone(path, out, **options)
    return folder, built.data


def build(path: Path, out: Path, **options) -> tuple[Path, dict]:
    """`content-watch rebuild`: the sheet for a video, or for a `timeline.json` already made, written beside the
    timeline as rebuild.json and rebuild.md. Returns the folder and the sheet."""
    folder, data = timeline_for(path, out, **options)
    found = sheet(data)
    write(folder, "rebuild", found, render_md(found))
    return folder, found
