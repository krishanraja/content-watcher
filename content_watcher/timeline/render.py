"""A timeline as plain text: one line a still, written for a model or a session to read instead of frames."""

from __future__ import annotations

from ..read.render import _clock, _quote


def timeline_lines(data: dict, heading: str = "##", links: dict[str, str] | None = None) -> list[str]:
    counts = data["counts"]
    out = ["", f"{heading} Timeline: {counts['stills']} stills ({counts['images']} pictures), {data['profile']} profile"]
    out.append("Each line: time, still, why it was taken, what was said around it, words on screen, tags. "
               "Tags are rules over what was measured, not a picture model.")
    words = data.get("words") or {}
    if words.get("agreement") is not None:
        out.append(f"Captions and transcription agree on {int(words['agreement'] * 100)}% of words.")
    if data.get("ux_signals"):
        out.append("UX signals: " + "; ".join(
            f"{_clock(hit['t'])} {hit['signal']} (\"{hit['term']}\", still {hit['index']:02d})" for hit in data["ux_signals"][:40]
        ) + ".")
    if data.get("post_tags"):
        out.append("Post: " + " ".join(data["post_tags"][:30]))
    for entry in data["entries"]:
        bits = [f"[{_clock(entry['t'])}] still {entry['index']:02d}"
                + (f" (same picture as {entry['same_as']:02d})" if entry.get("same_as") else ""),
                ", ".join(entry["triggers"])]
        if entry.get("said"):
            bits.append(f"said: \"{_quote(entry['said'], 240)}\"")
        if entry.get("screen_text"):
            bits.append(f"screen: \"{_quote(entry['screen_text'], 160)}\"")
        if links and links.get(entry.get("file") or ""):
            bits.append(f"still: {links[entry['file']]}")
        rest = [tag for tag in entry["tags"] if not tag.startswith("trigger:")]
        if rest:
            bits.append("tags: " + " ".join(rest))
        out.append(" | ".join(bits))
    if data.get("unmeasured"):
        out.append("Not measured for this timeline: " + ", ".join(data["unmeasured"]) + ".")
    return out


def _percent(share: float) -> str:
    return f"{round(share * 100)}%"


def measure_lines(data: dict, heading: str = "##") -> list[str]:
    """What the standalone timeline measured beyond its stills, as plain text: the shots with their camera setup,
    grade and motion, the sudden changes that are not cuts, the sound's beat and hits, the screen events, and where
    the words on screen sit. Empty for a timeline made without those measures."""
    out: list[str] = []
    shots = data.get("shots") or []
    if shots:
        cuts = data.get("cuts") or {}
        finder = "the change between consecutive frames" if cuts.get("finder") == "frame_difference" else "ffmpeg's scene score"
        out += ["", f"{heading} Shots: {len(shots)}, cut by {finder}",
                "Grade: brightness and contrast are on a 0 to 255 scale, saturation runs from 0 to 1, and warmth is "
                "red minus blue (below zero is a cool picture). Motion is the mean change between frames in grey levels."]
        for shot in shots[:150]:
            bits = [f"{shot['index'] + 1}. {_clock(shot['start'])}–{_clock(shot['end'])}"]
            if (shot.get("cut_in") or {}).get("soft"):
                bits.append("a soft cut in, as a punch-in at the same angle gives")
            if shot.get("continues") is not None:
                bits.append(f"back to the camera setup of shot {shot['continues'] + 1}")
            if shot.get("move"):
                bits.append(shot["move"].replace("_", " "))
            look = shot.get("look")
            if look:
                bits.append(f"grade: brightness {look['luma']}, contrast {look['contrast']}, saturation "
                            f"{look['saturation']}, warmth {look['warmth']}"
                            + (", black and white" if look["bw_share"] >= 0.5 else ""))
            energy = shot.get("motion_energy")
            if energy:
                bits.append(f"motion {energy['mean']} (peak {energy['peak']}, still {_percent(energy['still_share'])} of the time)")
            out.append(", ".join(bits))
        if len(shots) > 150:
            out.append(f"… {len(shots) - 150} more shots in timeline.json")
        if cuts.get("not_cuts"):
            out.append("Sudden changes that are not cuts: " + ", ".join(
                f"{'light flash' if n['kind'] == 'flash' else 'fast move'} at {_clock(n['t'])}" for n in cuts["not_cuts"][:40]) + ".")
    event_map = data.get("event_map")
    if event_map:
        counts = event_map["counts"]
        out += ["", f"{heading} Screen events on a {event_map['grid']} grid",
                "Cells are named by row and column from the top left, so r0c0 is the top left cell. "
                + ", ".join(f"{count} {kind}" for kind, count in counts.items()) + "."]
        sound = event_map.get("sound")
        if sound:
            if sound.get("bpm"):
                out.append(f"Sound: a steady beat at {sound['bpm']} beats a minute ({len(sound['beats'])} beats, "
                           f"confidence {sound['beat_confidence']} out of 1), {len(sound['onsets'])} onsets.")
            else:
                out.append(f"Sound: no steady beat was found, {len(sound['onsets'])} onsets.")
            if sound.get("strong_onsets"):
                out.append("Strongest sound hits: " + ", ".join(_clock(t) for t in sound["strong_onsets"][:40]) + ".")
        for window in event_map["windows"][:60]:
            hits = f", sound hits at {', '.join(_clock(t) for t in window['onsets'][:6])}" if window.get("onsets") else ""
            out.append(f"[{_clock(window['start'])}–{_clock(window['end'])}] {'; '.join(window['what'][:8])}{hits}")
        if len(event_map["windows"]) > 60:
            out.append(f"… {len(event_map['windows']) - 60} more windows in timeline.json")
    track = data.get("screen_text_track") or []
    if track:
        out += ["", f"{heading} Words on screen, with where they sit",
                "Each line of text: how far its left edge is from the left of the picture, how far its top is from "
                "the top, and its height, all as shares of the picture."]
        for sample in track[:60]:
            lines = "; ".join(f"\"{_quote(line['text'], 80)}\" {_percent(line['x'])} from the left, {_percent(line['y'])} "
                              f"down, {round(line['size'] * 100, 1)}% tall" for line in sample["lines"][:6])
            out.append(f"[{_clock(sample['t'])}] {lines}")
        if len(track) > 60:
            out.append(f"… {len(track) - 60} more in timeline.json")
    return out


def render_timeline_md(data: dict, links: dict[str, str] | None = None, intro: list[str] | None = None) -> str:
    """The timeline as a file; with `links` (a still's file to its Drive link) each line links its picture, and
    `intro` lines go under the title."""
    source = data.get("source") or {}
    lines = [f"# Timeline: {source.get('file', 'video')}", ""]
    if intro:
        lines += [*intro, ""]
    lines.append(f"{data['duration_s']} s, profile {data['profile']} ({data.get('profile_reason') or 'asked for'}).")
    words = data.get("words") or {}
    heard = data.get("heard")
    lines.append(f"Words from {words.get('source', 'none')}" + (f" ({heard['heard_class']})" if heard else "") + ".")
    lines.append("Each line links the still of that moment in Drive." if links else
                 "Stills are in the stills folder beside this file; nothing here was uploaded.")
    lines += timeline_lines(data, links=links)
    lines += measure_lines(data)
    if data.get("sentences"):
        lines += ["", "## Everything that was said"]
        lines += [f"[{_clock(s['start'])}] {s['text']}" for s in data["sentences"]]
    return "\n".join(lines).strip() + "\n"
