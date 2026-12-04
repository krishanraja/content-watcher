"""The optional sherpa-onnx speech kernel and `content-watch bench-speech`, with synthetic audio made here and every
model mocked: nothing is downloaded and sherpa-onnx need not be installed."""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import tempfile
import types
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except Exception:  # noqa: BLE001
    np = None

from content_watcher import bench, doctor, transcribe
from content_watcher.cli import main
from content_watcher.read import audio, sherpa, speakers

RATE = 16_000
LOW, HIGH = 120.0, 240.0  # the two synthetic voices' pitches


def _voice(f0: float, seconds: float, seed: int):
    """A buzzy harmonic tone with syllable-like gaps: enough of a voice for a fake print to tell two apart."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    tone = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 8))
    envelope = (np.sin(2 * np.pi * 4 * t) > -0.3).astype(float)
    return (0.2 * tone * envelope + 0.005 * rng.normal(size=t.size)).astype(np.float32)


def _conversation():
    """Four turns, low, high, low, high, of 4 s each with 0.5 s gaps; the words and the true speaker of each."""
    gap = np.zeros(RATE // 2, dtype=np.float32)
    pieces, words, truth, segments, clock = [], [], [], [], 0.0
    for turn, f0 in enumerate((LOW, HIGH, LOW, HIGH)):
        pieces += [_voice(f0, 4.0, turn), gap]
        for index in range(16):
            words.append({"start": round(clock + index * 0.25, 2), "end": round(clock + index * 0.25 + 0.2, 2),
                          "word": f"w{turn}{index}"})
            truth.append(turn % 2)
        segments.append((clock, clock + 4.0, turn % 2))
        clock += 4.5
    return np.concatenate(pieces), words, truth, segments


def _pitch(chunk) -> float:
    spectrum = np.abs(np.fft.rfft(chunk * np.hanning(len(chunk))))
    return float(np.fft.rfftfreq(len(chunk), 1 / RATE)[spectrum[1:].argmax() + 1])


class FakeVoiceModel:
    """Stands in for the WeSpeaker model: a print that is one direction for a low voice and another for a high."""

    def __init__(self, *args, **kwargs):
        pass

    def embed(self, chunks, batch: int = 32):
        rows = np.zeros((len(chunks), 256), dtype=np.float32)
        for row, chunk in enumerate(chunks):
            rows[row, 0 if _pitch(chunk) < (LOW + HIGH) / 2 else 1] = 1.0
            rows[row, 2] = 0.1
        return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def _fake_sherpa(segments, vad_spans):
    """A fake sherpa_onnx module with the classes read/sherpa.py builds, recording what it was given."""
    seen = {}

    class Config:
        def __init__(self, **kwargs):
            seen.setdefault("configs", []).append(kwargs)
            self.__dict__.update(kwargs)

        def validate(self):
            return True

    class Row:
        def __init__(self, start, end, speaker):
            self.start, self.end, self.speaker = start, end, speaker

    class Result(list):
        def sort_by_start_time(self):
            return sorted(self, key=lambda row: row.start)

    class Diarization:
        sample_rate = RATE

        def __init__(self, config):
            seen["diarization"] = config

        def process(self, samples, callback=None):
            seen["samples"] = len(samples)
            return Result(Row(*segment) for segment in reversed(segments))

    class Silero:
        model, threshold, min_silence_duration, min_speech_duration, window_size = "", 0.5, 0.5, 0.25, 512

    class VadConfig:
        def __init__(self):
            self.silero_vad, self.sample_rate, self.num_threads = Silero(), RATE, 1

    class Segment:
        def __init__(self, start, end):
            self.start, self.samples = int(start * RATE), [0.0] * int((end - start) * RATE)

    class Detector:
        def __init__(self, config, buffer_size_in_seconds=60):
            seen["vad"] = config
            self.queue, self.flushed = [], False

        def accept_waveform(self, chunk):
            seen["chunks"] = seen.get("chunks", 0) + 1

        def flush(self):
            self.queue = [Segment(*span) for span in vad_spans]

        def empty(self):
            return not self.queue

        @property
        def front(self):
            return self.queue[0]

        def pop(self):
            self.queue.pop(0)

    module = types.SimpleNamespace(
        __version__="2.0.3", OfflineSpeakerDiarizationConfig=Config, OfflineSpeakerSegmentationModelConfig=Config,
        OfflineSpeakerSegmentationPyannoteModelConfig=Config, SpeakerEmbeddingExtractorConfig=Config,
        FastClusteringConfig=Config, OfflineSpeakerDiarization=Diarization, VadModelConfig=VadConfig,
        VoiceActivityDetector=Detector,
    )
    return module, seen


class _Home:
    """A private state folder with the three sherpa models already in place (so nothing is fetched)."""

    def __enter__(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": self.temp.name})
        self.env.start()
        self.patches = []
        for model in (sherpa.SEGMENTATION, sherpa.EMBEDDING, sherpa.VAD):
            path = sherpa.models_dir() / model.name
            path.parent.mkdir(parents=True, exist_ok=True)
            body = f"fake {model.name}".encode()
            path.write_bytes(body)
            digest = hashlib.sha256(body).hexdigest()
            field = "member_sha256" if model.member else "sha256"
            replaced = sherpa.Model(**{**model.__dict__, field: digest})
            patch = mock.patch.object(sherpa, {sherpa.SEGMENTATION.name: "SEGMENTATION",
                                               sherpa.EMBEDDING.name: "EMBEDDING",
                                               sherpa.VAD.name: "VAD"}[model.name], replaced)
            patch.start()
            self.patches.append(patch)
        return Path(self.temp.name)

    def __exit__(self, *exc):
        for patch in self.patches:
            patch.stop()
        self.env.stop()
        self.temp.cleanup()


@unittest.skipIf(np is None, "numpy is required")
class SegmentTests(unittest.TestCase):
    def test_vad_spans_become_windows_even_when_long(self):
        spans = speakers.speech_windows_from_spans([(0.0, 6.0), (10.0, 10.2)], 12.0)
        self.assertTrue(spans)
        # one long span, cut so it is not dropped as padding; the 0.2 s blip is too short for a window
        self.assertTrue(all(end <= 6.0 + speakers.WINDOW * (1 - speakers.MIN_COVER) + 1e-6 for _, end in spans))
        self.assertGreaterEqual(len(spans), 9)
        self.assertEqual(spans[0], (0.0, 1.5))

    def test_words_take_the_segment_they_overlap_most(self):
        words = [{"start": 0.0, "end": 0.4, "word": "a"}, {"start": 0.9, "end": 1.3, "word": "b"},
                 {"start": 5.0, "end": 5.2, "word": "c"}]
        segments = [(0.0, 1.0, 3), (1.0, 2.0, 7)]
        self.assertEqual(speakers.label_words_by_segments(words, segments), [3, 7, 7])  # c: nearest segment
        self.assertEqual(speakers.label_words_by_segments(words, []), [0, 0, 0])
        self.assertEqual(speakers.label_words_by_segments([], segments), [])

    def test_diarized_speakers_are_lettered_by_first_speech_and_enrolled_ones_named(self):
        _, words, truth, _ = _conversation()
        raw = [5 if label else 9 for label in truth]  # the diarizer's own indices, low voice first
        spans = [(word["start"], word["start"] + 1.5) for word in words]
        prints = np.zeros((len(spans), 256), dtype=np.float32)
        for row, label in enumerate(truth):
            prints[row, label] = 1.0
        labels, found = speakers.name_segment_speakers(raw, spans, prints, words)
        self.assertEqual(found.names, ["A", "B"])
        self.assertEqual(labels[:16], [0] * 16)
        krish = np.zeros(256)
        krish[1] = 1.0  # the high voice
        labels, found = speakers.name_segment_speakers(raw, spans, prints, words, {"Krish": krish})
        self.assertEqual(found.names, ["Krish", "A"])
        self.assertEqual(found.enrolled, [True, False])
        self.assertEqual(found.names[labels[16]], "Krish")
        self.assertEqual(found.names[labels[0]], "A")


class ModelTests(unittest.TestCase):
    def _archive(self, member: bytes) -> bytes:
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w:bz2") as archive:
            info = tarfile.TarInfo(sherpa.SEGMENTATION.member)
            info.size = len(member)
            archive.addfile(info, io.BytesIO(member))
        return buffer.getvalue()

    def test_the_segmentation_model_comes_out_of_its_archive_checked(self):
        inner = b"pyannote weights"
        body = self._archive(inner)
        model = sherpa.Model(sherpa.SEGMENTATION.name, "https://example.invalid/x.tar.bz2",
                             hashlib.sha256(body).hexdigest(), sherpa.SEGMENTATION.member,
                             hashlib.sha256(inner).hexdigest())
        calls = []

        def opener(url, timeout):
            calls.append(url)
            return io.BytesIO(body)

        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": home}):
            path = sherpa.ensure(model, opener=opener)
            self.assertEqual(path.read_bytes(), inner)
            self.assertEqual(sherpa.ensure(model, opener=opener), path)
            self.assertEqual(len(calls), 1)
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), [path.name])

    def test_a_wrong_download_leaves_nothing_behind(self):
        model = sherpa.Model("silero_vad.onnx", "https://example.invalid/v.onnx", "0" * 64)
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, {"CONTENT_WATCH_HOME": home}):
            with self.assertRaises(RuntimeError):
                sherpa.ensure(model, opener=lambda url, timeout: io.BytesIO(b"not it"))
            self.assertEqual(list(sherpa.models_dir().iterdir()), [])

    def test_the_real_digests_are_pinned(self):
        for model in (sherpa.SEGMENTATION, sherpa.EMBEDDING, sherpa.VAD):
            self.assertRegex(model.sha256, r"^[0-9a-f]{64}$")
            self.assertTrue(model.url.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/"))


@unittest.skipIf(np is None, "numpy is required")
class BackendTests(unittest.TestCase):
    def test_without_sherpa_onnx_it_says_so_and_the_default_is_untouched(self):
        with mock.patch.object(sherpa, "available", return_value=False):
            with self.assertRaises(ValueError) as caught:
                transcribe.check_kernel("sherpa", "words")
            self.assertIn("pip install sherpa-onnx", str(caught.exception))
            transcribe.check_kernel("windows", "words")  # the default needs nothing
            with self.assertRaises(RuntimeError):
                sherpa.diarize(np.zeros(RATE, dtype=np.float32))
        with self.assertRaises(ValueError):
            transcribe.check_kernel("pyannote", "words")

    def test_diarize_and_vad_build_their_configs_and_read_the_results(self):
        samples, _, _, segments = _conversation()
        fake, seen = _fake_sherpa(segments, [(0.1, 4.0), (4.5, 8.5)])
        with _Home(), mock.patch.dict("sys.modules", {"sherpa_onnx": fake}):
            found = sherpa.diarize(samples, count=2, threads=3)
            spans = sherpa.vad(samples)
        self.assertEqual([row[2] for row in found], [0, 1, 0, 1])
        self.assertEqual(found[0][:2], (0.0, 4.0))
        clustering = next(c for c in seen["configs"] if "num_clusters" in c)
        self.assertEqual(clustering["num_clusters"], 2)
        self.assertEqual(seen["samples"], len(samples))
        self.assertEqual(spans, [(0.1, 4.0), (4.5, 8.5)])
        self.assertEqual(seen["vad"].silero_vad.model.endswith("silero_vad.onnx"), True)
        self.assertGreater(seen["chunks"], 100)

    def test_an_unknown_count_lets_the_threshold_decide(self):
        samples, _, _, segments = _conversation()
        fake, seen = _fake_sherpa(segments, [])
        with _Home(), mock.patch.dict("sys.modules", {"sherpa_onnx": fake}):
            sherpa.diarize(samples)
        clustering = next(c for c in seen["configs"] if "num_clusters" in c)
        self.assertEqual(clustering["num_clusters"], -1)
        self.assertEqual(clustering["threshold"], sherpa.CLUSTER_THRESHOLD)

    def test_both_kernels_find_the_two_voices(self):
        samples, words, truth, segments = _conversation()
        duration = len(samples) / RATE
        with mock.patch.object(speakers, "VoiceModel", FakeVoiceModel):
            labels, found, took = transcribe.label_speakers(samples, words, duration, count=2)
            self.assertEqual(set(took), {"speech", "prints", "speakers"})
            self.assertEqual(bench.agreement(words, truth, labels)["words"], 1.0)
            with mock.patch.object(sherpa, "available", return_value=True), \
                    mock.patch.object(sherpa, "diarize", return_value=segments) as diarize:
                labels, found, _ = transcribe.label_speakers(samples, words, duration, count=2, diarizer="sherpa")
            diarize.assert_called_once()
            self.assertEqual(found.names, ["A", "B"])
            self.assertEqual(bench.agreement(words, truth, labels)["words"], 1.0)

    def test_sherpa_vad_feeds_the_window_kernel(self):
        samples, words, truth, _ = _conversation()
        speech = [(turn * 4.5, turn * 4.5 + 4.0) for turn in range(4)]
        with mock.patch.object(speakers, "VoiceModel", FakeVoiceModel), \
                mock.patch.object(sherpa, "available", return_value=True), \
                mock.patch.object(sherpa, "vad", return_value=speech) as vad:
            labels, _, _ = transcribe.label_speakers(samples, words, len(samples) / RATE, count=2, vad="sherpa")
        vad.assert_called_once()
        self.assertEqual(bench.agreement(words, truth, labels)["words"], 1.0)


@unittest.skipIf(np is None, "numpy is required")
class AgreementTests(unittest.TestCase):
    def setUp(self):
        self.words = [{"start": float(i), "end": i + 0.5, "word": f"w{i}"} for i in range(10)]

    def test_renamed_speakers_still_agree(self):
        first = [0, 0, 0, 1, 1, 1, 0, 0, 2, 2]
        second = [5, 5, 5, 3, 3, 3, 5, 5, 4, 4]
        result = bench.agreement(self.words, first, second)
        self.assertEqual(result["words"], 1.0)
        self.assertEqual(result["speech_time"], 1.0)
        self.assertEqual(result["change_agreement"], 1.0)

    def test_a_late_change_is_matched_within_tolerance_and_a_wrong_word_counts(self):
        first = [0, 0, 0, 0, 0, 1, 1, 1, 1, 1]
        second = [0, 0, 0, 0, 0, 0, 1, 1, 1, 1]  # changes one word (1 s) later
        result = bench.agreement(self.words, first, second)
        self.assertEqual(result["words"], 0.9)
        self.assertEqual(result["changes_matched"], 1)
        result = bench.agreement(self.words, first, second, tolerance=0.5)
        self.assertEqual(result["changes_matched"], 0)
        self.assertEqual(result["change_agreement"], 0.0)

    def test_one_speaker_against_two(self):
        first = [0] * 10
        second = [0] * 5 + [1] * 5
        self.assertEqual(bench.agreement(self.words, first, second)["words"], 0.5)
        self.assertEqual(bench.mapping(first, second), {0: 0})
        self.assertEqual(bench.agreement([], [], [])["words"], None)

    def test_many_speakers_map_greedily(self):
        first = list(range(10))
        second = [label + 20 for label in first]
        self.assertEqual(bench.agreement(self.words, first, second)["words"], 1.0)

    def test_disagreements_are_listed_longest_first(self):
        first = [0, 0, 0, 1, 1, 1, 1, 1, 1, 1]
        second = [0, 0, 1, 1, 1, 1, 1, 1, 0, 0]
        runs = bench.disagreements(self.words, first, second, ["A", "B"], ["A", "B"])
        self.assertEqual(len(runs), 2)
        self.assertGreaterEqual(runs[0]["end"] - runs[0]["start"], runs[1]["end"] - runs[1]["start"])
        self.assertEqual({run["windows"] for run in runs}, {"A", "B"})


@unittest.skipIf(np is None, "numpy is required")
class BenchCommandTests(unittest.TestCase):
    def _recording(self, folder: Path):
        samples, words, truth, segments = _conversation()
        path = folder / "talk.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes((samples * 32767).astype(np.int16).tobytes())
        made = folder / "talk.transcript.json"
        made.write_text(json.dumps({"model": "turbo", "words": words}), encoding="utf-8")
        return path, made, samples, segments

    def _run(self, argv, samples, segments):
        decoded = __import__("array").array("f", samples.tolist())
        out = io.StringIO()
        with mock.patch.object(speakers, "VoiceModel", FakeVoiceModel), \
                mock.patch.object(sherpa, "available", return_value=True), \
                mock.patch.object(sherpa, "version", return_value="2.0.3"), \
                mock.patch.object(sherpa, "diarize", return_value=segments), \
                mock.patch.object(audio, "has_audio_stream", return_value=True), \
                mock.patch.object(audio, "decode_samples", return_value=decoded), \
                mock.patch.object(audio, "transcribe_samples") as whisper, redirect_stdout(out):
            code = main(argv)
        return code, out.getvalue(), whisper

    def test_bench_speech_compares_both_kernels_and_writes_one_local_report(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            path, made, samples, segments = self._recording(folder)
            argv = ["bench-speech", str(path), "--speakers", "2", "--words", str(made), "--out", str(folder / "out")]
            code, printed, whisper = self._run(argv, samples, segments)
            self.assertEqual(code, 0, printed)
            whisper.assert_not_called()  # the words came from the transcript: nothing heard again
            report = json.loads((folder / "out" / "talk.speech-bench.json").read_text(encoding="utf-8"))
            self.assertEqual(report["agreement"]["words"], 1.0)
            for side in ("windows", "sherpa"):
                self.assertEqual(report[side]["speakers"], 2)
                self.assertEqual(report[side]["turns"], 4)
                self.assertGreaterEqual(report[side]["rtf"], 0)
            self.assertEqual(report["disagreements"], [])
            self.assertIn("Agreement: 100% of words", printed)
            self.assertNotIn("w00", printed)  # the terminal shows numbers, never the recording's words
            code, printed, _ = self._run(argv, samples, segments)
            self.assertEqual(code, 2)
            self.assertIn("already exists", printed)

    def test_bench_speech_without_sherpa_onnx_stops_before_hearing(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(sherpa, "available", return_value=False), \
                mock.patch.object(audio, "decode_samples") as decode:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["bench-speech", str(Path(folder) / "x.wav"), "--out", folder])
            self.assertEqual(code, 2)
            self.assertIn("pip install sherpa-onnx", out.getvalue())
            decode.assert_not_called()

    def test_transcribe_refuses_sherpa_it_cannot_run_before_hearing(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(sherpa, "available", return_value=False), \
                mock.patch.object(audio, "decode_samples") as decode:
            out = io.StringIO()
            with redirect_stdout(out):
                code = main(["transcribe", str(Path(folder) / "x.wav"), "--diarizer", "sherpa", "--out", folder])
            self.assertEqual(code, 2)
            decode.assert_not_called()

    def test_doctor_reports_the_optional_kernel_as_optional(self):
        row = next(r for r in doctor.checks(doctor.Config()) if r["check"] == "sherpa-onnx")
        self.assertFalse(row["required"])


if __name__ == "__main__":
    unittest.main()
