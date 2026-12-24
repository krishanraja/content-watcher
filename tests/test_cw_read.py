"""Readings of generated media with known content: each test fails when a measure is wrong."""

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from content_watcher import tools
from content_watcher.post import Post
from content_watcher.read import read_path, read_post
from content_watcher.read import audio
from content_watcher.timeline import build_standalone
from tests.cw_helpers import FFMPEG, FIXTURES, ffmpeg, make_image, make_video, word_errors

HAS_TESSERACT = bool(shutil.which("tesseract"))
HAS_ESPEAK = bool(shutil.which("espeak-ng") or shutil.which("espeak"))
HAS_NUMPY = importlib.util.find_spec("numpy") is not None
HAS_PILLOW = importlib.util.find_spec("PIL") is not None


def whisper_ready() -> bool:
    try:
        from faster_whisper import WhisperModel  # noqa: F401
        WhisperModel("tiny", device="cpu", compute_type="int8")
    except Exception:  # noqa: BLE001
        return False
    return True


WHISPER = whisper_ready() if HAS_ESPEAK else False


@unittest.skipUnless(FFMPEG, "FFmpeg is required")
class VideoReadingTests(unittest.TestCase):
    """Shot 1: a title card with screen text and speech. Cut at 2 s. Shot 2: a push-in. Cut at 4 s. Shot 3: a pan."""

    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="cw-read-test-")
        root = Path(cls.temp.name)
        cls.root = root
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=720x1280", "-frames:v", "1", str(root / "still.png"))
        ffmpeg("-f", "lavfi", "-i", "mandelbrot=s=1440x1280", "-frames:v", "1", str(root / "wide.png"))
        speech = root / "speech.wav"
        if HAS_ESPEAK:
            espeak = shutil.which("espeak-ng") or shutil.which("espeak")
            subprocess.run([espeak, "-w", str(speech), "Here is the hook. Three ways to make your videos better."], check=True)
        else:
            ffmpeg("-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono", "-t", "6", str(speech))
        cls.video = root / "known.mp4"
        ffmpeg(
            "-f", "lavfi", "-i", "color=c=navy:s=720x1280:d=2:r=25,drawtext=text='BIG IDEA':fontsize=130:fontcolor=white:x=(w-tw)/2:y=(h-th)/2",
            "-loop", "1", "-i", str(root / "still.png"),
            "-loop", "1", "-i", str(root / "wide.png"),
            "-i", str(speech),
            "-filter_complex",
            "[1:v]zoompan=z='1+0.006*on':d=50:s=720x1280:fps=25,trim=duration=2,setpts=PTS-STARTPTS[z];"
            "[2:v]fps=25,crop=720:1280:'min(t*120,720)':0,trim=duration=2,setpts=PTS-STARTPTS[p];"
            "[0:v][z][p]concat=n=3:v=1:a=0,format=yuv420p[v];[3:a]apad=whole_dur=6[a]",
            "-map", "[v]", "-map", "[a]", "-t", "6", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(cls.video),
        )
        cls.readings = read_path(cls.video, out=root / "readings", whisper_model="tiny")
        cls.reading = cls.readings[0]
        cls.data = cls.reading.read

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_files_written_and_contract_fields_present(self):
        folder = self.reading.folder
        self.assertTrue((folder / "read.json").is_file())
        self.assertTrue((folder / "read.md").is_file())
        saved = json.loads((folder / "read.json").read_text())
        for key in ("format", "engine_rev", "sha256", "shape", "post", "heard", "words_text"):
            self.assertIn(key, saved)
        self.assertEqual(saved["shape"], "video")
        self.assertEqual(len(saved["sha256"]), 64)
        row = self.reading.contract_row()
        self.assertEqual(set(row), {"sha256", "source_url", "platform", "shape", "engine_rev", "read", "read_md"})
        self.assertEqual(row["platform"], "own")

    def test_known_cuts(self):
        cuts = self.data["shots"]["cuts"]
        self.assertEqual(len(cuts), 2, cuts)
        self.assertAlmostEqual(cuts[0], 2.0, delta=0.15)
        self.assertAlmostEqual(cuts[1], 4.0, delta=0.15)
        self.assertEqual(self.data["shots"]["count"], 3)
        self.assertAlmostEqual(self.data["shots"]["cuts_per_min"], 20.0, delta=1.0)

    def test_known_push_in_and_pan(self):
        moves = {round(m["start"]): m["kind"] for m in self.data["camera_moves"]}
        self.assertEqual(moves.get(2), "push_in", self.data["camera_moves"])
        self.assertTrue(str(moves.get(4, "")).startswith("pan_"), self.data["camera_moves"])
        self.assertNotIn(0, moves)  # the static title card does not move

    @unittest.skipUnless(HAS_TESSERACT, "tesseract is required")
    def test_known_screen_text(self):
        texts = " ".join(item["text"] for item in self.data["screen_text"])
        self.assertIn("BIG IDEA", texts)
        self.assertIn("BIG IDEA", " ".join(self.data["hook"]["screen_text"]))
        self.assertIn("BIG IDEA", self.reading.read_md)
        self.assertEqual(self.data["shots"]["list"][0]["screen_text"][0], "BIG IDEA")

    @unittest.skipUnless(WHISPER, "faster-whisper with the tiny model and espeak are required")
    def test_known_words(self):
        self.assertEqual(self.data["heard"], "words")
        self.assertIn("hook", self.data["words_text"].lower())
        self.assertIn("hook", self.data["hook"]["words"].lower())
        self.assertIn("hook", self.reading.read_md.lower())
        self.assertGreater(self.data["pace"]["words_per_min"], 0)

    def test_hook_and_chosen_frames(self):
        self.assertEqual(self.data["hook"]["cuts"], 1)  # the cut at 2 s is inside the first 3 s
        roles = [frame["role"] for frame in self.data["frames"]]
        self.assertIn("hook", roles)
        self.assertLessEqual(len(roles), 2)
        for frame in self.data["frames"]:
            self.assertTrue((self.reading.folder / frame["file"]).is_file())

    def test_loudness_measured(self):
        self.assertIsNotNone(self.data["audio"]["integrated_lufs"])


@unittest.skipUnless(FFMPEG and WHISPER, "FFmpeg, faster-whisper with the tiny model and espeak are required")
class SpokenWordsTests(unittest.TestCase):
    """A script read aloud by a robot voice, heard through the whole reader, and scored word by word.

    24 December 2026: 8 of the 58 words wrong, and 9 with another processor's instructions, so the mark is a quarter.
    Losing the last third of the sound makes 23 wrong and fails. It says nothing about how well a real post is heard:
    that needs real posts with words a person has checked (docs/QUALITY_MANUAL.md).
    """

    SCRIPT = ("Most people lose their viewer in the first three seconds. Open with the result, then show how you got "
              "there. Cut every pause longer than a breath. Put the words on the screen, because half of the people "
              "watching have the sound turned off. End on one clear question and ask them to answer it in the comments.")

    def test_a_known_script_is_heard_within_the_word_error_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            sound = Path(tmp) / "note.wav"
            subprocess.run([shutil.which("espeak-ng") or shutil.which("espeak"), "-v", "en", "-s", "150",
                            "-w", str(sound), self.SCRIPT], check=True)
            heard = read_path(sound, out=Path(tmp) / "r", whisper_model="tiny")[0].read["words_text"]
        wrong, said = word_errors(self.SCRIPT, heard)
        self.assertLessEqual(wrong / said, 0.25, f"{wrong} of {said} words wrong. Heard: {heard}")


@unittest.skipUnless(FFMPEG, "FFmpeg is required")
class CaptionTests(unittest.TestCase):
    def test_auto_captions_are_deduplicated(self):
        heard = audio.parse_captions(FIXTURES / "youtube_auto.en.vtt")
        self.assertEqual(heard.source, "captions")
        self.assertEqual([s["text"] for s in heard.segments],
                         ["the hook is", "everything you say first", "then you earn the next ten seconds"])

    def test_platform_captions_win_over_transcription(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = make_video(root / "tiktok_1.mp4", seconds=6)
            shutil.copy(FIXTURES / "youtube_auto.en.vtt", root / "tiktok_1.en.vtt")
            post = Post("tiktok", "https://www.tiktok.com/@a/video/1", "1", "a", media=[video],
                        captions_file=root / "tiktok_1.en.vtt", method="ytdlp")
            post.save(root)
            reading = read_post(root, out=root / "r", whisper_model="tiny")[0]
        self.assertEqual(reading.read["words"]["source"], "captions")
        self.assertIn("everything you say first", reading.read["words_text"])
        self.assertEqual(reading.read["post"]["platform"], "tiktok")
        self.assertEqual(reading.platform, "tiktok")

    def test_silent_video_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = make_video(root / "silent.mp4", seconds=2, audio=False)
            reading = read_path(video, out=root / "r")[0]
        self.assertEqual(reading.read["heard"], "silent")
        self.assertEqual(reading.read["heard_class"], "no_audio_stream")


@unittest.skipUnless(FFMPEG, "FFmpeg is required")
class CarouselTests(unittest.TestCase):
    def test_one_reading_per_slide_and_the_first_covers_the_post(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slides = [
                make_image(root / "instagram_Cx_01.jpg", "ONE IDEA"),
                make_image(root / "instagram_Cx_02.jpg", "SECOND POINT", colour="black", font_colour="white"),
                make_image(root / "instagram_Cx_03.png", "42%", fontsize=400),
            ]
            post = Post("instagram", "https://www.instagram.com/p/Cx/", "Cx", "carousel.example",
                        caption="Five ways to open a talk", media=slides, method="apify_instagram_post")
            post.save(root)
            readings = read_post(root, out=root / "r")
            shas = {r.sha256 for r in readings}
            first_md = readings[0].read_md
            folder_files = sorted(p.name for p in (root / "r").iterdir())
        self.assertEqual(len(readings), 3)
        self.assertEqual(len(shas), 3)
        self.assertTrue(all(r.shape == "carousel" for r in readings))
        self.assertEqual([r.read["position"]["index"] for r in readings], [1, 2, 3])
        self.assertEqual(len(readings[0].read["post_slides"]), 3)
        self.assertIn("Five ways to open a talk", first_md)
        self.assertEqual(len(folder_files), 3)
        self.assertEqual(readings[1].read["slide"]["colours"][0]["hex"][:3], "#00")
        if HAS_TESSERACT:
            order = [first_md.find("ONE IDEA"), first_md.find("SECOND POINT"), first_md.find("42%")]
            self.assertTrue(all(i >= 0 for i in order), first_md)
            self.assertEqual(order, sorted(order))
            self.assertIn("one_number", readings[2].read["slide"]["layout"])


@unittest.skipUnless(FFMPEG, "FFmpeg is required")
class UnreadTextTests(unittest.TestCase):
    """A busy machine can run the text reader out of time. That picture is then unmeasured, never "no text"."""

    def setUp(self):
        real_run, real_which = tools.run, tools.which
        self.blank_first = 0  # pictures read as blank before the reader starts to run out of time

        def out_of_time(args, **kwargs):
            if "tsv" in [str(arg) for arg in args]:
                self.blank_first -= 1
                return tools.Ran(0, "", "") if self.blank_first >= 0 else tools.Ran(-1, "", "", timed_out=True)
            return real_run(args, **kwargs)

        for patch in (mock.patch.object(tools, "run", out_of_time),
                      mock.patch.object(tools, "which", lambda name: name if name == "tesseract" else real_which(name))):
            patch.start()
            self.addCleanup(patch.stop)

    def test_an_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            reading = read_path(make_image(Path(tmp) / "a.jpg", "ONE IDEA"), out=Path(tmp) / "r")[0]
        self.assertIn("screen_text", reading.read["unmeasured"])
        self.assertNotIn("no_text", reading.read["slide"]["layout"])
        self.assertRegex(reading.read_md, r"Not measured on this machine: .*screen_text")

    def test_a_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            reading = read_path(make_video(Path(tmp) / "a.mp4", seconds=2, audio=False), out=Path(tmp) / "r")[0]
        self.assertIn("screen_text", reading.read["unmeasured"])

    def test_a_later_slide_is_named_in_the_reading_that_covers_the_post(self):
        self.blank_first = 1
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            slides = [make_image(root / f"instagram_Cy_0{i}.jpg", text) for i, text in ((1, "ONE"), (2, "TWO"))]
            post = Post("instagram", "https://www.instagram.com/p/Cy/", "Cy", "carousel.example", media=slides)
            post.save(root)
            first, second = read_post(root, out=root / "r")
        self.assertIsNotNone(first.read["slide"]["text"])  # slide 1 itself was read
        self.assertIsNone(second.read["slide"]["text"])
        self.assertIn("screen_text", first.read["unmeasured"])
        self.assertRegex(first.read_md, r"Not measured on this machine: .*screen_text")

    @unittest.skipUnless(shutil.which("pdftoppm") and HAS_PILLOW, "poppler and Pillow are required")
    def test_a_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            from PIL import Image  # type: ignore
            pdf = Path(tmp) / "a.pdf"
            Image.open(make_image(Path(tmp) / "a.png", "FIRST PAGE")).convert("RGB").save(pdf)
            reading = read_path(pdf, out=Path(tmp) / "r")[0]
        self.assertIn("screen_text", reading.read["unmeasured"])

    @unittest.skipUnless(HAS_NUMPY, "numpy is required")
    def test_the_timeline_of_a_post_and_of_a_feedback_recording(self):
        with tempfile.TemporaryDirectory() as tmp:
            video = make_video(Path(tmp) / "a.mp4", seconds=2, audio=False)
            for profile in ("social", "ux"):
                with self.subTest(profile=profile):
                    _, built = build_standalone(video, Path(tmp) / profile, profile=profile)
                    self.assertIn("screen_text", built.data["unmeasured"])


@unittest.skipUnless(FFMPEG and shutil.which("pdftoppm") and HAS_PILLOW, "FFmpeg, poppler and Pillow are required")
class DocumentTests(unittest.TestCase):
    def test_a_pdf_is_read_page_by_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pages = [make_image(root / f"p{i}.png", text, size="1200x1500") for i, text in enumerate(("FIRST PAGE", "SECOND PAGE"), 1)]
            pdf = root / "linkedin_7250000000000000000.pdf"
            from PIL import Image  # type: ignore
            Image.open(pages[0]).convert("RGB").save(pdf, save_all=True, append_images=[Image.open(pages[1]).convert("RGB")])
            reading = read_path(pdf, out=root / "r")[0]
        self.assertEqual(reading.shape, "document")
        self.assertEqual(reading.read["document"]["page_count"], 2)
        if HAS_TESSERACT:
            self.assertLess(reading.read_md.find("FIRST PAGE"), reading.read_md.find("SECOND PAGE"))


class TextPostTests(unittest.TestCase):
    def test_filed_linkedin_markdown_reads_back_its_author_and_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "linkedin_7250000000000000000.md"
            path.write_text(
                "# LinkedIn post by Pat Example\n\nAuthor: Pat Example\nPosted: 2026-10-19\n"
                "Link: https://www.linkedin.com/feed/update/urn:li:activity:7250000000000000000/\nPlatform: linkedin\n\n"
                "Most decks fail on slide one.\n\n1. One idea a slide\n2. A number\n3. The ask #decks\n",
                encoding="utf-8",
            )
            reading = read_path(path, out=Path(tmp) / "r")[0]
        self.assertEqual(reading.shape, "text")
        self.assertEqual(reading.read["post"]["author"], "Pat Example")
        self.assertEqual(reading.platform, "linkedin")
        self.assertEqual(reading.read["text"]["list_lines"], 3)
        self.assertEqual(reading.read["text"]["first_line"], "Most decks fail on slide one.")
        self.assertIn("Most decks fail on slide one.", reading.read_md)
        self.assertEqual(reading.read["heard"], "silent")


if __name__ == "__main__":
    unittest.main()
