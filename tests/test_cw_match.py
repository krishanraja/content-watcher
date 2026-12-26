"""`content-watch match`: two videos compared frame by frame. The arithmetic is proved on numbers written by hand,
and the whole command on clips ffmpeg draws."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content_watcher import cli
from content_watcher.read import cutfinder, match
from tests.cw_helpers import FFMPEG, ffmpeg

try:
    import numpy
except Exception:  # noqa: BLE001
    numpy = None

NEEDS = unittest.skipUnless(FFMPEG and numpy is not None, "FFmpeg and numpy are required")
ENCODE = ["-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8"]


class ScoreArithmeticTests(unittest.TestCase):
    def test_the_percentile_is_the_value_that_share_of_the_way_up(self):
        values = [i / 100 for i in range(100)]
        self.assertEqual(match.percentile(values, 0.05), 0.05)
        self.assertEqual(match.percentile([0.3], 0.05), 0.3)
        self.assertEqual(match.percentile([], 0.05), 0.0)

    def test_scores_give_the_mean_the_fifth_percentile_and_the_worst_cell(self):
        frame = [1.0] * 19 + [0.5]
        worst_cell = [0.9] * 19 + [0.1]
        found = match.scores(frame, worst_cell)
        self.assertEqual(found, {"frames": 20, "mean": 0.975, "p05": 1.0, "min": 0.5, "cell_p05": 0.9, "cell_min": 0.1})
        self.assertEqual(match.scores([], [])["frames"], 0)

    def test_a_good_mean_does_not_pass_when_the_worst_cell_is_bad(self):
        limits = {"mean": 0.92, "p05": 0.85, "cell": 0.75}
        self.assertTrue(match.passes({"frames": 10, "mean": 0.95, "p05": 0.9, "cell_p05": 0.8}, limits))
        self.assertFalse(match.passes({"frames": 10, "mean": 0.98, "p05": 0.96, "cell_p05": 0.3}, limits))
        self.assertFalse(match.passes({"frames": 10, "mean": 0.9, "p05": 0.9, "cell_p05": 0.8}, limits))
        self.assertFalse(match.passes({"frames": 0, "mean": 1.0, "p05": 1.0, "cell_p05": 1.0}, limits))

    def test_the_worst_moments_are_the_lowest_cells_half_a_second_apart_in_time_order(self):
        worst_cell = [1.0] * 100
        worst_cell[10], worst_cell[12], worst_cell[60], worst_cell[90] = 0.2, 0.3, 0.5, 0.979
        ks = list(range(100))
        self.assertEqual(match.worst_indexes(worst_cell, ks, 25.0, 4), [10, 60, 90])  # 12 is 0.08 s from 10
        self.assertEqual(match.worst_indexes(worst_cell, ks, 25.0, 1), [10])
        self.assertEqual(match.worst_indexes([0.99] * 50, list(range(50)), 25.0, 4), [])  # all but the same picture

    def test_an_offset_keeps_only_the_frames_both_videos_have(self):
        self.assertEqual(match.overlap_frames(100, 25.0, 0.0, 100), (0, 100))
        self.assertEqual(match.overlap_frames(100, 25.0, -1.0, 100), (25, 100))  # the second video runs a second ahead
        self.assertEqual(match.overlap_frames(100, 25.0, 1.0, 100), (0, 75))
        self.assertEqual(match.overlap_frames(100, 25.0, 10.0, 100), (0, 0))

    def test_cells_are_even_sized_and_named_from_the_top_left(self):
        self.assertEqual(match.cell_size(1080, 1920), (270, 480))
        self.assertEqual(match.cell_size(322, 182), (80, 44))
        self.assertEqual((match.cell_name(0), match.cell_name(7), match.cell_name(15)), ("r0c0", "r1c3", "r3c3"))
        self.assertEqual(match.cell_roi(15, 320, 180), [240, 132, 80, 44])

    def test_the_frame_rate_is_written_as_the_fraction_ffmpeg_reads(self):
        self.assertEqual(match.rate_text(25.0), "25")
        self.assertEqual(match.rate_text(30000 / 1001), "30000/1001")
        self.assertEqual(match.rate_text(24000 / 1001), "24000/1001")

    def test_each_side_is_renumbered_and_only_the_second_is_always_read_at_the_references_rate(self):
        self.assertEqual(match.side_filters("25"), ["settb=1/25", "setpts=N"])
        self.assertEqual(match.side_filters("30000/1001", resample=True), ["fps=30000/1001", "settb=1001/30000", "setpts=N"])
        self.assertEqual(match.side_filters("25", k0=10, k1=20, resample=True, offset=-0.5),
                         ["fps=25:start_time=-0.5", "select=between(n\\,10\\,19)", "settb=1/25", "setpts=N"])


@unittest.skipUnless(numpy is not None, "numpy is required")
class CutAndContentTests(unittest.TestCase):
    @staticmethod
    def film(levels: list[int]):
        """One flat grey level a frame, with a little fixed texture so no frame is perfectly flat."""
        texture = (numpy.arange(cutfinder.FRAME_BYTES) % 7).astype(numpy.int16)
        return numpy.stack([numpy.clip(texture + level, 0, 255).astype(numpy.uint8) for level in levels])

    def test_the_same_cuts_on_both_sides_agree(self):
        frames = self.film([20] * 40 + [200] * 40 + [90] * 40)
        report = match.cut_report(frames, frames.copy(), 0, 25.0)
        self.assertEqual(report["reference"], [1.6, 3.2])
        self.assertEqual((report["yours"], report["missing"], report["extra"], report["pass"]), ([1.6, 3.2], [], [], True))

    def test_a_cut_the_second_video_lacks_and_one_only_it_has_are_both_named(self):
        ref = self.film([20] * 40 + [200] * 40 + [200] * 40)
        yours = self.film([20] * 40 + [20] * 40 + [200] * 40)
        report = match.cut_report(ref, yours, 0, 25.0)
        self.assertEqual((report["missing"], report["extra"], report["pass"]), ([1.6], [3.2], False))

    def test_a_cut_one_frame_out_is_the_same_cut_and_times_count_from_the_first_frame_compared(self):
        ref = self.film([20] * 40 + [200] * 40)
        yours = self.film([20] * 41 + [200] * 39)
        report = match.cut_report(ref, yours, 50, 25.0)
        self.assertTrue(report["pass"])
        self.assertEqual((report["reference"], report["yours"]), ([3.6], [3.64]))
        late = self.film([20] * 44 + [200] * 36)
        self.assertFalse(match.cut_report(ref, late, 0, 25.0)["pass"])  # four frames out is another cut

    def test_an_unmatched_cut_where_the_reference_was_moving_fast_is_a_fast_move_not_an_extra_cut(self):
        cut = {"frame": 50, "frames": 1, "change": 30.0}
        calm = [0.0] * 100
        busy = [0.0] * 100
        busy[48] = 25.0
        self.assertEqual(match.cuts_beyond_motion([cut], calm, [], 25.0), {"extra": [cut], "fast": []})
        self.assertEqual(match.cuts_beyond_motion([cut], busy, [], 25.0), {"extra": [], "fast": [cut]})
        # the reference's own cut is not movement: it does not excuse an extra cut beside it
        own = {"frame": 48, "frames": 1, "change": 25.0}
        self.assertEqual(match.cuts_beyond_motion([cut], busy, [own], 25.0)["extra"], [cut])

    def test_cell_spreads_are_measured_cell_by_cell(self):
        grey = numpy.zeros((1, 16, 16), dtype=numpy.uint8)
        grey[0, :4, :4] = numpy.tile(numpy.array([0, 100], dtype=numpy.uint8), (4, 2))
        spreads = match.cell_spreads(grey)
        self.assertEqual(spreads.shape, (1, 16))
        self.assertEqual(float(spreads[0, 0]), 50.0)
        self.assertEqual(float(spreads[0, 1:].max()), 0.0)

    def test_a_part_the_reference_fills_and_the_second_video_leaves_flat_is_missing_content(self):
        full = [[20.0] * 16 for _ in range(10)]
        hollow = [[20.0] * 16 for _ in range(10)]
        for j in range(4, 8):
            hollow[j][5] = 0.5
        found = match.missing_from_spreads(full, hollow, full, list(range(10)), 1, 10.0)
        self.assertEqual((found["share"], found["spans"], found["pass"]), (0.4, [[0.4, 0.8]], False))
        self.assertEqual(found["texture"], {"share": 0.0, "spans": []})
        # where the reference has only fine texture in that cell, it is reported and does not fail
        fine = [[20.0] * 5 + [1.0] + [20.0] * 10 for _ in range(10)]
        found = match.missing_from_spreads(full, hollow, fine, list(range(10)), 1, 10.0)
        self.assertEqual((found["share"], found["pass"], found["texture"]["share"]), (0.0, True, 0.4))
        same = match.missing_from_spreads(full, full, full, list(range(10)), 1, 10.0)
        self.assertEqual((same["share"], same["pass"]), (0.0, True))

    def test_the_sound_offset_is_found_from_where_sounds_start(self):
        rng = numpy.random.default_rng(3)
        clicks = numpy.zeros(match.SOUND_RATE * 6)
        for at in sorted(rng.choice(match.SOUND_RATE * 5, size=30, replace=False)):
            clicks[at:at + 200] = 0.8
        late = numpy.concatenate([numpy.zeros(match.SOUND_HOP * 8), clicks])[:len(clicks)]  # 80 ms late
        a, b = match.onset_curve_of(clicks), match.onset_curve_of(late)
        found = match.sound_offset_of(a, b, 25.0)
        self.assertEqual((found["offset_ms"], found["pass"]), (80, False))
        same = match.sound_offset_of(a, a, 25.0)
        self.assertEqual((same["offset_ms"], same["pass"], same["match"]), (0, True, 1.0))
        steady = match.onset_curve_of(numpy.full(match.SOUND_RATE * 6, 0.3))
        flat = match.sound_offset_of(steady, steady, 25.0)
        self.assertEqual((flat["offset_ms"], flat["pass"]), (None, True))
        self.assertIn("too few distinct sounds", flat["note"])


BURSTS = (0.2, 0.75, 1.6, 2.35)  # seconds: tone bursts at uneven times, so only one delay lines two copies up


def _reference(path: Path, *, sound: bool | str = False) -> Path:
    """Three seconds at 25 frames a second, 320 x 180: a moving test pattern, then colour bars from 2.0 s. With
    `sound`, a tone that is on for 0.04 s every 0.37 s; with `sound="uneven"`, a tone burst at each of `BURSTS`.
    The repeating tone looks the same 0.37 s later, so a delay can only be read from the uneven one."""
    args = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=2", "-f", "lavfi", "-i", "smptebars=s=320x180:r=25:d=1"]
    graph, maps = "[0][1]concat=n=2:v=1[v]", ["-map", "[v]"]
    if sound:
        args += ["-f", "lavfi", "-t", "3", "-i", "sine=frequency=880:sample_rate=44100"]
        gate = ("+".join(f"between(t,{t},{t + 0.04})" for t in BURSTS) if sound == "uneven"
                else "if(lt(mod(t,0.37),0.04),1,0)")
        graph += f";[2]volume='{gate}':eval=frame[a]"
        maps += ["-map", "[a]", "-c:a", "aac"]
    ffmpeg(*args, "-filter_complex", graph, *maps, *ENCODE, str(path))
    return path


@NEEDS
class MatchOnDrawnClipsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-match-test-")
        cls.root = Path(cls.tmp.name)
        cls.ref = _reference(cls.root / "reference.mp4")
        # the same film encoded again: a close copy
        cls.copy = cls.root / "copy.mp4"
        ffmpeg("-i", str(cls.ref), "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "14", str(cls.copy))
        # a white box that should not be there, in the bottom right corner, for frames 10 to 40
        cls.boxed = cls.root / "boxed.mp4"
        ffmpeg("-i", str(cls.ref), "-vf", "drawbox=x=250:y=140:w=60:h=30:color=white:t=fill:enable='between(n,10,40)'",
               *ENCODE, str(cls.boxed))
        # the cut moved from 2.0 s to 1.0 s, and the film is 0.4 s shorter
        cls.recut = cls.root / "recut.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=25:d=1", "-f", "lavfi", "-i", "smptebars=s=320x180:r=25:d=1.6",
               "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", *ENCODE, str(cls.recut))
        cls.close = match.compare(cls.ref, cls.copy)
        cls.folder, cls.box = match.match(cls.ref, cls.boxed, cls.root / "out")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_video_against_itself_scores_one_everywhere(self):
        found = match.compare(self.ref, self.ref)
        self.assertEqual(found["ssim"], {"frames": 75, "mean": 1.0, "p05": 1.0, "min": 1.0, "cell_p05": 1.0, "cell_min": 1.0})
        self.assertTrue(found["pass"])
        self.assertEqual(found["worst"], [])
        self.assertEqual(found["checks"], {"ssim": True, "complete": True, "missing_content": True, "cuts": True,
                                           "duration": True, "sound": True})
        self.assertEqual(found["files"], {"log": None, "frames": None, "side_by_side": None})  # nothing written

    def test_every_frame_is_paired_with_its_own_number_on_the_other_side(self):
        # Frame times worked out as seconds can round down a tick on one side, pairing frames 29 and 47 of this
        # very clip with the frame before: the whole-number timestamps are what stop that.
        series = match.ssim_series(self.ref, self.ref, match.side_filters("25"), match.side_filters("25", resample=True), 320, 180)
        self.assertEqual(series["frame"], [1.0] * 75)
        self.assertEqual(len(series["cells"][0]), 16)

    def test_a_close_copy_matches(self):
        self.assertTrue(self.close["pass"])
        self.assertGreater(self.close["ssim"]["mean"], 0.97)
        self.assertEqual(self.close["cuts"]["reference"], [2.0])
        self.assertEqual((self.close["cuts"]["missing"], self.close["cuts"]["extra"]), ([], []))
        self.assertEqual(self.close["duration"], {"reference": 3.0, "yours": 3.0, "difference": 0.0, "pass": True})
        self.assertEqual(self.close["window"], [0.0, 3.0])
        self.assertTrue(self.close["grade"]["same"])
        self.assertGreater(self.close["motion"]["r"], 0.9)

    def test_a_wrong_box_passes_on_the_mean_and_fails_on_the_worst_cell(self):
        found = self.box["ssim"]
        self.assertGreaterEqual(found["mean"], match.DEFAULT_MIN_MEAN)  # the whole picture hardly notices
        self.assertGreaterEqual(found["p05"], match.DEFAULT_MIN_P05)
        self.assertLess(found["cell_p05"], match.DEFAULT_MIN_CELL)  # the cell with the box does
        self.assertFalse(self.box["checks"]["ssim"])
        self.assertFalse(self.box["pass"])
        self.assertEqual(self.box["worst_region"]["cell"], "r3c3")
        self.assertEqual(self.box["worst_region"]["roi"], [240, 132, 80, 44])
        self.assertTrue(self.box["cuts"]["pass"])  # the cut is still where it was

    def test_the_worst_moments_name_the_cell_and_come_with_pictures(self):
        worst = self.box["worst"]
        self.assertTrue(worst)
        boxed = [moment for moment in worst if 10 <= moment["frame"] <= 40]
        self.assertTrue(boxed)
        for moment in boxed:
            self.assertEqual(moment["cell"]["name"], "r3c3")
            self.assertLess(moment["cell"]["ssim"], 0.75)
            self.assertEqual(moment["t"], round(moment["frame"] / 25.0, 3))
        for moment in worst:
            for name in (moment["reference"], moment["yours"], moment["cell"]["picture"]):
                self.assertEqual((self.folder / name).read_bytes()[:8], b"\x89PNG\r\n\x1a\n")

    def test_the_folder_holds_the_report_the_log_and_every_frames_score(self):
        names = {path.name for path in self.folder.iterdir()}
        self.assertTrue({"match.json", "match.md", "ssim.log", "frames.tsv"} <= names)
        self.assertEqual(json.loads((self.folder / "match.json").read_text(encoding="utf-8")), self.box)
        rows = (self.folder / "frames.tsv").read_text(encoding="utf-8").splitlines()
        self.assertEqual(rows[0], "t\tframe\tssim\tworst_cell\tcell")
        self.assertEqual(len(rows), 76)
        self.assertEqual(rows[21].split("\t")[1:], ["20", rows[21].split("\t")[2], rows[21].split("\t")[3], "r3c3"])
        self.assertEqual(self.box["format"], "match-1")
        self.assertEqual(self.box["reference"]["file"], "reference.mp4")
        self.assertEqual(len(self.box["reference"]["sha256"]), 64)

    def test_the_text_says_the_verdict_and_what_each_number_is(self):
        text = (self.folder / "match.md").read_text(encoding="utf-8")
        for wanted in ("# Match: boxed.mp4 against reference.mp4", "does not match the reference",
                       "SSIM runs from 0 to 1, and 1 is the same picture.", "No model looked at a frame and nothing was uploaded.",
                       "Worst cell of a 4x4 grid, 5th percentile:", "The region that differs most over the whole comparison is cell r3c3",
                       "The reference has 1 cut and the second video has 1 cut. The two sets of cuts agree.",
                       "The reference runs 3.0 s and the second video 3.0 s", "which its authors call provisional"):
            self.assertIn(wanted, text)

    def test_a_moved_cut_and_a_shorter_film_are_both_reported(self):
        found = match.compare(self.ref, self.recut)
        self.assertEqual((found["cuts"]["missing"], found["cuts"]["extra"], found["cuts"]["pass"]), ([2.0], [1.0], False))
        self.assertEqual((found["duration"]["reference"], found["duration"]["yours"], found["duration"]["pass"]), (3.0, 2.6, False))
        self.assertEqual(found["ssim"]["frames"], 65)  # the second video ends early
        self.assertFalse(found["checks"]["complete"])
        self.assertFalse(found["pass"])
        self.assertTrue(any("ends early" in warning for warning in found["warnings"]))

    def test_a_part_of_the_reference_can_be_compared_on_its_own(self):
        found = match.compare(self.ref, self.boxed, start=2.0, end=3.0)
        self.assertEqual((found["window"], found["ssim"]["frames"]), ([2.0, 3.0], 25))
        self.assertTrue(found["pass"])  # the box is gone by then
        self.assertIsNone(found["duration"])  # lengths are only judged for the whole film
        self.assertIsNone(found["checks"]["duration"])
        self.assertIn("only a part of the reference was asked for", match.render_md(found))

    def test_an_offset_lines_up_a_second_video_that_starts_late(self):
        late = self.root / "late.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x180:r=25:d=0.4", "-i", str(self.ref),
               "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", *ENCODE, str(late))
        unaligned = match.compare(self.ref, late)
        aligned = match.compare(self.ref, late, offset=0.4)
        self.assertFalse(unaligned["pass"])
        self.assertGreater(aligned["ssim"]["mean"], 0.97)
        self.assertGreater(aligned["ssim"]["mean"], unaligned["ssim"]["mean"])
        self.assertEqual(aligned["ssim"]["frames"], 75)
        self.assertEqual((aligned["offset_s"], aligned["duration"]["pass"]), (0.4, None))
        self.assertTrue(aligned["cuts"]["pass"])
        self.assertTrue(aligned["pass"])
        with self.assertRaisesRegex(ValueError, "leaves no part"):
            match.compare(self.ref, self.copy, offset=30.0)

    def test_a_second_video_that_starts_early_is_lined_up_with_an_offset_below_zero(self):
        early = self.root / "early.mp4"
        ffmpeg("-i", str(self.ref), "-vf", "select=gte(n\\,10),setpts=N/25/TB", *ENCODE, str(early))
        found = match.compare(self.ref, early, offset=-0.4)
        self.assertEqual((found["window"], found["ssim"]["frames"]), ([0.4, 3.0], 65))
        self.assertGreater(found["ssim"]["mean"], 0.97)
        self.assertEqual(found["cuts"]["reference"], [2.0])  # on the reference's clock, not the second video's
        self.assertTrue(found["cuts"]["pass"])
        self.assertTrue(any("10 of 75 frames fall outside" in warning for warning in found["warnings"]))
        self.assertTrue(found["pass"])

    def test_an_offset_is_taken_off_the_sound_as_well_as_the_picture(self):
        # The offset used to line up the picture only: the two sounds were still compared from zero, so a second
        # video correctly lined up by 0.4 s was told its sound was 400 ms out and failed.
        loud = _reference(self.root / "bursts.mp4", sound="uneven")
        late = self.root / "bursts-late.mp4"
        ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x180:r=25:d=0.4", "-i", str(loud), "-filter_complex",
               "[0][1:v]concat=n=2:v=1[v];[1:a]adelay=400:all=1[a]", "-map", "[v]", "-map", "[a]", "-c:a", "aac",
               *ENCODE, str(late))
        unaligned = match.compare(loud, late)
        self.assertEqual((unaligned["sound"]["offset_ms"], unaligned["checks"]["sound"], unaligned["pass"]),
                         (400, False, False))
        self.assertNotIn("after_offset_s", unaligned["sound"])
        aligned = match.compare(loud, late, offset=0.4)
        self.assertLessEqual(abs(aligned["sound"]["offset_ms"]), 10)
        self.assertGreater(aligned["sound"]["match"], 0.9)
        self.assertEqual((aligned["sound"]["after_offset_s"], aligned["sound"]["pass"]), (0.4, True))
        self.assertEqual(aligned["checks"], {"ssim": True, "complete": True, "missing_content": True, "cuts": True,
                                             "duration": None, "sound": True})
        self.assertTrue(aligned["pass"])
        self.assertIn("once the offset of 0.4 s you gave is taken off", match.render_md(aligned))
        # The other way round: the reference is the late one, so the second video runs 0.4 s early.
        early = match.compare(late, loud, offset=-0.4)
        self.assertLessEqual(abs(early["sound"]["offset_ms"]), 10)
        self.assertEqual((early["sound"]["after_offset_s"], early["checks"]["sound"]), (-0.4, True))

    def test_a_picture_lined_up_by_an_offset_does_not_excuse_a_sound_that_is_not(self):
        loud = _reference(self.root / "bursts-b.mp4", sound="uneven")
        late_picture = self.root / "bursts-late-picture.mp4"  # the picture is 0.4 s late and the sound is not
        ffmpeg("-f", "lavfi", "-i", "color=c=black:s=320x180:r=25:d=0.4", "-i", str(loud), "-filter_complex",
               "[0][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-map", "1:a", "-c:a", "aac", *ENCODE, str(late_picture))
        found = match.compare(loud, late_picture, offset=0.4)
        self.assertEqual((found["sound"]["offset_ms"], found["sound"]["pass"]), (-400, False))
        self.assertTrue(found["checks"]["ssim"])
        self.assertFalse(found["pass"])

    def test_an_offset_that_leaves_under_a_second_of_sound_says_so_and_does_not_judge_it(self):
        loud = _reference(self.root / "bursts-c.mp4", sound="uneven")
        sound = match.sound_offset(loud, loud, True, True, 25.0, offset=2.5)
        self.assertEqual((sound["offset_ms"], sound["match"], sound["pass"], sound["after_offset_s"]),
                         (None, None, True, 2.5))
        self.assertIn("too little sound is left after the offset", sound["note"])
        self.assertIn("too little sound is left", match.render_md({**match.compare(loud, loud), "sound": sound}))

    def test_a_reference_with_unevenly_spaced_frames_is_read_at_a_steady_rate_and_says_so(self):
        with mock.patch.object(cutfinder, "uneven", return_value=True):
            found = match.compare(self.ref, self.ref)
        self.assertTrue(found["reference"]["uneven_frames"])
        self.assertEqual((found["ssim"]["frames"], found["ssim"]["mean"]), (75, 1.0))
        self.assertTrue(any("unevenly spaced" in warning for warning in found["warnings"]))

    def test_a_second_video_at_another_frame_rate_is_read_at_the_references(self):
        slow = self.root / "slow.mp4"
        ffmpeg("-i", str(self.ref), "-vf", "fps=12.5", *ENCODE, str(slow))
        found = match.compare(self.ref, slow)
        self.assertEqual(found["ssim"]["frames"], 75)
        self.assertEqual(found["yours"]["fps"], 12.5)
        self.assertTrue(any("12.5 frames a second" in warning for warning in found["warnings"]))
        self.assertLess(found["ssim"]["mean"], 1.0)  # every other frame is a repeat of the one before

    def test_the_comparison_can_be_made_smaller_and_the_marks_changed(self):
        found = match.compare(self.ref, self.boxed, width=160, thresholds={"cell": 0.05})
        self.assertEqual(found["compared_at"], {"width": 160, "height": 90, "fps": 25.0, "grid": "4x4"})
        self.assertEqual(found["thresholds"], {"mean": 0.92, "p05": 0.85, "cell": 0.05})
        self.assertTrue(found["checks"]["ssim"])

    def test_a_film_with_sound_against_one_without_fails_on_sound_and_the_same_sound_lines_up(self):
        loud = _reference(self.root / "loud.mp4", sound=True)
        self.assertEqual(match.compare(self.ref, loud)["sound"],
                         {"reference_has_sound": False, "yours_has_sound": True, "pass": False})
        same = match.compare(loud, loud)["sound"]
        self.assertEqual((same["offset_ms"], same["pass"]), (0, True))

    def test_a_measure_that_fails_is_named_and_the_score_still_comes_out(self):
        with mock.patch.object(match, "missing_content", side_effect=RuntimeError("no frames")), \
                mock.patch.object(match, "_signatures", side_effect=RuntimeError("no frames")):
            found = match.compare(self.ref, self.copy)
        self.assertEqual(found["unmeasured"], ["cuts", "missing_content"])
        self.assertIsNone(found["cuts"])
        self.assertIsNone(found["missing_content"])
        self.assertEqual((found["checks"]["cuts"], found["checks"]["missing_content"]), (None, None))
        self.assertTrue(found["pass"])
        text = match.render_md(found)
        self.assertIn("The cuts were not compared.", text)

    def test_two_films_too_long_to_hold_leave_the_cuts_unmeasured_and_say_so(self):
        with mock.patch.object(cutfinder, "frame_budget", return_value=20):
            found = match.compare(self.ref, self.copy)
        self.assertIn("cuts", found["unmeasured"])
        self.assertTrue(any("too long to hold" in warning for warning in found["warnings"]))

    def test_an_earlier_folder_is_never_written_over(self):
        again, _ = match.match(self.ref, self.boxed, self.root / "out")
        self.assertNotEqual(again, self.folder)
        self.assertEqual(again.name, "boxed_against_reference_2")
        self.assertTrue((self.folder / "match.json").is_file())

    def test_a_comparison_that_cannot_be_made_leaves_nothing_behind(self):
        with self.assertRaises(ValueError):
            match.match(self.ref, self.root / "missing.mp4", self.root / "none")
        self.assertFalse((self.root / "none").exists())
        with self.assertRaises(ValueError):
            match.match(self.ref, self.copy, self.root / "empty", start=5.0, end=6.0)
        self.assertEqual(list((self.root / "empty").iterdir()), [])

    def test_the_command_exits_0_for_a_match_1_for_no_match_and_2_when_it_cannot_run(self):
        with contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(cli.main(["match", str(self.ref), str(self.copy), "--out", str(self.root / "cli")]), 0)
            self.assertEqual(cli.main(["match", str(self.ref), str(self.boxed), "--out", str(self.root / "cli")]), 1)
            self.assertEqual(cli.main(["match", str(self.ref), str(self.boxed), "--out", str(self.root / "cli"),
                                       "--min-cell", "0.05", "--width", "160", "--worst", "1"]), 0)
            self.assertEqual(cli.main(["match", str(self.ref), str(self.root / "missing.mp4"), "--out", str(self.root / "cli")]), 2)
        text = said.getvalue()
        self.assertEqual((text.count("\nMatch: ") + text.startswith("Match: "), text.count("No match: ")), (2, 1))
        self.assertIn("Cuts: 1 in the reference, 1 in the second video, 0 missing, 0 extra", text)
        self.assertIn("Length: 3.0 s against 3.0 s", text)
        self.assertIn("Failed: ", text)

    def test_both_videos_can_be_written_side_by_side(self):
        folder, found = match.match(self.ref, self.copy, self.root / "sbs", sbs=True)
        self.assertEqual(found["files"]["side_by_side"], "side-by-side.mp4")
        from video_compression.ffmpeg import probe_media

        made = probe_media(folder / "side-by-side.mp4")
        self.assertEqual((made.width, made.height), (640, 180))


if __name__ == "__main__":
    unittest.main()
