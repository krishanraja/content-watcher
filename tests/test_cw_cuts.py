"""The frame-difference cut finder and the camera-setup matcher.

The cases in the first four classes are the test cases of HyperFrames' `packages/cli/src/measure/cuts.test.ts` and
`continues.test.ts` at commit 199c12c (Apache-2.0, Copyright 2026 HeyGen, Inc.), rewritten in Python: they prove
the port gives the original's answers. Every picture here is drawn by the test; no real footage is used.
"""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content_watcher import cli, cutbench
from content_watcher.read import cutfinder, setups, visual
from content_watcher.read.cutfinder import SIG_H, SIG_W
from tests.cw_helpers import FFMPEG, ffmpeg

try:
    import numpy
except Exception:  # noqa: BLE001
    numpy = None

PIXELS = SIG_W * SIG_H


def changes(count: int, base: float, at: dict[int, float]) -> list[float]:
    """Frame changes: `base` everywhere, with the given changes at their frames."""
    return [0.0 if i == 0 else at.get(i, base) for i in range(count)]


def flat(level: float):
    return numpy.full(PIXELS, int(level), dtype=numpy.uint8)


def still(level: float, count: int) -> list:
    return [flat(level)] * count


def slide(start: float, end: float, count: int) -> list:
    return [flat(start + (end - start) * (k + 1) / (count + 1)) for k in range(count)]


def window(width: float):
    """A dark window `width` wide on grey, centred, with a lighter title bar."""
    frame = numpy.full((SIG_H, SIG_W), 235, dtype=numpy.uint8)
    height = width * 0.8
    top = (SIG_H - 1) / 2 - height / 2
    for y in range(SIG_H):
        for x in range(SIG_W):
            if abs(x - (SIG_W - 1) / 2) <= width / 2 and abs(y - (SIG_H - 1) / 2) <= height / 2:
                frame[y, x] = 60 if y - top < 2 else 25
    return frame.reshape(-1)


def room(seed: int):
    """A room: 40 boxes of seeded sizes and grey levels on a mid-grey wall, so every part of the frame has edges."""
    state = seed

    def following() -> float:
        nonlocal state
        state = (state * 1664525 + 1013904223) & 0xFFFFFFFF
        return state / 2 ** 32

    frame = numpy.full((SIG_H, SIG_W), 120, dtype=numpy.uint8)
    for _ in range(40):
        x0, y0 = int(following() * SIG_W), int(following() * SIG_H)
        w, h, level = 4 + int(following() * 14), 3 + int(following() * 10), following() * 255
        frame[y0:min(SIG_H, y0 + h), x0:min(SIG_W, x0 + w)] = int(level)
    return frame.reshape(-1)


def over(frame, x0: int, y0: int, w: int, h: int, level: int = 20):
    """The frame with a box drawn over it: a person standing at x0, or a title."""
    out = frame.reshape(SIG_H, SIG_W).copy()
    out[y0:y0 + h, x0:x0 + w] = level
    return out.reshape(-1)


def person(frame, x: int):
    return over(frame, x, 14, 6, 16)


def moved(frame, scale: float, dx: int = 0):
    """The frame scaled about its centre and shifted right by dx pixels, edges held."""
    picture = frame.reshape(SIG_H, SIG_W)
    cx, cy = (SIG_W - 1) / 2, (SIG_H - 1) / 2
    xs = numpy.clip(numpy.floor((numpy.arange(SIG_W) - cx - dx) / scale + cx + 0.5), 0, SIG_W - 1).astype(int)
    ys = numpy.clip(numpy.floor((numpy.arange(SIG_H) - cy) / scale + cy + 0.5), 0, SIG_H - 1).astype(int)
    return picture[ys][:, xs].reshape(-1)


def cut(frame: int, frames: int = 1) -> dict:
    return {"frame": frame, "frames": frames, "change": 40}


def kinds(found: list[dict]) -> list:
    return [[c["frame"], c.get("kind")] for c in found]


class CutsInTests(unittest.TestCase):
    def test_a_hard_cut_and_a_two_frame_whip_as_one_cut(self):
        self.assertEqual(cutfinder.cuts_in(changes(60, 1, {20: 40, 40: 30, 41: 25})),
                         [{"frame": 20, "frames": 1, "change": 40}, {"frame": 40, "frames": 2, "change": 30}])

    def test_a_soft_same_angle_punch_in_that_nothing_near_it_rivals(self):
        self.assertEqual(cutfinder.cuts_in(changes(60, 1, {30: 11.3})),
                         [{"frame": 30, "frames": 1, "change": 11.3, "soft": True}])

    def test_a_jump_cut_in_a_nearly_still_take_with_a_few_small_moves_around_it(self):
        few = {24: 1.5, 26: 1.5, 27: 1.5, 33: 1.5, 35: 1.5}
        self.assertEqual(cutfinder.cuts_in(changes(60, 0.3, {**few, 30: 11.3})),
                         [{"frame": 30, "frames": 1, "change": 11.3, "soft": True}])

    def test_a_cut_in_live_footage_where_only_a_few_neighbours_move(self):
        few = {24: 5.8, 26: 5.8, 27: 5.8, 33: 5.8, 35: 5.8}
        self.assertEqual(cutfinder.cuts_in(changes(60, 0.3, {**few, 30: 20})), [{"frame": 30, "frames": 1, "change": 20}])

    def test_a_smaller_change_among_moving_frames_or_a_stepped_animation_is_left_alone(self):
        self.assertEqual(cutfinder.cuts_in(changes(60, 1, {25: 5, 30: 11})), [])
        self.assertEqual(cutfinder.cuts_in([0 if i % 2 else 10.5 for i in range(60)]), [])
        self.assertEqual(cutfinder.cuts_in(changes(60, 1, {30: 9})), [])

    def test_a_fast_move_drawn_on_twos_is_left_alone_and_a_cut_inside_one_is_found(self):
        self.assertEqual(cutfinder.cuts_in([0 if i % 2 else 20 for i in range(60)]), [])
        stepped = [0 if i % 2 else 6 for i in range(60)]
        stepped[30] = 60
        self.assertEqual(cutfinder.cuts_in(stepped), [{"frame": 30, "frames": 1, "change": 60}])

    def test_confirms_cut_matches_a_clear_change_within_a_frame(self):
        soft = {"frame": 30, "frames": 1, "change": 11.3, "soft": True}
        self.assertTrue(cutfinder.confirms_cut(changes(60, 1, {31: 7}), soft))
        self.assertFalse(cutfinder.confirms_cut(changes(60, 1, {32: 7}), soft))
        self.assertFalse(cutfinder.confirms_cut(changes(60, 1, {30: 4}), soft))
        self.assertFalse(cutfinder.confirms_cut(changes(60, 2, {30: 7}), soft))


@unittest.skipUnless(numpy is not None, "numpy is required")
class FindCutsTests(unittest.TestCase):
    def test_changes_are_read_from_grey_frames(self):
        self.assertEqual(cutfinder.find_cuts(still(100, 20) + still(140, 20)), [{"frame": 20, "frames": 1, "change": 40}])

    def test_a_quick_insert_shot_is_two_cuts_not_two_flashes(self):
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts(still(100, 20) + still(30, 8) + still(100, 20))], [20, 28])

    def test_a_five_frame_transition_to_another_shot_is_a_cut(self):
        found = cutfinder.classified_cuts(still(40, 20) + slide(40, 220, 4) + still(220, 20))
        self.assertEqual([[c["frame"], c["frames"], c.get("kind")] for c in found], [[20, 5, None]])

    def test_a_wipe_through_black_between_two_matching_pictures_is_a_cut(self):
        self.assertEqual(kinds(cutfinder.classified_cuts(still(120, 20) + slide(120, 0, 3) + still(125, 20))), [[20, None]])

    def test_a_five_frame_whip_that_keeps_its_tones_is_a_fast_move(self):
        def half(a: int, b: int):
            frame = numpy.empty((SIG_H, SIG_W), dtype=numpy.uint8)
            frame[:, :SIG_W // 2], frame[:, SIG_W // 2:] = a, b
            return frame.reshape(-1)

        swap = [half(30, 200) if k % 2 else half(200, 30) for k in range(6)]
        found = cutfinder.classified_cuts([swap[0]] * 20 + swap + [swap[5]] * 20)
        self.assertEqual([c.get("kind") for c in found], ["fast"])

    def test_a_zoom_that_speeds_up_past_a_cuts_level_is_a_fast_move(self):
        widths = [20, 20, 20, 20, 20.5, 22, 25, 30, 32, 33.5, 34.5, 35, 35.5] + [36] * 13
        frames = [window(w) for w in widths]
        self.assertEqual(kinds(cutfinder.classified_cuts(frames)), [[7, "fast"]])
        self.assertEqual(cutfinder.find_cuts(frames), [])

    def _sliding_card(self, top: int | None):
        image = numpy.full((SIG_H, SIG_W), 20, dtype=numpy.uint8)
        image[3, 12:52] = 140
        if top is not None:
            image[top:min(SIG_H, top + 23), 11:53] = 220
        return image.reshape(-1)

    def test_a_card_sliding_out_of_the_picture_stays_one_shot(self):
        for positions in ([8, 9, 10, 11, 12, 15, 18, 22, 27, 35], [8, 9, 10, 11, 12, 15, 19, 23, 28, 35]):
            frames = ([self._sliding_card(8)] * 30 + [self._sliding_card(p) for p in positions]
                      + [self._sliding_card(None)] * 20)
            self.assertEqual([c.get("kind") for c in cutfinder.classified_cuts(frames)], ["fast"], positions)

    def test_a_moving_card_giving_way_to_a_different_shot_is_a_cut(self):
        frames = ([self._sliding_card(8)] * 30 + [self._sliding_card(p) for p in (8, 9, 10, 11, 12, 15, 18, 20)]
                  + still(110, 20))
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts(frames)], [38])

    def test_a_punch_in_out_of_a_still_picture_is_a_cut(self):
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts([window(20)] * 13 + [window(28)] * 13)], [13])
        frames = [window(20)] * 13 + [window(25)] + [window(27)] * 16
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts(frames)], [13])

    def test_a_punch_out_into_a_still_picture_after_a_moving_shot_is_a_cut(self):
        frames = [window(27)] * 16 + [window(25)] + [window(20)] * 13
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts(frames)], [17])

    def test_a_light_flash_is_a_flash_and_the_cut_after_it_is_a_cut(self):
        frames = still(100, 20) + still(250, 2) + still(100, 20) + still(30, 20)
        self.assertEqual(kinds(cutfinder.classified_cuts(frames)), [[20, "flash"], [22, "flash"], [42, None]])
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts(frames)], [42])


@unittest.skipUnless(numpy is not None, "numpy is required")
class SameSetupTests(unittest.TestCase):
    def setUp(self):
        self.wide, self.other = room(1), room(2)

    def test_a_setup_is_known_again_when_the_person_has_moved_and_the_exposure_has_drifted(self):
        later = numpy.minimum(255, person(self.wide, 41) * 1.1 + 6).astype(numpy.uint8)
        self.assertTrue(setups.same_setup([person(self.wide, 9)], [later]))
        self.assertEqual(setups.setup_likeness([self.wide], [self.wide]), {"textured": 48, "agreeing": 48})

    def test_two_scenes_are_told_apart_with_or_without_the_same_person(self):
        self.assertFalse(setups.same_setup([self.wide], [self.other]))
        self.assertFalse(setups.same_setup([person(self.wide, 25)], [person(self.other, 25)]))

    def test_a_title_over_part_of_the_frame_is_allowed(self):
        self.assertTrue(setups.same_setup([over(self.wide, 16, 0, 32, 6, 250)], [person(self.wide, 33)]))

    def test_a_pixel_of_drift_is_allowed_and_a_punch_in_is_refused(self):
        self.assertTrue(setups.same_setup([self.wide], [moved(self.wide, 1, 1)]))
        self.assertFalse(setups.same_setup([self.wide], [moved(self.wide, 1.3)]))

    def test_a_flat_card_matches_nothing_not_even_itself(self):
        card = flat(160)
        self.assertFalse(setups.same_setup([card], [self.wide]))
        self.assertFalse(setups.same_setup([self.wide], [card]))
        self.assertFalse(setups.same_setup([card], [card]))

    def test_a_split_screen_that_keeps_its_top_half_is_refused(self):
        def split(bottom):
            out = self.wide.copy()
            out[PIXELS // 2:] = bottom[PIXELS // 2:]
            return out

        self.assertEqual(setups.setup_likeness([split(self.other)], [split(room(3))]), {"textured": 48, "agreeing": 23})
        self.assertFalse(setups.same_setup([split(self.other)], [split(room(3))]))
        self.assertTrue(setups.same_setup([split(self.other)], [split(self.other)]))

    def test_the_median_of_three_frames_drops_one_flashed_frame(self):
        flash = flat(250)
        self.assertTrue(setups.same_setup([self.wide] * 3, [flash, self.wide, self.wide]))
        self.assertFalse(setups.same_setup([self.wide], [flash]))


@unittest.skipUnless(numpy is not None, "numpy is required")
class ContinuedShotsTests(unittest.TestCase):
    def setUp(self):
        self.wide, self.insert, self.third = room(1), room(2), room(3)

    def test_the_shot_a_take_returns_to_after_an_insert_is_named(self):
        frames = [person(self.wide, 9)] * 20 + [self.insert] * 10 + [person(self.wide, 41)] * 20
        cuts = cutfinder.find_cuts(frames)
        self.assertEqual([c["frame"] for c in cuts], [20, 30])
        self.assertEqual(setups.continued_shots(frames, cuts), [None, None, 0])

    def test_nothing_is_named_among_three_different_shots_or_for_one_shot(self):
        frames = [self.wide] * 10 + [self.insert] * 10 + [self.third] * 10
        self.assertEqual(setups.continued_shots(frames, [cut(10), cut(20)]), [None, None, None])
        self.assertEqual(setups.continued_shots([self.wide] * 10, []), [None])

    def test_the_most_recent_shot_of_the_setup_is_named(self):
        frames = ([person(self.wide, 9)] * 10 + [person(self.wide, 25)] * 10 + [self.insert] * 10
                  + [person(self.wide, 41)] * 10)
        self.assertEqual(setups.continued_shots(frames, [cut(10), cut(20), cut(30)]), [None, None, None, 1])

    def test_a_jump_cut_returns_to_nothing(self):
        frames = ([person(self.wide, 9)] * 10 + [self.insert] * 10 + [person(self.wide, 25)] * 10
                  + [person(self.wide, 41)] * 10)
        self.assertEqual(setups.continued_shots(frames, [cut(10), cut(20), cut(30)]), [None, None, 0, None])

    def test_two_setups_cut_back_and_forth_are_followed(self):
        frames = [f for picture in (self.wide, self.insert, self.wide, self.insert, self.wide) for f in [picture] * 10]
        self.assertEqual(setups.continued_shots(frames, [cut(10), cut(20), cut(30), cut(40)]), [None, None, 0, 1, 2])

    def test_where_a_shot_was_left_is_compared_not_its_first_frames(self):
        frames = [self.wide] * 10 + [self.third] * 10 + [self.insert] * 10 + [self.wide] * 10
        self.assertEqual(setups.continued_shots(frames, [cut(20), cut(30)]), [None, None, None])

    def test_a_three_frame_dissolve_back_into_the_take_still_returns_to_it(self):
        def mix(k: int):
            return ((self.insert.astype(float) * (3 - k) + self.wide * k) / 3).astype(numpy.uint8)

        frames = [self.wide] * 10 + [self.insert] * 10 + [mix(1), mix(2)] + [self.wide] * 10
        self.assertEqual(setups.continued_shots(frames, [cut(10), cut(20, 3)]), [None, None, 0])


def _three_shots(path: Path) -> Path:
    """A wide shot for 2 s, a different shot for 1 s, and the wide shot again for 2 s: the take is returned to."""
    ffmpeg("-f", "lavfi", "-t", "5", "-i", "testsrc=size=640x360:rate=25",
           "-f", "lavfi", "-t", "1", "-i", "mandelbrot=size=640x360:rate=25",
           "-filter_complex", "[0]split[a][b];[a]trim=0:2,setpts=PTS-STARTPTS[a1];[b]trim=3:5,setpts=PTS-STARTPTS[a2];"
           "[a1][1][a2]concat=n=3:v=1[v]", "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", str(path))
    return path


@unittest.skipUnless(FFMPEG and numpy is not None, "FFmpeg and numpy are required")
class FrameCutsOnVideoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-cuts-test-")
        cls.root = Path(cls.tmp.name)
        cls.clip = _three_shots(cls.root / "three.mp4")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_originals_own_clip_has_exactly_one_cut(self):
        # HyperFrames' test clip: a fast pan with a white flash at 2 s, then a hard cut into a one-second dissolve.
        clip = self.root / "pan.mp4"
        ffmpeg("-f", "lavfi", "-i", "testsrc2=size=160x90:rate=24:duration=4",
               "-f", "lavfi", "-i", "smptebars=size=160x90:rate=24:duration=2",
               "-f", "lavfi", "-i", "rgbtestsrc=size=160x90:rate=24:duration=2",
               "-filter_complex",
               "[0]scroll=horizontal=0.015,eq=brightness='if(between(t,2,2.1),1,0)':eval=frame,format=yuv420p[a];"
               "[1]format=yuv420p[b];[2]format=yuv420p[c];[b][c]xfade=transition=fade:duration=1:offset=1[bc];"
               "[a][bc]concat=n=2:v=1[v]", "-map", "[v]", "-c:v", "libx264", "-crf", "12", str(clip))
        self.assertEqual([c["frame"] for c in cutfinder.find_cuts(cutfinder.signatures(clip))], [96])

    def test_cuts_carry_their_frame_and_the_returning_shot_names_the_first(self):
        found = visual.frame_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertEqual([c["frame"] for c in found["cuts"]], [50, 75])
        self.assertEqual([c["t"] for c in found["cuts"]], [2.0, 3.0])
        self.assertEqual([s.get("continues") for s in found["shots"]], [None, None, 0])
        self.assertEqual((found["method"], found["fps"], found["frames"], found["every_frame"], found["timed_by"]),
                         ("frame_difference", 25.0, 125, True, "timestamps"))

    def test_a_film_with_uneven_frames_is_timed_by_its_own_timestamps(self):
        # 25 frames a second for 2 s, then the same picture source at 5 frames a second for 2 s: the cut is frame
        # 50 at 2.0 s, and a second cut ten frames later is at 4.0 s, not at the 2.4 s a steady rate would give.
        clip = self.root / "uneven.mkv"
        ffmpeg("-f", "lavfi", "-t", "2", "-i", "testsrc=size=320x180:rate=25",
               "-f", "lavfi", "-t", "2", "-i", "mandelbrot=size=320x180:rate=5",
               "-f", "lavfi", "-t", "1", "-i", "smptehdbars=size=320x180:rate=25",
               "-filter_complex", "[0][1][2]concat=n=3:v=1[v]", "-map", "[v]", "-fps_mode", "vfr",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(clip))
        times = cutfinder.frame_times(clip)
        self.assertEqual(len(times), 50 + 10 + 25)
        self.assertAlmostEqual(times[60], 4.0, delta=0.01)
        found = visual.frame_cuts(clip, duration=5.0, fps=17.0)
        self.assertEqual((found["timed_by"], found["uneven_frames"], found["frames"]), ("timestamps", True, 85))
        self.assertEqual([c["frame"] for c in found["cuts"]], [50, 60])
        self.assertEqual([c["t"] for c in found["cuts"]], [2.0, 4.0])
        self.assertTrue(cutfinder.uneven(times))
        self.assertFalse(cutfinder.uneven(cutfinder.frame_times(self.clip)))
        self.assertFalse(cutfinder.uneven(None))

    def test_the_event_map_of_a_film_with_uneven_frames_is_read_at_a_steady_rate(self):
        from content_watcher.read import events

        clip = self.root / "uneven-events.mkv"
        ffmpeg("-f", "lavfi", "-t", "2", "-i", "color=c=0x101830:s=320x180:r=25",
               "-f", "lavfi", "-t", "2", "-i", "color=c=0x103018:s=320x180:r=5",
               "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-fps_mode", "vfr",
               "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(clip))
        found = events.event_map(clip, duration=4.0, fps=15.0, width=320, height=180, has_audio=False)
        self.assertTrue(found["evened_out"])
        self.assertEqual([e["t"] for e in found["events"] if e["type"] == "cut"], [2.0])
        steady = events.event_map(self.clip, duration=5.0, fps=25.0, width=640, height=360, has_audio=False)
        self.assertFalse(steady["evened_out"])

    def test_the_frames_are_read_a_batch_at_a_time_and_held_once(self):
        # ffmpeg's whole output used to be collected and then copied into an array: twice the film in memory.
        import tracemalloc

        clip = self.root / "long.mp4"
        ffmpeg("-f", "lavfi", "-t", "100", "-i", "testsrc2=size=64x36:rate=30", "-c:v", "libx264",
               "-preset", "ultrafast", "-g", "300", str(clip))
        with mock.patch.object(cutfinder.tools, "run_bytes", side_effect=AssertionError("the whole film at once")):
            tracemalloc.start()
            frames = cutfinder.signatures(clip, expected=3000)
            peak = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
        self.assertEqual(frames.shape, (3000, PIXELS))
        self.assertLess(peak, 1.35 * frames.nbytes, f"{peak} bytes at peak for {frames.nbytes} bytes of frames")
        grown = cutfinder.signatures(clip)  # nothing expected: the array starts at 256 frames and grows
        self.assertTrue((grown == frames).all())

    def test_the_frames_are_the_same_whatever_size_was_expected(self):
        whole = cutfinder.signatures(self.clip, expected=125)
        self.assertEqual(whole.shape, (125, PIXELS))
        grown = cutfinder.signatures(self.clip)  # nothing expected: the array starts small and grows
        self.assertTrue((grown == whole).all())
        from content_watcher.read import frames as frame_reader

        with mock.patch.object(frame_reader, "stream", wraps=frame_reader.stream) as asked:
            cutfinder.signatures(self.clip, expected=1)
        self.assertTrue(asked.call_args.kwargs["picked"])

    def test_a_file_with_more_frames_than_may_be_held_is_refused_and_the_scene_score_answers(self):
        with self.assertRaises(RuntimeError):
            cutfinder.signatures(self.clip, expected=125, limit=100)
        with mock.patch.object(cutfinder, "frame_budget", return_value=125), mock.patch.object(cutfinder, "OVERRUN", 0.5):
            times, detail = visual.shot_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertIsNone(detail)
        self.assertEqual(len(times), 2)

    def test_with_little_memory_free_a_film_is_read_at_a_lower_frame_rate(self):
        self.assertEqual(cutfinder.frame_budget(), min(cutfinder.MAX_FRAMES, cutfinder.frame_budget()))
        with mock.patch.object(cutfinder, "free_memory", return_value=None):
            self.assertEqual(cutfinder.frame_budget(), cutfinder.MAX_FRAMES)
        with mock.patch.object(cutfinder, "free_memory", return_value=8 * 2 ** 30):
            self.assertEqual(cutfinder.frame_budget(), cutfinder.MAX_FRAMES)
        with mock.patch.object(cutfinder, "free_memory", return_value=50 * 4 * PIXELS):
            self.assertEqual(cutfinder.frame_budget(), 50)
            found = visual.frame_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertEqual((found["every_frame"], found["fps"], found["frames"]), (False, 10.0, 50))
        self.assertEqual([round(c["t"]) for c in found["cuts"]], [2, 3])

    def test_with_almost_no_memory_free_the_scene_score_answers(self):
        with mock.patch.object(cutfinder, "free_memory", return_value=4 * PIXELS):
            self.assertIsNone(visual.frame_cuts(self.clip, duration=5.0, fps=25.0))
            times, detail = visual.shot_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertIsNone(detail)
        self.assertEqual(len(times), 2)

    def test_running_out_of_memory_falls_back_to_the_scene_score(self):
        with mock.patch.object(cutfinder, "signatures", side_effect=MemoryError()):
            times, detail = visual.shot_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertIsNone(detail)
        self.assertEqual(len(times), 2)

    def test_without_timestamps_a_frame_is_timed_by_the_frame_rate(self):
        with mock.patch.object(cutfinder, "frame_times", return_value=None):
            found = visual.frame_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertEqual((found["timed_by"], [c["t"] for c in found["cuts"]]), ("frame_rate", [2.0, 3.0]))
        with mock.patch.object(cutfinder, "frame_times", return_value=[0.0, 0.04]):  # not one a frame: not trusted
            self.assertEqual(visual.frame_cuts(self.clip, duration=5.0, fps=25.0)["timed_by"], "frame_rate")

    def test_a_cut_at_the_very_edge_of_the_film_is_left_out_as_the_reading_always_did(self):
        found = cutfinder.frame_cuts(self.clip, duration=5.0, fps=25.0, margin=2.5)
        self.assertEqual([c["t"] for c in found["cuts"]], [])
        self.assertEqual(len(found["shots"]), 1)

    def test_a_long_film_is_read_at_a_lower_frame_rate_and_says_so(self):
        with mock.patch.object(cutfinder, "MAX_FRAMES", 50):
            found = visual.frame_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertFalse(found["every_frame"])
        self.assertEqual(found["fps"], 10.0)
        self.assertEqual([round(c["t"]) for c in found["cuts"]], [2, 3])

    def test_the_default_finder_is_the_frame_difference_and_the_scene_score_can_be_asked_for(self):
        times, detail = visual.shot_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertEqual(times, [2.0, 3.0])
        self.assertEqual(detail["method"], "frame_difference")
        with mock.patch.dict("os.environ", {"CONTENT_WATCH_CUT_FINDER": "scene_score"}):
            times, detail = visual.shot_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertIsNone(detail)
        self.assertEqual(len(times), 2)

    def test_a_failing_frame_finder_falls_back_to_the_scene_score(self):
        with mock.patch.object(visual, "frame_cuts", side_effect=RuntimeError("no frames")):
            times, detail = visual.shot_cuts(self.clip, duration=5.0, fps=25.0)
        self.assertIsNone(detail)
        self.assertEqual(len(times), 2)
        with mock.patch.object(visual, "frame_cuts", return_value=None):  # numpy is not installed
            self.assertIsNone(visual.shot_cuts(self.clip, duration=5.0, fps=25.0)[1])

    def test_a_reading_says_which_finder_it_used_and_which_shot_returns(self):
        from content_watcher.read import read_path

        reading = read_path(self.clip, out=self.root / "readings")[0]
        shots = reading.read["shots"]
        self.assertEqual(shots["cut_finder"], "frame_difference")
        self.assertEqual(shots["cuts"], [2.0, 3.0])
        self.assertEqual([c["frame"] for c in shots["cut_details"]], [50, 75])
        self.assertEqual(shots["not_cuts"], [])
        self.assertEqual(shots["frames_read"], {"fps": 25.0, "frames": 125, "every_frame": True,
                                                "timed_by": "timestamps", "uneven_frames": False})
        self.assertEqual(shots["list"][2]["continues"], 0)
        self.assertNotIn("continues", shots["list"][1])
        self.assertIn("back to the camera setup of shot 1", reading.read_md)

    def test_a_reading_on_the_scene_score_keeps_its_old_shape(self):
        from content_watcher.read import read_path

        with mock.patch.dict("os.environ", {"CONTENT_WATCH_CUT_FINDER": "scene_score"}):
            reading = read_path(self.clip, out=self.root / "readings-old")[0]
        shots = reading.read["shots"]
        self.assertEqual(shots["cut_finder"], "scene_score")
        self.assertEqual(len(shots["cuts"]), 2)
        for added in ("cut_details", "not_cuts", "frames_read"):
            self.assertNotIn(added, shots)

    def test_the_cuts_command_prints_json(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["cuts", str(self.clip), "--compare"])
        self.assertEqual(code, 0)
        printed = json.loads(out.getvalue())
        self.assertEqual([c["t"] for c in printed["cuts"]], [2.0, 3.0])
        self.assertEqual(len(printed["scene_score_cuts"]), 2)
        self.assertEqual(printed["file"], "three.mp4")


class DoctorTests(unittest.TestCase):
    def test_doctor_says_which_cut_finder_readings_use(self):
        from content_watcher import doctor
        from content_watcher.config import Config

        def row():
            with tempfile.TemporaryDirectory(prefix="cw-doctor-test-") as home, \
                    mock.patch.dict("os.environ", {"CONTENT_WATCH_HOME": home}):
                return next(r for r in doctor.checks(Config()) if r["check"] == "cut finder")

        default = row()
        self.assertEqual((default["ok"], default["required"]), (numpy is not None, False))
        self.assertIn("frame by frame (the default)", default["detail"])
        with mock.patch.dict("os.environ", {"CONTENT_WATCH_CUT_FINDER": "scene_score"}):
            asked = row()
        self.assertTrue(asked["ok"])
        self.assertIn("ffmpeg's scene score", asked["detail"])
        with mock.patch.object(doctor, "_module_version", return_value=None):
            missing = row()
        self.assertFalse(missing["ok"])
        self.assertIn("numpy is missing", missing["detail"])


class ScoreTests(unittest.TestCase):
    def test_each_found_cut_pairs_with_at_most_one_true_cut(self):
        self.assertEqual(cutbench.score([2.01, 2.05, 7.0], [2.0, 4.0]), {"found": 1, "missed": [4.0], "false": [2.05, 7.0]})
        self.assertEqual(cutbench.score([], []), {"found": 0, "missed": [], "false": []})

    def test_a_dissolve_is_found_by_a_cut_anywhere_inside_it_and_a_hard_cut_is_not(self):
        self.assertEqual(cutbench.score([5.9], [4.0, 5.5], fades=[5.5]), {"found": 1, "missed": [4.0], "false": []})
        self.assertEqual(cutbench.score([4.4], [4.0, 5.5], fades=[5.5]), {"found": 0, "missed": [4.0, 5.5], "false": [4.4]})
        self.assertEqual(cutbench.score([4.4], [4.0], fades=[]), {"found": 0, "missed": [4.0], "false": [4.4]})

    def test_every_dissolve_drawn_is_a_true_cut_and_none_is_a_trap(self):
        # One clip used to count its one-second dissolve as a true cut and another counted the same thing as a
        # change that is not a cut.
        drawn = cutbench.cases()
        with_dissolve = [case["name"] for case in drawn if "xfade" in case["graph"]]
        self.assertEqual(with_dissolve, ["pan_and_flash", "slow_fade"])
        for case in drawn:
            self.assertEqual(len(case["fades"]), case["graph"].count("xfade"), case["name"])
            self.assertNotIn("dissolve", [trap["kind"] for trap in case["traps"]], case["name"])
        self.assertEqual(sum(len(case["cuts"]) + len(case["fades"]) for case in drawn), 15)

    def test_the_totals_are_also_given_without_the_one_effect_drawn_twice(self):
        def row(clip, old_found, new_found):
            return {"clip": clip, "true_cuts": [1.0, 2.0],
                    "scene_score": {"found": old_found, "missed": [], "false": [], "seconds": 0.1},
                    "frame_difference": {"found": new_found, "missed": [], "false": [], "seconds": 0.1}}

        totals = cutbench.verdict([row("hard_cut", 2, 2), row("punch_in", 0, 2), row("punch_in_small", 0, 2)])
        self.assertTrue(totals["frame_difference_wins"])
        rest = totals["without_one_effect_twice"]
        self.assertEqual((rest["left_out"], rest["true_cuts"]), (["punch_in", "punch_in_small"], 2))
        self.assertEqual((rest["scene_score"]["true_found"], rest["frame_difference"]["true_found"]), (2, 2))
        self.assertFalse(rest["frame_difference_wins"])
        self.assertNotIn("without_one_effect_twice", cutbench.verdict([row("mine.mp4", 1, 2)]))

    def test_the_rule_needs_more_true_cuts_and_no_more_false_ones(self):
        def row(old_found, old_false, new_found, new_false):
            return {"true_cuts": [1.0, 2.0],
                    "scene_score": {"found": old_found, "missed": [], "false": [0.0] * old_false, "seconds": 0.1},
                    "frame_difference": {"found": new_found, "missed": [], "false": [0.0] * new_false, "seconds": 0.1}}

        self.assertTrue(cutbench.verdict([row(1, 1, 2, 1)])["frame_difference_wins"])
        self.assertFalse(cutbench.verdict([row(1, 0, 2, 1)])["frame_difference_wins"])
        self.assertFalse(cutbench.verdict([row(2, 1, 2, 0)])["frame_difference_wins"])


@unittest.skipUnless(FFMPEG and numpy is not None, "FFmpeg and numpy are required")
class CutBenchTests(unittest.TestCase):
    """The table that decided the default: both finders on drawn clips whose cuts are known."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="cw-cutbench-test-")
        cls.root = Path(cls.tmp.name)
        cls.target, cls.report = cutbench.bench(cls.root / "bench")
        cls.rows = {row["clip"]: row for row in cls.report["rows"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_kind_of_edit_asked_for_is_on_the_table(self):
        for name in ("hard_cut", "punch_in", "flash", "whip_pan", "slow_fade"):
            self.assertIn(name, self.rows)

    def test_the_frame_difference_finds_both_hard_cuts_and_reports_nothing_false(self):
        new = self.rows["hard_cut"]["frame_difference"]
        self.assertEqual((new["found"], new["false"]), (2, []))

    def test_only_the_frame_difference_finds_a_punch_in_at_the_same_angle(self):
        for name in ("punch_in", "punch_in_small"):
            self.assertEqual(self.rows[name]["frame_difference"]["found"], 2, name)
            self.assertEqual(self.rows[name]["frame_difference"]["false"], [], name)
            self.assertEqual(self.rows[name]["scene_score"]["found"], 0, name)

    def test_a_flash_is_named_a_flash_by_one_and_called_a_cut_by_the_other(self):
        row = self.rows["flash"]
        self.assertEqual(row["frame_difference"]["false"], [])
        self.assertEqual({n["kind"] for n in row["frame_difference"]["not_cuts"]}, {"flash"})
        self.assertEqual(row["frame_difference"]["traps_named"], 1)
        self.assertEqual(len(row["scene_score"]["false"]), 1)

    def test_what_neither_finder_gets_right_is_on_the_table_too(self):
        # A one-second fade has no single frame that changes enough, and this whip moves too far a frame to match.
        self.assertEqual(self.rows["slow_fade"]["frame_difference"]["found"], 0)
        self.assertEqual(self.rows["slow_fade"]["scene_score"]["found"], 0)
        # The same fade ends another clip, and is counted the same way there: a true cut both finders miss.
        row = self.rows["pan_and_flash"]
        self.assertEqual((row["true_cuts"], row["fades"]), ([4.0, 5.5], [5.5]))
        for finder in ("scene_score", "frame_difference"):
            self.assertEqual((row[finder]["found"], row[finder]["missed"]), (1, [5.5]), finder)
        self.assertEqual(len(self.rows["whip_pan"]["frame_difference"]["false"]), 1)
        self.assertEqual(len(self.rows["whip_pan"]["scene_score"]["false"]), 1)

    def test_steady_movement_and_a_slower_pan_are_not_cut(self):
        for name in ("no_cut_motion", "fast_pan"):
            self.assertEqual(self.rows[name]["frame_difference"]["false"], [], name)

    def test_the_totals_decide_the_default_by_the_rule(self):
        totals = self.report["totals"]
        old, new = totals["scene_score"], totals["frame_difference"]
        self.assertGreater(new["true_found"], old["true_found"])
        self.assertLessEqual(new["false"], old["false"])
        self.assertTrue(totals["frame_difference_wins"])
        self.assertEqual(visual.cut_finder(), "frame_difference")
        # The numbers the README's table and the quality manual quote.
        self.assertEqual((totals["true_cuts"], old["true_found"], old["false"], new["true_found"], new["false"]),
                         (15, 8, 3, 13, 2))
        rest = totals["without_one_effect_twice"]
        self.assertEqual((rest["true_cuts"], rest["scene_score"]["true_found"], rest["scene_score"]["false"],
                          rest["frame_difference"]["true_found"], rest["frame_difference"]["false"]), (11, 8, 3, 9, 2))
        self.assertTrue(rest["frame_difference_wins"])

    def test_the_report_and_the_readme_say_the_clips_are_not_an_independent_test(self):
        self.assertIn("not an independent test", self.report["independence"])
        readme = (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8")
        said = " ".join(readme.split())
        self.assertIn("13 of 15 true cuts with 2 false ones, against 8 of 15 with 3", said)
        self.assertIn("9 of 11 true cuts with 2 false ones, against 8 of 11 with 3", said)
        self.assertIn("No real footage has been measured", said)
        self.assertIn("| **Total** | | **15** | **8** | **3** | **13** | **2** | |", readme)

    def test_the_report_is_written_once_and_the_clips_are_not_kept(self):
        self.assertEqual(json.loads(self.target.read_text(encoding="utf-8"))["format"], "content-watcher.cut-bench/1")
        self.assertEqual([p.name for p in self.target.parent.iterdir()], ["cut-bench.json"])
        with self.assertRaises(FileExistsError):
            cutbench.bench(self.root / "bench")

    def test_the_table_prints_a_line_a_clip_and_the_verdict(self):
        lines = cutbench.summary(self.report)
        self.assertEqual(len(lines), 3 + len(self.rows) + 4)
        self.assertTrue(lines[-3].startswith("no punch-ins"))
        self.assertIn("wins by the rule", lines[-2])
        self.assertIn("not an independent test", lines[-1])

    def test_a_clip_of_your_own_is_scored_against_the_cuts_you_marked(self):
        clip = _three_shots(self.root / "mine.mp4")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(["bench-cuts", "--out", str(self.root / "mine"), "--clip", str(clip), "--cuts", "2,3"])
        self.assertEqual(code, 0)
        report = json.loads((self.root / "mine" / "cut-bench.json").read_text(encoding="utf-8"))
        self.assertEqual(report["rows"][0]["frame_difference"]["found"], 2)
        self.assertEqual(report["clips"], "one clip given by hand")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["bench-cuts", "--out", str(self.root / "half"), "--clip", str(clip)]), 2)


if __name__ == "__main__":
    unittest.main()
