"""The measures a rebuild of a video needs: frames in batches, each shot's grade and motion energy, the sound's
onsets and beats, the event map, and the word boxes, word timings and face samples the standalone timeline keeps.

Every picture and sound here is drawn or synthesised by the test; no real footage, post or voice is used. The
event-map case is HyperFrames' own test clip (`packages/cli/src/measure/events.test.ts` at commit 199c12c,
Apache-2.0, Copyright 2026 HeyGen, Inc.), and the beat and onset numbers were checked once against the original's
code on the same signals, on 26 December 2026.
"""

import contextlib
import io
import json
import math
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from content_watcher import cli, tools
from content_watcher.read import audio, events, look, read_path, rhythm, visual
from content_watcher.read import frames as frame_reader
from content_watcher.timeline import build_standalone
from content_watcher.timeline.build import _text_track
from tests.cw_helpers import FFMPEG, ffmpeg

try:
    import numpy
except Exception:  # noqa: BLE001
    numpy = None

NEEDS = unittest.skipUnless(FFMPEG and numpy is not None, "FFmpeg and numpy are required")


def _two_colours(path: Path) -> Path:
    """Two seconds of flat red, then one second of flat light blue, at 25 frames a second."""
    ffmpeg("-f", "lavfi", "-i", "color=c=red:s=320x180:d=2:r=25", "-f", "lavfi", "-i", "color=c=0x5070ff:s=320x180:d=1:r=25",
           "-filter_complex", "[0][1]concat=n=2:v=1,format=yuv420p[v]", "-map", "[v]", "-c:v", "libx264",
           "-preset", "ultrafast", str(path))
    return path


def _event_clip(path: Path, *, sound: bool = False) -> Path:
    """25 frames a second, 3 s: a white box appears on frame 13, the whole frame flashes white on frame 30 only,
    and the background cuts from dark blue to dark green on frame 50. With `sound`, a click every half second."""
    args = ["-f", "lavfi", "-i", "color=c=0x101830:s=320x180:r=25:d=2",
            "-f", "lavfi", "-i", "color=c=0x103018:s=320x180:r=25:d=1"]
    graph = ("[0][1]concat=n=2:v=1[bg];[bg]drawbox=x=200:y=100:w=60:h=40:color=white:t=fill:enable='gte(n,13)',"
             "drawbox=x=0:y=0:w=320:h=180:color=white:t=fill:enable='eq(n,30)'[v]")
    maps = ["-map", "[v]"]
    if sound:
        args += ["-f", "lavfi", "-t", "3", "-i", "sine=frequency=880:sample_rate=44100"]
        graph += ";[2]volume='if(lt(mod(t,0.5),0.04),1,0)':eval=frame[a]"
        maps += ["-map", "[a]", "-c:a", "aac"]
    ffmpeg(*args, "-filter_complex", graph, *maps, "-pix_fmt", "yuv420p", "-c:v", "libx264", "-crf", "0", str(path))
    return path


def clicks(times: list[float], seconds: float):
    """A short decaying 900 Hz burst at each time, as one channel of samples at the analysis rate."""
    rate = rhythm.ANALYSIS_RATE
    samples = numpy.zeros(int(rate * seconds), dtype=numpy.float32)
    k = numpy.arange(600)
    burst = (numpy.sin(2 * numpy.pi * 900 * k / rate) * numpy.exp(-k / 90)).astype(numpy.float32)
    for t in times:
        i = int(t * rate)
        samples[i:i + 600] += burst[:max(0, min(600, len(samples) - i))]
    return samples


@NEEDS
class FrameReaderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-measures-test-")
        cls.root = Path(cls.tmp.name)
        cls.clip = _two_colours(cls.root / "two.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_frames_arrive_in_batches_and_add_up_to_the_whole_film(self):
        batches = list(frame_reader.stream(self.clip, ["scale=32:18"], 32, 18, batch=20))
        self.assertEqual([len(b) for b in batches][:3], [20, 20, 20])
        self.assertEqual(sum(len(b) for b in batches), 75)
        self.assertEqual(batches[0].shape[1:], (18, 32))
        colour = frame_reader.read(self.clip, ["scale=32:18"], 32, 18, channels=3, start=2.2, seconds=0.4)
        self.assertEqual(colour.shape[1:], (18, 32, 3))
        self.assertGreater(int(colour[0, 9, 16, 2]), int(colour[0, 9, 16, 0]))  # blue after the cut

    def test_a_failing_ffmpeg_is_an_error_not_an_empty_film(self):
        with self.assertRaises(RuntimeError):
            list(frame_reader.stream(self.root / "missing.mp4", ["scale=32:18"], 32, 18))

    def test_the_height_stays_even(self):
        self.assertEqual(frame_reader.scaled_height(720, 1280, 160), 284)
        self.assertEqual(frame_reader.scaled_height(1920, 1080, 160), 90)

    def test_a_png_is_written_with_its_size_and_pixels(self):
        picture = numpy.zeros((4, 6, 3), dtype=numpy.uint8)
        picture[1, 2] = (255, 0, 0)
        raw = frame_reader.write_png(self.root / "p.png", picture).read_bytes()
        self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(raw[16:24], (6).to_bytes(4, "big") + (4).to_bytes(4, "big"))
        body = zlib.decompress(raw[raw.index(b"IDAT") + 4:raw.index(b"IEND") - 8])
        self.assertEqual(body[19 + 1 + 6:19 + 1 + 9], b"\xff\x00\x00")  # row 1 starts at byte 19, after its filter byte


@unittest.skipUnless(numpy is not None, "numpy is required")
class LookTests(unittest.TestCase):
    def frame(self, r: int, g: int, b: int):
        return numpy.full((1, 10, 16, 3), (r, g, b), dtype=numpy.uint8)

    def test_a_grey_frame_is_black_and_white_and_a_red_one_is_warm(self):
        grey = look.frame_looks(self.frame(120, 120, 120))[0]
        self.assertTrue(grey["bw"])
        self.assertEqual((round(grey["luma"]), grey["contrast"], grey["sat"], grey["warm"]), (120, 0.0, 0.0, 0.0))
        red = look.frame_looks(self.frame(200, 40, 40))[0]
        self.assertFalse(red["bw"])
        self.assertEqual((round(red["sat"], 2), red["warm"]), (0.8, 160.0))
        self.assertLess(look.frame_looks(self.frame(40, 40, 200))[0]["warm"], 0)

    def test_several_frames_become_one_look(self):
        both = look.summarise(look.frame_looks(numpy.concatenate([self.frame(120, 120, 120), self.frame(200, 40, 40)])))
        self.assertEqual((both["frames"], both["bw_share"], both["warmth"]), (2, 0.5, 80.0))

    def test_two_looks_are_compared_as_ratios_and_differences(self):
        ref = look.summarise(look.frame_looks(self.frame(200, 40, 40)))
        same = look.compare_look(ref, ref)
        self.assertEqual((same["luma_ratio"], same["saturation_ratio"], same["warmth_diff"]), (1.0, 1.0, 0.0))
        self.assertTrue(look.same_look(same))
        cool = look.summarise(look.frame_looks(self.frame(40, 40, 200)))
        self.assertFalse(look.same_look(look.compare_look(ref, cool)))

    def test_each_shot_gets_its_share_of_the_energy_curve_without_the_cut(self):
        curve = [0.0] * 24 + [90.0] + [2.0] * 11  # two seconds still, the cut, one second moving
        first, second = look.shot_energy(curve, [(0.0, 2.0), (2.0, 3.0)])
        self.assertEqual((first["mean"], first["peak"], first["still_share"]), (0.0, 0.0, 1.0))
        self.assertEqual((second["mean"], second["peak"], second["still_share"]), (2.0, 2.0, 0.0))
        self.assertEqual(look.shot_energy(curve, [(0.0, 0.1)]), [None])  # too short to hold a pair of frames

    def test_two_energy_curves_are_compared_at_their_best_lag(self):
        curve = [5 + 5 * math.sin(k * k * 0.37) for k in range(60)]  # never repeats within a second
        same = look.compare_energy(curve, curve)
        self.assertEqual((same["r"], same["lag_s"], same["mean_ratio"], same["peak_ratio"]), (1.0, 0.0, 1.0, 1.0))
        late = look.compare_energy(curve, [0.0, 0.0, 0.0, *curve])
        self.assertEqual((late["r"], late["lag_s"]), (1.0, 0.25))


@NEEDS
class ShotLookOnVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-look-test-")
        cls.clip = _two_colours(Path(cls.tmp.name) / "two.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_red_shot_is_warm_and_a_blue_one_is_cool(self):
        red, blue = look.shot_looks(self.clip, [(0.0, 2.0), (2.0, 3.0)], duration=3.0, width=320, height=180)
        self.assertEqual((red["frames"], blue["frames"]), (4, 2))
        self.assertGreater(red["warmth"], 150)
        self.assertLess(blue["warmth"], -150)
        self.assertEqual((red["bw_share"], blue["bw_share"]), (0.0, 0.0))

    def test_a_shot_too_short_for_a_sample_gets_a_frame_of_its_own(self):
        short = look.shot_looks(self.clip, [(2.1, 2.3)], duration=3.0, width=320, height=180)[0]
        self.assertEqual(short["frames"], 1)
        self.assertLess(short["warmth"], -150)

    def test_flat_colour_has_no_motion_and_the_cut_is_not_motion(self):
        curve = look.energy_curve(self.clip, width=320, height=180)
        self.assertEqual(len(curve), 35)  # 36 frames on the 12 a second grid
        self.assertGreater(max(curve), 20)  # the cut itself
        first, second = look.shot_energy(curve, [(0.0, 2.0), (2.0, 3.0)])
        self.assertEqual((first["peak"], second["peak"]), (0.0, 0.0))
        self.assertEqual((first["still_share"], second["still_share"]), (1.0, 1.0))


@unittest.skipUnless(numpy is not None, "numpy is required")
class RhythmTests(unittest.TestCase):
    def test_every_click_is_an_onset_at_its_time(self):
        times = [0.3 + k * 60 / 128 for k in range(60)]
        found = rhythm.onsets(clicks(times, 30))
        self.assertEqual(len(found), 60)
        for said, heard in zip(times, found):
            self.assertAlmostEqual(heard["t"], said, delta=0.02)
        self.assertEqual(max(o["strength"] for o in found), 1.0)

    def test_a_steady_click_gives_its_beat_and_tempo(self):
        found = rhythm.beats(clicks([0.3 + k * 60 / 128 for k in range(60)], 30))
        self.assertEqual(len(found["times"]), 60)
        self.assertAlmostEqual(found["confidence"], 0.965, delta=0.01)  # the original's answer on this signal
        self.assertNotIn("reason", found)
        pace = rhythm.tempo(found["times"])
        self.assertEqual(pace["value"], 128.0)
        self.assertEqual({point["bpm"] for point in pace["curve"]}, {128.0})

    def test_no_beat_is_said_with_a_reason_never_guessed(self):
        speeding = rhythm.beats(clicks(list(numpy.cumsum([0.6 - 0.004 * k for k in range(50)])), 30))
        self.assertEqual((speeding["times"], speeding["reason"]), ([], "no steady beat"))
        short = rhythm.beats(clicks([0.2, 0.7, 1.2, 1.7], 3))
        self.assertEqual((short["times"], short["reason"]), ([], "too short for a steady beat"))
        silent = numpy.zeros(rhythm.ANALYSIS_RATE * 8, dtype=numpy.float32)
        self.assertEqual(rhythm.onsets(silent), [])
        self.assertEqual(rhythm.beats(silent)["times"], [])
        self.assertEqual(rhythm.tempo([]), {"value": None, "curve": []})
        self.assertEqual(rhythm.onsets(numpy.zeros(0, dtype=numpy.float32)), [])

    def test_two_hits_closer_than_the_gap_keep_the_stronger(self):
        found = rhythm.onsets(clicks([1.0, 3.0], 5))
        self.assertEqual(len(found), 2)
        self.assertGreaterEqual(found[1]["t"] - found[0]["t"], 1.9)


@NEEDS
class EventMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-events-test-")
        cls.root = Path(cls.tmp.name)
        cls.clip = _event_clip(cls.root / "events.mp4")
        cls.loud = _event_clip(cls.root / "loud.mp4", sound=True)
        cls.found = events.detect_in_video(cls.clip, fps=25.0, width=320, height=180, start=0, end=3)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def of(self, kind: str, found: dict | None = None) -> list[dict]:
        return [e for e in (found or self.found)["events"] if e["type"] == kind]

    def test_an_appear_a_one_frame_flash_a_cut_and_a_hold_are_told_apart_each_on_its_frame(self):
        self.assertEqual([e["frame"] for e in self.of("appear")], [13])
        self.assertEqual(self.of("appear")[0]["cells"], ["r2c2", "r2c3", "r3c2", "r3c3"])
        self.assertEqual(self.of("appear")[0]["roi"], [160, 90, 160, 90])
        self.assertEqual([[e["frame"], e["frames"]] for e in self.of("flash")], [[30, 1]])
        self.assertEqual([e["frame"] for e in self.of("cut")], [50])
        self.assertEqual([e["t"] for e in self.of("cut")], [2.0])
        self.assertGreater(len(self.of("hold")), 0)
        self.assertEqual(events.count_events(self.found["events"]),
                         {"cut": 1, "flash": 1, "appear": 1, "disappear": 0, "change": 0, "hold": 4})

    def test_the_events_group_into_windows_worth_a_look(self):
        windows = events.look_windows(self.found["events"], 25.0, [0.5, 1.21, 2.9])
        self.assertEqual([w["what"][0].split(" ")[0] for w in windows], ["appear", "flash", "cut"])
        self.assertEqual(windows[1]["onset_frames"], [30])
        self.assertEqual(windows[1]["what"], ["flash 1f"])
        self.assertEqual([w.get("onsets") for w in windows], [[0.5], [1.21], None])

    def test_events_close_together_share_a_window_up_to_a_second_and_a_half(self):
        near = [{"type": "change", "t": 1.0, "frame": 25, "frames": 1}, {"type": "change", "t": 1.2, "frame": 30, "frames": 1},
                {"type": "cut", "t": 4.0, "frame": 100}, {"type": "hold", "t": 4.0, "frame": 100, "seconds": 1.0}]
        windows = events.look_windows(near, 25.0)
        self.assertEqual([w["what"] for w in windows], [["change", "change"], ["cut"]])
        self.assertEqual(windows[0]["onset_frames"], [25, 30])

    def test_one_region_can_be_measured_on_its_own(self):
        found = events.detect_in_video(self.clip, fps=25.0, width=320, height=180, start=0.2, end=3,
                                       roi=[160, 90, 160, 90], grid=None)
        self.assertEqual([(e["type"], e["frame"]) for e in found["events"] if e["type"] != "hold"],
                         [("appear", 13), ("flash", 30), ("cut", 50)])
        self.assertNotIn("cells", self.of("appear", found)[0])

    def test_a_long_film_read_in_stretches_finds_each_event_once(self):
        whole = events.event_map(self.clip, duration=3.0, fps=25.0, width=320, height=180, has_audio=False)
        with mock.patch.object(events, "STRETCH_S", 1.1), mock.patch.object(events, "LEAD_S", 0.6), \
                mock.patch.object(events, "TAIL_S", 0.3):
            parts = events.event_map(self.clip, duration=3.0, fps=25.0, width=320, height=180, has_audio=False)
        for found in (whole, parts):
            self.assertEqual([(e["type"], e["frame"]) for e in found["events"] if e["type"] not in ("hold",)],
                             [("appear", 13), ("flash", 30), ("cut", 50)])
            self.assertEqual(found["shots"], [{"start": 0.0, "end": 2.0}, {"start": 2.0, "end": 3.0}])
            self.assertIsNone(found["sound"])
        self.assertEqual((whole["frames"], parts["frames"]), (75, 75))
        held = [{"t": 0.0, "seconds": 0.52}, {"t": 0.52, "seconds": 0.68}, {"t": 1.24, "seconds": 0.76},
                {"t": 2.0, "seconds": 1.0}]
        self.assertEqual(whole["holds"], held)
        self.assertEqual(parts["holds"], held)  # a hold that runs across a join is still one hold

    def test_the_map_carries_the_sounds_hits_beside_the_pictures(self):
        found = events.event_map(self.loud, duration=3.0, fps=25.0, width=320, height=180, has_audio=True)
        sound = found["sound"]
        for said in (0.5, 1.0, 1.5, 2.0, 2.5):  # each click starts with a strong onset (and ends with another)
            self.assertTrue(any(abs(heard - said) <= 0.06 for heard in sound["strong_onsets"]), (said, sound["strong_onsets"]))
        self.assertEqual(len(sound["onsets"]), len({o["t"] for o in sound["onsets"]}))
        self.assertEqual((sound["beats"], sound["bpm"], sound["beat_reason"]), ([], None, "too short for a steady beat"))
        cut_window = next(w for w in found["windows"] if "cut" in w["what"])
        self.assertTrue(cut_window["onsets"])  # the click at 2 s lands with the cut

    def test_a_strip_picture_shows_each_event_before_and_after(self):
        strip = events.draw_strip(self.clip, self.found, self.root / "strip.png", fps=25.0, width=320, height=180)
        self.assertEqual(strip.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(int.from_bytes(strip.read_bytes()[16:20], "big"), 3 * (2 * 160 + 12))
        self.assertIsNone(events.draw_strip(self.clip, {"shown": []}, self.root / "none.png", fps=25.0, width=320, height=180))

    def test_the_events_command_prints_json_or_writes_once(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["events", str(self.clip)]), 0)
        printed = json.loads(out.getvalue())
        self.assertEqual((printed["file"], printed["grid"], printed["counts"]["cut"]), ("events.mp4", "4x4", 1))
        folder = self.root / "written"
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["events", str(self.clip), "--out", str(folder), "--grid", "2x2"]), 0)
            self.assertEqual(cli.main(["events", str(self.clip), "--out", str(folder)]), 2)  # never over an earlier one
            self.assertEqual(cli.main(["events", str(self.clip), "--grid", "wide"]), 2)
            self.assertEqual(cli.main(["events", str(self.clip), "--start", "2", "--end", "1"]), 2)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["events.events.json", "events.events.png"])
        written = json.loads((folder / "events.events.json").read_text(encoding="utf-8"))
        self.assertEqual((written["grid"], written["strip"]), ("2x2", "events.events.png"))
        self.assertIn("already exists", said.getvalue())

    def test_under_three_frames_there_is_nothing_to_say(self):
        self.assertEqual(events.detect(numpy.zeros((2, 90, 160), dtype=numpy.uint8), fps=25.0)["events"], [])

    def test_a_confirmed_cut_inside_a_run_of_whole_frame_changes_is_kept_as_the_cut(self):
        def never(span):
            return False

        # Frames 5 to 9 all change everywhere: a fast-moving shot that ends on a hard cut at frame 9.
        self.assertEqual(events.confirmed_cuts([[5, 9]], {9}, never), [[9, 9]])
        self.assertEqual(events.confirmed_cuts([[5, 9]], {5, 6}, never), [[5, 6]])  # a cut into a moving shot
        self.assertEqual(events.confirmed_cuts([[5, 9]], {5, 9}, never), [[5, 5], [9, 9]])
        self.assertEqual(events.confirmed_cuts([[5, 9], [20, 20]], set(), lambda span: span == [20, 20]), [[20, 20]])
        self.assertEqual(events.confirmed_cuts([[5, 5], [6, 6]], {5, 6}, never), [[5, 5], [6, 6]])

    def test_a_hard_cut_straight_out_of_a_fast_moving_shot_is_a_cut_in_the_map(self):
        # Twenty frames of a picture sliding a third of its width a frame (every cell changes on every frame),
        # then a hard cut on frame 20 to a still picture. The map used to test only the run's first frame against
        # the cut finder's cuts, and so reported this cut as nothing but movement.
        rng = numpy.random.default_rng(7)
        wide = numpy.kron(rng.integers(0, 255, (9, 160), dtype=numpy.uint8), numpy.ones((10, 10), dtype=numpy.uint8))
        moving = [wide[:, 53 * k % 1440:53 * k % 1440 + 160] for k in range(20)]
        after = numpy.kron(rng.integers(0, 255, (3, 4), dtype=numpy.uint8), numpy.ones((30, 40), dtype=numpy.uint8))
        grey = numpy.stack([*moving, *([after] * 20)])
        without = events.detect(grey, fps=25.0, real_cuts=set())
        self.assertEqual([e for e in without["events"] if e["type"] == "cut"], [])
        found = events.detect(grey, fps=25.0, real_cuts={20})
        cuts = [e for e in found["events"] if e["type"] == "cut"]
        self.assertEqual([(e["frame"], e["t"]) for e in cuts], [(20, 0.8)])
        self.assertNotIn("frames", cuts[0])

    def test_a_frame_is_timed_by_the_files_timestamps_when_they_are_given(self):
        self.assertEqual(events.frame_time(10, 25.0), 0.4)
        self.assertEqual(events.frame_time(10, 25.0, [0.35 + k / 25 for k in range(20)]), 0.75)
        self.assertEqual(events.frame_time(30, 25.0, [0.35 + k / 25 for k in range(20)]), 1.2)  # past the list
        self.assertEqual(events.frame_at(1.0, 25.0), 25)
        self.assertEqual(events.frame_at(0.75, 25.0, [0.35 + k / 25 for k in range(20)]), 10)
        self.assertEqual(events.frame_at(0.0, 25.0, [0.35 + k / 25 for k in range(20)]), 0)
        held = events.holds([0.0] * 20, 25.0, 0, [0.35 + k / 25 for k in range(20)])
        self.assertEqual((held[0]["frame"], held[0]["t"]), (0, 0.35))


def _late_picture(path: Path, source: Path, late: float, seconds: float) -> Path:
    """The same film with its picture starting `late` seconds after its sound, as many phone recordings do."""
    ffmpeg("-itsoffset", str(late), "-i", str(source), "-f", "lavfi", "-t", str(seconds + late), "-i",
           "sine=frequency=440:sample_rate=44100", "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", str(path))
    return path


@NEEDS
class EventMapNumbersFramesAsTheCutFinderDoesTests(unittest.TestCase):
    """A film whose picture starts later than its sound. ffmpeg used to pad the gap with copies of the first frame
    for the event map and not for the cut finder, so the two numbered the same cut ten frames apart in one file."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-late-test-")
        cls.root = Path(cls.tmp.name)
        cls.plain = _event_clip(cls.root / "events.mp4")
        cls.late = _late_picture(cls.root / "late.mp4", cls.plain, 0.4, 3.0)
        cls.cuts = visual.frame_cuts(cls.late, duration=3.4, fps=25.0)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def cut_events(self, found: dict) -> list[tuple[int, float]]:
        return [(e["frame"], e["t"]) for e in found["events"] if e["type"] == "cut"]

    def test_the_picture_really_starts_late(self):
        from content_watcher.read import cutfinder

        times = cutfinder.frame_times(self.late)
        self.assertEqual(len(times), 75)
        self.assertAlmostEqual(times[0], 0.4, delta=0.03)
        self.assertEqual([(c["frame"], c["t"]) for c in self.cuts["cuts"]], [(50, round(times[50], 3))])

    def test_the_map_and_the_cut_finder_give_one_cut_one_frame_and_one_time(self):
        known = {cut["frame"] for cut in self.cuts["cuts"]}
        for given in (known, None):
            found = events.event_map(self.late, duration=3.4, fps=25.0, width=320, height=180, has_audio=False,
                                     known_cuts=given)
            self.assertEqual(self.cut_events(found), [(c["frame"], c["t"]) for c in self.cuts["cuts"]], given)
            self.assertEqual((found["timed_by"], found["evened_out"], found["frames"]), ("timestamps", False, 75))
            self.assertEqual([(e["type"], e["frame"]) for e in found["events"] if e["type"] in ("appear", "flash")],
                             [("appear", 13), ("flash", 30)])
            self.assertEqual(len(found["shots"]), len(self.cuts["shots"]))

    def test_a_film_read_in_stretches_keeps_the_same_numbers_and_times(self):
        known = {cut["frame"] for cut in self.cuts["cuts"]}
        with mock.patch.object(events, "STRETCH_S", 1.1), mock.patch.object(events, "LEAD_S", 0.6), \
                mock.patch.object(events, "TAIL_S", 0.3):
            parts = events.event_map(self.late, duration=3.4, fps=25.0, width=320, height=180, has_audio=False,
                                     known_cuts=known)
        whole = events.event_map(self.late, duration=3.4, fps=25.0, width=320, height=180, has_audio=False,
                                 known_cuts=known)
        self.assertEqual(self.cut_events(parts), self.cut_events(whole))
        self.assertEqual([(e["type"], e["frame"], e["t"]) for e in parts["events"] if e["type"] != "hold"],
                         [(e["type"], e["frame"], e["t"]) for e in whole["events"] if e["type"] != "hold"])
        self.assertEqual(parts["frames"], 75)

    def test_a_part_of_the_film_is_numbered_by_the_whole_films_frames(self):
        found = events.detect_in_video(self.late, fps=25.0, width=320, height=180, start=1.5, end=3.4)
        self.assertEqual(found["timed_by"], "timestamps")
        self.assertEqual(self.cut_events(found), [(c["frame"], c["t"]) for c in self.cuts["cuts"]])

    def test_the_strip_picture_shows_the_frames_either_side_of_the_cut(self):
        found = events.detect_in_video(self.late, fps=25.0, width=320, height=180, start=0, end=3.4)
        asked = []
        real_read = frame_reader.read

        def spy(path, filters, *args, **kwargs):
            asked.append((filters, kwargs))
            return real_read(path, filters, *args, **kwargs)

        with mock.patch.object(frame_reader, "read", side_effect=spy):
            strip = events.draw_strip(self.late, found, self.root / "strip.png", fps=25.0, width=320, height=180)
        self.assertEqual(strip.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        self.assertIn("eq(n\\,49)+eq(n\\,50)", asked[0][0][0])  # frame 49 is the last blue one, 50 the first green
        self.assertTrue(asked[0][1]["picked"])
        frames = real_read(self.late, asked[0][0], 160, 90, channels=3, picked=True)
        cut = sorted({e[side] for e in found["shown"] for side in ("before", "after")}).index(49)
        self.assertGreater(int(frames[cut][45, 10, 2]), int(frames[cut][45, 10, 1]))  # blue before
        self.assertGreater(int(frames[cut + 1][45, 10, 1]), int(frames[cut + 1][45, 10, 2]))  # green after

    def test_without_timestamps_the_map_still_comes_out_timed_by_the_frame_rate(self):
        from content_watcher.read import cutfinder

        with mock.patch.object(cutfinder, "frame_times", return_value=None):
            found = events.event_map(self.plain, duration=3.0, fps=25.0, width=320, height=180, has_audio=False)
        self.assertEqual((found["timed_by"], self.cut_events(found)), ("frame_rate", [(50, 2.0)]))

    def test_timestamps_that_do_not_cover_the_frames_are_not_trusted(self):
        from content_watcher.read import cutfinder

        short = [k / 25 for k in range(40)]  # the file decodes 75 frames
        with mock.patch.object(cutfinder, "frame_times", return_value=short):
            found = events.event_map(self.plain, duration=3.0, fps=25.0, width=320, height=180, has_audio=False,
                                     known_cuts={50})
        self.assertEqual((found["timed_by"], found["frames"], self.cut_events(found)), ("frame_rate", 75, [(50, 2.0)]))

    def test_one_timeline_gives_each_cut_one_frame_and_one_time_in_both_lists(self):
        heard = audio.Heard("silent", "no_speech")
        with mock.patch.object(audio, "transcribe", return_value=heard), \
                mock.patch.object(visual, "faces", return_value={"available": False}):
            folder, built = build_standalone(self.late, self.root / "timeline", profile="social")
        data = json.loads((folder / "timeline.json").read_text(encoding="utf-8"))
        self.assertNotIn("event_map", data["unmeasured"])
        by_finder = [(cut["frame"], cut["t"]) for cut in data["cuts"]["cuts"]]
        self.assertEqual(by_finder, [(c["frame"], c["t"]) for c in self.cuts["cuts"]])
        self.assertEqual(self.cut_events(data["event_map"]), by_finder)
        self.assertEqual(len(data["event_map"]["shots"]), len(data["shots"]))
        self.assertEqual(data["event_map"]["timed_by"], "timestamps")

    def test_known_cuts_are_set_aside_when_the_map_is_not_numbered_by_the_files_own_frames(self):
        # A wrong frame number handed in must not make a cut where the picture does not change.
        found = events.detect_in_video(self.plain, fps=25.0, width=320, height=180, start=0, end=3,
                                       known_cuts={20}, by_frame_rate=True)
        self.assertEqual((found["timed_by"], self.cut_events(found)), ("frame_rate", [(50, 2.0)]))

    def test_a_film_read_at_a_steady_rate_starts_its_count_at_nought_seconds(self):
        found = events.event_map(self.late, duration=3.4, fps=25.0, width=320, height=180, has_audio=False,
                                 even_out=True)
        self.assertEqual((found["timed_by"], found["evened_out"]), ("frame_rate", True))
        self.assertEqual(self.cut_events(found), [(60, 2.4)])  # the cut is 2.4 s into the file: 0.4 s late, then 2 s
        strip_from = events.detect_in_video(self.late, fps=25.0, width=320, height=180, start=0, end=3.4, even_out=True)
        asked = []
        real_read = frame_reader.read

        def spy(path, filters, *args, **kwargs):
            asked.append(filters)
            return real_read(path, filters, *args, **kwargs)

        with mock.patch.object(frame_reader, "read", side_effect=spy):
            events.draw_strip(self.late, strip_from, self.root / "steady.png", fps=25.0, width=320, height=180)
        self.assertEqual(asked[0][0], "fps=25.0:start_time=0")


TSV = "\n".join([
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext",
    "1\t1\t0\t0\t0\t0\t0\t0\t1000\t2000\t-1\t",
    "5\t1\t1\t1\t1\t1\t100\t200\t300\t80\t96.5\tBIG",
    "5\t1\t1\t1\t1\t2\t420\t210\t280\t70\t91.2\tIDEA",
    "5\t1\t2\t1\t1\t1\t50\t1500\t200\t40\t88.0\tsmall",
    "5\t1\t2\t1\t1\t2\t270\t1500\t120\t40\t30.0\tblur",
    "5\t1\t3\t1\t1\t1\t10\t10\t5\t5\t99.0\t|",
])


class WordBoxTests(unittest.TestCase):
    def read(self) -> dict:
        with mock.patch.object(tools, "which", return_value="tesseract"), \
                mock.patch.object(tools, "run", return_value=tools.Ran(0, TSV, "")):
            return visual.ocr_image(Path("picture.png"))

    def test_what_a_reading_always_had_is_unchanged(self):
        found = self.read()
        self.assertEqual(found["text"], "BIG IDEA\nsmall")
        self.assertEqual(found["lines"], ["BIG IDEA", "small"])
        self.assertEqual(found["text_area_share"], round((300 * 80 + 280 * 70 + 200 * 40) / 2_000_000, 3))
        self.assertEqual(found["biggest_line_share"], 0.04)

    def test_each_word_and_line_keeps_its_box_and_size(self):
        found = self.read()
        self.assertEqual(found["page"], {"width": 1000, "height": 2000})
        self.assertEqual(found["boxes"], [
            {"text": "BIG", "line": 0, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.04, "conf": 96},
            {"text": "IDEA", "line": 0, "x": 0.42, "y": 0.105, "w": 0.28, "h": 0.035, "conf": 91},
            {"text": "small", "line": 1, "x": 0.05, "y": 0.75, "w": 0.2, "h": 0.02, "conf": 88},
        ])
        self.assertEqual(found["line_boxes"], [
            {"text": "BIG IDEA", "x": 0.1, "y": 0.1, "w": 0.6, "h": 0.04, "size": 0.04},
            {"text": "small", "x": 0.05, "y": 0.75, "w": 0.2, "h": 0.02, "size": 0.02},
        ])

    def test_the_layout_track_keeps_each_change_once(self):
        first = self.read()
        moved = json.loads(json.dumps(first))
        moved["line_boxes"][0]["y"] = 0.3
        samples = [{"t": 0.5, "ocr": first}, {"t": 1.0, "ocr": first}, {"t": 1.5, "ocr": None}, {"t": 2.0, "ocr": first},
                   {"t": 2.5, "ocr": moved}, {"t": 3.0, "ocr": {"text": "", "line_boxes": [], "boxes": []}}]
        track = _text_track(samples)
        self.assertEqual([entry["t"] for entry in track], [0.5, 2.0, 2.5])
        self.assertEqual(track[0]["lines"][0]["size"], 0.04)
        self.assertEqual(len(track[0]["words"]), 3)
        self.assertEqual(track[0]["page"], {"width": 1000, "height": 2000})


@unittest.skipUnless(numpy is not None, "numpy is required")
class FaceSampleTests(unittest.TestCase):
    def test_each_face_sample_keeps_the_box_it_was_found_in(self):
        class Detector:
            def __init__(self, path):
                pass

            def empty(self):
                return False

            def detectMultiScale(self, frame, **options):  # noqa: N802 - OpenCV's own name
                return numpy.array([[80, 36, 64, 72]]) if frame[0, 0] else numpy.zeros((0, 4))

        fake = mock.Mock()
        fake.data.haarcascades = "cascades"
        fake.CascadeClassifier = Detector
        frames = numpy.zeros((8, 180, 320), dtype=numpy.uint8)
        frames[:4] = 1  # a face in the first second, none in the second
        with mock.patch.object(visual, "_cv2", return_value=fake):
            found = visual.faces(visual.Frames(4.0, 320, 180, frames))
        self.assertEqual(found["samples"][0], {"t": 0.0, "height_share": 0.4, "centre_x": 0.35, "eye_line": 0.36,
                                               "box": [0.25, 0.2, 0.2, 0.4]})
        self.assertEqual(found["samples"][-1], {"t": 1.5})
        self.assertEqual((found["share_on_face"], found["framing"]), (0.5, "close"))


ADDED = ("word_timings", "face_samples", "screen_text_track", "cuts", "shots", "event_map")


@NEEDS
class StandaloneTimelineKeepsEverythingTests(unittest.TestCase):
    """`content-watch timeline` keeps what the reading measures and throws away."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-keep-test-")
        cls.root = Path(cls.tmp.name)
        cls.clip = _event_clip(cls.root / "kept.mp4", sound=True)
        cls.heard = audio.Heard("words", None, "whisper", "en", [{"start": 0.2, "end": 2.6, "text": "One two three. Four."}],
                                [{"start": 0.2, "end": 0.5, "word": "One"}, {"start": 0.6, "end": 0.9, "word": "two"},
                                 {"start": 1.0, "end": 1.4, "word": "three."}, {"start": 2.2, "end": 2.6, "word": "Four."}])
        cls.faces = {"available": True, "method": "test", "frames_checked": 3, "share_on_face": 0.667, "samples": [
            {"t": 0.0, "height_share": 0.3, "centre_x": 0.5, "eye_line": 0.4, "box": [0.4, 0.2, 0.2, 0.3]},
            {"t": 0.5}, {"t": 1.0, "height_share": 0.31, "centre_x": 0.5, "eye_line": 0.4, "box": [0.4, 0.2, 0.2, 0.31]}]}
        cls.ocr = {"text": "BIG IDEA", "lines": ["BIG IDEA"], "text_area_share": 0.05, "biggest_line_share": 0.04,
                   "page": {"width": 320, "height": 180},
                   "boxes": [{"text": "BIG", "line": 0, "x": 0.1, "y": 0.1, "w": 0.3, "h": 0.04, "conf": 96},
                             {"text": "IDEA", "line": 0, "x": 0.42, "y": 0.1, "w": 0.28, "h": 0.04, "conf": 91}],
                   "line_boxes": [{"text": "BIG IDEA", "x": 0.1, "y": 0.1, "w": 0.6, "h": 0.04, "size": 0.04}]}
        real_which = tools.which
        cls.patches = [
            mock.patch.object(audio, "transcribe", return_value=cls.heard),
            mock.patch.object(visual, "faces", return_value=json.loads(json.dumps(cls.faces))),
            mock.patch.object(visual, "ocr_image", side_effect=lambda *a, **k: json.loads(json.dumps(cls.ocr))),
            mock.patch.object(tools, "which", side_effect=lambda name: name if name == "tesseract" else real_which(name)),
        ]
        for patch in cls.patches:
            patch.start()
        try:
            cls.folder, cls.built = build_standalone(cls.clip, cls.root / "out", profile="social")
            cls.lean_folder, cls.lean = build_standalone(cls.clip, cls.root / "lean", profile="social", measures=False)
            cls.reading = read_path(cls.clip, out=cls.root / "readings")[0]
        finally:
            for patch in cls.patches:
                patch.stop()
        cls.data = cls.built.data

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_words_timing_is_kept(self):
        self.assertEqual(self.data["word_timings"], self.heard.words)

    def test_every_face_sample_is_kept_with_its_box(self):
        self.assertEqual(self.data["face_samples"], self.faces["samples"])

    def test_each_still_and_the_layout_track_say_where_the_words_sit(self):
        boxed = [entry for entry in self.data["entries"] if "text_boxes" in entry]
        self.assertTrue(boxed)
        self.assertEqual(boxed[0]["text_boxes"]["words"], self.ocr["boxes"])
        self.assertEqual(boxed[0]["text_boxes"]["lines"], self.ocr["line_boxes"])
        self.assertEqual(boxed[0]["text_boxes"]["page"], {"width": 320, "height": 180})
        self.assertNotIn("layout_ocr", boxed[0])
        self.assertEqual(len(self.data["screen_text_track"]), 1)  # the same words in the same place, read once
        self.assertEqual(self.data["screen_text_track"][0]["text"], "BIG IDEA")

    def test_the_cuts_come_by_frame_with_what_is_not_a_cut(self):
        cuts = self.data["cuts"]
        self.assertEqual((cuts["finder"], cuts["fps"], cuts["every_frame"]), ("frame_difference", 25.0, True))
        self.assertEqual([(c["t"], c["frame"]) for c in cuts["cuts"]], [(2.0, 50)])
        self.assertEqual({n["kind"] for n in cuts["not_cuts"]}, {"flash"})

    def test_each_shot_has_its_setup_grade_and_motion(self):
        shots = self.data["shots"]
        self.assertEqual([(s["index"], s["start"], s["end"]) for s in shots], [(0, 0.0, 2.0), (1, 2.0, 3.0)])
        self.assertEqual(shots[1]["cut_in"]["frame"], 50)
        self.assertIsNone(shots[1]["continues"])
        for shot in shots:
            self.assertEqual(set(shot["look"]), {"frames", "luma", "contrast", "saturation", "bw_share", "warmth"})
            self.assertEqual(set(shot["motion_energy"]), {"mean", "peak", "still_share", "samples"})
        self.assertGreater(shots[0]["motion_energy"]["peak"], shots[1]["motion_energy"]["peak"])  # the box and the flash
        self.assertEqual(shots[1]["motion_energy"]["still_share"], 1.0)

    def test_the_event_map_is_there_with_the_sound(self):
        found = self.data["event_map"]
        self.assertEqual((found["counts"]["cut"], found["counts"]["flash"], found["counts"]["appear"]), (1, 1, 1))
        self.assertGreaterEqual(len(found["sound"]["strong_onsets"]), 5)
        self.assertEqual(self.data["source"]["fps"], 25.0)
        self.assertEqual(self.data["unmeasured"], [])

    def test_the_text_file_says_it_in_plain_words(self):
        text = (self.folder / "timeline.md").read_text(encoding="utf-8")
        for heading in ("## Shots: 2, cut by the change between consecutive frames", "## Screen events on a 4x4 grid",
                        "## Words on screen, with where they sit"):
            self.assertIn(heading, text)
        self.assertIn("Sudden changes that are not cuts: light flash at 0:01.2", text)
        self.assertIn('"BIG IDEA" 10% from the left, 10% down, 4.0% tall', text)
        self.assertIn("Sound: no steady beat was found", text)
        self.assertEqual(json.loads((self.folder / "timeline.json").read_text(encoding="utf-8"))["shots"], self.data["shots"])

    def test_lean_keeps_the_timeline_as_it_always_was(self):
        for key in ADDED:
            self.assertNotIn(key, self.lean.data)
        self.assertTrue(all("text_boxes" not in entry for entry in self.lean.data["entries"]))
        self.assertNotIn("## Shots", (self.lean_folder / "timeline.md").read_text(encoding="utf-8"))
        self.assertEqual(set(self.lean.data["source"]), {"file", "sha256", "bytes", "width", "height", "has_audio"})

    def test_lean_finds_its_cuts_with_the_scene_score_as_before(self):
        from content_watcher.read import cutfinder

        refuse = AssertionError("the frame-difference finder ran on a lean timeline")
        with mock.patch.object(cutfinder, "signatures", side_effect=refuse), \
                mock.patch.object(visual, "frame_cuts", side_effect=refuse), \
                mock.patch.object(visual, "shot_cuts", wraps=visual.shot_cuts) as asked, \
                mock.patch.object(audio, "transcribe", return_value=self.heard), \
                mock.patch.object(visual, "faces", return_value=json.loads(json.dumps(self.faces))):
            build_standalone(self.clip, self.root / "lean-again", profile="social", measures=False)
        self.assertEqual([call.kwargs["finder"] for call in asked.call_args_list], ["scene_score"])

    def test_a_readings_timeline_stays_the_size_it_was(self):
        timeline = self.reading.read["timeline"]
        for key in ADDED:
            self.assertNotIn(key, timeline)
        self.assertTrue(all("text_boxes" not in entry for entry in timeline["entries"]))
        self.assertNotIn("samples", self.reading.read["faces"])

    def test_a_measure_that_fails_is_named_and_the_timeline_still_comes_out(self):
        with mock.patch.object(look, "shot_looks", side_effect=RuntimeError("no frames")), \
                mock.patch.object(look, "energy_curve", side_effect=RuntimeError("no frames")), \
                mock.patch.object(events, "event_map", side_effect=RuntimeError("no frames")), \
                mock.patch.object(visual, "frame_cuts", return_value=None), \
                mock.patch.object(audio, "transcribe", return_value=self.heard):
            _, built = build_standalone(self.clip, self.root / "failing", profile="social")
        self.assertEqual([name for name in built.data["unmeasured"] if name in
                          ("event_map", "frame_cuts", "motion_energy", "shot_look")],
                         ["event_map", "frame_cuts", "motion_energy", "shot_look"])
        self.assertEqual(built.data["cuts"]["finder"], "scene_score")
        self.assertIsNone(built.data["cuts"]["not_cuts"])
        self.assertTrue(all(shot["look"] is None and shot["motion_energy"] is None for shot in built.data["shots"]))
        self.assertNotIn("event_map", built.data)

    def test_a_film_too_long_to_map_whole_says_so(self):
        with mock.patch.object(events, "MAP_MAX_S", 1.0), mock.patch.object(audio, "transcribe", return_value=self.heard):
            _, built = build_standalone(self.clip, self.root / "long", profile="social")
        self.assertIn("event_map", built.data["unmeasured"])
        self.assertNotIn("event_map", built.data)

    def test_the_command_has_a_lean_switch(self):
        with mock.patch.object(audio, "transcribe", return_value=self.heard), contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["timeline", str(self.clip), "--out", str(self.root / "cli"), "--lean"]), 0)
            self.assertEqual(cli.main(["timeline", str(self.clip), "--out", str(self.root / "cli-full")]), 0)
        self.assertEqual(said.getvalue().count(" shots, "), 1)


if __name__ == "__main__":
    unittest.main()
