"""content-watch transcribe: a recording of people talking (an appointment, a meeting, a call) as a transcript
with who said what, made on this machine. Nothing is uploaded, filed or reported.

Whisper hears the words; the speaker model (read/speakers.py) tells the voices apart and names any voice enrolled
with `content-watch voice add`. Speakers it cannot name are lettered A, B, C in the order they first speak, and
`--relabel` renames them afterwards without hearing the recording again.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .read import audio, speakers

# Measured 4 December 2026 on 120 s of a hand-checked recording, Linux ARM64, 12 threads: turbo batched at beam 1
# ran 1.9x real time with a 29% word error rate, the small model batched 1.9x with 30%, turbo one stretch at a
# time 1.1x with 30%. Turbo costs nothing extra batched, so a conversation gets it.
DEFAULT_MODEL = "turbo"
DEFAULT_BEAM = audio.BEAM_SIZE
DEFAULT_BATCHED = audio.BATCHED

# The speech kernel: who spoke when, and where speech is. "windows" and "words" are the kernel measured on the
# 4 December 2026 appointment; "sherpa" is the optional sherpa-onnx backend (read/sherpa.py), opt-in until
# `content-watch bench-speech` on Krish's own recordings says it earns the default.
DIARIZERS = ("windows", "sherpa")
VADS = ("words", "sherpa")
DEFAULT_DIARIZER = "windows"
DEFAULT_VAD = "words"


def check_kernel(diarizer: str, vad: str) -> None:
    """Refuse an unknown kernel, and a sherpa one this Python cannot run, before any audio is heard."""
    from .read import sherpa

    if diarizer not in DIARIZERS:
        raise ValueError(f"unknown diarizer {diarizer!r} (choose {', '.join(DIARIZERS)})")
    if vad not in VADS:
        raise ValueError(f"unknown vad {vad!r} (choose {', '.join(VADS)})")
    if "sherpa" in (diarizer, vad) and not sherpa.available():
        raise ValueError(sherpa.missing_reason())


def label_speakers(samples, words: list[dict], duration: float, *, count: int | None = None,
                   voices: dict | None = None, diarizer: str = DEFAULT_DIARIZER, vad: str = DEFAULT_VAD,
                   voice_model=None, clock=time.monotonic) -> tuple[list[int], "speakers.Speakers", dict]:
    """The speaker of each word, by the chosen kernel. Returns (labels, speakers, seconds each step took).

    windows: voice prints over every 1.5 s window of speech, grouped by k-means (read/speakers.py).
    sherpa: sherpa-onnx's pyannote segmentation and clustering find who spoke when; each word takes the speaker
    its time overlaps, and the window prints are used only to name enrolled voices.
    vad words: speech is where Whisper heard words. vad sherpa: speech is where Silero VAD hears it.
    """
    from .read import sherpa

    check_kernel(diarizer, vad)
    took: dict[str, float] = {}
    began = clock()
    if vad == "sherpa":
        spans = speakers.speech_windows_from_spans(sherpa.vad(samples, threads=audio.threads()), duration)
    else:
        spans = speakers.speech_windows(words, duration)
    took["speech"] = clock() - began
    need_prints = diarizer == "windows" or bool(voices)
    began = clock()
    if need_prints:
        model = voice_model or speakers.VoiceModel(threads=audio.threads())
        prints = speakers.window_prints(model, samples, spans)
    else:
        import numpy as np

        prints = np.zeros((0, 256), dtype=np.float32)
    took["prints"] = clock() - began
    began = clock()
    if diarizer == "sherpa":
        segments = sherpa.diarize(samples, count=count, threads=audio.threads())
        raw = speakers.label_words_by_segments(words, segments)
        labels, found = speakers.name_segment_speakers(raw, spans, prints, words, voices)
    else:
        found = speakers.find_speakers(prints, count=count, voices=voices)
        labels = speakers.label_words(words, spans, prints, found)
    took["speakers"] = clock() - began
    return labels, found, {step: round(seconds, 2) for step, seconds in took.items()}


@dataclass
class Transcript:
    markdown: Path
    data_path: Path
    data: dict


def _clock(seconds: float) -> str:
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60:02d}:{rest % 60:02d}"


def render(data: dict, names: dict[str, str] | None = None) -> str:
    """The transcript as Markdown. `names` maps a speaker label (A, B or an enrolled name) to the name to print."""
    names = names or {}

    def who(label: str) -> str:
        return names.get(label, label if label in data.get("enrolled", []) else f"Speaker {label}")

    lines = [f"# Transcript: {data['source']}", ""]
    lines.append(f"Recording: `{data['source']}`, {_clock(data['duration'])} long. Transcribed {data['made']} on this "
                 f"machine with Whisper {data['model']} and "
                 f"{'sherpa-onnx diarization' if data.get('diarizer') == 'sherpa' else 'local voice prints'}; "
                 "nothing was uploaded.")
    lines.append(f"Took {_clock(data['took_seconds'])} ({data['realtime']}x real time).")
    lines += ["", "| Speaker | Talk time | Share | Voice pitch | How named |", "|---|---|---|---|---|"]
    for row in data["speakers"]:
        pitch = f"about {row['pitch_hz']} Hz" if row.get("pitch_hz") else "unknown"
        how = "enrolled voice" if row["enrolled"] else ("--relabel" if row["label"] in names else "unnamed")
        lines.append(f"| {who(row['label'])} | {_clock(row['seconds'])} | {row['share']}% | {pitch} | {how} |")
    lines += ["", "Voice pitch helps put a name to a letter: lower voices sit around 85 to 155 Hz, higher ones around "
              "165 to 255 Hz.",
              "Speakers are told apart by voice alone: check short lines, and any line the context makes doubtful.", "",
              "---", ""]
    for turn in data["turns"]:
        lines += [f"**[{_clock(turn['start'])}] {who(turn['speaker'])}:** {turn['text']}", ""]
    return "\n".join(lines).rstrip() + "\n"


def relabel(data_path: Path, names: dict[str, str]) -> Transcript:
    """Rename speakers in a transcript already made: rewrites the Markdown from the saved JSON, hears nothing."""
    data = json.loads(data_path.read_text(encoding="utf-8"))
    known = {row["label"] for row in data["speakers"]}
    unknown = sorted(set(names) - known)
    if unknown:
        raise ValueError(f"no speaker labelled {', '.join(unknown)} in this transcript (it has {', '.join(sorted(known))})")
    data["names"] = {**data.get("names", {}), **names}
    data_path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    markdown = data_path.with_name(data_path.name.replace(".transcript.json", ".transcript.md"))
    markdown.write_text(render(data, data["names"]), encoding="utf-8")
    return Transcript(markdown, data_path, data)


def transcribe(path: Path, out: Path, *, count: int | None = None, voices: list[str] | None = None,
               use_voices: bool = True, names: dict[str, str] | None = None, model: str = DEFAULT_MODEL,
               language: str | None = None, beam_size: int = DEFAULT_BEAM, batched: bool = DEFAULT_BATCHED,
               diarizer: str = DEFAULT_DIARIZER, vad: str = DEFAULT_VAD, say=print) -> Transcript:
    """Transcribe one recording with speakers. Writes <stem>.transcript.md and .transcript.json into `out`;
    an existing transcript is never overwritten. `diarizer` and `vad` choose the speech kernel (see
    label_speakers); the defaults are the 1.5 s window voice prints over Whisper's words."""
    import numpy as np

    check_kernel(diarizer, vad)

    out.mkdir(parents=True, exist_ok=True)
    markdown, data_path = out / f"{path.stem}.transcript.md", out / f"{path.stem}.transcript.json"
    for target in (markdown, data_path):
        if target.exists():
            raise FileExistsError(f"{target} already exists (use --relabel to rename its speakers)")
    if not audio.has_audio_stream(path):
        raise ValueError(f"{path} has no audio stream")
    began = time.monotonic()
    samples = np.frombuffer(audio.decode_samples(path).tobytes(), dtype=np.float32)
    duration = len(samples) / audio.SAMPLE_RATE
    say(f"Hearing {_clock(duration)} of audio with Whisper {model} on {audio.threads()} threads...")
    heard = audio.transcribe_samples(samples, model_size=model, language=language, beam_size=beam_size,
                                     batched=batched)
    if heard.heard != "words":
        raise RuntimeError(f"Whisper heard no words ({heard.heard_class})")
    words = heard.words
    say(f"  {len(words)} words in {_clock(time.monotonic() - began)}. Telling the voices apart...")
    enrolled = speakers.load_voices(voices) if use_voices else {}
    labels, found, _ = label_speakers(samples, words, duration, count=count, voices=enrolled, diarizer=diarizer,
                                      vad=vad)
    spoken = speakers.turns(words, labels, found.names)
    took = time.monotonic() - began
    rows = []
    talk = sum(turn["end"] - turn["start"] for turn in spoken) or 1.0
    for index, label in enumerate(found.names):
        own = [(turn["start"], turn["end"]) for turn in spoken if turn["speaker"] == label]
        seconds = sum(b - a for a, b in own)
        if not own:
            continue
        rows.append({"label": label, "enrolled": found.enrolled[index], "seconds": round(seconds, 1),
                     "share": round(100 * seconds / talk), "pitch_hz": speakers.pitch_hz(samples, own)})
    data = {
        "source": path.name, "duration": round(duration, 2), "made": date.today().isoformat(),
        "model": model, "beam_size": beam_size, "batched": batched, "language": heard.language,
        "speaker_model": speakers.MODEL_NAME, "diarizer": diarizer, "vad": vad, "took_seconds": round(took, 1),
        "realtime": round(duration / max(took, 1e-9), 1), "enrolled": [row["label"] for row in rows if row["enrolled"]],
        "names": names or {}, "speakers": rows, "turns": spoken, "words": words,
    }
    data_path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    markdown.write_text(render(data, data["names"]), encoding="utf-8")
    return Transcript(markdown, data_path, data)


def enroll(name: str, path: Path, *, parts: list[tuple[float, float]] | None = None,
           model: str = DEFAULT_MODEL) -> tuple[Path, float]:
    """Save a voice print for `name` from parts of a recording where only they speak (seconds; default the whole
    file). Short parts are fine: a person who speaks in two-second bursts between other voices can still be
    enrolled from three or four of them. Needs at least 4 windows of clear speech in all."""
    import numpy as np

    speakers.check_name(name)
    samples = np.frombuffer(audio.decode_samples(path).tobytes(), dtype=np.float32)
    parts = parts or [(0.0, len(samples) / audio.SAMPLE_RATE)]
    voice_model = speakers.VoiceModel(threads=audio.threads())
    prints, speech = [], 0.0
    for start, end in parts:
        if end <= start:
            raise ValueError(f"a part must end after it starts, not {start}-{end}")
        piece = samples[int(start * audio.SAMPLE_RATE): int(end * audio.SAMPLE_RATE)]
        heard = audio.transcribe_samples(piece, model_size=model, beam_size=1, batched=False)
        words = heard.words if heard.heard == "words" else []
        spans = speakers.speech_windows(words, len(piece) / audio.SAMPLE_RATE)
        if spans:
            prints.append(speakers.window_prints(voice_model, piece, spans))
        speech += sum(word["end"] - word["start"] for word in words)
    every = np.concatenate(prints) if prints else np.zeros((0, 256), dtype=np.float32)
    if len(every) < 4:
        raise ValueError("too little clear speech to learn a voice from: give about 4 seconds or more of only them "
                         "talking, in one part or several")
    saved = speakers.save_voice(name, every.mean(axis=0), source=path.name,
                                span=(parts[0][0], parts[-1][1]), seconds=speech)
    return saved, speech
