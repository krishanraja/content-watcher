---
repo: krishanraja/content-watcher
product: Content Watcher
as_of: 2026-12-25
head: ef7b665
lifecycle: beta
production_url: none
state_doc: NOW.md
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

## Where it is right now (as of 2026-12-25)

<!-- north-star-state {"week_of":"2026-12-21","week_target":100,"current":60,"current_as_of":"2026-11-19","current_source":"Control Center content_watch_requests joined to content_reads on read_id: links pasted this ISO week, at least 15 minutes old, read within 15 minutes of the paste, read by Control Center","urgency":4,"urgency_reason":"the last reading is 32 days old; no link has been pasted since 2026-11-18, so no later week can be measured"} --> **North Star number: U4, far behind.** Share of links he pastes that become a card with a full reading within 15 minutes, with no manual step: 60% on 2026-11-19 (3 of 5 that week), 40 points short of the 100% every week asks for. No link has been pasted since 18 November, so there is nothing newer to measure: a week with no paste is unknown, never zero. The next pasted link measures it.

Lifecycle: beta. Content Watcher is built, merged and installed on the worker and both home computers. All time, 28 links were pasted (27 October to 18 November), 21 became a reading, 19 of them within 15 minutes, and 7 failed (`content_watch_requests` joined to `content_reads`, Supabase, read-only counts, 2026-12-21).

- The two lines in the North Star file that say which of Krish's goals this project helps, and what the project is for, are now plain sentences that make sense to someone who has never seen it. The North Star, its number, target and date are unchanged. (2026-12-25)
- The North Star file now names the goal of Krish's that this repository serves, and says in one line what the repository is there to do. Its North Star, number, target and date are unchanged. (2026-12-25)
- `docs/QUALITY_MANUAL.md` now says, for each part, what good means, the check, the last real result and what to try next. Accuracy on real posts has no mark and no check yet. (2026-12-24)
- A sound file Krish drops in either Inspiration folder is now read like a video's sound is: transcribed on his own machine and sent to the engine. Until 22 December nothing read it, while the content engine's inspiration scan said this repository did. Proven by tests only; no sound has been dropped yet. (2026-12-22)
- A link no longer fails for one bad step: a cut-off download is refused, a dropped connection moves on to the next method, and a pasted article files as its own words. A dropped file that fails once is tried three times over about an hour before it is given up, and `content-watch doctor` counts the ones given up. Every pull request now runs the whole test suite, which none did before. All of this is proven by tests only; no link has gone through it since 18 November. (2026-12-21)
- The path has had no traffic for 33 days: no link since 18 November and no reading stored in any week after that one. Whether it still works today is unproven until a link goes through. (2026-12-21)
- Every Instagram link (9) and YouTube link (11) Krish pasted became a reading. All 7 failures are plain web links, none a post on a supported platform; 5 of them date from 5 November, the private Drive and Docs files that Control Center now files itself (`docs/CAMOUFOX.md`; `docs/history/NOW-changes.md`, 2026-11-29). No TikTok or LinkedIn link has arrived, so those two chains are proven only by fixture tests and the cloud run in `docs/FALLBACKS.md`. (2026-12-21)
- The worker (`cloud-vps`) claims every link first; the home computers are its backup after 15 minutes, and take YouTube links at once because YouTube refuses the worker (Ruling, Krish, 2026-11-15; `AGENTS.md`, "The worker").
- `content-watch transcribe` names who said what in a recording, local only. The optional sherpa-onnx kernel has never been benched on a real recording, so the default stays (README, "The second speech kernel").
- The Video Compression Engine is published; `video_compression/` last changed on 2026-11-29. Its own state is `docs/STATE.md`.
- Tests: 241 run on 2026-12-21 on Linux, all pass, 4 skipped. They use fixtures and generated media; none reaches a platform.

## What changed recently

- 2026-12-24 The pull request suite now runs the spoken-words and PDF tests it had been skipping, scores a 58-word script (at most a quarter wrong), and fails when a tool is missing. A picture the text reader had no time for is now named as unmeasured; it used to be filed as having no text.
- 2026-12-21 The full-suite check exists because fetching, filing and reading could have broken and still merged green.
- 2026-12-21 the documents were checked against the code and the live counts. They still said no home computer had reached the engine routes and that the YouTube chain was untested, when 20 pasted posts had already gone through; and they showed a 32-day-old reading as this week's.
- 2026-12-04 Whisper got several times faster for every reading, and `transcribe` puts each line under its speaker, after a 24 minute recording took over 30 minutes by hand-assembled scripts (#50). `bench-speech` compares the two speaker kernels on the same words (#53).

Every earlier change, newest first, is in `docs/history/NOW-changes.md`. `NOW.md` stays under its byte cap (12,000 bytes, `tests/test_layout.py`).

## What is next and what is waiting on Krish

- Next (2026-12-25): Krish pastes one Instagram and one YouTube post into the Inspiration box on Control Center; done when both rows in `content_watch_requests` read `status: read` with a reading stored within 15 minutes of the paste, which gives this week's number.
- Hold: the speed of a link the worker cannot take. If a pasted link sits unclaimed, a session on the worker runs `content-watch doctor`, then `content-watch watch --once`, and fixes the first line that is not `ok`.
- Hold: the token comparison (`docs/BRIEF.md` section 10, step 2). A session on a home computer reads one saved video from the Inspiration folders and sets its `read.md` token count beside the taste ledger's eight 512px frames; done when both counts are in `docs/DECISIONS.md`.
- Hold: which speaker kernel is the default. A session on the machine holding a real recording runs `content-watch bench-speech <file> --speakers N`; Krish then picks from its numbers.
- Hold: the 2026-12-20 step "verify that the repository administration publisher sees no pending changes" is not confirmed. Its last change landed as #64 on 2026-12-20 and no pull request is open; a session in ai-harness clears it by running the publisher's own check for this repository.
- North Star check (2026-12-25): holds.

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
- `docs/history/NOW-changes.md` and every dated count in `docs/DECISIONS.md`: records of their day. The live counts are in this file.
