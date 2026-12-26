"""The rebuild sheet and the proposed clips: both arrange what the standalone timeline measured, and neither may
say anything that was not measured. Every timeline here is written by hand or read from a drawn clip."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content_watcher import cli, clips, rebuild, tools
from content_watcher.read import audio, visual
from content_watcher.timeline import TimelineBudget, build_standalone
from content_watcher.timeline.build import _text_track
from tests.cw_helpers import FFMPEG
from tests.test_cw_measures import _event_clip

try:
    import numpy
except Exception:  # noqa: BLE001
    numpy = None

NEEDS = unittest.skipUnless(FFMPEG and numpy is not None, "FFmpeg and numpy are required")


def _look(luma: float = 100.0) -> dict:
    return {"frames": 4, "luma": luma, "contrast": 40.0, "saturation": 0.4, "bw_share": 0.0, "warmth": 5.0}


def _energy(mean: float) -> dict:
    return {"mean": mean, "peak": mean * 2, "still_share": 0.1, "samples": 20}


def _line(text: str, y: float) -> dict:
    return {"text": text, "x": 0.1, "y": y, "w": 0.6, "h": 0.04, "size": 0.04}


def timeline_by_hand() -> dict:
    """Ten seconds, three shots: a talking head, a cutaway, and the talking head again from the same place."""
    return {
        "format": "timeline-1",
        "profile": "social",
        "duration_s": 10.0,
        "source": {"file": "drawn.mp4", "sha256": "ab" * 32, "bytes": 1000, "width": 1080, "height": 1920,
                   "has_audio": True, "duration_s": 10.0, "fps": 30.0},
        "unmeasured": [],
        "entries": [{"index": 1, "t": 0.5, "file": "stills/a.jpg"}, {"index": 2, "t": 4.2, "file": "stills/b.jpg"},
                    {"index": 3, "t": 10.0, "file": "stills/c.jpg"}],
        "sentences": [{"start": 0.2, "end": 3.0, "text": "This is the first thing."},
                      {"start": 6.2, "end": 9.0, "text": "And this is the last."}],
        "word_timings": [{"start": 0.2, "end": 0.5, "word": " This"}, {"start": 0.6, "end": 0.9, "word": " is"},
                         {"start": 1.0, "end": 1.4, "word": " the"}, {"start": 2.0, "end": 2.4, "word": " first"},
                         {"start": 2.5, "end": 3.0, "word": " thing."}, {"start": 6.2, "end": 6.6, "word": " And"},
                         {"start": 7.0, "end": 7.4, "word": " this"}, {"start": 8.0, "end": 9.0, "word": " last."}],
        "face_samples": [{"t": 0.0, "height_share": 0.4, "centre_x": 0.5, "eye_line": 0.3, "box": [0.3, 0.1, 0.4, 0.4]},
                         {"t": 0.5, "height_share": 0.42, "centre_x": 0.52, "eye_line": 0.32, "box": [0.3, 0.1, 0.4, 0.42]},
                         {"t": 4.5}, {"t": 5.0},
                         {"t": 7.0, "height_share": 0.2, "centre_x": 0.5, "eye_line": 0.3, "box": [0.4, 0.2, 0.2, 0.2]}],
        "screen_text_track": [
            {"text": "BIG IDEA", "t": 1.0, "until": 5.0, "page": {"width": 720, "height": 1280},
             "lines": [_line("BIG IDEA", 0.1)], "words": [{"text": "BIG"}, {"text": "IDEA"}]},
            {"text": "THE END", "t": 8.0, "until": None, "page": {"width": 720, "height": 1280},
             "lines": [_line("THE END", 0.8)], "words": [{"text": "THE"}, {"text": "END"}]},
        ],
        "cuts": {"finder": "frame_difference", "fps": 30.0, "frames": 300, "every_frame": True, "timed_by": "timestamps",
                 "uneven_frames": False,
                 "cuts": [{"t": 4.0, "frame": 120, "change": 60.0}, {"t": 6.0, "frame": 180, "change": 14.0, "soft": True}],
                 "not_cuts": [{"t": 2.5, "frame": 75, "frames": 1, "kind": "flash", "change": 80.0}]},
        "shots": [
            {"index": 0, "start": 0.0, "end": 4.0, "seconds": 4.0, "continues": None, "look": _look(100), "motion_energy": _energy(1.0)},
            {"index": 1, "start": 4.0, "end": 6.0, "seconds": 2.0, "continues": None, "move": "push_in", "look": _look(60),
             "cut_in": {"t": 4.0, "frame": 120, "change": 60.0}, "motion_energy": _energy(6.0)},
            {"index": 2, "start": 6.0, "end": 10.0, "seconds": 4.0, "continues": 0, "look": _look(101),
             "cut_in": {"t": 6.0, "frame": 180, "change": 14.0, "soft": True}, "motion_energy": None},
        ],
        "event_map": {
            "grid": "4x4", "fps": 30.0, "counts": {},
            "events": [{"type": "appear", "t": 1.0, "frame": 30, "frames": 2, "cells": ["r0c1", "r0c2"],
                        "roi": [270, 0, 540, 480], "magnitude": 30.0},
                       {"type": "hold", "t": 1.5, "frame": 45, "seconds": 1.0},
                       {"type": "flash", "t": 2.5, "frame": 75, "frames": 1, "magnitude": 80.0},
                       {"type": "cut", "t": 4.0, "frame": 120, "magnitude": 60.0},
                       {"type": "change", "t": 4.5, "frame": 135, "frames": 4, "cells": ["r3c0"], "roi": [0, 1440, 270, 480],
                        "magnitude": 12.0},
                       {"type": "cut", "t": 6.0, "frame": 180, "magnitude": 14.0}],
            "sound": {"bpm": 120.0, "beat_confidence": 0.6, "beats": [0.5, 1.0, 1.5, 2.0, 4.02, 6.5],
                      "onsets": [{"t": 1.0, "strength": 0.9}, {"t": 3.2, "strength": 0.2}, {"t": 4.05, "strength": 1.0},
                                 {"t": 6.4, "strength": 0.6}],
                      "strong_onsets": [1.0, 4.05, 6.4]},
        },
    }


class RebuildSheetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sheet = rebuild.sheet(timeline_by_hand())
        cls.shots = cls.sheet["shots"]

    def test_each_shot_keeps_its_timing_and_the_cut_that_starts_it(self):
        self.assertEqual([(s["timing"]["start"], s["timing"]["end"], s["timing"]["seconds"]) for s in self.shots],
                         [(0.0, 4.0, 4.0), (4.0, 6.0, 2.0), (6.0, 10.0, 4.0)])
        self.assertIsNone(self.shots[0]["timing"]["cut_in"])
        self.assertEqual(self.shots[1]["timing"]["cut_in"]["frame"], 120)
        self.assertTrue(self.shots[2]["timing"]["cut_in"]["soft"])
        self.assertEqual(self.shots[1]["timing"]["share_of_film"], 0.2)

    def test_a_shot_that_returns_to_an_earlier_angle_shares_its_setup_number(self):
        self.assertEqual([s["camera"]["setup"] for s in self.shots], [1, 2, 1])
        self.assertEqual(self.shots[2]["camera"]["returns_to_shot"], 0)
        self.assertEqual(self.sheet["camera_setups"], [{"setup": 1, "shots": [0, 2], "seconds": 8.0},
                                                       {"setup": 2, "shots": [1], "seconds": 2.0}])
        self.assertEqual(self.sheet["summary"]["camera_setups"], 2)
        self.assertEqual(self.shots[1]["camera"]["move"], "push_in")

    def test_the_face_is_framed_from_the_samples_inside_the_shot_only(self):
        first, cutaway, back = (s["camera"]["face"] for s in self.shots)
        self.assertEqual((first["samples"], first["on_share"], first["framing"], first["height_share"]), (2, 1.0, "close", 0.41))
        self.assertEqual((cutaway["samples"], cutaway["on_share"], cutaway["framing"]), (2, 0.0, None))
        self.assertEqual((back["framing"], back["centre_x"]), ("medium", 0.5))

    def test_text_boxes_say_where_the_words_sit_and_whether_they_were_already_there(self):
        first, cutaway, back = (s["text_boxes"] for s in self.shots)
        self.assertEqual([(b["text"], b["from"], b["to"], b["carried_in"]) for b in first], [("BIG IDEA", 1.0, 4.0, False)])
        self.assertEqual([(b["text"], b["from"], b["to"], b["carried_in"]) for b in cutaway], [("BIG IDEA", 4.0, 5.0, True)])
        # the last layout was still on screen on the last frame read, so it runs to the end of the film
        self.assertEqual([(b["text"], b["from"], b["to"], b["carried_in"]) for b in back], [("THE END", 8.0, 10.0, False)])
        self.assertEqual(first[0]["lines"], [_line("BIG IDEA", 0.1)])
        self.assertEqual((first[0]["words"], first[0]["page"]), (2, {"width": 720, "height": 1280}))

    def test_a_layout_with_no_end_time_is_listed_only_where_it_was_read(self):
        data = timeline_by_hand()
        for layout in data["screen_text_track"]:
            del layout["until"]
        shots = rebuild.sheet(data)["shots"]
        self.assertEqual([(b["from"], b["to"]) for b in shots[0]["text_boxes"]], [(1.0, 1.0)])
        self.assertEqual(shots[1]["text_boxes"], [])

    def test_the_words_and_the_pace_are_counted_shot_by_shot(self):
        self.assertEqual([s["said"]["words"] for s in self.shots], [5, 0, 3])
        self.assertEqual(self.shots[0]["said"]["text"], "This is the first thing.")
        self.assertEqual(self.shots[0]["said"]["first_word_into_shot_s"], 0.2)
        self.assertIsNone(self.shots[1]["said"]["first_word_into_shot_s"])
        self.assertEqual([s["pace"]["words_per_second"] for s in self.shots], [1.25, 0.0, 0.75])
        self.assertEqual([s["pace"]["screen_events"] for s in self.shots], [2, 1, 0])
        self.assertEqual(self.shots[0]["pace"]["held_still_s"], 1.0)
        self.assertEqual(self.shots[1]["pace"]["motion_energy"], _energy(6.0))
        self.assertIsNone(self.shots[2]["pace"]["motion_energy"])  # not measured stays empty

    def test_the_grade_is_the_shots_own(self):
        self.assertEqual([s["grade"]["luma"] for s in self.shots], [100, 60, 101])

    def test_sound_hits_and_whether_each_cut_lands_on_one(self):
        first, cutaway, back = (s["sound"] for s in self.shots)
        self.assertEqual(first["strong_hits"], [{"t": 1.0, "into_shot_s": 1.0, "strength": 0.9}])
        self.assertEqual(first["onsets"], 2)
        self.assertNotIn("cut_on_hit", first)  # the first shot starts on no cut
        self.assertEqual(cutaway["cut_on_hit"], {"t": 4.05, "offset_s": 0.05, "strength": 1.0})
        self.assertEqual(cutaway["cut_on_beat"], {"t": 4.02, "offset_s": 0.02})
        self.assertIsNone(back["cut_on_hit"])  # the nearest onset is 0.4 s away
        self.assertIsNone(back["cut_on_beat"])
        self.assertEqual((self.sheet["summary"]["cuts_on_a_sound_hit"], self.sheet["summary"]["cuts_on_a_beat"]), (1, 1))

    def test_screen_events_holds_and_stills_fall_in_their_shots(self):
        self.assertEqual([e["type"] for e in self.shots[0]["screen_events"]], ["appear", "flash"])
        self.assertEqual(self.shots[0]["screen_events"][0]["cells"], ["r0c1", "r0c2"])
        self.assertEqual(self.shots[0]["holds"], [{"t": 1.5, "seconds": 1.0}])
        self.assertEqual([[still["index"] for still in s["stills"]] for s in self.shots], [[1], [2], [3]])

    def test_the_summary_counts_what_is_there(self):
        summary = self.sheet["summary"]
        self.assertEqual((summary["shots"], summary["cuts"], summary["soft_cuts"]), (3, 2, 1))
        self.assertEqual((summary["median_shot_s"], summary["shortest_shot_s"], summary["longest_shot_s"]), (4.0, 2.0, 4.0))
        self.assertEqual((summary["cuts_per_minute"], summary["words"], summary["words_per_minute"]), (12.0, 8, 48.0))
        self.assertEqual((summary["bpm"], summary["strong_sound_hits"], summary["text_layouts"]), (120.0, 3, 2))
        self.assertEqual(self.sheet["not_cuts"][0]["kind"], "flash")
        self.assertEqual((self.sheet["format"], self.sheet["cut_finder"]), ("rebuild-1", "frame_difference"))
        self.assertEqual(self.sheet["source"]["duration_s"], 10.0)

    def test_what_the_timeline_could_not_measure_stays_empty_and_is_named(self):
        data = timeline_by_hand()
        del data["event_map"]
        data["unmeasured"] = ["event_map"]
        data["face_samples"] = []
        for shot in data["shots"]:
            shot.pop("continues")
            shot["look"] = None
        data["cuts"] = {"finder": "scene_score", "cuts": [{"t": 4.0}, {"t": 6.0}], "not_cuts": None}
        sheet = rebuild.sheet(data)
        self.assertEqual(sheet["unmeasured"], ["camera_setups", "event_map"])
        for shot in sheet["shots"]:
            self.assertIsNone(shot["camera"]["setup"])
            self.assertIsNone(shot["camera"]["face"])
            self.assertIsNone(shot["sound"])
            self.assertIsNone(shot["screen_events"])
            self.assertIsNone(shot["holds"])
            self.assertIsNone(shot["grade"])
            self.assertIsNone(shot["pace"]["screen_events_per_second"])
        self.assertIsNone(sheet["sound"])
        self.assertEqual(sheet["camera_setups"], [])
        for key in ("camera_setups", "bpm", "strong_sound_hits", "cuts_on_a_sound_hit", "cuts_on_a_beat"):
            self.assertIsNone(sheet["summary"][key])
        self.assertIn("Not measured for this film: camera_setups, event_map.", rebuild.render_md(sheet))

    def test_a_lean_timeline_is_refused_with_the_reason(self):
        data = timeline_by_hand()
        del data["shots"]
        with self.assertRaisesRegex(rebuild.NotASheet, "--lean"):
            rebuild.sheet(data)

    def test_the_text_says_it_in_plain_words(self):
        text = rebuild.render_md(self.sheet)
        for wanted in ("# Rebuild sheet: drawn.mp4", "## The whole film", "### Shot 2: 0:04.0 to 0:06.0 (2.0 s)",
                       "Shots: 3, with 2 cuts between them (1 soft",
                       "setup 1 is shots 1, 3 (8.0 s); setup 2 is shot 2 (2.0 s)",
                       "setup 1, back to the setup of shot 1; a soft cut in",
                       "- Text from 0:04.0 to 0:05.0 (already on screen when the shot starts): \"BIG IDEA\" 10% from the left, 10% down, 4.0% tall",
                       "- Said (5 words, 1.25 a second): \"This is the first thing.\"",
                       "the cut in lands 0.05 s before a sound onset; the cut in is on a beat",
                       "Cuts that land within 0.1 s of a sound onset: 1 of 2. Cuts on a beat: 1.",
                       "- 0:01.0: appear in r0c1, r0c2", "No model looked at a frame and nothing was uploaded."):
            self.assertIn(wanted, text)

    def test_the_layout_track_says_when_each_layout_left_the_screen(self):
        def read(text: str, y: float = 0.1) -> dict:
            return {"text": text, "line_boxes": [{"text": text, "x": 0.1, "y": y, "w": 0.5, "h": 0.04, "size": 0.04}], "boxes": []}

        track = _text_track([{"t": 0.5, "ocr": read("A")}, {"t": 1.0, "ocr": read("A")}, {"t": 1.5, "ocr": None},
                             {"t": 2.0, "ocr": read("A")}, {"t": 2.5, "ocr": read("A", 0.3)},
                             {"t": 3.0, "ocr": {"text": "", "line_boxes": [], "boxes": []}}, {"t": 4.0, "ocr": read("B")}])
        self.assertEqual([(entry["t"], entry["until"]) for entry in track], [(0.5, 1.5), (2.0, 2.5), (2.5, 3.0), (4.0, None)])


def recording(busy: tuple[float, float] | None = (120.0, 150.0), *, minutes: float = 5.0, events: bool = True,
              timings: bool = True) -> dict:
    """A drawn recording: one four-second sentence every six seconds. Between `busy` seconds the speaker says
    three times as many words, and the screen and the sound have events they have nowhere else."""
    duration = minutes * 60
    sentences, words = [], []
    t = 0.0
    while t + 4.0 <= duration:
        fast = busy is not None and busy[0] <= t < busy[1]
        count = 24 if fast else 8
        text = " ".join(f"w{int(t)}n{k}" for k in range(count - 1)) + " end."
        sentences.append({"start": t, "end": t + 4.0, "text": text})
        words += [{"start": round(t + k * 4.0 / count, 3), "end": round(t + (k + 1) * 4.0 / count, 3), "word": word}
                  for k, word in enumerate(text.split())]
        t += 6.0
    data = {
        "format": "timeline-1",
        "source": {"file": "long.mp4", "sha256": "cd" * 32, "width": 1920, "height": 1080, "has_audio": True,
                   "fps": 30.0, "duration_s": duration},
        "sentences": sentences,
        "word_timings": words if timings else [],
        "shots": [{"index": 0, "start": 0.0, "end": duration, "seconds": duration, "motion_energy": None}],
        "entries": [],
        "unmeasured": [],
    }
    if events:
        inside = [busy[0] + k * 1.5 for k in range(20)] if busy else []
        outside = [10.0, 60.0, 200.0, 280.0]
        data["event_map"] = {
            "events": [{"type": "appear", "t": t, "frame": int(t * 30)} for t in sorted(inside + outside)]
            + [{"type": "hold", "t": 20.0, "frame": 600, "seconds": 3.0}],
            "sound": {"strong_onsets": sorted([t + 0.1 for t in inside] + [30.0, 250.0]), "onsets": [], "beats": []},
        }
    return data


def even_recording(*, lead: float = 0.0, event_at: float = 0.0, event_every: float | None = None,
                   motion: bool = True) -> dict:
    """A drawn five-minute recording that is the same all the way through: one two-second, six-word sentence every
    three seconds starting at `lead`, and one screen event and one strong sound hit `event_at` seconds into each
    sentence, or every `event_every` seconds whatever is being said."""
    duration = 300.0
    sentences, words = [], []
    t = lead
    while t + 2.0 <= duration:
        text = " ".join(f"w{round(t * 10)}n{k}" for k in range(5)) + " end."
        sentences.append({"start": t, "end": t + 2.0, "text": text})
        words += [{"start": round(t + k / 3, 3), "end": round(t + (k + 1) / 3, 3), "word": word}
                  for k, word in enumerate(text.split())]
        t += 3.0
    if event_every:
        times = [round(0.7 + k * event_every, 3) for k in range(int((duration - 0.7) / event_every))]
    else:
        times = [round(s["start"] + event_at, 3) for s in sentences]
    return {
        "format": "timeline-1",
        "source": {"file": "even.mp4", "sha256": "ef" * 32, "width": 1920, "height": 1080, "has_audio": True,
                   "fps": 30.0, "duration_s": duration},
        "sentences": sentences,
        "word_timings": words,
        "shots": [{"index": 0, "start": 0.0, "end": duration, "seconds": duration,
                   "motion_energy": {"mean": 4.0} if motion else None}],
        "entries": [],
        "unmeasured": [],
        "event_map": {"events": [{"type": "appear", "t": t, "frame": int(t * 30)} for t in times],
                      "sound": {"strong_onsets": [round(t + 0.05, 3) for t in times], "onsets": [], "beats": []}},
    }


class ProposedClipsTests(unittest.TestCase):
    def test_the_busy_stretch_is_proposed_first_and_runs_on_whole_sentences(self):
        found = clips.propose(recording())
        self.assertTrue(found["clips"])
        best = found["clips"][0]
        self.assertEqual(best["rank"], 1)
        self.assertGreaterEqual(best["start"], 114.0)
        self.assertLessEqual(best["end"], 154.0)
        starts = {s["start"] for s in recording()["sentences"]}
        ends = {s["end"] for s in recording()["sentences"]}
        for clip in found["clips"]:
            self.assertIn(clip["start"], starts)
            self.assertIn(clip["end"], ends)
            self.assertTrue(15.0 <= clip["seconds"] <= 60.0)
            self.assertGreater(clip["score"], 0.5)

    def test_the_label_and_the_words_are_the_recordings_own(self):
        data = recording()
        best = clips.propose(data)["clips"][0]
        first = next(s for s in data["sentences"] if s["start"] == best["start"])
        self.assertEqual(best["label"], first["text"] if len(first["text"]) <= 80 else first["text"][:79] + "…")
        self.assertEqual(best["start"], 120.0)  # the stretch furthest over the average, not just the earliest
        inside = [s["text"] for s in data["sentences"] if best["start"] <= s["start"] and s["end"] <= best["end"]]
        self.assertEqual(best["said"], " ".join(inside))
        self.assertEqual(best["sentences"], len(inside))

    def test_every_score_is_the_mean_of_measured_ratios_and_nothing_else(self):
        found = clips.propose(recording())
        self.assertEqual(found["measured"], ["speech", "screen_events", "sound_hits"])
        self.assertEqual(found["unmeasured"], ["motion"])
        for clip in found["clips"]:
            self.assertEqual(set(clip["measures"]), {"speech", "screen_events", "sound_hits"})
            parts = []
            for name, measure in clip["measures"].items():
                self.assertEqual(measure["recording"], found["recording"][name])
                self.assertAlmostEqual(measure["ratio"], measure["clip"] / measure["recording"], delta=0.02)
                parts.append(min(2.0, measure["clip"] / measure["recording"]) / 2.0)
            self.assertAlmostEqual(clip["score"], sum(parts) / len(parts), delta=0.01)

    def test_the_counts_inside_a_clip_are_the_real_counts(self):
        data = recording()
        best = clips.propose(data)["clips"][0]
        said = sum(1 for word in data["word_timings"] if best["start"] <= word["start"] < best["end"])
        speaking = 4.0 * best["sentences"]  # every drawn sentence lasts four seconds
        self.assertAlmostEqual(best["measures"]["speech"]["clip"], said / speaking, places=3)
        # Screen events are counted over the clip and half of the pause on either side of it (one second each way
        # in this drawing, where sentences sit two seconds apart), which is what the recording's own rate covers.
        shown = sum(1 for event in data["event_map"]["events"]
                    if event["type"] != "hold" and best["start"] - 1.0 <= event["t"] < best["end"] + 1.0)
        self.assertAlmostEqual(best["measures"]["screen_events"]["clip"], shown / (best["seconds"] + 2.0), places=3)
        heard = sum(1 for t in data["event_map"]["sound"]["strong_onsets"] if best["start"] - 1.0 <= t < best["end"] + 1.0)
        self.assertAlmostEqual(best["measures"]["sound_hits"]["clip"], heard / (best["seconds"] + 2.0), places=3)

    def test_clips_do_not_overlap_and_stop_at_the_count_asked_for(self):
        found = clips.propose(recording(), count=3)
        self.assertLessEqual(len(found["clips"]), 3)
        spans = sorted((clip["start"], clip["end"]) for clip in found["clips"])
        for (_, end), (start, _) in zip(spans, spans[1:]):
            self.assertLessEqual(end, start)
        self.assertEqual([clip["rank"] for clip in found["clips"]], list(range(1, len(found["clips"]) + 1)))
        scores = [clip["score"] for clip in found["clips"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_a_recording_with_no_spoken_sentences_proposes_nothing_and_says_why(self):
        data = recording()
        data["sentences"], data["word_timings"] = [], []
        found = clips.propose(data)
        self.assertEqual(found["clips"], [])
        self.assertIn("No spoken sentences were heard", found["reason"])
        self.assertIn("No clip is proposed. No spoken sentences were heard", clips.render_md(found))

    def test_a_recording_that_is_the_same_all_the_way_through_proposes_nothing(self):
        found = clips.propose(recording(busy=None, events=False))
        self.assertGreater(found["candidates"], 0)
        self.assertEqual(found["clips"], [])
        self.assertIn("above the recording's own average", found["reason"])

    def test_an_even_recording_with_screen_events_and_sound_hits_proposes_nothing(self):
        # A clip is cut to the edges of its sentences. Counting events over the clip's own length made every clip
        # beat the recording's rate, which includes the pauses, wherever the events sat near the speech.
        cases = {
            "an event as each sentence starts": even_recording(),
            "an event as each sentence ends": even_recording(event_at=1.9),
            "an event in the middle of each sentence": even_recording(event_at=1.0),
            "speech that starts late": even_recording(lead=1.3),
            "events on their own clock": even_recording(event_every=2.3),
            "sparse events on their own clock": even_recording(event_every=11.0),
            "no motion measured": even_recording(motion=False),
        }
        for name, data in cases.items():
            with self.subTest(name):
                found = clips.propose(data)
                self.assertGreater(found["candidates"], 0)
                self.assertIn("screen_events", found["measured"])
                self.assertIn("sound_hits", found["measured"])
                self.assertEqual(found["clips"], [])
                self.assertIn("above the recording's own average", found["reason"])

    def test_events_are_counted_over_the_clip_and_half_of_each_pause_beside_it(self):
        data = even_recording()
        self.assertEqual(clips._reaches(data["sentences"][:3], 9.0), [0.0, 2.5, 5.5, 9.0])
        self.assertEqual(clips._reaches([], 9.0), [])
        # The shares cover the recording once, so every event belongs to exactly one sentence.
        reaches = clips._reaches(data["sentences"], 300.0)
        self.assertEqual((reaches[0], reaches[-1], len(reaches)), (0.0, 300.0, len(data["sentences"]) + 1))
        self.assertEqual(reaches, sorted(reaches))

    def test_one_event_more_or_fewer_is_the_recordings_own_rate(self):
        self.assertEqual(clips._event_rate(6, 15.0, 1 / 3), 1 / 3)
        self.assertEqual(clips._event_rate(4, 15.0, 1 / 3), 1 / 3)
        self.assertEqual(clips._event_rate(7, 15.0, 1 / 3), 7 / 15)
        self.assertEqual(clips._event_rate(3, 15.0, 1 / 3), 3 / 15)
        self.assertEqual(clips._event_rate(0, 15.0, 1 / 3), 0.0)

    def test_a_burst_of_events_in_an_even_recording_is_still_proposed(self):
        data = even_recording()
        burst = [round(150.0 + k * 0.5, 3) for k in range(40)]
        data["event_map"]["events"] = sorted(
            data["event_map"]["events"] + [{"type": "flash", "t": t, "frame": int(t * 30)} for t in burst],
            key=lambda event: event["t"])
        data["event_map"]["sound"]["strong_onsets"] = sorted(data["event_map"]["sound"]["strong_onsets"] + burst)
        found = clips.propose(data)
        self.assertTrue(found["clips"])
        best = found["clips"][0]
        self.assertLess(best["start"], 170.0)
        self.assertGreater(best["end"], 150.0)
        self.assertGreater(best["measures"]["screen_events"]["ratio"], 1.0)

    def test_a_recording_too_short_for_one_clip_proposes_nothing(self):
        found = clips.propose(recording(busy=None, minutes=0.2))
        self.assertEqual((found["candidates"], found["clips"]), (0, []))
        self.assertIn("between 15 and 60 seconds", found["reason"])

    def test_with_nothing_measured_nothing_is_scored(self):
        data = recording(events=False)
        data["source"]["duration_s"] = 0.0
        found = clips.propose(data)
        self.assertEqual((found["clips"], found["measured"]), ([], []))
        self.assertIn("None of the four measures", found["reason"])

    def test_a_measure_that_was_not_taken_is_named_and_left_out_of_every_score(self):
        found = clips.propose(recording(events=False))
        self.assertEqual(found["measured"], ["speech"])
        self.assertEqual(found["unmeasured"], ["screen_events", "sound_hits", "motion"])
        self.assertTrue(found["clips"])
        for clip in found["clips"]:
            self.assertEqual(set(clip["measures"]), {"speech"})

    def test_words_are_counted_from_the_sentences_when_no_word_was_timed(self):
        found = clips.propose(recording(events=False, timings=False))
        self.assertTrue(found["clips"])
        best = found["clips"][0]
        self.assertAlmostEqual(best["measures"]["speech"]["clip"], len(best["said"].split()) / (4.0 * best["sentences"]),
                               places=3)

    def test_motion_is_weighted_by_the_time_spent_in_each_shot(self):
        data = recording(busy=None, events=False)
        data["shots"] = [{"index": 0, "start": 0.0, "end": 100.0, "seconds": 100.0, "motion_energy": _energy(1.0)},
                         {"index": 1, "start": 100.0, "end": 130.0, "seconds": 30.0, "motion_energy": _energy(9.0)},
                         {"index": 2, "start": 130.0, "end": 300.0, "seconds": 170.0, "motion_energy": _energy(1.0)}]
        found = clips.propose(data)
        self.assertIn("motion", found["measured"])
        self.assertAlmostEqual(found["recording"]["motion"], (100 + 270 + 170) / 300, places=3)
        best = found["clips"][0]
        self.assertTrue(best["start"] < 130.0 and best["end"] > 100.0)
        self.assertTrue(any(clip["starts_on_cut"] is False for clip in found["clips"]))

    def test_a_word_of_the_next_sentence_is_never_counted_in_a_clip(self):
        # Two sentences with no pause between them: the second one's first word starts as the first one ends.
        data = recording(busy=None, events=False)
        data["sentences"] = [{"start": 0.0, "end": 20.0, "text": "a b c d."}, {"start": 20.0, "end": 40.0, "text": "e f."},
                             {"start": 100.0, "end": 120.0, "text": "g."}]
        data["word_timings"] = [{"start": t, "end": t + 1, "word": w} for t, w in
                                ((0.0, "a"), (5.0, "b"), (10.0, "c"), (15.0, "d."), (20.0, "e"), (30.0, "f."), (100.0, "g."))]
        found = clips.propose(data, count=1)
        self.assertEqual([(clip["start"], clip["end"]) for clip in found["clips"]], [(0.0, 20.0)])
        self.assertEqual(found["clips"][0]["measures"]["speech"]["clip"], 0.2)  # four words in twenty seconds, not five

    def test_a_shot_with_no_text_in_a_film_that_has_a_text_track_lists_none(self):
        data = timeline_by_hand()
        data["screen_text_track"] = data["screen_text_track"][:1]  # only BIG IDEA, gone by 5.0 s
        data["entries"][2]["text_boxes"] = {"t": 10.0, "page": None, "lines": [_line("STRAY", 0.5)], "words": []}
        self.assertEqual(rebuild.sheet(data)["shots"][2]["text_boxes"], [])

    def test_a_ux_timeline_takes_its_text_boxes_from_its_stills(self):
        data = timeline_by_hand()
        data["screen_text_track"] = []
        data["entries"][1].update({"screen_text": "Settings", "text_boxes": {
            "t": 4.2, "page": {"width": 1280, "height": 720}, "lines": [_line("Settings", 0.05)], "words": [{"text": "Settings"}]}})
        boxes = rebuild.sheet(data)["shots"][1]["text_boxes"]
        self.assertEqual([(b["text"], b["from"], b["still"], b["words"]) for b in boxes], [("Settings", 4.2, 2, 1)])

    def test_the_pauses_either_side_are_measured(self):
        best = clips.propose(recording())["clips"][0]
        self.assertEqual((best["pause_before_s"], best["pause_after_s"]), (2.0, 2.0))

    def test_a_long_first_sentence_is_cut_short_in_the_label_and_kept_whole_in_said(self):
        data = recording()
        long = " ".join(["word"] * 40) + "."
        for sentence in data["sentences"]:
            if 120.0 <= sentence["start"] < 150.0:
                sentence["text"] = long
        best = clips.propose(data)["clips"][0]
        self.assertEqual(best["label"], long[:79] + "…")
        self.assertTrue(best["said"].startswith(long))

    def test_settings_that_make_no_sense_are_refused(self):
        with self.assertRaises(ValueError):
            clips.propose(recording(), min_s=30, max_s=10)
        with self.assertRaises(ValueError):
            clips.propose(recording(), count=0)

    def test_the_text_says_what_the_score_is_and_is_not(self):
        text = clips.render_md(clips.propose(recording()))
        for wanted in ("# Proposed clips: long.mp4", "0.5 is the recording's own average",
                       "It does not say the stretch is good.", "Measures that could not be taken: motion.",
                       "words for each second of speaking, against", "- Edges: a pause of 2.0 s before it; a pause of 2.0 s after it."):
            self.assertIn(wanted, text)


@NEEDS
class RebuildAndClipsOnADrawnClipTests(unittest.TestCase):
    """Both commands on a clip drawn by ffmpeg, with the words and the on-screen text given, as no speech model
    or text reader is needed to prove the arranging."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-rebuild-test-")
        cls.root = Path(cls.tmp.name)
        cls.clip = _event_clip(cls.root / "drawn.mp4", sound=True)
        cls.heard = audio.Heard("words", None, "whisper", "en", [{"start": 0.2, "end": 2.6, "text": "One two three. Four."}],
                                [{"start": 0.2, "end": 0.5, "word": "One"}, {"start": 0.6, "end": 0.9, "word": "two"},
                                 {"start": 1.0, "end": 1.4, "word": "three."}, {"start": 2.2, "end": 2.6, "word": "Four."}])
        cls.ocr = {"text": "BIG IDEA", "lines": ["BIG IDEA"], "text_area_share": 0.05, "biggest_line_share": 0.04,
                   "page": {"width": 320, "height": 180},
                   "boxes": [{"text": "BIG", "line": 0, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.04, "conf": 96}],
                   "line_boxes": [{"text": "BIG IDEA", "x": 0.1, "y": 0.1, "w": 0.6, "h": 0.04, "size": 0.04}]}
        real_which = tools.which
        cls.patches = [
            mock.patch.object(audio, "transcribe", return_value=cls.heard),
            mock.patch.object(visual, "faces", return_value={"available": False}),
            mock.patch.object(visual, "ocr_image", side_effect=lambda *a, **k: json.loads(json.dumps(cls.ocr))),
            mock.patch.object(tools, "which", side_effect=lambda name: name if name == "tesseract" else real_which(name)),
        ]
        for patch in cls.patches:
            patch.start()
        cls.folder, cls.sheet = rebuild.build(cls.clip, cls.root / "out", profile="social")

    @classmethod
    def tearDownClass(cls):
        for patch in cls.patches:
            patch.stop()
        cls.tmp.cleanup()

    def test_the_sheet_is_written_beside_the_timeline_it_was_made_from(self):
        names = {path.name for path in self.folder.iterdir()}
        self.assertTrue({"timeline.json", "timeline.md", "rebuild.json", "rebuild.md", "stills"} <= names)
        self.assertEqual(json.loads((self.folder / "rebuild.json").read_text(encoding="utf-8")), self.sheet)
        timeline = json.loads((self.folder / "timeline.json").read_text(encoding="utf-8"))
        self.assertEqual(rebuild.sheet(timeline), self.sheet)

    def test_the_drawn_clips_two_shots_come_out_with_everything_measured(self):
        shots = self.sheet["shots"]
        self.assertEqual([(s["timing"]["start"], s["timing"]["end"]) for s in shots], [(0.0, 2.0), (2.0, 3.0)])
        self.assertEqual([s["camera"]["setup"] for s in shots], [1, 2])
        self.assertEqual(shots[1]["timing"]["cut_in"]["frame"], 50)
        self.assertEqual([s["said"]["text"] for s in shots], ["One two three.", "Four."])
        self.assertEqual([e["type"] for e in shots[0]["screen_events"]], ["appear", "flash"])
        self.assertEqual(shots[0]["text_boxes"][0]["text"], "BIG IDEA")
        self.assertTrue(shots[1]["text_boxes"][0]["carried_in"])  # the words never left the screen
        self.assertEqual(shots[1]["text_boxes"][0]["to"], 3.0)
        self.assertEqual(set(shots[0]["grade"]), {"frames", "luma", "contrast", "saturation", "bw_share", "warmth"})
        self.assertGreater(shots[0]["pace"]["motion_energy"]["peak"], shots[1]["pace"]["motion_energy"]["peak"])
        self.assertGreaterEqual(len(shots[0]["sound"]["strong_hits"]), 3)
        self.assertIsNotNone(shots[1]["sound"]["cut_on_hit"])  # a click falls on the cut at 2.0 s
        self.assertEqual(self.sheet["unmeasured"], ["faces"])
        self.assertEqual(self.sheet["source"]["sha256"], tools.sha256_file(self.clip))

    def test_a_sheet_or_a_clip_list_already_written_is_never_written_over(self):
        before = (self.folder / "rebuild.json").read_bytes()
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["rebuild", str(self.folder / "timeline.json")]), 2)
        self.assertIn("already exists", said.getvalue())
        self.assertEqual((self.folder / "rebuild.json").read_bytes(), before)

    def test_the_commands_take_a_video_or_a_timeline_already_made(self):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["rebuild", str(self.clip), "--out", str(self.root / "cli"), "--profile", "social"]), 0)
            self.assertEqual(cli.main(["clips", str(self.folder / "timeline.json")]), 0)
        text = said.getvalue()
        self.assertIn("2 shots on 2 camera setups, 1 text layouts, 4 timed words", text)
        self.assertIn("No clip is proposed. No run of whole sentences lasts between 15 and 60 seconds", text)
        made = json.loads((self.folder / "clips.json").read_text(encoding="utf-8"))
        self.assertEqual((made["format"], made["clips"]), ("clips-1", []))
        self.assertIn("No clip is proposed.", (self.folder / "clips.md").read_text(encoding="utf-8"))
        folders = [path for path in (self.root / "cli").iterdir()]
        self.assertEqual(len(folders), 1)
        self.assertTrue((folders[0] / "rebuild.md").is_file())

    def test_short_clips_can_be_asked_for_and_are_scored_on_real_counts(self):
        timeline = json.loads((self.folder / "timeline.json").read_text(encoding="utf-8"))
        found = clips.propose(timeline, min_s=0.5, max_s=2.0, count=2)
        self.assertGreater(found["candidates"], 0)
        for clip in found["clips"]:
            self.assertIn(clip["label"], ("One two three.", "Four."))
            self.assertGreater(clip["score"], 0.5)

    def test_a_lean_timeline_given_to_rebuild_fails_with_the_reason(self):
        folder, _ = build_standalone(self.clip, self.root / "lean", profile="social", measures=False)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["rebuild", str(folder / "timeline.json")]), 2)
        self.assertIn("--lean", said.getvalue())
        self.assertFalse((folder / "rebuild.json").exists())

    def test_a_file_that_is_not_a_timeline_fails_in_one_line(self):
        other = self.root / "other.json"
        other.write_text('{"hello": 1}', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["clips", str(other)]), 2)
        self.assertIn("is not a timeline.json", said.getvalue())

    def test_running_past_the_time_budget_says_how_to_give_longer(self):
        with mock.patch.object(rebuild, "timeline_for", side_effect=TimelineBudget("stills")), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["rebuild", str(self.clip), "--out", str(self.root / "late")]), 2)
            self.assertEqual(cli.main(["clips", str(self.clip), "--out", str(self.root / "late")]), 2)
        self.assertEqual(said.getvalue().count("--budget SECONDS"), 2)

    def test_map_all_maps_a_film_the_timeline_would_leave_unmapped(self):
        from content_watcher.read import events

        with mock.patch.object(events, "MAP_MAX_S", 1.0):
            _, capped = build_standalone(self.clip, self.root / "capped", profile="social")
            _, whole = build_standalone(self.clip, self.root / "whole", profile="social", map_whole=True)
        self.assertNotIn("event_map", capped.data)
        self.assertIn("event_map", capped.data["unmeasured"])
        self.assertEqual(whole.data["event_map"]["counts"]["cut"], 1)


if __name__ == "__main__":
    unittest.main()
