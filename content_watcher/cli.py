"""content-watch: fetch, read, timeline, rebuild, clips, match, cuts, events, audio, transcribe, bench-speech,
bench-cuts, voice, watch and doctor."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import Config


def _fetch(args: argparse.Namespace) -> int:
    from .fetch import fetch

    result = fetch(args.url, Path(args.out).expanduser().resolve(), Config.load())
    for attempt in result.attempts:
        print(f"  {attempt.method}: {attempt.outcome}")
    if result.post is None:
        print(f"Failed: {result.status_class} ({result.detail})")
        return 2
    post = result.post
    print(f"Got a {post.platform} {post.infer_shape()} by {post.author or 'unknown'} with {len(post.media)} file(s):")
    for path in post.media:
        print(f"  {path}")
    return 0


def _read(args: argparse.Namespace) -> int:
    from .read import read_path

    readings = read_path(Path(args.path).expanduser().resolve(), out=Path(args.out).expanduser().resolve(),
                         whisper_model=args.whisper or Config.load().whisper_model)
    for reading in readings:
        print(f"{reading.shape} {reading.sha256[:12]}: heard {reading.read.get('heard')}, "
              f"{len(reading.read_md)} characters")
        print(f"  {reading.folder / 'read.md'}")
    return 0


def _timeline(args: argparse.Namespace) -> int:
    """A timeline of one file on its own: written only to --out, never filed, reported or uploaded."""
    from .timeline import build_standalone

    folder, built = build_standalone(
        Path(args.path).expanduser().resolve(), Path(args.out).expanduser().resolve(), profile=args.profile,
        whisper_model=args.whisper or Config.load().whisper_model, max_stills=args.max, measures=not args.lean,
    )
    data = built.data
    print(f"{data['counts']['stills']} stills ({data['counts']['images']} pictures), profile {data['profile']}, "
          f"{len(data['ux_signals'])} UX signals")
    if "shots" in data:
        counts = (data.get("event_map") or {}).get("counts") or {}
        print(f"{len(data['shots'])} shots, {len(data['word_timings'])} timed words, "
              f"{len(data['screen_text_track'])} screen text layouts, {sum(counts.values())} screen events")
    print(f"  {folder / 'timeline.md'}")
    print(f"  {folder / 'stills'}")
    return 0


def _reading_options(args: argparse.Namespace) -> dict:
    """What `rebuild` and `clips` pass on when they are given a video and have to read it first."""
    return {"profile": args.profile, "whisper_model": args.whisper or Config.load().whisper_model,
            "max_stills": args.max, "budget_s": args.budget}


def _budget_message(stage: Exception) -> str:
    return (f"Failed: reading the video ran past its time budget while working on its {stage}. Give it longer with "
            "--budget SECONDS, for example --budget 3600.")


def _rebuild(args: argparse.Namespace) -> int:
    """One video as a shot-by-shot rebuild sheet: local only, never filed, reported or uploaded."""
    from . import rebuild
    from .timeline import TimelineBudget

    path = Path(args.path).expanduser().resolve()
    try:
        folder, found = rebuild.build(path, Path(args.out).expanduser().resolve(),
                                      **({} if path.suffix.lower() == ".json" else _reading_options(args)))
    except TimelineBudget as stage:
        print(_budget_message(stage))
        return 2
    except (ValueError, FileExistsError, RuntimeError, OSError) as exc:
        print(f"Failed: {exc}")
        return 2
    summary = found["summary"]
    print(f"{summary['shots']} shots"
          + (f" on {summary['camera_setups']} camera setups" if summary["camera_setups"] is not None else "")
          + f", {summary['text_layouts']} text layouts, {summary['words']} timed words"
          + (f", {summary['strong_sound_hits']} strong sound hits" if summary["strong_sound_hits"] is not None else ""))
    if found["unmeasured"]:
        print("Not measured: " + ", ".join(found["unmeasured"]))
    print(f"  {folder / 'rebuild.md'}")
    print(f"  {folder / 'rebuild.json'}")
    return 0


def _clips(args: argparse.Namespace) -> int:
    """The strongest stretches of a long recording, from measurements alone: local only, never uploaded."""
    from . import clips, rebuild
    from .timeline import TimelineBudget

    path = Path(args.path).expanduser().resolve()
    options = {} if path.suffix.lower() == ".json" else {**_reading_options(args), "map_whole": args.map_all}
    try:
        folder, found = clips.build(path, Path(args.out).expanduser().resolve(), min_s=args.min_seconds,
                                    max_s=args.max_seconds, count=args.count, **options)
    except TimelineBudget as stage:
        print(_budget_message(stage))
        return 2
    except (ValueError, FileExistsError, RuntimeError, OSError) as exc:
        print(f"Failed: {exc}")
        return 2
    if found["clips"]:
        print(f"{len(found['clips'])} clips proposed from {found['candidates']} candidates, scored on "
              + ", ".join(name.replace("_", " ") for name in found["measured"]) + ":")
        for clip in found["clips"]:
            print(f"  {clip['rank']}. {rebuild._clock(clip['start'])} to {rebuild._clock(clip['end'])}, score "
                  f"{clip['score']}: {clip['label']}")
    else:
        print(f"No clip is proposed. {found.get('reason', '')}")
    print(f"  {folder / 'clips.md'}")
    print(f"  {folder / 'clips.json'}")
    return 0


def _match(args: argparse.Namespace) -> int:
    """Two videos compared frame by frame. Returns 0 when they match by the marks, 1 when they do not, and 2
    when the comparison could not be made."""
    from .read import match

    thresholds = {name: value for name, value in (("mean", args.min_mean), ("p05", args.min_p05), ("cell", args.min_cell))
                  if value is not None}
    try:
        folder, result = match.match(
            Path(args.reference).expanduser().resolve(), Path(args.yours).expanduser().resolve(),
            Path(args.out).expanduser().resolve(), offset=args.offset, start=args.start, end=args.end,
            width=args.width, thresholds=thresholds, worst=args.worst, sbs=args.side_by_side)
    except Exception as exc:  # noqa: BLE001 - say what went wrong in one line
        print(f"Failed: {exc}")
        return 2
    found = result["ssim"]
    print(f"{'Match' if result['pass'] else 'No match'}: {found['frames']} frames, mean {found['mean']}, 5th percentile "
          f"{found['p05']}, worst 4x4 cell {found['cell_p05']} at its 5th percentile and {found['cell_min']} at its lowest")
    cuts, duration = result["cuts"], result["duration"]
    if cuts:
        print(f"Cuts: {len(cuts['reference'])} in the reference, {len(cuts['yours'])} in the second video, "
              f"{len(cuts['missing'])} missing, {len(cuts['extra'])} extra")
    if duration:
        print(f"Length: {duration['reference']} s against {duration['yours']} s")
    for warning in result["warnings"]:
        print(f"Note: {warning}")
    print(f"  {folder / 'match.md'}")
    print(f"  {folder / 'match.json'}")
    return 0 if result["pass"] else 1


def _audio(args: argparse.Namespace) -> int:
    """A video's audio on its own, with ffmpeg alone: no model and no tokens."""
    from .read.audio import extract

    try:
        output = extract(Path(args.path).expanduser().resolve(), Path(args.out).expanduser().resolve(),
                         fmt=args.format, speech=args.speech)
    except (ValueError, FileExistsError, RuntimeError) as exc:
        print(f"Failed: {exc}")
        return 2
    print(f"Audio, {output.stat().st_size / 1_000_000:.1f} MB:")
    print(f"  {output}")
    return 0


def _pairs(values: list[str] | None) -> dict[str, str]:
    names = {}
    for value in values or []:
        label, _, name = value.partition("=")
        if not label or not name:
            raise ValueError(f"--name wants LABEL=Name, e.g. A=Alex, not {value!r}")
        names[label.strip()] = name.strip()
    return names


def _seconds(value: str) -> float:
    total = 0.0
    for part in value.strip().split(":"):
        total = total * 60 + float(part)
    return total


def _parts(values: list[str] | None) -> list[tuple[float, float]] | None:
    """START-END pairs in seconds or m:ss, e.g. 22:44-22:47."""
    if not values:
        return None
    out = []
    for value in values:
        start, sep, end = value.partition("-")
        if not sep:
            raise ValueError(f"--part wants START-END, e.g. 22:44-22:47, not {value!r}")
        out.append((_seconds(start), _seconds(end)))
    return out


def _transcribe(args: argparse.Namespace) -> int:
    """A conversation as a transcript with who said what: local only, never filed, reported or uploaded."""
    from . import transcribe

    try:
        names = _pairs(args.name)
        if args.relabel:
            made = transcribe.relabel(Path(args.relabel).expanduser().resolve(), names)
        else:
            if not args.path:
                print("Failed: give a recording, or --relabel a .transcript.json")
                return 2
            from .read.audio import emulated

            if emulated():
                print("Note: this Python is x64 under emulation on an ARM64 CPU, so Whisper runs several times "
                      "slower than it could; README 'Transcribing a conversation' says how to run it in WSL.")
            made = transcribe.transcribe(
                Path(args.path).expanduser().resolve(), Path(args.out).expanduser().resolve(), count=args.speakers,
                voices=args.voice, use_voices=not args.no_voices, names=names, model=args.model,
                language=args.language, beam_size=args.beam, batched=not args.sequential,
                diarizer=args.diarizer, vad=args.vad,
            )
    except (ValueError, FileExistsError, RuntimeError) as exc:
        print(f"Failed: {exc}")
        return 2
    data = made.data
    print(f"{len(data['turns'])} turns from {len(data['speakers'])} speakers "
          f"in {data['took_seconds']}s ({data['realtime']}x real time):")
    for row in data["speakers"]:
        label = data.get("names", {}).get(row["label"], row["label"])
        print(f"  {label}: {row['seconds']}s, {row['share']}%, pitch {row.get('pitch_hz') or '?'} Hz"
              + (" (enrolled voice)" if row["enrolled"] else ""))
    print(f"  {made.markdown}")
    return 0


def _bench_speech(args: argparse.Namespace) -> int:
    """Both speech kernels on one local recording: prints the comparison and writes a local JSON report."""
    from . import bench

    try:
        target, report = bench.bench(
            Path(args.path).expanduser().resolve(), Path(args.out).expanduser().resolve(), count=args.speakers,
            words_from=Path(args.words).expanduser().resolve() if args.words else None, model=args.model,
            language=args.language,
        )
    except (ValueError, FileExistsError, RuntimeError) as exc:
        print(f"Failed: {exc}")
        return 2
    for line in bench.summary(report):
        print(line)
    print(f"  {target}")
    return 0


def _cuts(args: argparse.Namespace) -> int:
    """One video's cuts by frame, the sudden changes that are not cuts, and its shots, printed as JSON."""
    from video_compression.ffmpeg import probe_media

    from .read import visual

    path = Path(args.path).expanduser().resolve()
    try:
        info = probe_media(path)
        found = visual.frame_cuts(path, duration=info.duration_seconds, fps=info.fps)
    except Exception as exc:  # noqa: BLE001 - say what went wrong in one line
        print(f"Failed: {exc}")
        return 2
    if found is None:
        print("Failed: the frame-difference cut finder needs numpy and a video with at least two frames")
        return 2
    if args.compare:
        found["scene_score_cuts"] = [t for t in visual.cuts(path) if 0.1 < t < info.duration_seconds - 0.1]
    print(json.dumps({"file": path.name, "duration_s": round(info.duration_seconds, 3), **found}, indent=2))
    return 0


def _events(args: argparse.Namespace) -> int:
    """One video's event map, printed as JSON, or written with a strip picture when --out is given."""
    import re

    from video_compression.ffmpeg import probe_media

    from .read import events

    path = Path(args.path).expanduser().resolve()
    grid = re.fullmatch(r"(\d+)x(\d+)", args.grid or "")
    if not grid or int(grid.group(1)) < 1 or int(grid.group(2)) < 1:
        print(f"Failed: --grid must be COLSxROWS, for example 4x4, not {args.grid!r}")
        return 2
    cells = (int(grid.group(1)), int(grid.group(2)))
    try:
        info = probe_media(path)
        end = info.duration_seconds if args.end is None else min(args.end, info.duration_seconds)
        if end - args.start <= 0:
            print("Failed: --end must be after --start")
            return 2
        found = events.event_map(path, duration=info.duration_seconds, fps=info.fps, width=info.width,
                                 height=info.height, has_audio=info.has_audio, start=args.start, end=end,
                                 grid=cells, thr=args.thr)
        result = {"file": path.name, **found}
        if args.out:
            out = Path(args.out).expanduser().resolve()
            out.mkdir(parents=True, exist_ok=True)
            target = out / f"{path.stem}.events.json"
            strip = out / f"{path.stem}.events.png"
            if target.exists() or strip.exists():
                print(f"Failed: {target} or its strip picture already exists")
                return 2
            if end - args.start <= events.STRETCH_S:
                shown = events.detect_in_video(path, fps=info.fps, width=info.width, height=info.height,
                                               start=args.start, end=end, grid=cells, thr=args.thr)
                made = events.draw_strip(path, shown, strip, fps=info.fps, width=info.width, height=info.height)
                result["strip"] = made.name if made else None
            else:
                result["strip"] = None  # a strip shows one stretch of up to 40 s: give --start and --end for one
            target.write_text(json.dumps(result, indent=2), encoding="utf-8")
            counts = found["counts"]
            print(", ".join(f"{count} {kind}" for kind, count in counts.items()) + f"; {len(found['windows'])} windows")
            print(f"  {target}")
            if result["strip"]:
                print(f"  {strip}")
            return 0
    except Exception as exc:  # noqa: BLE001 - say what went wrong in one line
        print(f"Failed: {exc}")
        return 2
    print(json.dumps(result, indent=2))
    return 0


def _bench_cuts(args: argparse.Namespace) -> int:
    """Both cut finders on clips whose cuts are known: prints the table and writes a local JSON report."""
    from . import cutbench

    try:
        marked = [float(value) for value in args.cuts.split(",") if value.strip()] if args.cuts else None
        if (args.clip is None) != (marked is None):
            print("Failed: give --clip and --cuts together, e.g. --clip reel.mp4 --cuts 1.2,3.45")
            return 2
        target, report = cutbench.bench(
            Path(args.out).expanduser().resolve(),
            clip=Path(args.clip).expanduser().resolve() if args.clip else None, clip_cuts=marked, keep=args.keep,
        )
    except (ValueError, FileExistsError, RuntimeError) as exc:
        print(f"Failed: {exc}")
        return 2
    for line in cutbench.summary(report):
        print(line)
    print(f"  {target}")
    return 0


def _voice(args: argparse.Namespace) -> int:
    from . import transcribe
    from .read import speakers

    if args.action != "list" and not args.name:
        print(f"Failed: voice {args.action} needs a NAME")
        return 2
    if args.action == "list":
        folder = speakers.voices_dir()
        rows = sorted(folder.glob("*.json")) if folder.is_dir() else []
        if not rows:
            print("No enrolled voices. Add one: content-watch voice add NAME RECORDING --part 1:02-1:20")
        for path in rows:
            data = json.loads(path.read_text(encoding="utf-8"))
            print(f"{data['name']}: {data['speech_seconds']}s of speech from {data['source']}, enrolled {data['enrolled']}")
        return 0
    if args.action == "remove":
        target = speakers.voices_dir() / f"{speakers.check_name(args.name)}.json"
        if not target.is_file():
            print(f"Failed: no enrolled voice called {args.name}")
            return 2
        target.unlink()
        print(f"Removed {target}")
        return 0
    if not args.path:
        print("Failed: give a recording of them speaking")
        return 2
    try:
        saved, speech = transcribe.enroll(args.name, Path(args.path).expanduser().resolve(), parts=_parts(args.part))
    except (ValueError, RuntimeError) as exc:
        print(f"Failed: {exc}")
        return 2
    print(f"Enrolled {args.name} from {speech:.0f}s of speech:")
    print(f"  {saved}")
    return 0


def _watch(args: argparse.Namespace) -> int:
    from .watch import watch_once

    counts = watch_once()
    print(json.dumps(dict(sorted(counts.items()))))
    return 0


def _doctor(args: argparse.Namespace) -> int:
    from .doctor import checks, render

    rows = checks(Config.load())
    print(json.dumps(rows, indent=2) if args.json else render(rows))
    return 0 if all(row["ok"] for row in rows if row["required"]) else 1


def _config(args: argparse.Namespace) -> int:
    config = Config.load()
    for field in ("filing", "inspiration_root", "machine_stills", "video_inspiration", "cold_ideas", "drive_root", "engine_url", "machine", "whisper_model", "cobalt_url"):
        value = getattr(args, field)
        if value is not None:
            setattr(config, field, value)
    if args.cookies:
        platform, _, profile = args.cookies.partition("=")
        if profile:
            config.cookies[platform] = profile
        else:
            config.cookies.pop(platform, None)
    if args.apify_cap is not None:
        config.apify_monthly_cap_usd = args.apify_cap
        config.apify_enabled = args.apify_cap > 0
    path = config.save()
    print(f"Saved {path}")
    print(json.dumps(config.__dict__, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="content-watch", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    fetch = sub.add_parser("fetch", help="fetch one post into a local folder")
    fetch.add_argument("url")
    fetch.add_argument("--out", default="fetched")
    fetch.set_defaults(func=_fetch)

    read = sub.add_parser("read", help="read a file, a folder or a fetched post into read.json and read.md")
    read.add_argument("path")
    read.add_argument("--out", default="readings")
    read.add_argument("--whisper", help="faster-whisper model size (default from config, small)")
    read.set_defaults(func=_read)

    timeline = sub.add_parser("timeline", help="a video as timestamped stills with what was said and shown at each "
                              "(local only: nothing is filed, reported or uploaded)")
    timeline.add_argument("path")
    timeline.add_argument("--out", default="timelines")
    timeline.add_argument("--profile", choices=("auto", "ux", "social"), default="auto",
                          help="ux for a narrated screen recording, social for a reel (default: decide from the video)")
    timeline.add_argument("--max", type=int, help="most stills to keep (default 120 for ux, 40 for social)")
    timeline.add_argument("--whisper", help="faster-whisper model size (default from config, small)")
    timeline.add_argument("--lean", action="store_true",
                          help="only the stills and the words: leave out the word boxes, word timings, face "
                          "samples, cuts by frame, each shot's grade and motion energy, and the event map")
    timeline.set_defaults(func=_timeline)

    def reading(command: argparse.ArgumentParser) -> None:
        command.add_argument("--profile", choices=("auto", "ux", "social"), default="auto",
                             help="how to read the video: ux for a narrated screen recording, social for a reel "
                             "(default: decide from the video)")
        command.add_argument("--max", type=int, help="most stills to keep (default 120 for ux, 40 for social)")
        command.add_argument("--whisper", help="faster-whisper model size (default from config, small)")
        command.add_argument("--budget", type=float, metavar="SECONDS",
                             help="how long reading the video may take (default 240 for social, 900 for ux)")

    rebuild = sub.add_parser("rebuild", help="a video as a shot-by-shot rebuild sheet: each shot's timing, camera "
                             "setup, text boxes, pace, grade and sound hits, as JSON and as text another engine can "
                             "read (local only: nothing is filed, reported or uploaded)")
    rebuild.add_argument("path", help="a video, or a timeline.json that content-watch timeline already wrote")
    rebuild.add_argument("--out", default="rebuilds")
    reading(rebuild)
    rebuild.set_defaults(func=_rebuild)

    clips = sub.add_parser("clips", help="the strongest stretches of a long recording as proposed clips: start, end, "
                           "label and a score built only from measurements (local only; an empty result stays empty)")
    clips.add_argument("path", help="a recording, or a timeline.json that content-watch timeline already wrote")
    clips.add_argument("--out", default="clips")
    clips.add_argument("--min-seconds", dest="min_seconds", type=float, default=15.0, help="shortest clip (default 15)")
    clips.add_argument("--max-seconds", dest="max_seconds", type=float, default=60.0, help="longest clip (default 60)")
    clips.add_argument("--count", type=int, default=5, help="most clips to propose (default 5)")
    clips.add_argument("--map-all", action="store_true",
                       help="also map the screen events and the sound of a recording longer than 20 minutes, which "
                       "takes longer and holds the whole sound in memory (default: score those on speech and motion)")
    reading(clips)
    clips.set_defaults(func=_clips)

    match = sub.add_parser("match", help="compare two videos frame by frame: mean, 5th percentile and worst 4x4 cell "
                           "SSIM, the cuts that differ and the lengths (local only; exits 1 when they do not match)")
    match.add_argument("reference", help="the video to match")
    match.add_argument("yours", help="the video being scored against it")
    match.add_argument("--out", default="matches")
    match.add_argument("--offset", type=float, default=0.0,
                       help="seconds the second video runs behind the reference (below zero: ahead)")
    match.add_argument("--start", type=float, help="first second of the reference to compare (default 0)")
    match.add_argument("--end", type=float, help="last second of the reference to compare (default: the end)")
    match.add_argument("--width", type=int, help="compare at this width in pixels (default: the reference's own)")
    match.add_argument("--worst", type=int, default=4, help="how many worst moments to picture (default 4)")
    match.add_argument("--min-mean", dest="min_mean", type=float, help="lowest mean SSIM that matches (default 0.92)")
    match.add_argument("--min-p05", dest="min_p05", type=float, help="lowest 5th percentile SSIM (default 0.85)")
    match.add_argument("--min-cell", dest="min_cell", type=float,
                       help="lowest 5th percentile of each frame's worst cell (default 0.75)")
    match.add_argument("--side-by-side", dest="side_by_side", action="store_true",
                       help="also write both videos next to each other as one file")
    match.set_defaults(func=_match)

    events = sub.add_parser("events", help="a video's event map: what appears, changes, flashes and holds in each "
                            "part of the frame, with the sound's onsets and beats (JSON, local only)")
    events.add_argument("path")
    events.add_argument("--start", type=float, default=0.0, help="first second (default 0)")
    events.add_argument("--end", type=float, help="last second (default: the end)")
    events.add_argument("--grid", default="4x4", help="split the frame into COLSxROWS cells (default 4x4)")
    events.add_argument("--thr", type=float, default=5.0,
                        help="mean grey-level change that counts as an appear or a cut (default 5)")
    events.add_argument("--out", help="a folder to write events.json into, with a strip picture of each event's "
                        "frame before and frame after (default: print the JSON and write nothing)")
    events.set_defaults(func=_events)

    audio = sub.add_parser("audio", help="a video's audio track as its own file, with ffmpeg alone (no AI)")
    audio.add_argument("path")
    audio.add_argument("--out", default="audio")
    audio.add_argument("--format", choices=("copy", "wav", "mp3"), default="copy",
                       help="copy keeps the original audio untouched and is fastest (default); wav and mp3 re-encode")
    audio.add_argument("--speech", action="store_true", help="with --format wav: 16 kHz mono, the shape Whisper reads")
    audio.set_defaults(func=_audio)

    talk = sub.add_parser("transcribe", help="a conversation (interview, meeting, call) as a transcript with who "
                          "said what (local only: nothing is filed, reported or uploaded)")
    talk.add_argument("path", nargs="?")
    talk.add_argument("--out", default="transcripts")
    talk.add_argument("--speakers", type=int, help="how many people speak, if known (default: worked out)")
    talk.add_argument("--voice", action="append", help="use only this enrolled voice (repeatable; default: all)")
    talk.add_argument("--no-voices", action="store_true", help="name no one: letter every speaker")
    talk.add_argument("--name", action="append", help="LABEL=Name, e.g. A=Alex (repeatable)")
    talk.add_argument("--relabel", metavar="JSON", help="rename speakers in a .transcript.json already made, "
                      "with --name, without hearing the recording again")
    talk.add_argument("--model", default="turbo", help="faster-whisper model (default turbo; small is quicker, rougher)")
    talk.add_argument("--language", help="the language spoken, e.g. en (default: Whisper decides)")
    talk.add_argument("--beam", type=int, default=1, help="beam size (default 1; 5 is slower for little gain)")
    talk.add_argument("--sequential", action="store_true", help="one stretch at a time instead of batched")
    talk.add_argument("--diarizer", choices=("windows", "sherpa"), default="windows",
                      help="who spoke when: windows, the 1.5 s voice prints (default), or sherpa, sherpa-onnx's "
                      "pyannote segmentation (optional: pip install sherpa-onnx)")
    talk.add_argument("--vad", choices=("words", "sherpa"), default="words",
                      help="where speech is: words, where Whisper heard words (default), or sherpa, Silero VAD")
    talk.set_defaults(func=_transcribe)

    bench_speech = sub.add_parser("bench-speech", help="both speech kernels (1.5 s windows and sherpa-onnx) on one "
                                  "local recording: agreement, time and real-time factor (local only)")
    bench_speech.add_argument("path")
    bench_speech.add_argument("--speakers", type=int, help="how many people speak, if known (default: worked out)")
    bench_speech.add_argument("--out", default="transcripts")
    bench_speech.add_argument("--words", metavar="JSON", help="take the words from a .transcript.json already "
                              "made instead of hearing the recording again")
    bench_speech.add_argument("--model", default="turbo", help="faster-whisper model when hearing (default turbo)")
    bench_speech.add_argument("--language", help="the language spoken, e.g. en (default: Whisper decides)")
    bench_speech.set_defaults(func=_bench_speech)

    cuts = sub.add_parser("cuts", help="one video's cuts read frame by frame, with light flashes and fast moves "
                          "listed apart and each shot naming the earlier camera setup it returns to (JSON, local only)")
    cuts.add_argument("path")
    cuts.add_argument("--compare", action="store_true", help="also list the cuts ffmpeg's scene score finds")
    cuts.set_defaults(func=_cuts)

    bench_cuts = sub.add_parser("bench-cuts", help="both cut finders on drawn clips with known cuts, or on one "
                                "clip whose cuts you marked: true cuts found and false cuts, side by side (local only)")
    bench_cuts.add_argument("--out", default="benches")
    bench_cuts.add_argument("--clip", help="score one clip of your own instead of the drawn ones")
    bench_cuts.add_argument("--cuts", help="with --clip: its true cut times in seconds, comma separated, e.g. 1.2,3.45")
    bench_cuts.add_argument("--keep", action="store_true", help="keep the drawn clips beside the report")
    bench_cuts.set_defaults(func=_bench_cuts)

    voice = sub.add_parser("voice", help="enrolled voices that transcripts name (kept on this machine only)")
    voice.add_argument("action", choices=("add", "list", "remove"))
    voice.add_argument("name", nargs="?")
    voice.add_argument("path", nargs="?")
    voice.add_argument("--part", action="append", metavar="START-END",
                       help="a stretch where only they speak, in seconds or m:ss, e.g. 22:44-22:47 (repeatable; "
                       "default the whole recording)")
    voice.set_defaults(func=_voice)

    watch = sub.add_parser("watch", help="one run of the queue and the drop folders")
    watch.add_argument("--once", action="store_true", required=True)
    watch.set_defaults(func=_watch)

    doctor = sub.add_parser("doctor", help="what this machine can and cannot do")
    doctor.add_argument("--json", action="store_true")
    doctor.set_defaults(func=_doctor)

    config = sub.add_parser("config", help="set this machine's settings")
    config.add_argument("--filing", choices=("local", "drive", "engine"))
    config.add_argument("--inspiration-root", dest="inspiration_root",
                        help="synced path of Ventures > Inspiration, with Content Inspo and Production Inspo below it")
    config.add_argument("--machine-stills", dest="machine_stills",
                        help="a machine-owned folder outside his Inspiration tree for the curated stills "
                             "(default: the layout's runtime folder)")
    config.add_argument("--production-inspo", "--video-inspiration", dest="video_inspiration",
                        help="synced path of Ventures > Inspiration > Production Inspo")
    config.add_argument("--content-inspo", "--cold-ideas", dest="cold_ideas",
                        help="synced path of Ventures > Inspiration > Content Inspo")
    config.add_argument("--drive-root", dest="drive_root",
                        help="synced path of My Drive, where feedback videos are read from (default: three up from Production Inspo)")
    config.add_argument("--engine-url", dest="engine_url")
    config.add_argument("--machine")
    config.add_argument("--whisper-model", dest="whisper_model")
    config.add_argument("--cobalt-url", dest="cobalt_url", help="a cobalt instance, e.g. http://localhost:9000")
    config.add_argument("--cookies", help="platform=FirefoxProfile, or platform= to clear")
    config.add_argument("--apify-cap", dest="apify_cap", type=float, help="standing monthly cap in USD; 0 turns Apify off")
    config.set_defaults(func=_config)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


def entrypoint() -> None:
    sys.exit(main())
