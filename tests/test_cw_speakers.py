"""Speakers and transcripts: features, grouping, naming, turns and the Markdown, without any model download."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except Exception:  # noqa: BLE001
    np = None

from content_watcher import transcribe
from content_watcher.cli import main
from content_watcher.read import audio, speakers


def _voices(seed: int = 0, dims: int = 256):
    rng = np.random.default_rng(seed)
    centres = rng.normal(size=(3, dims))
    return centres / np.linalg.norm(centres, axis=1, keepdims=True)


def _prints(centres, counts, noise=0.35, seed=1):
    rng = np.random.default_rng(seed)
    rows, truth = [], []
    for index, count in enumerate(counts):
        block = centres[index] + noise * rng.normal(size=(count, centres.shape[1])) / np.sqrt(centres.shape[1]) * 4
        rows.append(block)
        truth += [index] * count
    rows = np.concatenate(rows)
    return rows / np.linalg.norm(rows, axis=1, keepdims=True), np.array(truth)


def _agree(labels, truth) -> float:
    """Share of rows whose label matches the truth under the best one-to-one renaming."""
    from itertools import permutations

    names = sorted(set(labels))
    best = 0
    for order in permutations(sorted(set(truth)), len(names)):
        mapping = dict(zip(names, order))
        best = max(best, sum(mapping[label] == real for label, real in zip(labels, truth)))
    return best / len(truth)


@unittest.skipIf(np is None, "numpy is required")
class FeatureTests(unittest.TestCase):
    def test_fbank_frames_and_shape(self):
        feats = speakers.fbank(np.zeros(16_000, dtype=np.float32) + 1e-3)
        self.assertEqual(feats.shape, (98, 80))  # 1 + (16000 - 400) // 160 frames, kaldi snip_edges
        self.assertTrue(np.isfinite(feats).all())
        self.assertEqual(speakers.fbank(np.zeros(100)).shape, (0, 80))

    def test_a_tone_lands_in_its_mel_band(self):
        t = np.arange(16_000) / 16_000
        low = speakers.fbank(0.3 * np.sin(2 * np.pi * 300 * t)).mean(axis=0).argmax()
        high = speakers.fbank(0.3 * np.sin(2 * np.pi * 3000 * t)).mean(axis=0).argmax()
        self.assertLess(low, high)

    def test_mel_banks_cover_the_spectrum(self):
        banks = speakers._mel_banks()
        self.assertEqual(banks.shape, (80, 256))
        self.assertTrue((banks.sum(axis=1) > 0).all())

    def test_pitch_of_a_known_tone(self):
        t = np.arange(16_000 * 3) / 16_000
        tone = 0.3 * np.sign(np.sin(2 * np.pi * 150 * t))  # rich in harmonics, like a voice
        self.assertAlmostEqual(speakers.pitch_hz(tone, [(0.0, 3.0)]), 150, delta=6)


@unittest.skipIf(np is None, "numpy is required")
class WindowTests(unittest.TestCase):
    def test_windows_follow_the_words_and_skip_padding(self):
        words = [{"start": s / 4, "end": s / 4 + 0.24, "word": "w"} for s in range(0, 16)]  # 0 to 4 s of talk
        words.append({"start": 5.0, "end": 40.0, "word": "padding"})  # Whisper stretching a word over silence
        spans = speakers.speech_windows(words, 41.0)
        self.assertTrue(spans)
        self.assertTrue(all(end <= 4.6 for _, end in spans))


@unittest.skipIf(np is None, "numpy is required")
class GroupingTests(unittest.TestCase):
    def test_three_voices_are_found_when_counted(self):
        prints, truth = _prints(_voices(), [120, 80, 40])
        found = speakers.find_speakers(prints, count=3)
        labels = (prints @ found.centroids.T).argmax(axis=1)
        self.assertGreater(_agree(list(labels), list(truth)), 0.95)

    def test_the_count_is_worked_out(self):
        prints, _ = _prints(_voices(), [120, 80, 40])
        self.assertEqual(len(speakers.find_speakers(prints).names), 3)

    def test_an_enrolled_voice_is_named_and_an_absent_one_is_not(self):
        centres = _voices()
        prints, truth = _prints(centres, [120, 80, 40])
        stranger = _voices(seed=9)[0]
        found = speakers.find_speakers(prints, count=3, voices={"Krish": centres[2], "Stranger": stranger})
        self.assertEqual(found.names[0], "Krish")
        self.assertNotIn("Stranger", found.names)
        self.assertEqual(found.enrolled, [True, False, False])
        labels = (prints @ found.centroids.T).argmax(axis=1)
        self.assertGreater((labels[truth == 2] == 0).mean(), 0.95)

    def test_too_little_speech_is_one_speaker(self):
        found = speakers.find_speakers(np.zeros((0, 256), dtype=np.float32), count=3, voices={"Krish": np.ones(256)})
        self.assertEqual(found.names, ["A"])
        words = [{"start": 0.0, "end": 0.4, "word": "hi"}]
        labels = speakers.label_words(words, [], np.zeros((0, 256)), found)
        self.assertEqual(speakers.turns(words, labels, found.names)[0]["speaker"], "A")

    def test_a_crumb_of_a_cluster_is_folded_away(self):
        centres = _voices()
        prints, truth = _prints(centres, [200, 150, 2])
        with mock.patch.object(speakers, "kmeans", return_value=(truth, centres)):
            found = speakers.find_speakers(prints, count=3)
        self.assertEqual(found.names, ["A", "B"])
        self.assertEqual(len(found.centroids), 2)


@unittest.skipIf(np is None, "numpy is required")
class TurnTests(unittest.TestCase):
    def setUp(self):
        centres = _voices()
        # 20 one-second words: A for 0-10 s, B for 10-14 s, A again 14-20 s
        self.words = [{"start": float(i), "end": i + 0.8, "word": f"w{i}"} for i in range(20)]
        self.spans = [(float(i), i + 1.5) for i in range(19)]
        owner = [0 if (i < 10 or i >= 14) else 1 for i in range(19)]
        self.prints = np.stack([centres[o] for o in owner])
        self.found = speakers.Speakers(["A", "B"], centres[:2], [False, False])

    def test_words_take_their_voice_and_turns_follow(self):
        labels = speakers.label_words(self.words, self.spans, self.prints, self.found)
        out = speakers.turns(self.words, labels, self.found.names)
        self.assertEqual([turn["speaker"] for turn in out], ["A", "B", "A"])
        self.assertTrue(out[1]["text"].startswith("w10"))

    def test_a_long_pause_starts_a_new_turn(self):
        words = [{"start": 0.0, "end": 0.5, "word": "one"}, {"start": 5.0, "end": 5.5, "word": "two"}]
        self.assertEqual(len(speakers.turns(words, [0, 0], ["A"])), 2)


class ModelDownloadTests(unittest.TestCase):
    def test_a_wrong_download_leaves_nothing_behind(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": home}):
            def opener(url, timeout):
                return io.BytesIO(b"not the model")

            with self.assertRaises(RuntimeError):
                speakers.ensure_model(opener=opener)
            self.assertEqual(list((Path(home) / "models").iterdir()), [])

    def test_a_good_download_is_kept_and_not_fetched_again(self):
        body = b"model bytes"
        import hashlib

        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": home}), \
                mock.patch.object(speakers, "MODEL_SHA256", hashlib.sha256(body).hexdigest()):
            calls = []

            def opener(url, timeout):
                calls.append(url)
                return io.BytesIO(body)

            path = speakers.ensure_model(opener=opener)
            self.assertEqual(path.read_bytes(), body)
            speakers.ensure_model(opener=opener)
            self.assertEqual(len(calls), 1)


@unittest.skipIf(np is None, "numpy is required")
class VoiceStoreTests(unittest.TestCase):
    def test_save_load_and_names(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": home}):
            speakers.save_voice("Krish", np.ones(256), source="talk.m4a", span=(1, 9), seconds=7.5)
            voices = speakers.load_voices()
            self.assertEqual(list(voices), ["Krish"])
            self.assertAlmostEqual(float(np.linalg.norm(voices["Krish"])), 1.0, places=4)
            with self.assertRaises(ValueError):
                speakers.load_voices(["Nobody"])
            with self.assertRaises(ValueError):
                speakers.check_name("../escape")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                self.assertEqual(main(["voice", "list"]), 0)
            self.assertIn("Krish: 7.5s of speech from talk.m4a", buffer.getvalue())


class TranscriptTests(unittest.TestCase):
    DATA = {
        "source": "appointment.m4a", "duration": 95.0, "made": "2026-12-04", "model": "turbo", "took_seconds": 20.0,
        "realtime": 4.8, "enrolled": ["Krish"], "names": {},
        "speakers": [{"label": "A", "enrolled": False, "seconds": 50.0, "share": 60, "pitch_hz": 160},
                     {"label": "B", "enrolled": False, "seconds": 25.0, "share": 30, "pitch_hz": 120},
                     {"label": "Krish", "enrolled": True, "seconds": 8.0, "share": 10, "pitch_hz": None}],
        "turns": [{"speaker": "A", "start": 0.0, "end": 4.0, "text": "I have been unwell."},
                  {"speaker": "B", "start": 4.5, "end": 6.0, "text": "Since when?"},
                  {"speaker": "Krish", "start": 65.0, "end": 67.0, "text": "When is the colonoscopy?"}],
        "words": [],
    }

    def test_render_letters_names_and_clock(self):
        text = transcribe.render(self.DATA, {"A": "Mum"})
        self.assertIn("**[00:00] Mum:** I have been unwell.", text)
        self.assertIn("**[00:04] Speaker B:** Since when?", text)
        self.assertIn("**[01:05] Krish:** When is the colonoscopy?", text)
        self.assertIn("| Krish | 00:08 | 10% | unknown | enrolled voice |", text)
        self.assertNotIn(chr(0x2014), text)  # no em dashes

    def test_relabel_rewrites_without_hearing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "appointment.transcript.json"
            path.write_text(json.dumps(self.DATA), encoding="utf-8")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = main(["transcribe", "--relabel", str(path), "--name", "A=Mum", "--name", "B=Doctor"])
            self.assertEqual(code, 0)
            text = (Path(tmp) / "appointment.transcript.md").read_text(encoding="utf-8")
            self.assertIn("**[00:04] Doctor:** Since when?", text)
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["names"], {"A": "Mum", "B": "Doctor"})
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["transcribe", "--relabel", str(path), "--name", "Z=Nobody"]), 2)

    def test_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "talk.transcript.md").write_text("kept", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                transcribe.transcribe(Path(tmp) / "talk.m4a", Path(tmp))
            self.assertEqual((Path(tmp) / "talk.transcript.md").read_text(encoding="utf-8"), "kept")


class WhisperSpeedTests(unittest.TestCase):
    def test_threads_use_the_machine_and_the_override(self):
        with mock.patch.dict(os.environ, {"CONTENT_WATCH_THREADS": "3"}):
            self.assertEqual(audio.threads(), 3)
        with mock.patch.dict(os.environ, {"CONTENT_WATCH_THREADS": ""}), mock.patch("os.cpu_count", return_value=12):
            self.assertEqual(audio.threads(), 12)
        with mock.patch.dict(os.environ, {"CONTENT_WATCH_THREADS": ""}), mock.patch("os.cpu_count", return_value=64):
            self.assertEqual(audio.threads(), 16)

    def test_a_model_is_loaded_once_per_process(self):
        made = []

        class FakeModel:
            def __init__(self, size, **kwargs):
                made.append((size, kwargs))

        fake = mock.MagicMock(WhisperModel=FakeModel)
        with mock.patch.dict("sys.modules", {"faster_whisper": fake}), mock.patch.dict(audio._MODELS, clear=True):
            first = audio.whisper_model("small")
            second = audio.whisper_model("small")
            audio.whisper_model("turbo")
        self.assertIs(first, second)
        self.assertEqual([size for size, _ in made], ["small", "turbo"])
        self.assertEqual(made[0][1]["cpu_threads"], audio.threads())
        self.assertTrue(made[0][1]["local_files_only"])

    def test_emulation_is_spotted(self):
        x64_build = "3.12.10 (tags/v3.12.10, Apr  8 2025) [MSC v.1943 64 bit (AMD64)]"
        arm_build = "3.12.16 [MSC v.1943 64 bit (ARM64)]"
        with mock.patch("sys.platform", "win32"), mock.patch("platform.machine", return_value="ARM64"):
            with mock.patch("sys.version", x64_build):
                self.assertTrue(audio.emulated())
            with mock.patch("sys.version", arm_build):
                self.assertFalse(audio.emulated())
        with mock.patch("sys.platform", "win32"), mock.patch("platform.machine", return_value="AMD64"), \
                mock.patch("sys.version", x64_build):
            self.assertFalse(audio.emulated())

    def test_a_model_not_on_disk_is_fetched_once(self):
        made = []

        class FakeModel:
            def __init__(self, size, **kwargs):
                if kwargs.get("local_files_only"):
                    raise OSError("not cached")
                made.append(size)

        fake = mock.MagicMock(WhisperModel=FakeModel)
        with mock.patch.dict("sys.modules", {"faster_whisper": fake}), mock.patch.dict(audio._MODELS, clear=True):
            audio.whisper_model("tiny")
            audio.whisper_model("tiny")
        self.assertEqual(made, ["tiny"])


if __name__ == "__main__":
    unittest.main()
