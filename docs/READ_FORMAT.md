# The reading format

Status: Current. Format `content-watcher.read/1`, engine revision `cw-2026.10.29` (`content_watcher/__init__.py`).

A reading is one piece of media turned into text on Krish's machine, with no model watching it. Each one is written as
two files and stored as one `content_reads` row, keyed by the sha256 of the file's exact bytes as filed:

- `read.json`: everything measured (this document).
- `read.md`: the same as plain text, at most 40,000 characters, written for a model or a session to read instead of
  frames. The most useful parts come first (caption, the whole post, the hook, pace, shots), and the full transcript
  comes last, so a reader that keeps only the first 30,000 characters loses the least.

Readers: taste-engine tags cards from `read_md` and these top-level fields of `read`: `post`, `heard`,
`words_text`. Those three are a promise: they are always present.

Every consumer of a reading, and the fields each relies on, is listed in the README under "Who reads my output". A
change to this format is announced to those consumers before it ships.

Fields are only ever added. The fields added on 26 December 2026 are marked "added 26 December 2026" below; no field
that existed before then was changed, renamed or removed, and the format name and the engine revision are the same.

## Top level (every reading)

| Field | Type | Meaning |
|---|---|---|
| `format` | string | `content-watcher.read/1` |
| `engine_rev` | string | The engine revision that measured it. A newer revision may read the same sha256 again. |
| `sha256` | string | Lowercase hex sha256 of the file's bytes as filed (for a text post, of the Markdown file as filed). |
| `shape` | string | `video`, `carousel`, `image`, `text`, `document`. Every file of a carousel says `carousel`. |
| `file` | object | `name`, `bytes`, `mime`. |
| `post` | object or null | `{ author, posted_at, caption, url, platform }` when the file came from a post; null for a hand-dropped file (a filed text post fills it from its own header). |
| `heard` | string | `words`, `silent` or `failed`. |
| `heard_class` | string or null | Why, when not `words`: `no_audio_stream`, `digital_silence`, `no_speech`, `empty_audio`, `empty_captions`, `not_applicable` (an image or text), `no_whisper`, `decode_error`, `whisper_error`, `transcript_language_mismatch` (a video whose words are in another language than its screen text, even after transcribing the file's own audio: the words are withheld, see `words.language_check`). |
| `words_text` | string | The plain transcript ("" when nothing was heard). |
| `position` | object | `{ index, of }`: where this file sits in its post (fetched posts only). |
| `unmeasured` | list | Measures this machine could not take, by name (`words`, `screen_text`, `faces`, `camera_moves`, `timeline`, and for a PDF `document_text` and `document_pages`). `screen_text` is also named when the text reader is installed and did not finish on a picture. Missing measures are named, never silently zero. |

## A video

| Field | Meaning |
|---|---|
| `video` | `duration_s`, `width`, `height`, `fps`, `aspect` (`9:16`, `4:5`, `1:1`, `16:9`, ...), `has_audio`. |
| `words` | `source` (`captions` when the platform supplied subtitles, else `whisper`), `language`, `segments` (`start`, `end`, `text`), `word_count`, and `language_check`: `words` and `screen` (the language each is in, an ISO 639-1 code or a script name such as `latin`, or null when there is too little to tell), `match` (true, false, or null when it cannot be told). Captions in another language than the screen text are a dub's or a translation's, so the file's audio is transcribed instead and `replaced` reads `captions`. When the words still do not match, `status` is `transcript_language_mismatch` and `withheld` keeps their `source` and `text` for inspection, outside `words_text`. |
| `shots` | `count`, `cuts` (seconds), `cuts_per_min`, `length_s` (`median`, `mean`, `min`, `max`), `list`: one entry per shot with `start`, `end`, and when measured `face_share`, `face_height`, `move`, `screen_text`. Added 26 December 2026: `cut_finder` says which finder gave the cuts, `frame_difference` (the default from that day) or `scene_score` (ffmpeg's scene score at 0.3, which every earlier reading used); with the frame-difference finder there are also `cut_details`, `not_cuts`, `frames_read` and, on a shot in `list`, `continues`. See "Cuts read frame by frame" below. |
| `camera_moves` | Per shot that moves: `kind` (`push_in`, `pull_out`, `pan_left`, `pan_right`, `tilt_up`, `tilt_down`), `zoom` (total scale across the shot), `shift_x_share`. Measured by matching consecutive frames (4 a second) for scale and shift. |
| `screen_text` | Words on screen: `t`, `shot`, `text`, `text_area_share`, from tesseract on the middle of each shot and every 3 seconds in long shots. Repeats are dropped. |
| `faces` | `available`, `share_on_face`, `face_height_median` (share of frame height), `eye_line_median` (share from the top), `framing` (`close`, `medium`, `wide`), from OpenCV's frontal face detector about twice a second. |
| `hook` | The first 3 seconds: `window_s` (3.0), `words`, `screen_text`, `cuts`, `face_on_screen`, `move`. |
| `pace` | `words_per_min`, `speech_share`, `pauses_over_0_6s`, `longest_pause_s`, `first_word_s`, `sound_without_words_share` (a rough sign of music or b-roll under no speech). |
| `audio` | `integrated_lufs`, `range_lu`, `true_peak_dbfs` (EBU R128), `silences`, `longest_silence_s`. |
| `frames` | At most two chosen frames kept beside the reading on the machine: `hook` (at 1 second) and `most_text` (the frame with the most screen text). `role`, `t`, `file`. They are not uploaded. |

### Cuts read frame by frame (added 26 December 2026)

The frame-difference finder shrinks every frame to 64 by 36 grey pixels and compares each with the one before. A
change that towers over the changes around it is a cut. A smaller change that stands quite alone is a soft cut, which
is how a punch-in at the same camera angle reads. A change the picture comes back from within three frames is a light
flash, and a change inside a run of moving frames that a zoom or a shift explains is a fast move; neither starts a new
shot. The method is HyperFrames' (Apache-2.0), ported in `content_watcher/read/cutfinder.py` and `setups.py`.

| Field | Meaning |
|---|---|
| `shots.cut_finder` | `frame_difference` or `scene_score`. `CONTENT_WATCH_CUT_FINDER=scene_score` on a machine goes back to the scene score. The scene score also answers when numpy is missing or the frame-difference finder fails on a file, so a reading never fails for want of it. |
| `shots.cut_details` | One entry per cut in `shots.cuts`, in the same order: `t` (seconds, to the millisecond), `frame` (the number of the first frame of the new shot, counting from 0), `frames` (when the cut takes more than one frame, as a two-frame dissolve does), `change` (the mean change in grey levels, 0 to 255) and `soft: true` for a soft cut. |
| `shots.not_cuts` | Sudden changes that are not cuts: `t`, `frame`, `frames`, `kind` (`flash` for a light flash, `fast` for a whip, a fast move or a quick zoom) and `change`. |
| `shots.frames_read` | `fps` (the film's frame rate as read), `frames` (how many were read), `every_frame` (false only for a film of more than 216,000 frames, about two hours at 30 a second, which is read at a lower rate), `timed_by` (`timestamps` when each cut is timed by its frame's own timestamp in the file, which is right even when frames are unevenly spaced; `frame_rate` when it is timed by its frame number over the frame rate) and `uneven_frames` (true when the file's frames are unevenly spaced, as in most phone and screen recordings). |
| `shots.list[].continues` | On a shot that returns to an earlier camera setup after at least one other shot: the index of that earlier shot in `shots.list`, counting from 0. A shot that carries on from the one right before it (a jump cut) has no `continues`. `read.md` says it as "back to the camera setup of shot N", counting from 1. |

`shots.cuts` holds the same kind of value it always did, cut times in seconds, so a reader of it needs no change. On
the same video the two finders can give different cuts: `content-watch bench-cuts` shows how each does on clips whose
cuts are known, and the README has its table.

## A carousel slide or an image

`slide`: `index`, `width`, `height`, `aspect`, `text` (OCR), `text_area_share`, `line_count`, `word_count`, `face`,
`layout` (any of `one_number`, `list`, `text_heavy`, `no_text`, `face`, `image_led`), `colours` (up to five, `hex` and
`share`). A video slide inside a carousel is read as a video.

For a carousel, **the first file's reading covers the whole post**: it adds `post_slides` (every slide in order with
its `sha256`, `kind`, `text`, `layout` and `words_text`) and its `read_md` lists all slides in order, because the card
is tagged from the first file. When the text reader did not finish on any slide, the first file's `unmeasured` names
`screen_text` for the whole post, and that slide's own reading says which one it was. A TikTok
photo post's sound is transcribed into the first file's `heard` and `words_text`, with `post_audio: true`.

## A text post

`text`: `body`, `word_count`, `paragraphs`, `first_line`, `list_lines`, `hashtags`. A LinkedIn post is filed as a
Markdown file whose header lines (`Author:`, `Posted:`, `Link:`, `Platform:`) fill `post`.

## A PDF

`document`: `page_count`, `text` (the PDF's own text), `word_count`, and `pages`, each with the fields of a slide above.
At most 30 pages are read, and `page_count` counts the pages read. `heard` is `silent`.

## A sound file dropped on its own (since 22 December 2026)

Its `shape` is `video`. It carries the top-level fields and `words` (`source`, `language`, `segments`, `word_count`), and
nothing measured from a picture: no `video`, `shots`, `hook`, `pace`, `audio` or `timeline`.

## The timeline (every video, from engine revision `cw-2026.10.29`)

Krish, 2026-10-28: turning a video into easily understood structured data is a core benefit of Content Watcher for
taste-engine, and every reel the watcher reads should get it. So every video reading carries `timeline`: stills
taken at the moments that matter, each with what was said and shown then, and tags. It is additive (the promised
fields are unchanged) and it can never fail a reading: if it errors, or runs past its budget (240 s, or
`CONTENT_WATCH_TIMELINE_BUDGET`), the reading goes out as before with `timeline` in `unmeasured`. In `read.md` it is
the `## Timeline` section, one line a still, before the full transcript. The still images stay on the machine in
`stills/` beside `read.json`; only this text and JSON reach the engine. Code: `content_watcher/timeline/`.

| Field | Meaning |
|---|---|
| `format` | `content-watcher.timeline/1` |
| `profile`, `profile_reason` | `social` for a reading. `ux` (a narrated screen recording) is for `content-watch timeline` on its own. |
| `words` | `source` (`whisper`, `captions`, or `captions+whisper` when both exist: the captions' text with the transcription's word timings), `language`, `captions`, `whisper`, and `agreement` (word overlap of the two, 0 to 1). |
| `counts` | `stills`, `images` (pictures taken; a still over an unchanged screen reuses the picture before it), `by_trigger`. |
| `lexicon` | The version of the UX signal rules (`ux-1`). |
| `post_tags` | `platform:`, `author:` and each `hashtag:` of the post. |
| `ux_signals` | Each `friction`, `confusion`, `expectation` or `delight` term heard, once: `t`, `index` (the still), `term`, `said` (its sentence). |
| `entries` | One per still, in time order (below). |

A still (`entries[]`): `index`, `t`, `triggers` (why it was taken: `start`, `cut`, `screen_change`, `caption_change`,
`speech`), `shot`, `file` (`stills/...jpg`), `still_sha256`, `dhash` (a 64-bit picture hash), `same_as` (when the
picture is an earlier still's), `said` (the words within 2 s either side), `words` (those words with their times),
`sentence` (the sentence being spoken), `screen_text` (OCR of the picture), `colours`, `face` (`on`, `framing`),
`layout`, `change_score` (the share of the picture that changed), `motion` (`scroll`, or the shot's camera move),
`ux_signals`, and `tags`.

Moments: the opening; just after each cut; each time the picture changes and settles; each time the words on screen
change (OCR twice a second in a film of 90 seconds or less and about 180 frames over a longer one, skipping repeated frames, a word misread by a letter counting as the same); and
each spoken sentence. Moments closer than 1.5 s merge and keep every trigger; at most 40 in a reading.

Tags, all rules over what was measured: `trigger:*`, `hook` (first 3 s), `layout:*`, `face:*`, `framing:*`,
`change:large|small` (15% of the picture), `motion:*`, `speech:yes|none`, `ux_signal:*`.

## The standalone timeline's extra measures (`content-watch timeline`, added 26 December 2026)

`content-watch timeline <file>` writes `timeline.json`, `timeline.md` and `stills/` into a new folder, and nothing
anywhere else. From 26 December 2026 its `timeline.json` also keeps what a reading measures and throws away, and
what rebuilding a video in the same shape needs. A reading's own `timeline` carries none of this, so the stored row
is the size it was, and the feedback lane (`content_watcher/feedback.py`) asks for none of it. `--lean` gives the
standalone timeline as it was before. The feedback lane and `--lean` also keep the cut finder they had, ffmpeg's
scene score, so their cuts, their stills and their cost are what they were. Everything here is measured on the machine; no model looks at a frame.

| Field | Meaning |
|---|---|
| `source` | Gains `duration_s` and `fps` beside `file`, `sha256`, `bytes`, `width`, `height` and `has_audio`. |
| `word_timings` | Every word heard, in order: `start`, `end` (seconds) and `word`. Empty when the words came from captions alone, which carry no word timings. |
| `face_samples` | Every frame the face detector looked at, about two a second: `t`, and when a face was found `height_share`, `centre_x`, `eye_line` and `box` (left, top, width and height as shares of the frame). Empty, with `faces` in `unmeasured`, when OpenCV is not installed. |
| `entries[].text_boxes` | On a still with words on screen: `t` (the time of the frame the words were read from), `page` (that frame's `width` and `height` in pixels), `lines` and `words`. A line has `text`, its box `x`, `y`, `w`, `h` (left edge, top edge, width and height as shares of the picture) and `size` (its tallest word as a share of the picture's height). A word has `text`, `line` (the index of its line), its box and `conf` (tesseract's confidence, 0 to 100). |
| `screen_text_track` | The words on screen as a layout over time, from the frames read in the `social` profile (twice a second in a film of 90 seconds or less, and about 180 frames spread evenly over a longer one: once a second at 3 minutes, once every 3.3 seconds at 10 minutes and never less than once every 5 seconds): one entry each time the words or their positions change, with `text`, `t`, `page`, `lines` and `words` as above, and `until`: the time of the first later frame read whose words or positions differ, or that has no words. The layout was on screen from `t` to `until`, because a frame is only read when the picture has changed. `until` is null when the layout was still there on the last frame read. Empty for the `ux` profile, whose stills carry their own `text_boxes`. |
| `cuts` | `finder`, `fps`, `frames`, `every_frame`, `timed_by`, `uneven_frames`, `cuts` and `not_cuts`, as in "Cuts read frame by frame" above. When the scene score had to answer, `finder` is `scene_score`, `cuts` holds only times, `not_cuts` is null and `frame_cuts` is in `unmeasured`. |
| `shots` | One entry per shot: `index`, `start`, `end`, `seconds`, `continues` (the index of the earlier shot whose camera setup it returns to, or null), `cut_in` (the `cuts` entry that starts it, for every shot but the first), `move` (the camera move, when there is one), `look` and `motion_energy`. |
| `shots[].look` | The shot's colour grade: `frames` (how many were sampled, two a second, 160 pixels wide), `luma` and `contrast` (mean brightness and its spread, 0 to 255), `saturation` (0 to 1), `bw_share` (the share of its frames that are black and white) and `warmth` (mean red minus mean blue: below zero is a cool picture). Null, with `shot_look` in `unmeasured`, when it could not be measured. |
| `shots[].motion_energy` | How much the shot moves: `mean` and `peak` change between consecutive frames, in grey levels, on a grid of 12 frames a second, 270 pixels wide; `still_share` (the share of the shot that changes by under 0.1 grey levels); `samples` (how many frame pairs). The pair of frames a cut falls between is left out. Null for a shot too short to hold a pair. |
| `event_map` | What happens on screen, and when. `grid` (`4x4`), `fps`, `frames`, `evened_out` (true when the file's frames are unevenly spaced, so it was read at a steady `fps` frames a second and `frame` counts those), `timed_by` (`timestamps` when each frame is numbered and timed as the file's own frame, which is how `cuts` numbers and times it too, so one cut has one `frame` and one `t` in both lists; `frame_rate` when the film was read at a steady rate or its timestamps could not be read, and a frame's time is then its number over `fps`), `thr`, `counts` (how many of each event), `events`, `shots`, `holds` (each `hold` of half a second or more), `windows` and `sound`. Absent, with `event_map` in `unmeasured`, for a film longer than 20 minutes; `content-watch events <file> --start S --end E` maps any part of one. |
| `event_map.events` | Each has `type`, `t`, `frame` and, by type: `cut` (most of the grid changes on one frame); `flash` (the picture, or a part of it, lights up for a frame or two and returns); `appear` and `disappear` (a part of the frame steps from one lasting look to another); `change` (other movement); `hold` (0.3 s or more with nothing moving, with `seconds`). Events in a part of the frame carry `cells` (grid cells named by row and column from the top left, so `r0c0` is the top left one), `roi` (left, top, width and height in the film's own pixels), `frames` (how long) and `magnitude` (the size of the change in grey levels). |
| `event_map.windows` | The events grouped into the stretches worth looking at frame by frame: `start`, `end`, `what` (for example `appear r1c2,r1c3`, `flash 1f`, `cut`), `onset_frames` (the frames its events start on) and `onsets` (the sound onsets inside it). |
| `event_map.sound` | Null for a file with no sound. Else `onsets` (each `t` and `strength`, 0 to 1 against the strongest onset in the same file), `strong_onsets` (the times of those at 0.5 or more), `beats` (beat times), `bpm`, `tempo_curve`, `beat_confidence` (0 to 1) and, when no steady beat was found, an empty `beats`, a null `bpm` and `beat_reason` saying so. |

Added names in `unmeasured` for the standalone timeline: `frame_cuts`, `shot_look`, `motion_energy`, `event_map`,
`sound_events`. A measure that fails is named there and the timeline still comes out.

`timeline.md` says the same in plain words after the stills: a `## Shots` section (camera setup, grade and motion of
each), a `## Screen events` section (the sound's beat and hits, then one line a window) and a `## Words on screen,
with where they sit` section.

Two smaller commands print one measure as JSON and write nothing unless asked: `content-watch cuts <file>` (the
`cuts`, `not_cuts` and `shots` above, with `--compare` adding the scene score's cuts) and `content-watch events <file>`
(the `event_map` above; `--out` writes it beside a picture of each event's frame before and frame after).

The grade, the motion energy, the event map and the onset and beat tracker are HyperFrames' (Apache-2.0), ported in
`content_watcher/read/look.py`, `events.py` and `rhythm.py`, each naming its source file.

## The rebuild sheet (`content-watch rebuild`, added 26 December 2026)

`content-watch rebuild <file>` reads a video exactly as `content-watch timeline <file>` does, and then writes two more
files into the same new folder: `rebuild.json` and `rebuild.md`. Given a `timeline.json` that is already written, it
reads nothing again and writes the two files beside it. It never writes over a file that is there.

The sheet is the skeleton of one video for another engine to lay a new cut over: content-engine's video engine is the
reader it was made for. It holds nothing the timeline did not measure. It arranges the same numbers by shot, so one
entry answers "what happens in this shot". No model looks at a frame and nothing is uploaded. A timeline made with
`--lean`, or the timeline inside a reading, has no shots and is refused with a sentence saying so.

Top level of `rebuild.json`:

| Field | Meaning |
|---|---|
| `format` | `rebuild-1`. Fields are only ever added. |
| `made_from` | `timeline_format` and `profile` of the timeline the sheet was made from. |
| `source` | `file`, `sha256`, `bytes`, `width`, `height`, `has_audio`, `fps` and `duration_s` of the video. |
| `cut_finder` | `frame_difference` or `scene_score`: which finder gave the shots. |
| `summary` | `shots`, `cuts`, `soft_cuts`, `camera_setups`, `median_shot_s`, `mean_shot_s`, `shortest_shot_s`, `longest_shot_s`, `cuts_per_minute`, `words`, `words_per_minute`, `text_layouts`, `bpm`, `beat_confidence`, `strong_sound_hits`, `cuts_on_a_sound_hit` (cuts within 0.1 s of a sound onset) and `cuts_on_a_beat`. A value that could not be measured is null. |
| `camera_setups` | One entry per camera setup: `setup` (its number, from 1 in the order setups first appear), `shots` (the indexes of the shots filmed from it) and `seconds`. Empty when the scene score gave the shots, because only the frame-difference finder names setups. |
| `not_cuts` | The sudden changes that are not cuts (light flashes and fast moves), as in `cuts.not_cuts`. |
| `sound` | `bpm`, `beat_confidence`, `beats`, `strong_onsets` and, when no steady beat was found, `beat_reason`. Null for a film with no sound or no event map. |
| `shots` | One entry per shot, below. |
| `unmeasured` | The timeline's own `unmeasured` list, plus `camera_setups` when no setup could be named. |

Each entry of `shots`:

| Field | Meaning |
|---|---|
| `index` | The shot's index, from 0, the same index the timeline's `shots` uses. |
| `timing` | `start`, `end` and `seconds`; `share_of_film` (the shot's length over the film's); `cut_in` (the cut that starts the shot, with its `frame`, `change` and `soft` when it is a soft cut; null for the first shot). |
| `camera` | `setup` (the camera setup number, shared by every shot filmed from the same place); `returns_to_shot` (the index of the earlier shot whose setup it returns to, or null); `move` (the camera move, when one was found); `face` (from the face samples inside the shot: `samples`, `on_share`, `framing` as `close`, `medium` or `wide`, and the median `height_share`, `centre_x` and `eye_line`; null when no sample falls in the shot or faces were not measured). |
| `text_boxes` | Each layout of on-screen words seen during the shot: `from` and `to` (the part of the shot it was on screen for), `first_read_at`, `carried_in` (true when it was already on screen when the shot started), `text`, `page`, `lines` (each line's `text`, box `x`, `y`, `w`, `h` and `size`, as shares of the picture) and `words` (how many word boxes the timeline's `screen_text_track` holds for it). For the `ux` profile each entry comes from a still and also carries `still`. |
| `said` | `text` (the words whose start falls in the shot), `words` (how many) and `first_word_into_shot_s`. |
| `pace` | `seconds`, `words_per_second`, `screen_events`, `screen_events_per_second`, `held_still_s` (the seconds of holds that start in the shot) and `motion_energy` (the timeline's `mean`, `peak`, `still_share` and `samples`). |
| `grade` | The shot's `look`: `frames`, `luma`, `contrast`, `saturation`, `bw_share` and `warmth`. |
| `sound` | `onsets` (how many sound onsets fall in the shot), `strong_hits` (each onset of strength 0.5 or more: `t`, `into_shot_s`, `strength`), `beats` (beat times in the shot), and for every shot but the first `cut_on_hit` (the nearest onset when it is within 0.1 s of the cut: `t`, `offset_s`, `strength`; else null) and `cut_on_beat`. Null when the sound was not measured. |
| `screen_events` | The `appear`, `disappear`, `change` and `flash` events that start in the shot, each with `type`, `t`, `frame` and, when it has them, `frames`, `cells`, `roi` and `magnitude`. Null when there is no event map. |
| `holds` | The holds that start in the shot: `t` and `seconds`. |
| `stills` | The timeline's stills taken in the shot: `index`, `t` and `file`. |

`rebuild.md` says the same in plain words: a paragraph on how to read it, "The whole film", then one block a shot
(camera, text with where it sits, what was said, pace, grade, sound and screen events).

## Proposed clips (`content-watch clips`, added 26 December 2026)

`content-watch clips <file>` reads a recording as `content-watch timeline <file>` does and writes `clips.json` and
`clips.md` into the same new folder. Given a `timeline.json` already written, it reads nothing again. It proposes the
stretches of a long recording that measure strongest. No model reads the words or looks at a frame.

A clip is a run of whole spoken sentences, so it never starts or stops inside one. Every run between `--min-seconds`
(15) and `--max-seconds` (60) long is a candidate. Four measures are taken in each candidate and over the whole
recording:

| Measure | What is counted |
|---|---|
| `speech` | Words for each second of speaking, with the pauses between sentences left out. |
| `screen_events` | Cuts, flashes, appears, disappears and changes from the event map, for each second of the candidate and half of the pause on either side of it. |
| `sound_hits` | Sound onsets of strength 0.5 or more, for each second of the candidate and half of the pause on either side of it. |
| `motion` | The mean motion energy, each shot weighted by the time the stretch spends in it. |

A candidate is cut to the edges of its sentences, so it leaves the pauses either side behind, while the whole
recording's rate includes every pause. Screen events and sound hits are therefore counted over the candidate's share of
the recording: every pause is split down the middle between the sentences either side of it, and the first and last
sentences take the silence before and after them. Where a clip is cut can still move a count by one event, so a count
within one event of what the recording's own rate gives for that many seconds is taken as the recording's rate. A
stretch has to hold at least two events more than the average to score above it on these two measures.

Each measure becomes the candidate's value divided by the whole recording's value, capped at 2 and halved. The score is
the mean of the measures that could be taken, so 0.5 is the recording's own average and 1 is twice as busy on every
measure. Only candidates above 0.5 are kept, strongest first, and no two overlap. A high score says a stretch is
busier than the rest of the recording. It does not say the stretch is good, funny or true.

An empty result stays empty. `clips` is `[]` and `reason` says why when no sentence was heard, when no run of
sentences has the asked length, when no measure could be taken, or when no stretch measures above the recording's
own average. Nothing is ever proposed to fill the list. A recording that is the same all the way through, with its
screen events and sound hits evenly spread, proposes nothing: `tests/test_cw_rebuild.py` holds that on drawn
recordings with an event map. It is not proved for every recording. A real one is never perfectly even, and a
stretch a little above the average on speech or motion is still proposed, with its score close to 0.5.

| Field | Meaning |
|---|---|
| `format` | `clips-1`. |
| `source` | `file`, `sha256`, `width`, `height`, `has_audio`, `fps` and `duration_s`. |
| `settings` | `min_s`, `max_s` and `count` as asked. |
| `method` | The paragraph above, in the file itself. |
| `recording` | `sentences` (how many were heard) and each measure's value over the whole recording. |
| `measured`, `unmeasured` | The names of the measures that went into the scores and of those that could not be taken. A measure whose whole-recording value is zero cannot rank anything and is listed as unmeasured. |
| `candidates` | How many runs of sentences were scored. |
| `clips` | Each proposal: `rank` (1 is the strongest), `start`, `end`, `seconds`, `label` (the first sentence as it was heard, cut to 80 characters), `score`, `measures` (for each measure taken: `clip`, `recording` and `ratio`; for `screen_events` and `sound_hits`, `clip` is the rate over the clip's share of the recording as described above, so it is not the count divided by `seconds`), `sentences` (how many), `said` (the sentences' own words), `pause_before_s`, `pause_after_s` and `starts_on_cut` (a cut within 0.3 s of the start). |
| `reason` | Only when `clips` is empty: one sentence saying why. |

A recording longer than 20 minutes has no event map in its timeline, so its clips are scored on speech and motion
alone and `screen_events` and `sound_hits` are named in `unmeasured`. `--map-all` maps the whole recording first. That
takes longer and holds the whole sound in memory.

## The match report (`content-watch match`, added 26 December 2026)

`content-watch match <reference> <yours>` compares two videos frame by frame and writes a new folder holding
`match.json`, `match.md`, `ssim.log` (ffmpeg's own line for every frame), `frames.tsv` (every compared frame's time,
number, score, worst cell score and worst cell) and three PNG pictures for each of the worst moments. It is how a
rebuild is scored against the video it was rebuilt from. Everything runs on the machine with ffmpeg: no model looks at
a frame and nothing is uploaded. The command exits 0 when the two match by the marks, 1 when they do not, and 2 when
the comparison could not be made.

The measure is SSIM, which runs from 0 to 1, where 1 is the same picture. Every frame of the second video is scored
against the frame with the same number in the reference, once for the whole picture and once for each cell of a 4x4
grid. A missing or misplaced element drags one cell down while the whole picture still scores high, so the worst cell
is reported beside the mean. The second video is read at the reference's frame rate and brought to its size.

| Field | Meaning |
|---|---|
| `format` | `match-1`. |
| `pass` | True when no check below is false. A check that could not be measured is null and does not fail the match. |
| `checks` | `ssim`, `complete` (every frame asked for was compared), `missing_content`, `cuts`, `duration` and `sound`: each true, false or null. |
| `reference`, `yours` | Each file's `file`, `sha256`, `width`, `height`, `fps` and `seconds`; the reference also has `frames` and `uneven_frames`. |
| `compared_at` | The `width`, `height`, `fps` and `grid` the comparison was made at. |
| `window` | The first and last second of the reference that were compared. |
| `offset_s` | How many seconds the second video was taken to run behind the reference (`--offset`). |
| `thresholds` | The marks: `mean` (0.92), `p05` (0.85) and `cell` (0.75), or what `--min-mean`, `--min-p05` and `--min-cell` set. |
| `ssim` | `frames` (how many were compared), `mean`, `p05` (the 5th percentile: nineteen frames in twenty score higher), `min`, `cell_p05` (the 5th percentile of each frame's worst cell) and `cell_min` (the lowest cell on any frame). `checks.ssim` is true when `mean`, `p05` and `cell_p05` each reach their mark. |
| `worst_region` | The cell with the lowest mean over the whole comparison: `cell` (named by row and column from the top left, so `r0c0` is the top left one), `roi` (left, top, width and height in the compared picture's pixels), `mean` and `min`. |
| `worst` | Up to `--worst` (4) moments with the lowest worst cell, at least half a second apart: `t`, `yours_t`, `frame`, `ssim`, and `cell` with its `name`, `roi`, `ssim` and `picture`. `reference` and `yours` name the pictures of both frames with the cell boxed in red. Frames whose worst cell scores 0.98 or more are never listed. |
| `missing_content` | `share` (the share of sampled frames where a cell that holds shapes in the reference is flat in the second video), `spans` (where, in seconds), `pass` (true at 2% or less) and `texture` (the same for fine texture only, which is reported and never fails). |
| `cuts` | `reference` and `yours` (each side's cut times on the reference's clock), `missing` (the reference's cuts the second video lacks), `extra` (cuts only the second video has), `not_cuts` (flashes and fast moves) and `pass`. A cut one frame out is the same cut. Null, with `cuts` in `unmeasured`, when the two films are too long to hold in memory. |
| `duration` | `reference`, `yours`, `difference` and `pass` (true when the lengths are within a frame and a half). Null when only a part was compared; `pass` is null with a `note` when an offset was given. |
| `sound` | `offset_ms` (how far the second video's sound sits from the reference's over the first 20 seconds; above zero is late), `match` and `pass` (true within one frame). With `--offset`, that offset is taken off the sound first, exactly as it is for the picture, and `after_offset_s` repeats it: `offset_ms` is then how far the sound sits from where the offset says it should, so a rebuild whose picture and sound are both late by the offset passes, and one whose picture is lined up by the offset while its sound is not fails. `offset_ms` is null with a `note` when the sound has too few distinct starts to line up, or when less than a second of sound is left after the offset. The search reaches half a second either way; a sound further out than that is reported as not lined up and is not failed. When only one of the two has sound, `reference_has_sound`, `yours_has_sound` and a false `pass`. |
| `grade`, `motion` | Reported and never judged: both films' grades with their comparison, and how alike their movement over time is (`r`, `lag_s`, `peak_ratio`, `mean_ratio`). |
| `files` | The names of `ssim.log`, `frames.tsv` and, with `--side-by-side`, `side-by-side.mp4`. |
| `unmeasured`, `warnings` | The names of the checks that could not be taken, and plain sentences about anything that changes how the numbers read. |

The comparison, its marks and its 4x4 grid are HyperFrames' (Apache-2.0), ported in `content_watcher/read/match.py`
from `packages/cli/src/measure/diff.ts`. Its project folders, segment files and checks on a re-shot person are not
ported: this command compares two video files and nothing else.

## Machine stills (every video reading with a timeline, W3.2)

The watcher reads the Inspiration root (`content-watch config --inspiration-root`: the parent folder with Content
Inspo and Production Inspo below it). From each video reading's timeline it curates at most 8 stills (one picture
each, the best of each equal stretch of the video, so they cover it end to end) and copies them to a machine-owned
folder outside his tree: `--machine-stills`, else the synced Drive folder My Drive > Ventures > Active Ventures >
makeyourmindup > 4 Growth > Machine stills (Drive id `1ryqrwjUloZwlKjn8UroVb6buwKIAPvwf`) when the machine has it, else the layout's runtime folder (`config/studio.json` `local_roots`
`runtime`, then `content-watcher/stills/<first 16 of sha256>/`). A folder inside or around his tree is refused, and
the reading goes out as before. The row carries `machine_stills`; taste-engine must never count these as his
inputs. The ux-feedback path (`content-watch timeline`, `feedback.py`) never makes them. Code:
`content_watcher/inspiration.py`.

| Field | Meaning |
|---|---|
| `format` | `content-watcher.machine-stills/1` |
| `owner`, `tags`, `counts_as_his` | Always `machine`, `["machine"]` and `false`. |
| `source_sha256`, `folder_key` | The reading's sha256, and the folder name the stills are in on the machine. |
| `drive_folder_id`, `synced` | The Machine stills Drive folder's id, and whether this reading's stills went into its synced copy (`false`: they stay in the runtime folder). |
| `limit`, `count` | 8, and how many were kept. |
| `items` | `index` (the timeline still), `t`, `name`, `still_sha256`, `tags` (`machine` first, then the still's own). |

taste-engine reads the folder by `drive_folder_id`; no permission was changed for it.

## What is not measured, honestly

- Music versus speech is not classified; `sound_without_words_share` is the hint.
- Layout labels are simple rules over OCR and face detection, not a picture model. A chart is not recognised.
- Words on screen come from sampled frames, so a caption shown for less than the gap between samples can be missed.
- Timeline tags are rules, not a picture model: a still is not described in words beyond its OCR, colours, faces
  and layout labels. UX signals are a small word list (`content_watcher/timeline/tags.py`), so sarcasm or a
  problem described without its words is missed.
- OCR reads dark text on light backgrounds best: light text on a coloured button, or a caption over a busy moving
  picture, can be missed.
- A scroll is named only when it moves less than a quarter of the screen between samples; a long jump reads as a
  screen change.
- A slow fade from one shot to another has no single frame that changes enough, so neither cut finder reports it: on
  the two bench clips with a one-second fade both found nothing.
- A light flash of up to three frames is named a flash. One that lasts four frames has its return read as a cut,
  and a longer one reads as two cuts. A whip pan that moves more than about a tenth of the frame's width a frame
  reads as a cut. A four-frame flash and such a whip are both on the bench table.
- The event map counts a cut in two ways: a frame the cut finder confirmed, or a frame where most of the grid
  changes that stands alone in time. The second way can report a cut the cut finder does not, on a picture that
  jumps for one frame, so `event_map.shots` can hold more shots than `shots`. A cut the cut finder confirmed is in
  both, on the same frame, even when it comes straight out of a fast-moving shot.
- In a film whose picture starts later than its sound, the map and the cut finder give a cut the same frame and
  time only when the file's timestamps can be read (`timed_by` is `timestamps`). Read at a steady rate, the map
  counts frames from 0 s of the file and the cut finder counts the file's own frames, so their frame numbers
  differ and only their times agree.
- The cut finders have been compared on drawn test patterns only, drawn by the session that ported the newer one. No real reel has been counted by hand against
  either, so which is better on real footage is not known.
- A camera setup is matched by the edges of its background. A shot of a flat wall or a plain card has too few edges
  to match anything, and the same room framed tighter or wider is a different setup.
- Beats are found from the sound alone. Speech with no music has no steady beat and says so. A `beat_confidence`
  under about 0.5 is a weak beat: irregular hits can still give a beat list at a low confidence.
- An onset's `strength` is relative to the strongest onset in the same file, so it cannot be compared between files,
  and steady noise gives many weak onsets. `strong_onsets` keeps those at 0.5 or more.
- The rebuild sheet adds no measurement of its own, so every weakness of the timeline is in it. Its text boxes run
  to `until`, which is only as fine as the frames read. That is half a second in a film of 90 seconds or less. A
  longer film is read at about 180 frames spread evenly over it, so `until`, and each layout's `t`, can be up to 1
  second late at 3 minutes, 3.3 seconds late at 10 minutes and 5 seconds late at 15 minutes or more. Do not time a
  caption in a long film from these alone: check it against the cuts and the event map, which are read on every frame.
- A proposed clip's score says how busy a stretch is against the rest of the same recording. It knows nothing of
  meaning: a strong point made slowly over a still screen scores low. Scores cannot be compared between recordings.
  It has been run on drawn recordings only.
- The match marks (0.92, 0.85 and 0.75) are the ones HyperFrames ships, which its authors call provisional. They
  have been tried here on drawn clips only. SSIM compares pictures frame for frame, so a rebuild that is right but
  one frame late scores low on anything that moves: line it up with `--offset` first. The sound is compared over
  its first 20 seconds only.
- The grade is five numbers about brightness and colour. It does not name a look, and the tolerance HyperFrames uses
  to call two grades the same is, in its own words, still to be calibrated.
- A word's box is tesseract's. Stylised captions, text over a busy moving picture and light text on a coloured
  button can be missed or boxed loosely, and no font, weight or colour is read.
