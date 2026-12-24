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
| `shots` | `count`, `cuts` (seconds), `cuts_per_min`, `length_s` (`median`, `mean`, `min`, `max`), `list`: one entry per shot with `start`, `end`, and when measured `face_share`, `face_height`, `move`, `screen_text`. Cuts come from ffmpeg's scene score at 0.3. |
| `camera_moves` | Per shot that moves: `kind` (`push_in`, `pull_out`, `pan_left`, `pan_right`, `tilt_up`, `tilt_down`), `zoom` (total scale across the shot), `shift_x_share`. Measured by matching consecutive frames (4 a second) for scale and shift. |
| `screen_text` | Words on screen: `t`, `shot`, `text`, `text_area_share`, from tesseract on the middle of each shot and every 3 seconds in long shots. Repeats are dropped. |
| `faces` | `available`, `share_on_face`, `face_height_median` (share of frame height), `eye_line_median` (share from the top), `framing` (`close`, `medium`, `wide`), from OpenCV's frontal face detector about twice a second. |
| `hook` | The first 3 seconds: `window_s` (3.0), `words`, `screen_text`, `cuts`, `face_on_screen`, `move`. |
| `pace` | `words_per_min`, `speech_share`, `pauses_over_0_6s`, `longest_pause_s`, `first_word_s`, `sound_without_words_share` (a rough sign of music or b-roll under no speech). |
| `audio` | `integrated_lufs`, `range_lu`, `true_peak_dbfs` (EBU R128), `silences`, `longest_silence_s`. |
| `frames` | At most two chosen frames kept beside the reading on the machine: `hook` (at 1 second) and `most_text` (the frame with the most screen text). `role`, `t`, `file`. They are not uploaded. |

## A carousel slide or an image

`slide`: `index`, `width`, `height`, `aspect`, `text` (OCR), `text_area_share`, `line_count`, `word_count`, `face`,
`layout` (any of `one_number`, `list`, `text_heavy`, `no_text`, `face`, `image_led`), `colours` (up to five, `hex` and
`share`). A video slide inside a carousel is read as a video.

For a carousel, **the first file's reading covers the whole post**: it adds `post_slides` (every slide in order with
its `sha256`, `kind`, `text`, `layout` and `words_text`) and its `read_md` lists all slides in order, because the card
is tagged from the first file. When the text reader did not finish on any slide, the first file's `unmeasured` names
`screen_text` for the whole post, and that slide's own reading says which one it was. A TikTok photo post's sound is transcribed into the first file's `heard` and
`words_text`, with `post_audio: true`.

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
change (OCR about twice a second, skipping repeated frames, a word misread by a letter counting as the same); and
each spoken sentence. Moments closer than 1.5 s merge and keep every trigger; at most 40 in a reading.

Tags, all rules over what was measured: `trigger:*`, `hook` (first 3 s), `layout:*`, `face:*`, `framing:*`,
`change:large|small` (15% of the picture), `motion:*`, `speech:yes|none`, `ux_signal:*`.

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
