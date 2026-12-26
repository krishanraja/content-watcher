"""content-watch bench-cuts: the two cut finders on clips whose cuts are known, side by side.

The first finder is ffmpeg's scene score at 0.3 (`visual.cuts`), which every reading has used. The second compares
consecutive frames (`visual.frame_cuts`, ported from HyperFrames). This command draws short test clips with ffmpeg
alone, each with a known edit in it (a hard cut, a punch-in at the same angle, a light flash, a whip pan, a slow
fade and more), runs both finders on each, and counts the true cuts each found and the cuts each reported that are
not there. A hand-marked clip of your own can be scored the same way with --clip and --cuts.

Local only: it prints a table and writes one JSON report into the folder it is given. Nothing is filed, reported
or uploaded. The drawn clips are test patterns, not footage, so the table says how the finders behave on clean
edits and never how they do on a real reel. The clips were drawn by the same hand, in the same session, as the
frame-difference finder was ported, so the table is a check that the port behaves as intended and not an
independent test. The report also gives the totals without the two punch-in clips, which are one drawn effect
at two sizes and account for four of the true cuts.

A dissolve is labelled the same way wherever it is drawn: a new shot with no single cut frame, counted as one
true cut at its middle and matched by a found cut anywhere inside it (`fades`).
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
from datetime import date
from pathlib import Path

from video_compression.ffmpeg import probe_media

from . import tools
from .read import visual

SIZE = "320x180"
RATE = 30
TOLERANCE_S = 0.12  # a found cut this close to a true one is that cut: three and a half frames at 30 a second
FADE_TOLERANCE_S = 0.55  # a one-second dissolve is found by a cut anywhere inside it, a frame and a half either side
ONE_EFFECT_TWICE = ("punch_in", "punch_in_small")  # one drawn effect at two sizes: also totalled without them
NOISE = "noise=alls=5:allf=t:all_seed=7"  # a little grain on every frame, as a camera sensor gives


def _source(kind: str, seconds: float, extra: str = "") -> list[str]:
    return ["-f", "lavfi", "-t", str(seconds), "-i", f"{kind}=size={SIZE}:rate={RATE}{extra}"]


def _case(name: str, what: str, inputs: list[list[str]], graph: str, cuts: list[float], traps: list[dict] | None = None,
          fades: list[float] | None = None) -> dict:
    """`cuts` are the times of the hard cuts; `fades` are the middles of the one-second dissolves, each a true
    shot change too; `traps` are the changes that are not a new shot."""
    return {"name": name, "what": what, "inputs": inputs, "graph": graph, "cuts": cuts, "traps": traps or [],
            "fades": fades or []}


def cases() -> list[dict]:
    """Every drawn clip: its ffmpeg inputs and filter graph, the times of its hard cuts, the middles of its
    dissolves, and the changes in it that are not a new shot (`traps`)."""
    room = "mandelbrot"  # a slowly drifting textured picture: the stand-in for a locked-off shot
    return [
        _case("hard_cut", "Three different pictures joined by two hard cuts.",
              [_source("testsrc2", 2), _source(room, 2), _source("smptehdbars", 2)],
              f"[0][1][2]concat=n=3:v=1,{NOISE}[v]", [2.0, 4.0]),
        _case("hard_cut_dim", "Two hard cuts between dim, low-contrast pictures.",
              [_source(room, 2), _source("testsrc2", 2), _source("smptehdbars", 2)],
              "[0]eq=brightness=-0.25:contrast=0.5[a];[1]eq=brightness=-0.25:contrast=0.4[b];"
              f"[2]eq=brightness=-0.3:contrast=0.5[c];[a][b][c]concat=n=3:v=1,{NOISE}[v]", [2.0, 4.0]),
        _case("punch_in", "One locked-off shot punched in by a quarter at 2 s and back out at 4 s: the same angle.",
              [_source(room, 6)],
              "[0]split[a][b];[b]crop=iw/1.25:ih/1.25,scale=320:180[z];"
              f"[a][z]overlay=enable='between(t,2,3.999)',{NOISE}[v]", [2.0, 4.0]),
        _case("punch_in_small", "The same shot punched in by an eighth at 2 s and back out at 4 s.",
              [_source(room, 6)],
              "[0]split[a][b];[b]crop=iw/1.125:ih/1.125,scale=320:180[z];"
              f"[a][z]overlay=enable='between(t,2,3.999)',{NOISE}[v]", [2.0, 4.0]),
        _case("quick_insert", "A shot, eight frames of another shot, and the first shot again.",
              [_source(room, 4.3), _source("testsrc2", 0.267)],
              f"[0]split[a][b];[a]trim=0:2,setpts=PTS-STARTPTS[a1];[b]trim=2.267:4.267,setpts=PTS-STARTPTS[a2];"
              f"[a1][1][a2]concat=n=3:v=1,{NOISE}[v]", [2.0, 2.267]),
        _case("flash", "One shot with a two-frame white flash at 2 s, then a hard cut at 4 s.",
              [_source(room, 4), _source("testsrc2", 2)],
              "[0]eq=brightness='if(between(t,2,2.06),0.9,0)':eval=frame[a];"
              f"[a][1]concat=n=2:v=1,{NOISE}[v]", [4.0], [{"t": 2.0, "end": 2.07, "kind": "flash"}]),
        _case("whip_pan", "A wide picture, held, whipped sideways over eight frames at 2 s, and held again.",
              ["-f", "lavfi", "-t", "4", "-i", f"testsrc2=size=1280x180:rate={RATE}"],
              "[0]crop=w=320:h=180:x='if(lt(t,2),0,if(lt(t,2.267),(t-2)/0.267*900,900))':y=0,"
              f"{NOISE}[v]", [], [{"t": 2.0, "end": 2.267, "kind": "fast"}]),
        _case("fast_pan", "A wide picture, held, panned sideways by a full frame width over a second, and held again.",
              ["-f", "lavfi", "-t", "5", "-i", f"testsrc2=size=1280x180:rate={RATE}"],
              "[0]crop=w=320:h=180:x='if(lt(t,2),0,if(lt(t,3),(t-2)*320,320))':y=0,"
              f"{NOISE}[v]", [], [{"t": 2.0, "end": 3.0, "kind": "fast"}]),
        _case("pan_and_flash", "A steady pan with a four-frame flash in it, then a hard cut to a one-second dissolve.",
              [_source("testsrc2", 4), _source("smptebars", 2), _source("rgbtestsrc", 2)],
              "[0]scroll=horizontal=0.015,eq=brightness='if(between(t,2,2.1),1,0)':eval=frame,format=yuv420p[a];"
              "[1]format=yuv420p[b];[2]format=yuv420p[c];[b][c]xfade=transition=fade:duration=1:offset=1[bc];"
              "[a][bc]concat=n=2:v=1[v]", [4.0], [{"t": 2.0, "end": 2.1, "kind": "flash"}], fades=[5.5]),
        _case("slow_fade", "One shot fading into another over one second: a new shot with no single cut frame.",
              [_source(room, 3), _source("testsrc2", 3)],
              f"[0][1]xfade=transition=fade:duration=1:offset=2,{NOISE}[v]", [], fades=[2.5]),
        _case("no_cut_motion", "One shot of steady movement with no edit in it.",
              [_source("testsrc2", 5)], f"[0]scroll=horizontal=0.004,{NOISE}[v]", []),
        _case("on_twos", "An animation that moves every other frame, with one hard cut at 2 s.",
              ["-f", "lavfi", "-t", "2", "-i", f"testsrc2=size={SIZE}:rate=15",
               "-f", "lavfi", "-t", "2", "-i", f"mandelbrot=size={SIZE}:rate=15:end_pts=40"],
              f"[0][1]concat=n=2:v=1,fps={RATE}[v]", [2.0]),
    ]


def _flatten(inputs: list) -> list[str]:
    if inputs and isinstance(inputs[0], list):
        return [item for group in inputs for item in group]
    return list(inputs)


def draw(case: dict, target: Path, timeout: float = 120) -> Path:
    """One test clip, drawn with ffmpeg's own picture sources."""
    ffmpeg = tools.need("ffmpeg")
    ran = tools.run(
        [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-filter_complex_threads", "1",
         *_flatten(case["inputs"]), "-filter_complex", case["graph"], "-map", "[v]", "-r", str(RATE),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-threads", "1",
         "-fflags", "+bitexact", "-flags:v", "+bitexact", target],
        timeout=timeout,
    )
    if ran.returncode != 0 or not target.is_file():
        raise RuntimeError(f"ffmpeg could not draw {case['name']}: {' '.join(ran.stderr.strip().splitlines()[-2:])}")
    return target


def score(found: list[float], truth: list[float], tolerance: float = TOLERANCE_S,
          fades: list[float] | None = None) -> dict:
    """True cuts found, true cuts missed and found cuts that are not there, pairing each found cut with at most
    one true cut within `tolerance` seconds. The true cuts listed in `fades` are dissolves, matched within
    `FADE_TOLERANCE_S` seconds instead."""
    left = sorted(found)
    hit, missed = [], []
    for true in sorted(truth):
        within = FADE_TOLERANCE_S if true in (fades or []) else tolerance
        near = [t for t in left if abs(t - true) <= within]
        if near:
            best = min(near, key=lambda t: abs(t - true))
            left.remove(best)
            hit.append(true)
        else:
            missed.append(true)
    return {"found": len(hit), "missed": missed, "false": [round(t, 3) for t in left]}


def _measure(path: Path) -> dict:
    """Both finders on one clip, with how long each took."""
    info = probe_media(path)
    began = time.monotonic()
    old = [t for t in visual.cuts(path, threshold=visual.SCENE_THRESHOLD) if 0.1 < t < info.duration_seconds - 0.1]
    old_seconds = time.monotonic() - began
    began = time.monotonic()
    new = visual.frame_cuts(path, duration=info.duration_seconds, fps=info.fps)
    new_seconds = time.monotonic() - began
    if new is None:
        raise RuntimeError("the frame-difference finder needs numpy, which is not installed")
    return {
        "duration_s": round(info.duration_seconds, 2),
        "scene_score": {"cuts": old, "seconds": round(old_seconds, 2)},
        "frame_difference": {"cuts": [cut["t"] for cut in new["cuts"]], "soft": [c["t"] for c in new["cuts"] if c.get("soft")],
                             "not_cuts": [{"t": n["t"], "kind": n["kind"]} for n in new["not_cuts"]],
                             "seconds": round(new_seconds, 2)},
    }


def _row(name: str, what: str, cuts: list[float], traps: list[dict], fades: list[float], measured: dict) -> dict:
    truth = sorted([*cuts, *fades])
    row = {"clip": name, "what": what, "true_cuts": truth, "fades": sorted(fades), "traps": traps,
           "tolerance_s": TOLERANCE_S, "fade_tolerance_s": FADE_TOLERANCE_S, **measured}
    for key in ("scene_score", "frame_difference"):
        row[key].update(score(row[key]["cuts"], truth, TOLERANCE_S, fades))
    named = row["frame_difference"]["not_cuts"]
    row["frame_difference"]["traps_named"] = sum(
        1 for trap in traps if any(trap["t"] - TOLERANCE_S <= n["t"] <= trap["end"] + TOLERANCE_S for n in named))
    return row


def _totals(rows: list[dict]) -> dict:
    totals = {}
    for key in ("scene_score", "frame_difference"):
        totals[key] = {
            "true_found": sum(row[key]["found"] for row in rows),
            "missed": sum(len(row[key]["missed"]) for row in rows),
            "false": sum(len(row[key]["false"]) for row in rows),
            "seconds": round(sum(row[key]["seconds"] for row in rows), 2),
        }
    old, new = totals["scene_score"], totals["frame_difference"]
    wins = new["true_found"] > old["true_found"] and new["false"] <= old["false"]
    return {"true_cuts": sum(len(row["true_cuts"]) for row in rows), **totals, "frame_difference_wins": wins}


def verdict(rows: list[dict]) -> dict:
    """The totals, and whether the frame-difference finder wins by the rule this repository set: more true cuts
    found and no more cuts reported that are not there. `without_one_effect_twice` gives the same totals with the
    two punch-in clips left out, when they are among the rows: they are one drawn effect at two sizes."""
    out = {**_totals(rows), "rule": "more true cuts found and no more false cuts than the scene score"}
    rest = [row for row in rows if row.get("clip") not in ONE_EFFECT_TWICE]
    if len(rest) != len(rows):
        out["without_one_effect_twice"] = {"left_out": [row["clip"] for row in rows if row.get("clip") in ONE_EFFECT_TWICE],
                                           **_totals(rest)}
    return out


def bench(out: Path, *, clip: Path | None = None, clip_cuts: list[float] | None = None,
          keep: bool = False) -> tuple[Path, dict]:
    """Draw every test clip (or score one hand-marked clip), run both finders and write `cut-bench.json`."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    target = out / "cut-bench.json"
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    rows = []
    if clip is not None:
        rows.append(_row(Path(clip).name, "A clip you gave, with the cuts you marked.", sorted(clip_cuts or []), [],
                         [], _measure(Path(clip))))
        drawn = False
    else:
        drawn = True
        work = out / "cut-bench-clips" if keep else Path(tempfile.mkdtemp(prefix="cw-cutbench-"))
        if keep and work.exists():
            raise FileExistsError(f"{work} already exists")
        work.mkdir(parents=True, exist_ok=True)
        try:
            for case in cases():
                path = draw(case, work / f"{case['name']}.mp4")
                rows.append(_row(case["name"], case["what"], case["cuts"], case["traps"], case["fades"],
                                 _measure(path)))
        finally:
            if not keep:
                shutil.rmtree(work, ignore_errors=True)
    report = {
        "format": "content-watcher.cut-bench/1",
        "made": date.today().isoformat(),
        "clips": "drawn test patterns, not footage" if drawn else "one clip given by hand",
        "independence": ("The clips were drawn in the same session as the frame-difference finder was ported, by the "
                         "same hand, so this is a check of the port and not an independent test.") if drawn else
                        "The cuts were marked by the person who gave the clip.",
        "finders": {"scene_score": f"ffmpeg scene score at {visual.SCENE_THRESHOLD}",
                    "frame_difference": "frame-to-frame difference, ported from HyperFrames cuts.ts at 199c12c"},
        "rows": rows,
        "totals": verdict(rows),
    }
    target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return target, report


def summary(report: dict) -> list[str]:
    """The report as a table for the terminal."""
    lines = [f"Cut finders on {len(report['rows'])} clips ({report['clips']}).",
             f"{'clip':<16} {'true':>4}  {'scene score':<22} {'frame difference':<22} not cuts named",
             f"{'':<16} {'':>4}  {'found  false  secs':<22} {'found  false  secs':<22}"]
    for row in report["rows"]:
        old, new = row["scene_score"], row["frame_difference"]
        named = ", ".join(f"{n['kind']} at {n['t']}" for n in new["not_cuts"]) or "none"
        lines.append(f"{row['clip']:<16} {len(row['true_cuts']):>4}  "
                     f"{old['found']:>5}  {len(old['false']):>5}  {old['seconds']:>4}   "
                     f"{new['found']:>5}  {len(new['false']):>5}  {new['seconds']:>4}   {named}")
    totals = report["totals"]
    old, new = totals["scene_score"], totals["frame_difference"]
    lines.append(f"{'total':<16} {totals['true_cuts']:>4}  "
                 f"{old['true_found']:>5}  {old['false']:>5}  {old['seconds']:>4}   "
                 f"{new['true_found']:>5}  {new['false']:>5}  {new['seconds']:>4}")
    rest = totals.get("without_one_effect_twice")
    if rest:
        lines.append(f"{'no punch-ins':<16} {rest['true_cuts']:>4}  "
                     f"{rest['scene_score']['true_found']:>5}  {rest['scene_score']['false']:>5}  "
                     f"{rest['scene_score']['seconds']:>4}   {rest['frame_difference']['true_found']:>5}  "
                     f"{rest['frame_difference']['false']:>5}  {rest['frame_difference']['seconds']:>4}")
    lines.append("The frame-difference finder wins by the rule (more true cuts, no more false ones)."
                 if totals["frame_difference_wins"]
                 else "The frame-difference finder does not win by the rule (more true cuts, no more false ones).")
    if report.get("independence"):
        lines.append(report["independence"])
    return lines
