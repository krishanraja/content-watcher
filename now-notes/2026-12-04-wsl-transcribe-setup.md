Status: Krish said yes to pulling and to WSL (2026-12-04): the laptop's watcher had already fast-forwarded itself to main, the worker's installed copy was 28 commits behind and was pulled by hand (its service has run clean every minute since), and `content-watch` is installed natively in WSL Ubuntu on the laptop with the turbo model cached inside WSL and Krish's voice enrolled, where 8 minutes of the appointment took 3 min 19 s with him named on his own lines. AGENTS.md says how to call it. Tests: 221 on the worker, all pass, 5 skipped.

Changed: the laptop's Windows watcher stays on Windows Python, emulated, because it reads its keys from Windows Credential Manager and files into the synced Drive folders, neither of which WSL has; only `transcribe` moved to WSL.

Next: check Krish's other home computer, which the laptop cannot reach: `content-watch doctor` there should show a `speakers` row, and if it does not, run `scripts/update-content-watch.ps1` there.

North Star check (2026-12-04): holds.
