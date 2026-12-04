"""An optional second speech kernel: sherpa-onnx's diarization and voice activity detection, on this machine.

Opt-in only (`content-watch transcribe --diarizer sherpa`, `--vad sherpa`, and `content-watch bench-speech`). The
default kernel stays the 1.5 s window voice prints in read/speakers.py; nothing here runs unless asked for, and
nothing is uploaded. sherpa-onnx is an optional package (`pip install sherpa-onnx`, Apache-2.0); without it every
call here says so and the default kernel is untouched.

Three models, fetched once into the state folder and checked against digests read on 4 December 2026:
  - pyannote segmentation 3.0 (finds where each voice speaks, overlaps included; MIT, 5.9 MB inside a 7 MB archive),
  - WeSpeaker ResNet34-LM (voice prints, the same network the default kernel uses, in sherpa-onnx's packaging),
  - Silero VAD (where anyone is speaking at all; MIT, 0.6 MB).
"""

from __future__ import annotations

import hashlib
import tarfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..config import state_dir

SAMPLE_RATE = 16_000
_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"


@dataclass(frozen=True)
class Model:
    name: str  # the file kept in the state folder
    url: str
    sha256: str  # of what is downloaded
    member: str | None = None  # the file to take out of a .tar.bz2
    member_sha256: str | None = None


SEGMENTATION = Model(
    "pyannote-segmentation-3-0.onnx",
    f"{_RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
    member="sherpa-onnx-pyannote-segmentation-3-0/model.onnx",
    member_sha256="220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
)
EMBEDDING = Model(
    "wespeaker_en_voxceleb_resnet34_LM.onnx",
    f"{_RELEASES}/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx",
    "e9848563da86f263117134dfd7ad63c92355b37de492b55e325400c9d9c39012",
)
VAD = Model(
    "silero_vad.onnx",
    f"{_RELEASES}/asr-models/silero_vad.onnx",
    "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
)

# sherpa-onnx's own defaults for its pyannote example: a cluster threshold of 0.5 when the count is unknown,
# a 0.3 s shortest speech and a 0.5 s shortest gap.
CLUSTER_THRESHOLD = 0.5
MIN_ON = 0.3
MIN_OFF = 0.5


def available() -> bool:
    try:
        import sherpa_onnx  # type: ignore  # noqa: F401
    except Exception:  # noqa: BLE001 - any import failure means the backend is not installed
        return False
    return True


def missing_reason() -> str:
    return "sherpa-onnx is not installed in this Python: pip install sherpa-onnx (optional; the default kernel needs nothing)"


def version() -> str | None:
    try:
        import sherpa_onnx  # type: ignore

        return getattr(sherpa_onnx, "__version__", None)
    except Exception:  # noqa: BLE001
        return None


def models_dir() -> Path:
    return state_dir() / "models" / "sherpa"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def ensure(model: Model, *, opener=urllib.request.urlopen, timeout: float = 300) -> Path:
    """One model on this machine, fetched once and checked against its digest; a failure leaves no partial file."""
    target = models_dir() / model.name
    want = model.member_sha256 or model.sha256
    if target.is_file() and _sha256(target) == want:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    download = target.with_name(target.name + ".download")
    partial = target.with_name(target.name + ".part")
    try:
        with opener(model.url, timeout=timeout) as response, download.open("wb") as handle:
            while block := response.read(1 << 20):
                handle.write(block)
        if _sha256(download) != model.sha256:
            raise RuntimeError("the download does not match its known digest")
        if model.member:
            with tarfile.open(download, "r:bz2") as archive:
                member = archive.getmember(model.member)
                if not member.isfile():
                    raise RuntimeError(f"{model.member} is not a file in the archive")
                source = archive.extractfile(member)
                with partial.open("wb") as handle:
                    while block := source.read(1 << 20):
                        handle.write(block)
            if _sha256(partial) != model.member_sha256:
                raise RuntimeError("the model inside the archive does not match its known digest")
        else:
            download.replace(partial)
        partial.replace(target)
    except Exception as exc:  # noqa: BLE001 - every failure leaves nothing half-written and says why
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"could not fetch the sherpa-onnx model {model.name} from {model.url}: {exc}") from exc
    finally:
        download.unlink(missing_ok=True)
    return target


def _module():
    if not available():
        raise RuntimeError(missing_reason())
    import sherpa_onnx  # type: ignore

    return sherpa_onnx


def diarize(samples, *, count: int | None = None, threads: int = 1,
            threshold: float = CLUSTER_THRESHOLD) -> list[tuple[float, float, int]]:
    """Who spoke when, as (start, end, speaker index) sorted by start. `count` fixes the number of speakers;
    without it the clustering threshold decides."""
    import numpy as np

    so = _module()
    config = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(ensure(SEGMENTATION))),
            num_threads=threads),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(ensure(EMBEDDING)), num_threads=threads),
        clustering=so.FastClusteringConfig(num_clusters=count if count else -1, threshold=threshold),
        min_duration_on=MIN_ON, min_duration_off=MIN_OFF,
    )
    if not config.validate():
        raise RuntimeError("sherpa-onnx refused the diarization configuration")
    engine = so.OfflineSpeakerDiarization(config)
    if engine.sample_rate != SAMPLE_RATE:
        raise RuntimeError(f"sherpa-onnx diarization wants {engine.sample_rate} Hz audio, not {SAMPLE_RATE}")
    result = engine.process(np.ascontiguousarray(samples, dtype=np.float32)).sort_by_start_time()
    return [(round(float(row.start), 2), round(float(row.end), 2), int(row.speaker)) for row in result]


def vad(samples, *, threads: int = 1, threshold: float = 0.5, min_silence: float = 0.25,
        min_speech: float = 0.25) -> list[tuple[float, float]]:
    """Where anyone is speaking, as (start, end) in seconds, by Silero VAD."""
    import numpy as np

    so = _module()
    config = so.VadModelConfig()
    config.silero_vad.model = str(ensure(VAD))
    config.silero_vad.threshold = threshold
    config.silero_vad.min_silence_duration = min_silence
    config.silero_vad.min_speech_duration = min_speech
    config.sample_rate = SAMPLE_RATE
    config.num_threads = threads
    window = config.silero_vad.window_size
    detector = so.VoiceActivityDetector(config, buffer_size_in_seconds=60)
    samples = np.ascontiguousarray(samples, dtype=np.float32)
    spans: list[tuple[float, float]] = []

    def drain():
        while not detector.empty():
            segment = detector.front
            start = segment.start / SAMPLE_RATE
            spans.append((round(start, 2), round(start + len(segment.samples) / SAMPLE_RATE, 2)))
            detector.pop()

    for first in range(0, len(samples), window):
        detector.accept_waveform(samples[first:first + window])
        drain()
    detector.flush()
    drain()
    return spans
