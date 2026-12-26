# Content Watcher

Anything Krish points at, a link to a post or a file he drops, becomes a full text reading on his own machine, with no
model watching it, and a card that asks why they like it. The number this repository is judged on is the share of links
Krish pastes that get there within 15 minutes with no manual step: the target is in [`docs/NORTH_STAR.md`](docs/NORTH_STAR.md),
the latest reading and the gap in [`NOW.md`](NOW.md). Work that makes a pasted link arrive faster or fail less comes first.

Its readings feed the content engine, which is a makeyourmindup product, not a Mindmake one. This
repository, `krishanraja/content-watcher` (renamed from `video-compression` on 2026-10-24), holds two things: Content
Watcher (package `content_watcher`, command `content-watch`) and the Video Compression Engine below (package
`video_compression`, command `video-compress`). His own recordings need both.

In Krish's AI second brain this is an engine, not a brain structure or a consultant: the eyes and ears. It serves the
job of using what is around him better, turning what inspires him on his phone into a style vocabulary the rest of the
brain can use ("Role in the brain" below has the detail).

## Content Watcher in one minute

```sh
pip install -e ".[watch]"          # faster-whisper, OpenCV, yt-dlp, gallery-dl, Instaloader and the YouTube helpers (see pyproject.toml)
content-watch doctor                # what this machine can and cannot do, naming each missing piece
content-watch read path/to/video.mp4 --out readings      # read.json + read.md, measured locally
content-watch fetch "https://www.tiktok.com/@a/video/1" --out fetched
content-watch timeline path/to/recording.mp4 --profile ux   # stills with what was said and shown at each; local only
content-watch cuts path/to/video.mp4                         # every cut by frame, flashes and fast moves apart, returning camera setups
content-watch events path/to/video.mp4                       # what appears, flashes and holds where, with the sound's hits and beat
content-watch audio path/to/video.mp4                        # the audio track as its own file, ffmpeg only, no AI (--format wav --speech for Whisper)
content-watch transcribe path/to/recording.m4a --speakers 3   # a conversation with who said what; local only
content-watch voice add Krish path/to/recording.m4a --part 22:44-22:47   # enrol a voice once; transcripts name it after
content-watch watch --once          # claim pasted links, fetch, file, read, report; then read new drops
```

- Making a part better, or judging how good it is: read [the quality manual](docs/QUALITY_MANUAL.md) first.
- What a reading holds: [`docs/READ_FORMAT.md`](docs/READ_FORMAT.md).
- Every video reading carries a timeline of stills; a narrated feedback recording gets one on its own with the `ux-feedback` skill (`.agents/skills/ux-feedback/SKILL.md`), which never reaches taste-engine.
- How the worker and the home computers reach the system: [`docs/WATCH_API.md`](docs/WATCH_API.md).
- The build brief and the decisions only Krish makes: [`docs/BRIEF.md`](docs/BRIEF.md), [`docs/DECISIONS.md`](docs/DECISIONS.md).
- Every way the watcher tries to get a post, per platform: [`docs/FALLBACKS.md`](docs/FALLBACKS.md); the research behind it, dated 24 October 2026: [`docs/FETCH_METHODS.md`](docs/FETCH_METHODS.md);
  the optional free downloader on a home computer: [`scripts/cobalt/README.md`](scripts/cobalt/README.md); the browser that was evaluated and not adopted: [`docs/CAMOUFOX.md`](docs/CAMOUFOX.md).
- The state of the video compression engine alone: [`docs/STATE.md`](docs/STATE.md). The recorded responses the tests use: [`tests/fixtures/README.md`](tests/fixtures/README.md).
- Install on a Windows home computer (checks first, installs nothing if a piece is missing):
  `powershell -ExecutionPolicy Bypass -File scripts\install-content-watch.ps1 -ProductionInspo "<synced path>" -ContentInspo "<synced path>" -CheckOnly`,
  then without `-CheckOnly`. The two paths are the synced Drive folders Ventures > Inspiration > Production Inspo and
  Content Inspo; the installer needs both and reuses them from an earlier install.

Fetched media is filed into Drive > Ventures > Inspiration: Production Inspo or Content Inspo.

Settings live in `%LOCALAPPDATA%\content-watcher\config.json` (`content-watch config --help`); keys are read from
Windows Credential Manager (`Mindmake/engine-operator-token`, `Mindmake/apify-token`) and never printed. The log there
carries counts and class names only. The `Mindmake/` key names and the scheduled task's name, `Mindmake Content Watcher`,
stay as they are: both home computers find them by name (`NOW.md`, 2026-10-28).

## Transcribing a conversation

A recording of people talking (an interview, a meeting, a call) becomes `<name>.transcript.md` and
`<name>.transcript.json`, with each line under the person who said it. Whisper hears the words; a 26 MB speaker
model (WeSpeaker ResNet34, ONNX, fetched once into the settings folder and checked against its digest) tells the
voices apart. Nothing is uploaded, filed or reported, and no language model is involved.

```sh
content-watch transcribe recording.m4a --speakers 3 --language en --out transcripts
content-watch transcribe --relabel transcripts/recording.transcript.json --name A=Alex --name B=Sam
content-watch voice add Krish recording.m4a --part 22:44-22:47 --part 22:48-22:50   # once; named from then on
content-watch voice list
```

- Speakers it cannot name are lettered A, B, C in the order they first speak. The table at the top gives each one's
  talk time and voice pitch, which is usually enough to put a name to a letter; `--relabel` then renames them from
  the saved JSON without hearing the recording again.
- An enrolled voice is named in every later transcript it speaks in, and left out of one it does not. A few
  seconds of only that person is enough, in one part or several short ones (`--part` is repeatable).
- `--speakers` is worth giving when known: without it the count is worked out from how cleanly the voices separate.
- Check short lines. Voices are told apart by sound alone, and a one-word reply between two other voices is the
  likeliest to land on the wrong person.

**How long it takes.** Measured on 4 December 2026 on 120 s of a 24 minute conversation, against a hand-checked
transcript (Krish's Snapdragon X Elite laptop, 12 cores, Linux ARM64 in WSL):

| Whisper setting | Speed | Word error |
|---|---|---|
| turbo, beam 1, batched (the `transcribe` default) | 1.9x real time | 29% |
| small, beam 1, batched (the `read` default) | 1.9x real time | 30% |
| turbo, beam 1, one stretch at a time | 1.1x real time | 30% |
| small, beam 5, one stretch at a time (the `read` default before this change) | 0.7x real time | 41% |
| turbo, beam 5, one stretch at a time (what the session that prompted this used) | 0.5x real time | 33% |

The whole 24 minute recording, end to end in WSL with one voice enrolled, took 7 min 24 s (3.2x real time;
hearing 5 min 28 s, the rest telling voices apart), against more than 30 minutes by hand-assembled scripts the same
day. 88% of its words sat under the same speaker as the hand-checked transcript, and the enrolled voice was named on
all four of the lines that were his. The misses are short replies inside another person's turn ("Why not?",
"Sorry?"), which a 1.5 s voice window cannot separate. (The word error rate counts every word that differs from a
cleaned-up transcript, so it reads high; the order is what matters.)

**On an ARM64 Windows computer, run it in WSL.** CTranslate2, Whisper's engine, publishes no Windows ARM64 build, so
on Krish's Snapdragon laptop Windows Python is x64 under emulation and Whisper runs several times slower than the
same CPU does natively in Linux (`content-watch doctor` shows `native cpu: no`, and `transcribe` says so before it
starts). In WSL Ubuntu, where CTranslate2 has a native ARM64 build:

```sh
python3 -m venv ~/.local/share/content-watcher-venv
~/.local/share/content-watcher-venv/bin/pip install -e "$(wslpath '<your clone, as a Windows path>')[watch]"
~/.local/share/content-watcher-venv/bin/content-watch transcribe "$(wslpath '<the recording>')" --speakers 3 --out transcripts
```

Set `HF_HUB_CACHE` to the Windows model cache (`.cache/huggingface/hub` in the Windows home, under `/mnt/c`) to reuse the models Windows already fetched (loading
across `/mnt/c` adds about 30 s), or leave it unset to fetch them once into WSL.

### The second speech kernel: sherpa-onnx, opt-in, and the bench that decides

Who spoke when is worked out by one of two kernels. The default is the one above: a voice print for every 1.5 s
window of speech, grouped by k-means. The second is [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)
(Apache-2.0): pyannote segmentation 3.0 finds where each voice speaks, overlaps and short replies included, and
the same WeSpeaker network clusters them. It is optional and never required: nothing changes unless it is asked for.

```sh
pip install sherpa-onnx              # or: pip install -e ".[watch,speech]"
content-watch bench-speech recording.m4a --speakers 3 --out transcripts
content-watch bench-speech recording.m4a --speakers 3 --words transcripts/recording.transcript.json
content-watch transcribe recording.m4a --speakers 3 --diarizer sherpa      # once the bench says it earns it
content-watch transcribe recording.m4a --speakers 3 --vad sherpa          # Silero VAD finds the speech instead of Whisper's words
```

- `bench-speech` hears the recording once (or takes the words from a `.transcript.json` already made, so nothing
  is heard again), runs both kernels on the same words and prints, for each, the speakers and turns it found, the
  seconds it took and its real-time factor (seconds taken per second of audio: under 1 is faster than real time).
  Then how far they agree: the share of words and of speech time under the same speaker once the letters are
  matched up, and how many speaker changes land within 1 s of each other.
- It writes `<name>.speech-bench.json` beside the transcripts, with the longest stretches where the two disagree
  (time, words, and who each kernel put them under) to listen to. The terminal shows numbers only. Nothing is
  filed, reported or uploaded, an existing report is never overwritten, and no enrolled voice is used, so the
  comparison is of the kernels alone.
- With `--diarizer sherpa`, an enrolled voice is still named: each sherpa speaker is matched to the enrolled voice
  its windows sound most like, at the same 0.45 bar over 3 windows.
- Three models are fetched once into `<settings>/models/sherpa/` from sherpa-onnx's GitHub releases and checked
  against digests read on 4 December 2026: pyannote segmentation 3.0 (MIT, 5.9 MB inside a 7 MB archive), WeSpeaker
  ResNet34-LM in sherpa-onnx's packaging (26 MB) and Silero VAD (MIT, 0.6 MB). `content-watch doctor` shows
  whether sherpa-onnx is installed.
- Agreement is not accuracy: where the two differ, listen to the stretches in the report, or score both against a
  hand-checked transcript. It has run end to end in a cloud container on synthetic voices only; no real recording
  has been benched yet, so nothing here says which kernel is better.

## Taking a video apart

From 26 December 2026 the watcher measures what rebuilding a video in the same shape needs, all on the machine and
with no model looking at a frame. The methods are HyperFrames' (HeyGen's open tool, Apache-2.0), ported to Python
from commit `199c12c`; each ported file names its source and keeps the licence notice. Those six files stay
under Apache-2.0 while the rest of this repository is MIT: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) lists
them, and the licence's full text is at [`LICENSES/Apache-2.0.txt`](LICENSES/Apache-2.0.txt) and inside every built
package. Nothing is sent to HeyGen or
anywhere else, and no HyperFrames program is installed or run.

- `content-watch timeline <file>` writes the stills as before, and now also keeps every word's timing, every face
  sample, where each on-screen word sits and how big it is, the cuts by frame, each shot's camera setup, colour grade
  and motion energy, and an event map with the sound's onsets and beats. `--lean` leaves these out and finds its cuts with the scene
  score, as the command did before. The fields are in
  [`docs/READ_FORMAT.md`](docs/READ_FORMAT.md), "The standalone timeline's extra measures".
- `content-watch cuts <file>` prints the cuts, the sudden changes that are not cuts, and the shots, each naming the
  earlier shot whose camera setup it returns to. `--compare` adds the cuts ffmpeg's scene score finds.
- `content-watch events <file>` prints the event map of a video, or of the part between `--start` and `--end`.
  `--out <folder>` writes it with a picture of each event's frame before and frame after.
- `content-watch bench-cuts` draws twelve test clips with known cuts and runs both cut finders on them.
  `--clip <file> --cuts 1.2,3.45` scores a clip of your own against the cuts you marked.

- `content-watch rebuild <file>` writes a shot-by-shot rebuild sheet: see "Rebuilding, clipping and matching" below.
- `content-watch clips <file>` proposes the strongest stretches of a long recording as clips.
- `content-watch match <reference> <yours>` scores one video against another, frame by frame.

All seven are local only: nothing is filed, reported or uploaded, and nothing already written is overwritten.

### Rebuilding, clipping and matching

These three commands turn the measures above into things another engine can use. None of them adds a model: the
rebuild sheet and the clips arrange what `content-watch timeline` measured, and the match is ffmpeg's SSIM measure.
Every field is in [`docs/READ_FORMAT.md`](docs/READ_FORMAT.md), under "The rebuild sheet", "Proposed clips" and "The
match report".

**A rebuild sheet.** `content-watch rebuild reel.mp4` reads the video as `timeline` does and writes `rebuild.json` and
`rebuild.md` beside `timeline.json`, in a new folder under `rebuilds/`. The sheet is the skeleton of the video, one
entry a shot: when it runs, which camera setup it is and which earlier shot it returns to, where each line of
on-screen text sits and for how long, what was said, how fast it moves and talks, its colour grade, and the sound
hits in it, with whether the cut lands on one. content-engine's video engine is the reader it is written for.

```
content-watch rebuild reel.mp4                      # reads the video, then writes the sheet
content-watch rebuild timelines/reel_ab12/timeline.json   # a timeline already made: nothing is read again
```

**Proposed clips.** `content-watch clips talk.mp4` writes `clips.json` and `clips.md`: up to five stretches of a long
recording, each a run of whole sentences between 15 and 60 seconds, with its start, its end, its first sentence as a
label and a score. The score is built only from counts made in the stretch (words while speaking, screen events,
strong sound hits, movement), each set against the same count over the whole recording, so 0.5 is the recording's own
average. Screen events and sound hits are counted over the stretch and half of the pause on either side of it, and one
event more or fewer than the average counts as the average, so a stretch is not called busy only because of where it
was cut. The score says a stretch is busier than the rest. It does not say the stretch is good. When nothing was heard, or
nothing stands above the average, the list is empty and a sentence says why: nothing is ever made up to fill it.
`--min-seconds`, `--max-seconds` and `--count` change the limits. A recording over 20 minutes is scored on speech and
movement alone unless `--map-all` is given, and reading one can need `--budget 3600` for the time it takes.

**A match score.** `content-watch match original.mp4 rebuild.mp4` compares the second video with the first, frame by
frame, and writes `match.json`, `match.md`, every frame's score and pictures of the worst moments into a new folder
under `matches/`. It reports the mean SSIM, the 5th percentile, and the 5th percentile of each frame's worst cell on a
4x4 grid, because a missing caption drags one cell down while the whole picture still scores high. It also lists the
cuts one video has and the other lacks, both lengths, parts of the picture left empty, and how far apart the two
sounds sit. It exits 0 for a match, 1 for no match and 2 when it could not run. `--offset 0.5` lines up a second
video that starts half a second late, picture and sound together, so the sound is then judged against where the
offset puts it; `--start` and `--end` compare a part, and `--width 480` makes a long
comparison quicker. The marks are HyperFrames' own and are provisional: they have been tried on drawn clips only.

None of the three has been run on a real video yet. Each was proved on clips ffmpeg drew and on timelines written by
hand, in `tests/test_cw_rebuild.py` and `tests/test_cw_match.py`.

### Which cut finder readings use, and the table that decided it

Readings used ffmpeg's scene score at 0.3 until 26 December 2026. The rule for changing was written down before the
table was made: the frame-difference finder becomes the default only if it finds more true cuts with no more false
ones. On the drawn clips it found 13 of 15 true cuts with 2 false ones, against 8 of 15 with 3, so it is the default
now. `CONTENT_WATCH_CUT_FINDER=scene_score` goes back on any machine, and every reading says which finder it used in
`shots.cut_finder`.

How much this table proves is less than an independent test would. The rule came first, but the twelve clips were
drawn in the same working session, by the same hand that ported the finder, and a review of that session found that
one clip's picture source was replaced after early runs. Four of the five extra true cuts come from the two punch-in
clips, which are one drawn effect at two sizes and a case the ported finder's own tests already cover; the fifth is
one dim hard cut. Without the two punch-in clips the frame-difference finder found 9 of 11 true cuts with 2 false
ones, against 8 of 11 with 3: ahead by the rule, by one cut. No real footage has been measured. So the default
changed on a check that the port behaves as designed, and whether it is better on real posts is not known until
three real Shorts are counted by hand (`docs/QUALITY_MANUAL.md`, "Shots, movement, sound and pace").

| Clip | What is in it | True cuts | Scene score found | Scene score false | Frame difference found | Frame difference false | Named as not a cut |
|---|---|---|---|---|---|---|---|
| `hard_cut` | Three different pictures joined by two hard cuts. | 2 | 2 | 0 | 2 | 0 | none |
| `hard_cut_dim` | Two hard cuts between dim, low-contrast pictures. | 2 | 1 | 0 | 2 | 0 | none |
| `punch_in` | One locked-off shot punched in by a quarter at 2 s and back out at 4 s: the same angle. | 2 | 0 | 0 | 2 | 0 | none |
| `punch_in_small` | The same shot punched in by an eighth at 2 s and back out at 4 s. | 2 | 0 | 0 | 2 | 0 | none |
| `quick_insert` | A shot, eight frames of another shot, and the first shot again. | 2 | 2 | 0 | 2 | 0 | none |
| `flash` | One shot with a two-frame white flash at 2 s, then a hard cut at 4 s. | 1 | 1 | 1 | 1 | 0 | flash at 2.0 s, flash at 2.067 s |
| `whip_pan` | A wide picture, held, whipped sideways over eight frames at 2 s, and held again. | 0 | 0 | 1 | 0 | 1 | none |
| `fast_pan` | A wide picture, held, panned sideways by a full frame width over a second, and held again. | 0 | 0 | 0 | 0 | 0 | none |
| `pan_and_flash` | A steady pan with a four-frame flash in it, then a hard cut to a one-second dissolve. | 2 | 1 | 1 | 1 | 1 | flash at 2.0 s |
| `slow_fade` | One shot fading into another over one second: a new shot with no single cut frame. | 1 | 0 | 0 | 0 | 0 | none |
| `no_cut_motion` | One shot of steady movement with no edit in it. | 0 | 0 | 0 | 0 | 0 | none |
| `on_twos` | An animation that moves every other frame, with one hard cut at 2 s. | 1 | 1 | 0 | 1 | 0 | none |
| **Total** | | **15** | **8** | **3** | **13** | **2** | |
| **Total without the two punch-in clips** | | **11** | **8** | **3** | **9** | **2** | |

Measured on 26 December 2026 in a cloud container, with the clips drawn by ffmpeg 6. Read it with three cautions.
The clips are test patterns, not footage, so the table says how each finder behaves on clean edits and never how it
does on a real reel. Both finders miss both one-second dissolves, the one in `slow_fade` and the one that ends
`pan_and_flash`. And the whip pan here moves too far a frame for the frame-difference finder to recognise as one
move, so both call it a cut; the slower `fast_pan` is left alone by both.

A dissolve is counted the same way in both clips that hold one: as one true cut at its middle, found by a cut
anywhere inside it. The table first written on 26 December counted 14 true cuts, because it counted the dissolve in
`slow_fade` as a true cut and the same dissolve in `pan_and_flash` as a change that is not a cut. Neither finder's
found or false counts moved when that was put right.

## Role in the brain

Content Watcher is the fleet's senses: the perception layer that turns what Krish sees into measured text, with no model
watching. It decides nothing about taste; it measures. The North Star it serves is in
[`docs/NORTH_STAR.md`](docs/NORTH_STAR.md) and this section does not restate it.

The creative loop it makes possible: a post he saves becomes measured mechanics (the hook, the pace, the shots and the
framing), and those become evidence for his taste ledger and material for the week's ideas in plan-week. Reaching the
style references `ve pace` measures a cut against is a further step, not built yet. It holds two mirrors up as well: his own raw recordings, read the same way and cut
into clips, and his UX-feedback videos, turned into stills with what he said at each.

The neighbours it feeds are taste-engine (once called inspirationhouse), content-engine and music-watcher, each listed with what it
relies on below. humour-engine and divergence-engine could read the same text; those routes are proposals that belong to
those repositories, not something this one calls.

## Who reads my output

Each consumer below depends on exact fields or commands. A change to any of them is announced to that consumer first
(`docs/READ_FORMAT.md` says the same for the reading).

| Consumer | What it reads | What it relies on |
|---|---|---|
| taste-engine: card tagging, `understand` and `links` | the `content_reads` row | `read_md` and `read.post`, `read.heard`, `read.words_text` (always present); `read.machine_stills.items[].still_sha256`; a request's `read_id` and the filed media's sha256, which link a card to its reading |
| Control Center's North Star reader (`READERS['content-watcher']` in control-center `api/_northStarRefresh.ts`) | `content_watch_requests` joined to `content_reads` | `status: read` and `read_id` set by the report, and the reading's `created_at` within 15 minutes of `requested_at` |
| content-engine: week options for plan-week and the Inspiration candidates | `content_reads` | `id`, `sha256`, `source_url`, `platform`, `shape`, `read_md` |
| content-engine's UX-feedback lane (`apps/control-plane/api/ux-feedback/`) | what `content_watcher/feedback.py` uploads to Ventures > Bugs & Issues > venture | the stills and `feedback.md` written by `timeline --profile ux` |
| music-watcher (trackcard) | the command line, run on the worker or a home computer | `content-watch fetch <url>` for the media and `content-watch audio <file> --format wav` for a 16-bit PCM WAV at the source's own sample rate (pinned by `tests/test_cw_audio.py`) |

### Fields added on 26 December 2026, and who is told

Nothing any consumer relies on was changed, renamed or removed. These are the additions, and the consumers they are
announced to before they ship, in the pull request that carries them:

| Consumer | What changes for it | What it is told |
|---|---|---|
| taste-engine | `read.shots` gains `cut_finder`, `cut_details`, `not_cuts`, `frames_read` and, on a shot, `continues`. `read_md` can gain a "Sudden changes that are not cuts" line and "back to the camera setup of shot N" on a shot. `post`, `heard`, `words_text` and `machine_stills` are untouched. | The new fields and lines, and that cut counts on a video read again can differ from an earlier reading, because the cut finder changed. |
| content-engine: week options for plan-week and the Inspiration candidates | The same new lines in `read_md`. `id`, `sha256`, `source_url`, `platform` and `shape` are untouched. | The same. |
| content-engine's video engine (a new reader, not one that relies on anything yet) | `content-watch timeline` keeps `word_timings`, `face_samples`, `text_boxes`, `screen_text_track` (each layout with `until`), `cuts`, `shots` (with `look` and `motion_energy`) and `event_map`; `content-watch cuts` and `content-watch events` print one measure each. Three new commands write new files and change none: `content-watch rebuild` (`rebuild.json`, format `rebuild-1`, the shot-by-shot skeleton written for this engine), `content-watch clips` (`clips.json`, format `clips-1`) and `content-watch match` (`match.json`, format `match-1`). | That these exist, where they are documented, and that they have been measured on drawn clips only. That `rebuild.json` is the file to read for a rebuild, and that the match marks are provisional. |
| content-engine's UX-feedback lane | Nothing. The lane asks for none of the added measures, and it still finds its cuts with ffmpeg's scene score, so a feedback recording gets the cuts, the stills, the `feedback.md` and the cost it had before. A test refuses the lane if the frame-difference finder or any added measure runs on it. | That nothing changes for it. |
| Control Center's North Star reader | Nothing it reads. A video reading still decodes the frames once for its cuts, but it now also reads the file's frame timestamps and holds every frame as 2,304 grey levels while it works: about 83 MB for twenty minutes at 30 frames a second and at most 498 MB, or less when the machine has less memory free. | That the cut finder changed, in case a reading's time or memory moves. |
| music-watcher | Nothing: `fetch` and `audio` are untouched. | Nothing to tell. |

---

# Video Compression Engine

Compress large videos locally, estimate the result before a long encode, and optionally let ChatGPT Work review the content and extract useful clips.

No video is uploaded by this engine. The source is preserved. FFmpeg does the media work on the user's machine, while ChatGPT Work can guide the conversation and make purpose-aware cut suggestions from a local review pack.

## Fastest start in ChatGPT Work

There are two supported ways to start.

### With the repository attached

1. Clone this repository.
2. Create a local project in the ChatGPT desktop app with this repository as the primary folder.
3. Add the folder containing the source video as another project folder when it is outside the repository.
4. Start ChatGPT Work and say:

> Need to compress a video

The repository's `AGENTS.md` and `.agents/skills/video-compression` skill are discovered automatically from the primary folder. The agent asks where the video is stored, what it is for, and whether you want suggested cuts. It then probes the file, estimates output size from representative samples, creates an optional review pack, compresses locally, and fully verifies the output.

### With a copy-paste opening prompt

Paste the complete [ChatGPT Work opening prompt](COPY-PASTE-PROMPT.md) into a new task. It contains the setup check, guided interview, autonomous compression workflow, honest media-review rules, output verification, and sanitized session-feedback loop in one reusable prompt.

The source can be supplied as either a cloud-drive share URL or a local file path. A cloud URL requires valid link, signed-in account, or connector permissions. A local path requires a local project or another local execution environment with the containing folder attached or permitted. ChatGPT Work controls the actual file-access approval.

## Simple terminal command

Requirements:

- Python 3.10 or newer
- FFmpeg and ffprobe on `PATH`

Run directly from the cloned repository:

```sh
python -m video_compression
```

The interactive command asks the same three questions and saves the compressed video beside the source in a new folder.

Every ChatGPT Work session can also produce a sanitized local review of problems, workarounds, and outcomes. With the user's opt-in and an authenticated GitHub CLI, the agent can submit that review directly as a labelled issue. Without GitHub access, the same Markdown report is ready to copy and paste. See [the session learning loop](docs/LEARNING.md).

Install the reusable command with pipx:

```sh
pipx install git+https://github.com/krishanraja/content-watcher.git
video-compress
```

### Install FFmpeg

Windows:

```powershell
winget install Gyan.FFmpeg
```

macOS:

```sh
brew install ffmpeg
```

Ubuntu or Debian:

```sh
sudo apt-get update
sudo apt-get install ffmpeg
```

## Composable commands

```sh
# Check the machine and test real encoders
python -m video_compression doctor

# Read metadata without changing the file
python -m video_compression probe "/path/to/input.mp4"

# Select a profile and working encoder
python -m video_compression plan "/path/to/input.mp4" --purpose "Drive sharing"

# Encode three representative samples and estimate the final size
python -m video_compression estimate "/path/to/input.mp4" --purpose "Drive sharing"

# Create a proxy, audio copy, contact sheet, and black/silence timeline
python -m video_compression analyze "/path/to/input.mp4" \
  --purpose "Find complete educational clips" \
  --output-dir "/path/to/output/review-pack"

# Compress atomically, then probe and fully decode the result
python -m video_compression compress "/path/to/input.mp4" \
  --purpose "Drive sharing" \
  --output "/path/to/output/compressed.mp4"

# Fully decode an existing output and compare it with its source (--quick for a faster check)
python -m video_compression verify "/path/to/input.mp4" "/path/to/output/compressed.mp4"

# Render purpose-aware segments selected in ChatGPT Work
python -m video_compression cut "/path/to/input.mp4" \
  --segments "/path/to/segments.json" \
  --purpose "Short social clips" \
  --output-dir "/path/to/output/segments"

# Record a problem that the user noticed
python -m video_compression --session-dir "/path/to/session" feedback note \
  --kind problem --message "The estimated size was too optimistic"

# Draft the sanitized end-of-session review
python -m video_compression --session-dir "/path/to/session" feedback draft \
  --output "/path/to/session/session-review.md" \
  --title "Estimate missed on screen recording" \
  --purpose "Email attachment" \
  --outcome "Compressed after lowering the target"
```

On PowerShell, put the command on one line or use PowerShell's backtick continuation instead of the shell backslashes shown above.

## Profiles and encoders

The purpose selects a sensible default profile:

| Purpose | Default | Typical use |
| --- | --- | --- |
| share | HEVC | Drive, messaging, family sharing |
| email | H.264 at 720p | Small, broadly playable attachment |
| universal | H.264 | Maximum playback compatibility |
| social | H.264 at 1080p | Social platform upload |
| web | H.264 fast-start | Website delivery |
| archive | HEVC | Smaller high-quality master |
| editing | High-quality H.264 | Later editing |

The engine tests encoders instead of trusting that a listed hardware encoder works. It prefers NVIDIA NVENC, Intel Quick Sync, or Apple VideoToolbox when available, then falls back to libx264, libx265, SVT-AV1, or libaom.

Use `--codec h264`, `--codec hevc`, or `--codec av1` to override the profile. AV1 is usually slow without recent hardware and is not the safest compatibility default.

Use `--quality high`, `--quality balanced`, or `--quality small`. A hard size cap can be requested with `--target-size-mb`, though content complexity means a small margin should be allowed.

## What "watching" means

The engine does not pretend motion statistics understand meaning. `analyze` creates evidence that a capable host can actually review:

- `review-proxy.mp4` for visual and audio review
- `review-audio.mp3` for audio-first material such as podcasts
- `contact-sheet.jpg` for quick navigation
- `timeline.json` for black and silent ranges
- `metadata.json` for technical facts

The ChatGPT Work skill requires the agent to say what it actually inspected. Suggested clips must be based on spoken or visual content and the user's purpose, not merely scene changes or silence. Accepted suggestions use [the segment schema](docs/segments.schema.json).

## Safety and output guarantees

- The source is never deleted by the engine.
- Output cannot equal the source path.
- Existing outputs are not replaced unless `--overwrite` is explicit.
- FFmpeg writes to a temporary file and the engine moves it into place only after a successful encode.
- Full verification checks streams, duration, size, and a complete decode.
- A JSON verification report is saved beside each compressed full video.

## Development

```sh
python -m unittest discover -s tests -v
```

A test whose tool is missing is skipped: FFmpeg, Tesseract, poppler, `espeak-ng`, Pillow, numpy, or the small speech model the tests use (75 MB, fetched once). `.github/workflows/checks.yml` runs the whole suite on every pull request with all of them installed, and fails if a test is skipped there. `.github/workflows/windows.yml` adds the one check only Windows can make.

`examples/github-workflows` holds two optional templates that are not in use here: one acknowledges a feedback issue, the other is a smaller test workflow for a copy of the compression engine.
