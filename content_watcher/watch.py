"""One watch run: claim pasted links, fetch, file, read, report; then read new hand-dropped files."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import ENGINE_REV, inspiration, session
from .config import Config, state_dir
from .engine import Engine, EngineError, put_upload
from .feedback import feedback_once
from .fetch import apify as paid
from .fetch import fetch
from .filing import FOLDERS, FilingError, file_post
from .post import Post, kind_of, mime_of
from .read.reader import read_path, read_post
from .read.render import render_md
from .state import DROP_RETRY_WAITS_S, DROP_TRIES, State, run_lock

DROP_LIMIT = 3  # hand-dropped files read per run, so a run stays short
# Unread files looked at per run before the engine is asked which it already holds. The folders also hold what the
# other machine and the cloud filed from links, which they read already: on 28 October 2026 each machine re-read
# those, nineteen files of whisper, ffmpeg and tesseract work (and a window for each program) with nothing new to say.
DROP_SCAN = 12
# The longest a run may live. From 25 and 26 October 2026 both home computers stopped logging at 08:00 and a press of
# Run did nothing: a run that never ends holds the scheduled task, which ignores new starts while one is running. A
# run past this logs where it was (stage.<name>), frees the lock and ends, so the next minute's run starts clean.
RUN_DEADLINE_S = 20 * 60
_STAGE = ["start"]


def heartbeat(stage: str) -> None:
    """Where this run is, for the health report the recordings pass sends the engine (content-engine
    scripts/recordings-upload.ps1). A stage name and a time only, never a link or a file name."""
    _STAGE[0] = stage
    try:
        target = state_dir() / "watch.heartbeat"
        target.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        target.write_text(json.dumps({"at": stamp, "stage": stage, "pid": os.getpid()}), encoding="utf-8")
    except OSError:
        pass


def _over_time(counts: Counter, exit_process=os._exit) -> None:
    """The deadline: log the stage the run was stuck in, free the lock, end the process."""
    counts["killed.over_time"] += 1
    counts[f"stage.{_STAGE[0]}"] += 1
    try:
        log_line(counts)
        (state_dir() / "watch.lock").unlink(missing_ok=True)
    finally:
        exit_process(3)


def log_line(counts: Counter) -> Path:
    """The local log: counts and class names only, never a link, a caption or a file name."""
    target = state_dir() / "watch.log"
    target.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with target.open("a", encoding="utf-8") as handle:
        handle.write(stamp + " " + json.dumps(dict(sorted(counts.items())), separators=(",", ":")) + "\n")
    return target


def engine_uploader(engine: Engine, request_id: str, machine: str, put=put_upload):
    """Filing for the cloud backup: the engine opens a Drive session in the lane's folder and the bytes go straight to
    Google, which answers the file's sha256. A different sha256 is a failed copy; nothing is ever deleted."""
    def upload(folder: str, source: Path, sha: str) -> str:
        mime = mime_of(source)
        try:
            answer = engine.upload(request_id, machine, folder=folder, name=source.name, sha256=sha,
                                   size=source.stat().st_size, mime=mime)
            if answer.get("exists"):
                return str(answer["name"])
            filed = put(answer["upload_url"], source, mime)
        except EngineError as failure:
            raise FilingError(failure.status_class) from None
        got = str(filed.get("sha256Checksum") or "").lower()
        if got and got != sha:
            raise FilingError("copy_mismatch")
        return str(filed.get("name") or answer["name"])
    return upload


def handle_request(request: dict, config: Config, engine: Engine, state: State, counts: Counter) -> None:
    request_id = str(request["id"])
    heartbeat("fetch")
    work = state_dir() / "fetch" / request_id
    work.mkdir(parents=True, exist_ok=True)
    try:
        _fetch_file_read(request, request_id, work, config, engine, state, counts)
    finally:
        # Every way out, a refused filing or an engine that stopped answering included: the next try fetches again.
        shutil.rmtree(work, ignore_errors=True)


def _fetch_file_read(request: dict, request_id: str, work: Path, config: Config, engine: Engine, state: State,
                     counts: Counter) -> None:
    with paid.engine_runs(engine, request_id, config.machine):
        result = fetch(request["url"], work, config)
    for attempt in result.attempts:
        counts[f"method.{attempt.method}.{attempt.outcome.split(':')[0]}"] += 1
    if result.post is None:
        engine.report(request_id, config.machine, "failed", status_class=result.status_class)
        counts[f"failed.{result.status_class}"] += 1
        return
    post: Post = result.post
    shape = post.infer_shape()
    remap: dict[str, str] = {}
    heartbeat("file")
    try:
        upload = engine_uploader(engine, request_id, config.machine) if config.filing == "engine" else None
        prior = {m["name"]: m for m in request.get("media") or [] if isinstance(m, dict) and m.get("name")}
        media = file_post(post, config, request.get("lane"), upload, prior=prior, remap=remap)
    except FilingError as failure:
        engine.report(request_id, config.machine, "failed", status_class="other", shape=shape)
        counts[f"failed.filing.{failure.status_class}"] += 1
        return
    engine.report(request_id, config.machine, "filed", shape=shape, media=media)
    counts["filed"] += 1
    heartbeat("read")
    readings = read_post(post.media[0].parent, out=state_dir() / "readings" / request_id,
                         whisper_model=config.whisper_model)
    for reading in readings:
        as_filed(reading, remap)
    inspiration.hand_over_all(readings, config, counts)
    rows = [reading.contract_row() for reading in readings]
    engine.report(request_id, config.machine, "read", shape=shape, media=media, reads=rows)
    for reading in readings:
        state.mark_sent(reading.sha256, ENGINE_REV)
        counts[f"heard.{reading.read.get('heard')}"] += 1
    counts["read"] += 1


def _swap(value, remap: dict):
    if isinstance(value, str):
        return remap.get(value, value)
    if isinstance(value, list):
        return [_swap(item, remap) for item in value]
    if isinstance(value, dict):
        return {key: _swap(item, remap) for key, item in value.items()}
    return value


def as_filed(reading, remap: dict) -> None:
    """A reading of re-fetched bytes stands for the file already filed under the same name: it takes that file's
    hash, everywhere it names one, so its card and its reading stay one."""
    if not remap:
        return
    reading.sha256 = remap.get(reading.sha256, reading.sha256)
    reading.read = _swap(reading.read, remap)
    reading.read_md = render_md(reading.read)


# What a hand-dropped file must be to be read here. A PDF is left to content-engine's inspiration scan, which reads the
# same folder; that scan counts a sound, a video and a picture it cannot take as this list's work
# (apps/control-plane/api/inspiration/_scan.ts, WATCHER_EXT), so the two change together.
DROP_KINDS = ("video", "audio", "image", "text")


def drop_candidates(config: Config, state: State, limit: int = DROP_LIMIT) -> list[tuple[Path, str, str]]:
    """Newest unread files first, stopping at the limit: hashing a Drive file can mean downloading it."""
    files = []
    for folder in FOLDERS:
        value = config.inspo_folder(folder)
        if not value or not Path(value).is_dir():
            continue
        for path in Path(value).iterdir():
            if path.is_file() and not path.name.startswith(".") and kind_of(path) in DROP_KINDS:
                files.append((path.stat().st_mtime, path, folder))
    found = []
    for _mtime, path, folder in sorted(files, key=lambda item: item[0], reverse=True):
        sha = state.sha_of(path)
        if not state.read_sent(sha, ENGINE_REV) and state.drop_tries(sha, ENGINE_REV)[1] <= time.time():
            found.append((path, sha, folder))
            if len(found) >= limit:
                break
    return found


def unheld_drops(config: Config, engine: Engine, state: State, counts: Counter,
                 limit: int = DROP_LIMIT) -> list[tuple[Path, str, str]]:
    """The unread files the engine holds no current reading of, newest first, up to the limit. Each file it already
    holds (the same or a newer revision, or a reading made from a link) is marked read here and never read again. An engine that cannot say (an older one, a failure) leaves the
    files to be read as before; its writes keep a reading made from a link in any case."""
    found = drop_candidates(config, state, DROP_SCAN)
    if not found:
        return []
    try:
        held = engine.held(config.machine, [sha for _path, sha, _folder in found], ENGINE_REV)
    except EngineError:
        counts["drop.held_unknown"] += 1
        return found[:limit]
    left = []
    for path, sha, folder in found:
        if sha in held:
            state.mark_sent(sha, ENGINE_REV)
            counts["drop.held"] += 1
        else:
            left.append((path, sha, folder))
    return left[:limit]


def _give_up_drop(sha: str, state: State, counts: Counter) -> None:
    """Not tried again until ENGINE_REV changes. The count is in the local log and `content-watch doctor` names it."""
    state.mark_sent(sha, ENGINE_REV)
    counts["drop.given_up"] += 1


def read_drops(config: Config, engine: Engine, state: State, counts: Counter, limit: int = DROP_LIMIT) -> None:
    for path, sha, _folder in unheld_drops(config, engine, state, counts, limit):
        tries = state.drop_tries(sha, ENGINE_REV)[0]
        if tries >= DROP_TRIES:
            _give_up_drop(sha, state, counts)  # its last read was killed at the deadline
            continue
        waits = (*DROP_RETRY_WAITS_S, 0)
        state.start_drop(sha, ENGINE_REV, tries + 1, time.time() + waits[tries])
        heartbeat("read_drop")
        try:
            readings = read_path(path, out=state_dir() / "readings" / "drops", whisper_model=config.whisper_model)
        except Exception:  # noqa: BLE001 - one bad file must not stop the run
            counts["drop.read_error"] += 1
            if tries + 1 >= DROP_TRIES:
                _give_up_drop(sha, state, counts)
            continue
        inspiration.hand_over_all(readings, config, counts)
        try:
            engine.read(config.machine, [reading.contract_row() for reading in readings])
        finally:
            state.clear_drop(sha)  # the file reads; an engine that is down is never the file's fault
        for reading in readings:
            state.mark_sent(reading.sha256, ENGINE_REV)
        counts["drop.read"] += 1


def watch_once(config: Config | None = None, engine: Engine | None = None, deadline_s: float = RUN_DEADLINE_S) -> Counter:
    counts: Counter = Counter()
    started = time.monotonic()
    heartbeat("start")
    timer = threading.Timer(deadline_s, _over_time, args=(counts,))
    timer.daemon = True
    timer.start()
    try:
        _watch_once(config, engine, counts, ends=started + deadline_s)
    except Exception as exc:  # noqa: BLE001 - a run that cannot start still logs, by class
        counts[f"run.error.{type(exc).__name__}"] += 1
    finally:
        timer.cancel()
    heartbeat("done")
    counts["seconds"] = int(time.monotonic() - started)
    log_line(counts)
    return counts


SESSION_NOTE_EVERY_S = 60 * 60


def note_sessions(config: Config, counts: Counter, now: float | None = None) -> None:
    """Once an hour, whether this machine holds his signed-in Firefox session for each platform it may use, as a
    count (session.instagram.firefox or session.instagram.none) that the recordings pass carries to the engine. A
    class only: never a profile name or a cookie."""
    now = time.time() if now is None else now
    stamp = state_dir() / "session-note.json"
    try:
        if now - float(json.loads(stamp.read_text(encoding="utf-8")).get("at", 0)) < SESSION_NOTE_EVERY_S:
            return
    except (OSError, ValueError):
        pass
    for platform in config.browser_sessions:
        found = config.cookies.get(platform) or session.signed_in_profile(platform)
        counts[f"session.{platform}.{'firefox' if found else 'none'}"] += 1
    try:
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(json.dumps({"at": now}), encoding="utf-8")
    except OSError:
        pass


def _watch_once(config: Config | None, engine: Engine | None, counts: Counter, ends: float | None = None) -> None:
    config = config or Config.load()
    with run_lock() as got:
        if not got:
            counts["skipped.already_running"] += 1
            return
        engine = engine or Engine(config.engine_url)
        note_sessions(config, counts)
        state = State()
        try:
            heartbeat("claim")
            try:
                requests = engine.claim(config.machine, config.claim_limit)
            except EngineError as failure:
                counts[f"engine.{failure.status_class}"] += 1
                requests = []
            counts["claimed"] += len(requests)
            for request in requests:
                try:
                    handle_request(request, config, engine, state, counts)
                except EngineError as failure:
                    counts[f"engine.{failure.status_class}"] += 1
                except Exception:  # noqa: BLE001 - report a class, never the message
                    counts["request.error"] += 1
                    try:
                        engine.report(str(request["id"]), config.machine, "failed", status_class="other")
                    except EngineError:
                        pass
            # A feedback video he added in Control Center: its own queue, never the Inspiration one (feedback.py).
            heartbeat("feedback")
            feedback_once(config, engine, counts,
                          time_left_s=(ends - time.monotonic()) if ends is not None else RUN_DEADLINE_S)
            # Dropped files only when the engine answered: their readings have nowhere to go otherwise.
            if not any(key.startswith("engine.") for key in counts):
                heartbeat("drops")
                try:
                    read_drops(config, engine, state, counts)
                except EngineError as failure:
                    counts[f"engine.{failure.status_class}"] += 1
        finally:
            state.close()
