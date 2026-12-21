# Project state

Scope: the Video Compression Engine only (`video_compression/`, the `video-compress` command and its repository skill). The state of the whole repository, including Content Watcher, is in `NOW.md`.

Last verified: 2026-12-21 for the tests (241 on Linux, all pass, 4 skipped) and 2026-11-29 for the code (`video_compression/` last changed on 2026-11-29, when the feedback default moved to the new repository address); 2026-09-15 for the remote readback and the ChatGPT Work discovery below, which could not be re-read on 2026-10-27.

STATE_ROUTE: `docs/STATE.md`

SOURCE_LAYERS: User product requirement, current repository implementation, official ChatGPT Work project and skill discovery documentation.

PRODUCT_TRUTH: A local-first FFmpeg engine that a ChatGPT Work conversation can discover through repository instructions and use to interview, inspect, estimate, compress, verify, and optionally render purpose-aligned clips.

NON_GOALS: Cloud media hosting, automatic source deletion, generative editing, silent uploads, or claiming semantic review without rendering media evidence.

SURFACE_DEPENDENCIES: Chat interview -> local file access -> probe and encoder check -> sample estimate -> optional review pack -> compression -> optional segment rendering -> full verification.

VERTICAL_SLICE: One local source video becomes one smaller verified MP4, with a sample-based size estimate before the full run.

FIRST_SURFACE: Repository-triggered ChatGPT Work conversation, with a complete versioned copy-paste prompt as the fallback entry route.

CURRENT PHASE: Published and remotely verified.

VERIFICATION: Eight tests (of the 241 in the repository, 2026-12-21) pass, including a real FFmpeg compression, review-pack, segment, and full-decode flow plus the full opening-prompt access and safety contract. Repository skill validation and Python package build passed on 2026-09-15 and were not re-run since. A local feedback capture and review-draft canary passes.

REMOTE READBACK: Public repository `krishanraja/video-compression` (renamed `krishanraja/content-watcher` on 2026-10-24; still public, read 2026-12-21), default branch `main`, implementation commit `e5ae0d54acb61898225290e2906f03a005055ced`, with `session-feedback` and `needs-triage` labels present.

NOT VERIFIED: Fresh ChatGPT Work discovery on a separate user's local project. Static discovery paths, the repository skill, and local behavior are verified. The read-only fresh-client canary was not authorized by the host because it would transmit repository content to an external model service.

NEXT ACTION: Run the first real user compression session from `COPY-PASTE-PROMPT.md` using either a permitted cloud-drive URL or an approved local file path, then submit any observed friction through the session learning loop.
