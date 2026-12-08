"""Durable, local receipts and a serial no-shell FFmpeg stage runner.

This module owns only caller-configured local asset/output/state paths. It has
no network or registry integrations. A process that is still running, or whose
completion cannot be proven after interruption, is never started again
automatically.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import selectors
import signal
import sqlite3
import stat
import subprocess
import threading
import time
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path
from typing import Any, Mapping

from .render import ManifestError, bind_and_verify_assets, compile_ffmpeg_plan


class JobError(RuntimeError):
    """Base error for durable job operations."""


class IdentityConflict(JobError):
    """An existing immutable job identity was submitted with different inputs."""


class StageBlocked(JobError):
    """The next stage cannot safely run from its current durable state."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_source_video_profile(video: Mapping[str, Any], *, slot_id: str) -> dict[str, Any]:
    """Enforce a conservative mechanical decode envelope and normalize probe facts.

    This is a resource/decoder safety envelope, not a claim that the source
    matches an unavailable editorial registry profile.
    """
    if not isinstance(video, Mapping):
        raise JobError(f"{slot_id} source video profile is malformed")
    codec = video.get("codec_name")
    width, height = video.get("width"), video.get("height")
    if (not isinstance(codec, str) or not codec.strip() or len(codec) > 64
            or type(width) is not int or type(height) is not int
            or width < 16 or height < 16 or width > 7680 or height > 4320
            or width * height > 33_177_600):
        raise JobError(f"{slot_id} source dimensions or codec are outside the supported probe envelope")
    fps: Fraction | None = None
    for raw in (video.get("avg_frame_rate"), video.get("r_frame_rate")):
        if not isinstance(raw, str) or not raw.strip():
            continue
        try:
            candidate = Fraction(raw)
        except (ValueError, ZeroDivisionError):
            continue
        if 1 <= float(candidate) <= 120:
            fps = candidate
            break
    if fps is None:
        raise JobError(f"{slot_id} source frame rate is missing or outside 1 to 120 fps")
    return {
        "codec_name": codec,
        "width": width,
        "height": height,
        "pixel_format": video.get("pix_fmt"),
        "frame_rate": f"{fps.numerator}/{fps.denominator}",
        "frame_rate_fps": float(fps),
    }


def validate_final_output_probe(payload: Mapping[str, Any], manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Require the final MP4 to match the declared codec, size, fps and duration."""
    if not isinstance(payload, Mapping) or not isinstance(manifest, Mapping):
        raise JobError("ffprobe result or bound manifest is malformed")
    streams = payload.get("streams")
    fmt = payload.get("format")
    if not isinstance(streams, list) or not isinstance(fmt, Mapping):
        raise JobError("ffprobe result lacks streams or container duration")
    videos = [stream for stream in streams
              if isinstance(stream, Mapping) and stream.get("codec_type") == "video"]
    audios = [stream for stream in streams
              if isinstance(stream, Mapping) and stream.get("codec_type") == "audio"]
    if len(videos) != 1 or len(audios) != 1:
        raise JobError("final MP4 must contain exactly one video and one audio stream")
    video, audio = videos[0], audios[0]
    export = manifest.get("export")
    try:
        if not isinstance(export, Mapping):
            raise ValueError("export profile missing")
        actual_fps = Fraction(str(video.get("r_frame_rate", "")))
        expected_fps = Fraction(int(export["fps"]), 1)
        duration = float(fmt.get("duration"))
        audio_duration = float(manifest["shared_media"]["audio"]["duration_s"])
        declared_tolerance = float(manifest.get("duration_tolerance_s", 0.05))
        width, height = int(export["width"]), int(export["height"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        raise JobError("ffprobe final media measurements are malformed") from None
    if (video.get("codec_name") != "h264" or audio.get("codec_name") != "aac"
            or video.get("width") != width or video.get("height") != height
            or actual_fps != expected_fps):
        raise JobError("final MP4 codec, dimensions, or frame rate differ from the approved export profile")
    tolerance = max(declared_tolerance, 0.15)
    measured_audio_duration = _stream_duration_seconds(audio)
    if (not math.isfinite(duration) or not math.isfinite(audio_duration)
            or not math.isfinite(declared_tolerance) or declared_tolerance < 0
            or abs(duration - audio_duration) > tolerance):
        raise JobError("final MP4 duration differs from the prepared narration")
    if (measured_audio_duration is None
            or abs(measured_audio_duration - audio_duration) > tolerance):
        raise JobError("final audio stream duration differs from the prepared narration")
    return {
        "format_name": str(fmt.get("format_name", "")),
        "duration_seconds": duration,
        "video_codec": video["codec_name"],
        "video_width": width,
        "video_height": height,
        "video_frame_rate": f"{actual_fps.numerator}/{actual_fps.denominator}",
        "audio_codec": audio["codec_name"],
        "audio_stream_duration_seconds": measured_audio_duration,
        "duration_tolerance_seconds": tolerance,
    }


def probe_source_media(path: str | Path, *, ffprobe_bin: str = "ffprobe",
                       timeout_seconds: float = 20.0) -> dict[str, Any]:
    """Measure one bound media file with a fixed, time-limited ffprobe call."""
    source = Path(path)
    if source.is_symlink() or not source.is_file():
        raise JobError("source media must be a regular file")
    command = [
        ffprobe_bin, "-v", "error", "-show_entries",
        "stream=codec_type,codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,duration,duration_ts,time_base,sample_rate,channels",
        "-show_entries", "format=format_name,duration", "-of", "json", str(source),
    ]
    try:
        returncode, stdout, _ = _bounded_probe_call(
            command, timeout_seconds=timeout_seconds, stdout_limit=65_536, stderr_limit=4_096)
    except (OSError, subprocess.TimeoutExpired, JobError) as exc:
        if isinstance(exc, JobError):
            raise
        raise JobError(f"bounded source ffprobe failed ({type(exc).__name__})") from None
    if returncode != 0:
        raise JobError("ffprobe rejected source media or exceeded its output bound")
    try:
        payload = json.loads(stdout)
        streams = payload["streams"]
        container = payload["format"]
        duration = float(container["duration"])
    except (TypeError, KeyError, ValueError, json.JSONDecodeError, OverflowError):
        raise JobError("ffprobe returned malformed source measurements") from None
    if (not isinstance(streams, list) or not isinstance(container, Mapping)
            or not math.isfinite(duration) or duration <= 0
            or not isinstance(container.get("format_name"), str)):
        raise JobError("ffprobe source measurements are incomplete")
    normalized: list[dict[str, Any]] = []
    for stream in streams:
        if not isinstance(stream, Mapping) or stream.get("codec_type") not in {"audio", "video"}:
            continue
        row: dict[str, Any] = {
            "codec_type": stream["codec_type"],
            "codec_name": stream.get("codec_name"),
        }
        stream_duration = _stream_duration_seconds(stream)
        if stream_duration is not None:
            row["duration_seconds"] = stream_duration
        for key in ("width", "height", "pix_fmt", "r_frame_rate", "avg_frame_rate", "sample_rate", "channels"):
            if key in stream:
                row[key] = stream[key]
        for key in ("duration_ts", "time_base"):
            if key in stream:
                row[key] = stream[key]
        normalized.append(row)
    return {"format_name": container["format_name"], "duration_seconds": duration,
            "streams": normalized}


def _stream_duration_seconds(stream: Mapping[str, Any]) -> float | None:
    """Return a measured stream duration without substituting container duration."""
    try:
        if stream.get("duration") not in (None, "N/A"):
            duration = float(stream["duration"])
        elif stream.get("duration_ts") not in (None, "N/A") and stream.get("time_base"):
            duration = float(Fraction(str(stream["duration_ts"]))
                             * Fraction(str(stream["time_base"])))
        else:
            return None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    return duration if math.isfinite(duration) and duration > 0 else None


def _bounded_probe_call(command: list[str], *, timeout_seconds: float,
                        stdout_limit: int, stderr_limit: int) -> tuple[int, bytes, bytes]:
    """Read bounded ffprobe pipes concurrently and terminate on time or size limits."""
    if timeout_seconds <= 0 or stdout_limit <= 0 or stderr_limit <= 0:
        raise JobError("ffprobe bounds must be positive")
    process = subprocess.Popen(command, shell=False, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               close_fds=True)
    assert process.stdout is not None and process.stderr is not None
    selector = selectors.DefaultSelector()
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    limits = {"stdout": stdout_limit, "stderr": stderr_limit}
    streams = {"stdout": process.stdout, "stderr": process.stderr}
    for name, stream in streams.items():
        os.set_blocking(stream.fileno(), False)
        selector.register(stream, selectors.EVENT_READ, name)
    deadline = time.monotonic() + timeout_seconds
    try:
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(command, timeout_seconds)
            for key, _ in selector.select(remaining):
                name = key.data
                allowance = limits[name] - len(buffers[name])
                chunk = os.read(key.fd, min(8_192, allowance + 1))
                if not chunk:
                    selector.unregister(key.fileobj)
                    key.fileobj.close()
                    continue
                buffers[name].extend(chunk)
                if len(buffers[name]) > limits[name]:
                    raise JobError(f"ffprobe {name} exceeded its output bound")
        returncode = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        return returncode, bytes(buffers["stdout"]), bytes(buffers["stderr"])
    except (OSError, subprocess.TimeoutExpired, JobError):
        if process.poll() is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            process.wait()
        raise
    finally:
        selector.close()
        for stream in streams.values():
            if not stream.closed:
                stream.close()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _proc_start_identity(pid: int) -> str | None:
    """Return Linux /proc start ticks, which disambiguate PID reuse."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
        # comm is parenthesized and may itself contain spaces or ')'.
        fields_after_comm = stat[stat.rfind(")") + 2:].split()
        return fields_after_comm[19]  # proc stat field 22 (starttime)
    except (OSError, IndexError, ValueError):
        return None


def _file_observation(path_text: str, *, include_hash: bool = True) -> dict[str, Any]:
    path = Path(path_text)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {"exists": False}
    except OSError as exc:
        return {"exists": None, "error": type(exc).__name__}
    if not path.is_file() or path.is_symlink():
        return {"exists": True, "regular_file": False,
                "size_bytes": info.st_size, "mode": info.st_mode,
                "device": info.st_dev, "inode": info.st_ino,
                "mtime_ns": info.st_mtime_ns}
    result = {"exists": True, "regular_file": True, "size_bytes": info.st_size,
              "device": info.st_dev, "inode": info.st_ino,
              "mtime_ns": info.st_mtime_ns}
    if not include_hash:
        return result
    try:
        result["sha256"] = _sha256_file(path)
        return result
    except OSError as exc:
        return {"exists": True, "regular_file": True,
                "size_bytes": info.st_size, "device": info.st_dev,
                "inode": info.st_ino, "mtime_ns": info.st_mtime_ns,
                "error": type(exc).__name__}


def _private_asset_root(path_text: str | Path) -> Path:
    """Require a canonical, runtime-owned mode-0700 asset root."""
    supplied = Path(path_text).expanduser()
    if ".." in supplied.parts:
        raise ValueError("asset_root must not contain parent traversal")
    candidate = supplied if supplied.is_absolute() else Path.cwd() / supplied
    candidate = Path(os.path.abspath(candidate))
    current = Path(candidate.anchor)
    for part in candidate.parts[1:]:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except OSError as exc:
            raise ValueError("asset_root path components must already exist") from exc
        if stat.S_ISLNK(mode):
            raise ValueError("asset_root must not contain symlink path components")
    try:
        resolved = candidate.resolve(strict=True)
        metadata = candidate.stat()
    except OSError as exc:
        raise ValueError("asset_root must be an existing directory") from exc
    if resolved != candidate or not stat.S_ISDIR(metadata.st_mode):
        raise ValueError("asset_root must be a canonical directory")
    if metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o700:
        raise ValueError("asset_root must be owned by the runtime user with mode 0700")
    return candidate


class JobRunner:
    """Create and run immutable manifest jobs under explicit local roots.

    ``asset_root`` and ``output_root`` are deployment configuration. The
    manifest may name only relative assets beneath the former and an output
    beneath the latter; arbitrary remote paths and URLs are not accepted.
    ``state_path`` must be a durable SQLite file, never ``:memory:``.
    """

    def __init__(self, state_path: str | Path, *, asset_root: str | Path,
                 output_root: str | Path, ffmpeg_bin: str = "ffmpeg",
                 ffprobe_bin: str = "ffprobe", stage_timeout_seconds: int = 900,
                 max_output_bytes: int = 536_870_912,
                 max_output_store_bytes: int = 17_179_869_184) -> None:
        if str(state_path) == ":memory:":
            raise ValueError("state_path must be a durable SQLite file")
        self.state_path = Path(state_path).expanduser().absolute()
        if self.state_path.exists() and self.state_path.is_symlink():
            raise ValueError("state_path must not be a symlink")
        if not self.state_path.parent.is_dir():
            raise ValueError("state_path parent directory must already exist")
        self.asset_root = _private_asset_root(asset_root)
        self.output_root = Path(output_root).resolve(strict=True)
        if not self.asset_root.is_dir() or not self.output_root.is_dir():
            raise ValueError("asset_root and output_root must be existing directories")
        if not isinstance(ffmpeg_bin, str) or not ffmpeg_bin.strip():
            raise ValueError("ffmpeg_bin must be a non-empty configured executable name")
        if not isinstance(ffprobe_bin, str) or not ffprobe_bin.strip():
            raise ValueError("ffprobe_bin must be a non-empty configured executable name")
        if type(stage_timeout_seconds) is not int or not 1 <= stage_timeout_seconds <= 3600:
            raise ValueError("stage_timeout_seconds must be an integer from 1 through 3600")
        if type(max_output_bytes) is not int or not 1_048_576 <= max_output_bytes <= 8_589_934_592:
            raise ValueError("max_output_bytes must be between 1 MiB and 8 GiB")
        if type(max_output_store_bytes) is not int or not 1_048_576 <= max_output_store_bytes <= 274_877_906_944:
            raise ValueError("max_output_store_bytes must be between 1 MiB and 256 GiB")
        self.ffmpeg_bin = ffmpeg_bin
        self.ffprobe_bin = ffprobe_bin
        self.stage_timeout_seconds = stage_timeout_seconds
        self.max_output_bytes = max_output_bytes
        self.max_output_store_bytes = max_output_store_bytes
        # This service owns one worker process and one output tree. Serialize
        # stages so concurrent API requests cannot race capacity admission.
        self._stage_run_lock = threading.Lock()
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.state_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=30000")
        connection.execute("PRAGMA synchronous=FULL")
        return connection

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    content_id TEXT NOT NULL,
                    style_id TEXT NOT NULL,
                    edit_revision TEXT NOT NULL,
                    input_sha256 TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    bound_manifest_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    state TEXT NOT NULL,
                    last_error TEXT
                );
                CREATE TABLE IF NOT EXISTS stages (
                    job_id TEXT NOT NULL REFERENCES jobs(job_id),
                    ordinal INTEGER NOT NULL,
                    stage_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    argv_json TEXT,
                    output_path TEXT,
                    attempt_count INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT,
                    finished_at TEXT,
                    pid INTEGER,
                    proc_start_identity TEXT,
                    exit_code INTEGER,
                    output_size_bytes INTEGER,
                    output_sha256 TEXT,
                    observation_json TEXT,
                    error TEXT,
                    PRIMARY KEY(job_id, stage_name),
                    UNIQUE(output_path)
                );
                CREATE INDEX IF NOT EXISTS stages_job_ordinal
                    ON stages(job_id, ordinal);
            """)

    def create_or_get(self, manifest: Mapping[str, Any], *,
                      edit_revision: str) -> dict[str, Any]:
        """Persist a job once, returning the existing receipt for an exact replay."""
        if not isinstance(edit_revision, str) or not edit_revision.strip():
            raise ValueError("edit_revision must be a non-empty accepted revision")
        raw_manifest = _canonical(dict(manifest))
        input_digest = _digest_bytes(raw_manifest.encode("utf-8"))
        identity = {
            "content_id": manifest.get("content_id"),
            "style_id": manifest.get("style_id"),
            "edit_revision": edit_revision,
        }
        job_id = "er-" + _digest_bytes(_canonical(identity).encode("utf-8"))[:32]

        with self._connect() as db:
            existing = db.execute("SELECT input_sha256 FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if existing:
            if existing["input_sha256"] != input_digest:
                raise IdentityConflict(
                    "immutable (content_id, style_id, edit_revision) already has different input")
            return self.status(job_id)

        # Hashing and ffprobe run outside SQLite's write transaction so status
        # reads and unrelated receipt work do not wait on media inspection.
        try:
            bound = bind_and_verify_assets(manifest, asset_root=self.asset_root,
                                           output_root=self.output_root)
            source_probes = self._measure_source_assets(bound)
            bound["source_probes"] = source_probes
            bound["shared_media"]["audio"]["duration_s"] = (
                source_probes["audio"]["duration_seconds"])
            plan = tuple(
                (*command[:-1], "-fs", str(self.max_output_bytes), command[-1])
                for command in compile_ffmpeg_plan(bound)
            )
        except (ManifestError, OSError, JobError) as exc:
            with self._connect() as db:
                existing = db.execute("SELECT input_sha256 FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if existing and existing["input_sha256"] == input_digest:
                return self.status(job_id)
            if existing:
                raise IdentityConflict(
                    "immutable (content_id, style_id, edit_revision) already has different input") from exc
            raise JobError(f"manifest preflight failed: {exc}") from exc
        if not plan:
            raise JobError("validated render plan is empty")
        bound_json = _canonical(bound)
        now = _now()

        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT input_sha256 FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if existing:
                if existing["input_sha256"] != input_digest:
                    db.execute("ROLLBACK")
                    raise IdentityConflict(
                        "immutable (content_id, style_id, edit_revision) already has different input")
                db.execute("COMMIT")
                return self.status(job_id)
            db.execute("""INSERT INTO jobs(job_id, content_id, style_id, edit_revision,
                         input_sha256, manifest_json, bound_manifest_json, created_at,
                         updated_at, state) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                       (job_id, identity["content_id"], identity["style_id"], edit_revision,
                        input_digest, raw_manifest, bound_json, now, now, "PENDING"))
            for ordinal, argv in enumerate(plan, start=1):
                command = list(argv)
                command[0] = self.ffmpeg_bin
                output_path = command[-1]
                self._verify_output_target(output_path)
                db.execute("""INSERT INTO stages(job_id, ordinal, stage_name, status,
                             argv_json, output_path) VALUES(?,?,?,?,?,?)""",
                           (job_id, ordinal, f"render_{ordinal:02d}", "PENDING",
                            _canonical(command), output_path))
            db.execute("""INSERT INTO stages(job_id, ordinal, stage_name, status,
                         observation_json) VALUES(?,?,?,?,?)""",
                       (job_id, 0, "preflight", "SUCCEEDED",
                        _canonical({"input_manifest_sha256": input_digest,
                                    "asset_root": str(self.asset_root),
                                    "output_root": str(self.output_root),
                                    "max_output_bytes_per_stage": self.max_output_bytes,
                                    "max_output_store_bytes": self.max_output_store_bytes,
                                    "source_probes": source_probes})))
            db.execute("UPDATE jobs SET updated_at=? WHERE job_id=?", (now, job_id))
            db.execute("COMMIT")
        return self.status(job_id)

    def _measure_source_assets(self, bound_manifest: Mapping[str, Any]) -> dict[str, Any]:
        """Bind render timing to measured source streams, not manifest claims."""
        measured_clips: list[dict[str, Any]] = []
        for slot in bound_manifest["slots"]:
            if not slot["occupied"]:
                continue
            clip = slot["clip"]
            probe = probe_source_media(clip["path"], ffprobe_bin=self.ffprobe_bin)
            videos = [stream for stream in probe["streams"]
                      if stream["codec_type"] == "video"]
            if len(videos) != 1:
                raise JobError(f"{slot['slot_id']} source must contain exactly one video stream")
            video = videos[0]
            if "duration_seconds" not in video:
                raise JobError(f"{slot['slot_id']} source video has no measurable stream duration")
            profile = validate_source_video_profile(video, slot_id=slot["slot_id"])
            actual_duration = video["duration_seconds"]
            try:
                declared_duration = float(clip["source_duration_s"])
                trim_out = float(clip["trim_out_s"])
            except (TypeError, ValueError, KeyError, OverflowError):
                raise JobError(f"{slot['slot_id']} declared source timing is malformed") from None
            if (abs(declared_duration - actual_duration) > 0.5
                    or trim_out > actual_duration + 0.03):
                raise JobError(f"{slot['slot_id']} declared duration or trim differs from probed video")
            measured_clips.append({
                "slot_id": slot["slot_id"],
                "duration_seconds": actual_duration,
                **profile,
            })

        audio_ref = bound_manifest["shared_media"]["audio"]
        audio_probe = probe_source_media(audio_ref["path"], ffprobe_bin=self.ffprobe_bin)
        audio_streams = [stream for stream in audio_probe["streams"]
                         if stream["codec_type"] == "audio"]
        if len(audio_streams) != 1:
            raise JobError("shared narration must contain exactly one audio stream")
        audio = audio_streams[0]
        if "duration_seconds" not in audio:
            raise JobError("shared narration has no measurable audio-stream duration")
        actual_audio_duration = audio["duration_seconds"]
        declared_audio_duration = float(audio_ref["duration_s"])
        declared_tolerance = max(float(bound_manifest.get("duration_tolerance_s", 0.05)), 0.15)
        if abs(declared_audio_duration - actual_audio_duration) > declared_tolerance:
            raise JobError("declared narration duration differs from probed audio")
        return {
            "clips": measured_clips,
            "audio": {
                "duration_seconds": actual_audio_duration,
                "codec_name": audio["codec_name"],
                "sample_rate": audio.get("sample_rate"),
                "channels": audio.get("channels"),
            },
        }

    def run(self, job_id: str) -> dict[str, Any]:
        """Run pending stages serially; stop at first failure or uncertain result."""
        self._assert_job_id(job_id)
        with self._stage_run_lock:
            while True:
                current = self.status(job_id)
                render_stages = [stage for stage in current["stages"]
                                 if stage["stage_name"].startswith("render_")]
                pending = next((stage for stage in render_stages
                                if stage["status"] == "PENDING"), None)
                if pending is None:
                    return self.status(job_id)
                earlier = render_stages[:pending["ordinal"] - 1]
                if any(stage["status"] != "SUCCEEDED" for stage in earlier):
                    raise StageBlocked("prior render stage is not durably accepted")
                self._run_stage(job_id, pending["stage_name"])

    def _run_stage(self, job_id: str, stage_name: str) -> None:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM stages WHERE job_id=? AND stage_name=?",
                             (job_id, stage_name)).fetchone()
            if row is None or row["status"] != "PENDING":
                db.execute("ROLLBACK")
                raise StageBlocked("stage is not pending; reconcile before any retry")
            command = json.loads(row["argv_json"])
            target = Path(row["output_path"])
            self._verify_output_target(str(target))
            used_output_bytes = self._measure_output_store()
            available_output_bytes = self.max_output_store_bytes - used_output_bytes
            if available_output_bytes <= 0:
                db.execute("ROLLBACK")
                raise StageBlocked("output store capacity is exhausted; no render stage was started")
            stage_output_cap = min(self.max_output_bytes, available_output_bytes)
            try:
                cap_index = command.index("-fs")
                command[cap_index + 1] = str(stage_output_cap)
            except (ValueError, IndexError, TypeError):
                db.execute("ROLLBACK")
                raise StageBlocked("render stage lacks its durable output-size guard") from None
            if target.exists() or target.is_symlink():
                observation = _file_observation(str(target))
                db.execute("UPDATE stages SET status='UNCERTAIN', observation_json=?, "
                           "error=? WHERE job_id=? AND stage_name=?",
                           (_canonical(observation), "output existed before stage admission",
                            job_id, stage_name))
                self._update_job_state(db, job_id)
                db.execute("COMMIT")
                raise StageBlocked("stage output already exists; no overwrite or retry")
            self._verify_inputs_for_stage(db, job_id, row["ordinal"])
            now = _now()
            db.execute("UPDATE stages SET status='RUNNING', attempt_count=attempt_count+1, "
                       "started_at=?, finished_at=NULL, pid=NULL, proc_start_identity=NULL, "
                       "exit_code=NULL, output_size_bytes=NULL, output_sha256=NULL, error=NULL, "
                       "argv_json=? "
                       "WHERE job_id=? AND stage_name=?",
                       (now, _canonical(command), job_id, stage_name))
            db.execute("UPDATE jobs SET state='RUNNING', updated_at=?, last_error=NULL WHERE job_id=?",
                       (now, job_id))
            db.execute("COMMIT")
        finally:
            db.close()

        try:
            # The only process launch path uses an argv vector and shell=False.
            process = subprocess.Popen(command, shell=False, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True, close_fds=True)
        except OSError as exc:
            self._finish_stage(job_id, stage_name, exit_code=None,
                               error=f"process launch failed: {type(exc).__name__}",
                               definitely_not_started=True)
            raise JobError("FFmpeg could not be started; inspect the durable stage receipt") from exc

        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE stages SET pid=?, proc_start_identity=? WHERE job_id=? AND stage_name=? "
                       "AND status='RUNNING'",
                       (process.pid, _proc_start_identity(process.pid), job_id, stage_name))
            db.execute("COMMIT")
        try:
            exit_code = process.wait(timeout=self.stage_timeout_seconds)
        except subprocess.TimeoutExpired:
            try:
                process.terminate()
            except OSError:
                pass
            try:
                process.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                    process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self._mark_uncertain(job_id, stage_name,
                                 f"FFmpeg exceeded {self.stage_timeout_seconds}s; output requires reconciliation")
            raise StageBlocked("render stage timed out; reconcile its output before any retry")
        except KeyboardInterrupt:
            try:
                process.send_signal(signal.SIGTERM)
                process.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    process.kill()
                    process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            self._mark_uncertain(job_id, stage_name, "runner interrupted while process result was in flight")
            raise
        except BaseException as exc:
            self._mark_uncertain(job_id, stage_name,
                                 f"runner lost process result: {type(exc).__name__}")
            raise
        output_probe = None
        probe_error = None
        if exit_code == 0:
            try:
                output_size = target.stat().st_size
            except OSError:
                output_size = 0
            try:
                total_output_bytes = self._measure_output_store()
            except JobError:
                total_output_bytes = self.max_output_store_bytes + 1
            if (output_size >= stage_output_cap
                    or total_output_bytes > self.max_output_store_bytes):
                self._mark_uncertain(
                    job_id, stage_name,
                    "FFmpeg output reached its file/store cap; reconcile before retry",
                )
                raise StageBlocked("render output reached its configured size/file-store cap; reconcile before retry")
        if stage_name == "render_05" and exit_code == 0:
            try:
                output_probe = self._probe_final_output(job_id, str(target))
            except JobError as exc:
                probe_error = str(exc)
        self._finish_stage(job_id, stage_name, exit_code=exit_code,
                           error=probe_error or (None if exit_code == 0
                                                 else f"ffmpeg exited with code {exit_code}"),
                           output_probe=output_probe)
        result = self.status(job_id)
        completed = next(stage for stage in result["stages"] if stage["stage_name"] == stage_name)
        if completed["status"] != "SUCCEEDED":
            raise StageBlocked(f"{stage_name} ended as {completed['status']}; reconcile before retry")

    def _probe_final_output(self, job_id: str, output_path: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT bound_manifest_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if row is None:
            raise JobError("final output has no durable manifest")
        try:
            manifest = json.loads(row["bound_manifest_json"])
            command = [
                self.ffprobe_bin, "-v", "error", "-show_entries",
                "stream=codec_type,codec_name,width,height,r_frame_rate,duration,duration_ts,time_base",
                "-show_entries", "format=format_name,duration", "-of", "json", output_path,
            ]
            returncode, stdout, _ = _bounded_probe_call(
                command, timeout_seconds=30, stdout_limit=65_536, stderr_limit=4_096)
        except (OSError, subprocess.TimeoutExpired, JobError) as exc:
            if isinstance(exc, JobError):
                raise
            raise JobError(f"bounded ffprobe failed ({type(exc).__name__})") from None
        if returncode != 0:
            raise JobError("ffprobe rejected the final MP4")
        try:
            payload = json.loads(stdout)
        except (TypeError, json.JSONDecodeError):
            raise JobError("ffprobe returned malformed JSON") from None
        return validate_final_output_probe(payload, manifest)

    def _verify_inputs_for_stage(self, db: sqlite3.Connection, job_id: str,
                                 ordinal: int) -> None:
        job = db.execute("SELECT bound_manifest_json FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        manifest = json.loads(job["bound_manifest_json"])
        # The stage may consume any original media in its filter/encode graph.
        # Recheck every source digest before each stage, plus the previous scratch
        # result when one exists.
        references: list[tuple[str, str]] = []
        for slot in manifest["slots"]:
            if slot["occupied"]:
                references.append((slot["clip"]["path"], slot["clip"]["sha256"]))
        for key in ("audio", "subtitle"):
            media = manifest["shared_media"][key]
            references.append((media["path"], media["sha256"]))
        for path_text, expected in references:
            path = Path(path_text)
            try:
                resolved = path.resolve(strict=True)
                if (path.is_symlink() or not resolved.is_relative_to(self.asset_root)
                        or not resolved.is_file() or _sha256_file(resolved) != expected):
                    raise StageBlocked(f"input bytes changed or disappeared: {path.name}")
            except OSError as exc:
                raise StageBlocked(f"input cannot be verified: {path.name}") from exc
        if ordinal > 1:
            previous = db.execute("SELECT output_path, output_sha256, status FROM stages "
                                  "WHERE job_id=? AND ordinal=?", (job_id, ordinal - 1)).fetchone()
            if not previous or previous["status"] != "SUCCEEDED":
                raise StageBlocked("previous render stage lacks an accepted output receipt")
            observed = _file_observation(previous["output_path"])
            if (not observed.get("regular_file") or
                    observed.get("sha256") != previous["output_sha256"]):
                self._set_stage_uncertain(db, job_id, f"render_{ordinal - 1:02d}", observed,
                                          "previous stage output changed before dependent stage")
                self._update_job_state(db, job_id)
                db.execute("COMMIT")
                raise StageBlocked("previous stage output no longer matches its receipt")

    def _verify_output_target(self, path_text: str) -> None:
        target = Path(path_text)
        try:
            parent = target.parent.resolve(strict=True)
        except OSError as exc:
            raise StageBlocked("output parent directory is missing or inaccessible") from exc
        if not parent.is_relative_to(self.output_root) or not parent.is_dir():
            raise StageBlocked("output parent is outside the configured output root")
        if not target.resolve(strict=False).is_relative_to(self.output_root):
            raise StageBlocked("output path resolves outside the configured output root")

    def _measure_output_store(self) -> int:
        """Count regular files below the dedicated output root without following links."""
        total = 0
        def fail_walk(error: OSError) -> None:
            raise JobError("output store traversal failed closed") from error

        for base, directories, filenames in os.walk(
                self.output_root, followlinks=False, onerror=fail_walk):
            base_path = Path(base)
            for name in directories:
                info = (base_path / name).lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                    raise JobError("output store contains a non-directory or symbolic link")
            for name in filenames:
                info = (base_path / name).lstat()
                if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                    raise JobError("output store contains a non-regular file")
                total += info.st_size
        return total

    def _finish_stage(self, job_id: str, stage_name: str, *, exit_code: int | None,
                      error: str | None, definitely_not_started: bool = False,
                      output_probe: Mapping[str, Any] | None = None) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT output_path FROM stages WHERE job_id=? AND stage_name=?",
                             (job_id, stage_name)).fetchone()
            observation = _file_observation(row["output_path"])
            if output_probe is not None:
                observation["ffprobe"] = dict(output_probe)
            status = "SUCCEEDED" if (exit_code == 0 and observation.get("regular_file")
                                      and observation.get("size_bytes", 0) > 0
                                      and "sha256" in observation
                                      and (stage_name != "render_05" or output_probe is not None)) else "FAILED"
            if (exit_code is None and not definitely_not_started) or (
                    exit_code != 0 and observation.get("exists")
                    or (stage_name == "render_05" and exit_code == 0 and output_probe is None)):
                status = "UNCERTAIN"
            db.execute("UPDATE stages SET status=?, finished_at=?, exit_code=?, "
                       "output_size_bytes=?, output_sha256=?, observation_json=?, error=?, "
                       "pid=NULL, proc_start_identity=NULL WHERE job_id=? AND stage_name=?",
                       (status, _now(), exit_code, observation.get("size_bytes"),
                        observation.get("sha256"), _canonical(observation), error,
                        job_id, stage_name))
            self._update_job_state(db, job_id)
            db.execute("COMMIT")

    def _mark_uncertain(self, job_id: str, stage_name: str, reason: str) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT output_path FROM stages WHERE job_id=? AND stage_name=?",
                             (job_id, stage_name)).fetchone()
            observation = _file_observation(row["output_path"])
            self._set_stage_uncertain(db, job_id, stage_name, observation, reason)
            self._update_job_state(db, job_id)
            db.execute("COMMIT")

    @staticmethod
    def _set_stage_uncertain(db: sqlite3.Connection, job_id: str, stage_name: str,
                             observation: Mapping[str, Any], reason: str) -> None:
        db.execute("UPDATE stages SET status='UNCERTAIN', finished_at=?, observation_json=?, "
                   "error=?, pid=NULL, proc_start_identity=NULL WHERE job_id=? AND stage_name=?",
                   (_now(), _canonical(dict(observation)), reason, job_id, stage_name))

    @staticmethod
    def _update_job_state(db: sqlite3.Connection, job_id: str) -> None:
        rows = db.execute("SELECT status FROM stages WHERE job_id=? AND ordinal>0 ORDER BY ordinal",
                          (job_id,)).fetchall()
        statuses = [row["status"] for row in rows]
        if any(status == "UNCERTAIN" for status in statuses):
            state = "UNCERTAIN"
        elif any(status == "RUNNING" for status in statuses):
            state = "RUNNING"
        elif any(status == "FAILED" for status in statuses):
            state = "FAILED"
        elif statuses and all(status == "SUCCEEDED" for status in statuses):
            state = "SUCCEEDED"
        else:
            state = "PENDING"
        db.execute("UPDATE jobs SET state=?, updated_at=? WHERE job_id=?",
                   (state, _now(), job_id))

    def status(self, job_id: str) -> dict[str, Any]:
        """Read a receipt and reconcile files/process identity without rerunning."""
        self._assert_job_id(job_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if job is None:
                db.execute("ROLLBACK")
                raise KeyError(f"unknown job_id {job_id}")
            rows = db.execute("SELECT * FROM stages WHERE job_id=? ORDER BY ordinal",
                              (job_id,)).fetchall()
            for stage in rows:
                if stage["ordinal"] == 0:
                    continue
                output = _file_observation(stage["output_path"], include_hash=False)
                if stage["status"] == "RUNNING":
                    pid = stage["pid"]
                    current_start = _proc_start_identity(pid) if pid else None
                    if pid and current_start and current_start == stage["proc_start_identity"]:
                        continue
                    self._set_stage_uncertain(db, job_id, stage["stage_name"], output,
                                              "stage was RUNNING but its process completion cannot be proven")
                elif stage["status"] == "PENDING" and output.get("exists"):
                    self._set_stage_uncertain(db, job_id, stage["stage_name"], output,
                                              "unclaimed output already exists")
                elif stage["status"] == "FAILED" and output.get("exists"):
                    self._set_stage_uncertain(db, job_id, stage["stage_name"], output,
                                              "output appeared after known failure")
                elif stage["status"] == "SUCCEEDED":
                    original = json.loads(stage["observation_json"] or "{}")
                    metadata_keys = ("device", "inode", "size_bytes", "mtime_ns")
                    unchanged = output.get("regular_file") and all(
                        output.get(key) == original.get(key) for key in metadata_keys)
                    if unchanged:
                        output["sha256"] = stage["output_sha256"]
                    else:
                        verified = _file_observation(stage["output_path"], include_hash=True)
                        if (not verified.get("regular_file") or
                                verified.get("sha256") != stage["output_sha256"]):
                            self._set_stage_uncertain(db, job_id, stage["stage_name"], verified,
                                                      "accepted output no longer matches receipt")
                        else:
                            db.execute("UPDATE stages SET observation_json=? WHERE job_id=? AND stage_name=?",
                                       (_canonical(verified), job_id, stage["stage_name"]))
            self._update_job_state(db, job_id)
            db.execute("COMMIT")
        with self._connect() as db:
            job = db.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            stages = db.execute("SELECT * FROM stages WHERE job_id=? ORDER BY ordinal",
                                (job_id,)).fetchall()
            return {
                "job_id": job["job_id"], "content_id": job["content_id"],
                "style_id": job["style_id"], "edit_revision": job["edit_revision"],
                "state": job["state"], "created_at": job["created_at"],
                "updated_at": job["updated_at"], "last_error": job["last_error"],
                "stages": [{
                    "stage_name": stage["stage_name"], "ordinal": stage["ordinal"],
                    "status": stage["status"], "attempt_count": stage["attempt_count"],
                    "started_at": stage["started_at"], "finished_at": stage["finished_at"],
                    "exit_code": stage["exit_code"], "output_path": stage["output_path"],
                    "output_size_bytes": stage["output_size_bytes"],
                    "output_sha256": stage["output_sha256"],
                    "observation": json.loads(stage["observation_json"])
                    if stage["observation_json"] else None,
                    "error": stage["error"],
                } for stage in stages],
            }

    def retry_failed_stage(self, job_id: str, stage_name: str) -> None:
        """Explicitly reset a known-completed failed stage only when output is absent."""
        self._assert_job_id(job_id)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM stages WHERE job_id=? AND stage_name=?",
                             (job_id, stage_name)).fetchone()
            if row is None or row["ordinal"] == 0 or row["status"] != "FAILED":
                db.execute("ROLLBACK")
                raise StageBlocked("only a known FAILED render stage can be explicitly retried")
            observation = _file_observation(row["output_path"])
            if observation.get("exists") is not False:
                db.execute("ROLLBACK")
                raise StageBlocked("failed-stage output is present or indeterminate; reconcile manually")
            later = db.execute("SELECT COUNT(*) FROM stages WHERE job_id=? AND ordinal>? "
                               "AND status!='PENDING'", (job_id, row["ordinal"])).fetchone()[0]
            if later:
                db.execute("ROLLBACK")
                raise StageBlocked("a later stage was admitted; retry requires separate review")
            db.execute("UPDATE stages SET status='PENDING', finished_at=NULL, exit_code=NULL, "
                       "output_size_bytes=NULL, output_sha256=NULL, observation_json=NULL, error=NULL "
                       "WHERE job_id=? AND stage_name=?", (job_id, stage_name))
            self._update_job_state(db, job_id)
            db.execute("COMMIT")

    @staticmethod
    def _assert_job_id(job_id: str) -> None:
        if not isinstance(job_id, str) or not job_id.startswith("er-") or len(job_id) != 35:
            raise ValueError("invalid local job_id")
