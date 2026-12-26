# Third-party notices

Content Watcher's own code is under the MIT licence in [`LICENSE`](LICENSE). Some files hold code derived from
another project under a different licence. This page names each of them, where it came from and which licence
covers it. The full text of that licence is in this repository, and in every built package, at
[`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt).

## HyperFrames (Apache License, Version 2.0)

HyperFrames is HeyGen's open video tool: <https://github.com/heygen-com/hyperframes>. Copyright 2026 HeyGen, Inc.
The files below were ported by hand from TypeScript to Python from commit
`199c12c743425dcdbef7feecef6284c3b3998b9e`. Each one carries the Apache-2.0 notice at its top, names the file it
came from and says what was changed. HyperFrames has no `NOTICE` file at that commit, so there is none to pass on.
No HyperFrames program is installed or run, and nothing is sent to HeyGen.

| File here | Ported from, in HyperFrames | What changed |
|---|---|---|
| `content_watcher/read/cutfinder.py` | `packages/cli/src/measure/cuts.ts` | Rewritten in Python on numpy. The frame reader, the cap on frames held, the memory budget and the timing of frames by the file's timestamps are new here. |
| `content_watcher/read/setups.py` | `packages/cli/src/measure/continues.ts` | Rewritten in Python on numpy. |
| `content_watcher/read/events.py` | `packages/cli/src/measure/events.ts` and the map part of `packages/cli/src/commands/measure/events.ts` | Rewritten in Python on numpy. A long film is read a stretch at a time, frames are numbered and timed by the file's timestamps, and a cut the cut finder confirmed is kept inside a run of movement. |
| `content_watcher/read/look.py` | `packages/cli/src/measure/look.ts` and `packages/cli/src/measure/energy.ts` | Rewritten in Python on numpy. Both measures are taken once over the whole film and shared out among its shots. |
| `content_watcher/read/rhythm.py` | the `onsets` function of `packages/core/src/audioAnalysis.ts` and the beat tracker of `packages/core/src/audioRhythm.ts` | Rewritten in Python on numpy. The sound is decoded by ffmpeg to one channel first. Downbeats and meter are not ported. |
| `content_watcher/read/match.py` | `packages/cli/src/measure/diff.ts` | Rewritten in Python on numpy. Only two video files are compared: project folders, segment files, the generated-clip ledger, re-shot people, drawn elements and hidden layers are not ported. Frames are paired by whole-number timestamps, an unevenly spaced reference is read at a steady rate, the comparison can be made at a smaller width, the worst moments are written as PNG pictures with no contact sheet, and the whole film's grade and motion are reported beside the score. |
| `tests/test_cw_cuts.py` (its first four classes) | `packages/cli/src/measure/cuts.test.ts` and `packages/cli/src/measure/continues.test.ts` | The test cases rewritten in Python. |
| `tests/test_cw_measures.py` (the event-map clip) | `packages/cli/src/measure/events.test.ts` | The test clip's recipe rewritten in Python. |

Every other file in this repository is original work under the MIT licence.
