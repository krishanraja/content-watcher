Status: The private local speech kernel has an optional second backend and a bench to choose between them (V10 groundwork).

- **sherpa-onnx backend, opt-in.** `content-watch transcribe --diarizer sherpa` uses pyannote segmentation 3.0 and sherpa-onnx's clustering for who spoke when; `--vad sherpa` uses Silero VAD to find speech instead of Whisper's word timings. sherpa-onnx is an optional package (`pip install sherpa-onnx`, or the new `speech` extra); without it the default kernel is unchanged and asking for sherpa stops before any audio is heard. Its three models are fetched once from sherpa-onnx's GitHub releases and checked against pinned digests. Enrolled voices are still named.
- **`content-watch bench-speech <file> --speakers N`.** Runs the default 1.5 s window kernel and the sherpa kernel on the same words (heard once, or taken from a `.transcript.json` with `--words`) and reports speakers, turns, seconds, real-time factor, and agreement by words, speech time and speaker changes within 1 s. Writes `<name>.speech-bench.json` locally with the longest disagreements to listen to; nothing is filed, reported or uploaded.
- **Verified:** 20 new tests with synthetic audio and the sherpa models mocked (241 in the suite, all passing); one end-to-end run with the real sherpa-onnx 2.0.3 models on synthetic voices in a cloud container. No real recording has been benched, so nothing yet says which kernel is better.

Next: on Lorimer in WSL, `pip install sherpa-onnx` in the content-watcher venv and run `content-watch bench-speech` on the 4 December appointment with `--words` from its transcript, then put the numbers to Krish to keep one kernel.

North Star check (2026-12-04): holds.
