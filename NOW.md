---
repo: krishanraja/content-watcher
product: Content Watcher
as_of: 2026-12-04
head: ef7b665
lifecycle: beta
production_url: none
state_doc: README.md
history_log: docs/history/LOG.md
truth_files: [docs/NORTH_STAR.md]
authority_order: [docs/NORTH_STAR.md, README.md]
steward: https://github.com/krishanraja/ai-harness/blob/main/docs/steward/RUNBOOK.md
---

# Content Watcher (with the Video Compression Engine): where it is right now

## What it is

Content Watcher turns a link Krish pastes (a TikTok, Instagram, YouTube or LinkedIn post) or a file he drops into a full text reading on his own machine, with no model watching it. This repository, `krishanraja/content-watcher` (renamed from `video-compression` on 2026-10-24), holds two things: Content Watcher itself (package `content_watcher`, command `content-watch` with `read`, `fetch`, `timeline`, `audio`, `watch --once`, `doctor` and `config`, plus a Windows installer), and the Video Compression Engine it grew from (package `video_compression`, command `video-compress`), which compresses large videos locally and cuts the useful clips with nothing uploaded.

## Who it is for and why it matters for Mindmake

Krish, and the systems that learn his taste. Posts he saves all day reach the content engine, the taste ledger and Control Center's Inspiration board as text measured on his own machine, so no Claude session spends his subscription watching frames (`docs/BRIEF.md` section 1). His own raw recordings get the same reading and have their best clips cut, ready for the content engine.

Its readings feed the content engine, which is a makeyourmindup product, not a Mindmake one (Ruling, Krish, 2026-10-28: "content-engine, which is not a mindmake product, it's a makeyourmindup product"). The heading above is the fleet's own wording, and it changes only through the docs steward.

## Where it is right now (as of 2026-12-04)

<!-- north-star-state {"week_of":"2026-11-09","week_target":100,"current":60,"current_as_of":"2026-11-19","current_source":"Control Center content_watch_requests joined to content_reads on read_id: links pasted this ISO week, at least 15 minutes old, read within 15 minutes of the paste, read by Control Center","urgency":3,"urgency_reason":"at 60% of this week's target"} --> **North Star number: U3, well behind.** Share of links he pastes that become a card with a full reading within 15 minutes, with no manual step: 60%, against 100% this week. Two experiments a week, growth output doubled.

Lifecycle: beta. Content Watcher is built, merged and installed on both home computers, and pasted links are followed end to end: 18 of 23 requests in `content_watch_requests` reached `read` between 27 October and 12 November (Supabase, read-only count, 2026-11-14). The Video Compression Engine is published and unchanged since 2026-09-15 (`git log -- video_compression`). The detail is in `README.md`.

- The private local speech kernel has an optional sherpa-onnx backend (`transcribe --diarizer sherpa`, `--vad sherpa`; `pip install sherpa-onnx`, never required, defaults unchanged) and `content-watch bench-speech <file> --speakers N`, which runs both diarizers on the same words and writes a local report of speakers, turns, seconds, real-time factor and agreement; nothing is filed, reported or uploaded. (2026-12-04)
- Krish said yes to pulling and to WSL (2026-12-04): the laptop's watcher had already fast-forwarded itself to main, the worker's installed copy was 28 commits behind and was pulled by hand (its service has run clean every minute since), and `content-watch` is installed natively in WSL Ubuntu on the laptop with the turbo model cached inside WSL and Krish's voice enrolled, where 8 minutes of the appointment took 3 min 19 s with him named on his own lines. AGENTS.md says how to call it. Tests: 221 on the worker, all pass, 5 skipped. (2026-12-04)
- Whisper is several times faster for every reading and conversations get speakers (#50), from a session where a 24 minute GP appointment took over 30 minutes to transcribe by hand-assembled scripts. Every reading now uses every core (faster-whisper's default was 4 threads), loads each model once per run and without a network check, and decodes batched at beam 1: on 120 s of a hand-checked recording the old read setting ran 0.7x real time at 41% word error, the new one 1.9x at 30% (README "Transcribing a conversation"). The new `content-watch transcribe` writes a transcript with each line under its speaker from a 26 MB local ONNX voice model with no new dependency, `content-watch voice add` enrols a voice once so later transcripts name it, and on the appointment the whole run took 7 min 24 s in WSL with 88% of words under the same speaker as the hand-checked transcript. (2026-12-04)
- the North Star now names what it serves above it (the Serves line Krish approved on 2026-11-29), so the auditor's vision check can trace its number to the Ikigai or the priority ladder. (2026-11-29)
- Google Drive and Docs links are no longer content-watcher's: Control Center files each one into his folder at save, claimed by control-center-drive and never queued (control-center api/inspiration.ts saveDriveLink), and its quick knock refiles the old ones content-watcher failed (refileDriveLinks), so the 2026-11-15 Next line is done. The prompt, its test and the feedback defaults now name krishanraja/content-watcher, which closes the old-address item under "Do not trust". The README names every consumer of a reading and what each relies on, and its role in the brain; tests/test_cw_audio.py pins music-watcher's `content-watch audio <file> --format wav` route. (2026-11-29)
- **Built and on main** (`git log`, `content_watcher/`): the reading engine, the fetch chains for Instagram, TikTok, YouTube and LinkedIn (`docs/FALLBACKS.md`, `content_watcher/fetch/__init__.py`), the watch loop, `doctor`, and `scripts/install-content-watch.ps1`. Merged as #3, #4, #6, #7 and #8; the build branch is gone.
- **Tests** (run 2026-11-14, `python -m unittest discover -s tests`, Linux container): 197 tests, all pass, 4 skipped. They use fixtures, fake responses and generated media; none reaches a platform. On 2026-10-28 the count was 133, and with faster-whisper, OpenCV and tesseract hidden, as on CI, all passed with 5 skipped.
- **Tested live, from a cloud machine on 2026-10-24** (`docs/FALLBACKS.md`): Instagram's embed player on a reel, a three-video carousel and a photo post, with a full fetch and reading of the reel through `content-watch`; TikWM on a TikTok video and photo post. **Not tested live:** the YouTube and LinkedIn chains (built from the research in `docs/FETCH_METHODS.md`, fixture tests only), Tikmate's download, and any Apify run.
- **Installed on both home computers** (2026-10-24, readback pasted by Krish; not checkable from this repository).
- **Engine routes** (`docs/WATCH_API.md`): recorded as merged in content-engine (#161, 2026-10-24). No live call from a home computer has reached them yet. This repository cannot read content-engine, so the merge is taken from the record.

## What changed recently

- 2026-12-04 content_watcher/read/sherpa.py, content_watcher/bench.py, transcribe and cli options, doctor row, 20 tests with synthetic audio and the sherpa models mocked (241 pass), README "The second speech kernel", docs/FALLBACKS.md; one end-to-end run with the real sherpa-onnx 2.0.3 models on synthetic voices only, so no kernel is proven better yet.
- 2026-12-04 the laptop's Windows watcher stays on Windows Python, emulated, because it reads its keys from Windows Credential Manager and files into the synced Drive folders, neither of which WSL has; only `transcribe` moved to WSL.
- 2026-12-04 `content-watch doctor` now shows `native cpu: no` where an x64 Python runs under emulation on an ARM64 CPU. Krish's Snapdragon laptop is one, and so is its installed watcher, an editable install from the `makeyourmindup\content-watcher` clone on Python 3.12, because CTranslate2 ships no Windows ARM64 build; README says how to run `transcribe` natively in WSL.
- 2026-11-29 still open after the fold, NOW.md's "Do not trust" bullet on the old address, its "Measure the North Star number" item and the duplicate D3 line need removing in a steward pass.
Each change, newest first, is in `docs/history/NOW-changes.md` (moved there verbatim on 2026-10-29). `NOW.md` stays under its byte cap (12,000 bytes, `tests/test_layout.py`).

## What is next and what is waiting on Krish

- Next (2026-12-04): on Lorimer in WSL, `pip install sherpa-onnx` in the content-watcher venv, run `content-watch bench-speech` on the 4 December appointment with `--words` from its transcript, and put the numbers to Krish to keep one kernel.
- **D1 answered** (2026-10-24, "Yes to Drive filing"): fetched media files into his two Drive folders. **D2 answered** ("Apify with $5 cap"). Both are in `docs/DECISIONS.md`.
- **Proved live on 28 October (head `2348567`):** on Surface a pasted Instagram reel, queued again at 08:27:43 UTC, was claimed, fetched, read with its words and reported by 08:29:09, with its one filed copy reused and nothing added to Drive. The YouTube file Krish shared, dropped in Content Inspo at 08:27:29, was read at 08:31:09 (140 s, words heard, 8 shots). Both computers run this head; neither holds a Firefox Instagram session (`session.instagram.none`), so an age-restricted post goes to the paid downloader, through the engine when a machine has no key of its own. content-engine's recordings pass now runs every console task of his with no window (Lorimer 7 of 7; Surface 4, with 3 installed with admin rights waiting on one admin run).
- Checkpoint still open (brief section 10 step 2): read one real saved video from his Inspiration folder and compare its `read.md` token count with the taste ledger's eight 512px frames. Needs the home computer or his go-ahead to read one Drive file.
- **W3.2 stills folder** (Krish's default, 2026-10-29): Drive > Ventures > Active Ventures > makeyourmindup > 4 Growth > Machine stills, id `1ryqrwjUloZwlKjn8UroVb6buwKIAPvwf`. A machine whose synced Drive has it files the stills there; inspirationhouse reads it by that id.
- Measure the North Star number and record it on the first line under "Where it is right now".
- North Star check (2026-12-04): holds.

## Read next

- `docs/NORTH_STAR.md`: the North Star, its number and its weekly ladder.
- `README.md`: what this repository is and how it runs, for both Content Watcher and the compression engine.
- `docs/DECISIONS.md`: Krish's rulings in his words, D1 to D3.
- `docs/FALLBACKS.md`: the chains the code runs, and what was tested live.
- `docs/READ_FORMAT.md`, `docs/WATCH_API.md`: the reading and the routes.
- `docs/FETCH_METHODS.md`: the 2026-10-24 research behind the chains, with prices and open questions.
- `docs/BRIEF.md`: the original build brief, with a status note at its top.
- `docs/STATE.md`: the compression engine's own state record.

## Do not trust

- `docs/BRIEF.md` section 6 (the per-platform methods) and sections 7 to 10 (what to build and in what order): written 2026-10-24 before the build and before Krish asked for every fallback. Superseded the same day by `docs/FETCH_METHODS.md` and then by `docs/FALLBACKS.md`, which is what the code runs. The file carries a status note.
- `docs/FETCH_METHODS.md` "Recommended chain" and "Do not build" lists: research of 2026-10-24. The code follows `docs/FALLBACKS.md` instead where they differ (Instagram's embed player first; Instaloader, cobalt, TikWM and Tikmate included). The file carries a status note.
- `docs/STATE.md`: the compression engine's state only, not the repository's. The repository's state is this file.
- `COPY-PASTE-PROMPT.md` and `video_compression/feedback.py` still name the old address `krishanraja/video-compression`, which `tests/test_prompt_contract.py` pins. Left as it is until the test and the code change together; GitHub should forward the old address to the new one (not re-checked).
