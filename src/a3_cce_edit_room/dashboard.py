"""Read-only, privacy-minimized dashboard snapshots for the worker API."""

from __future__ import annotations

import html
import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


_JOB_STATES = ("PENDING", "RUNNING", "SUCCEEDED", "FAILED", "UNCERTAIN")
_STAGE_STATES = _JOB_STATES
_BATCH_STATES = ("PENDING", "PARTIAL", "READY", "SKIPPED")
_STYLE_IDS = ("STYLE_01", "STYLE_02", "STYLE_03", "STYLE_04")


def _counts(rows: list[tuple[Any, Any]], allowed: tuple[str, ...]) -> dict[str, int]:
    result = {state: 0 for state in allowed}
    result["OTHER"] = 0
    for state, count in rows:
        key = state if isinstance(state, str) and state in result else "OTHER"
        if isinstance(count, int) and count >= 0:
            result[key] += count
        else:
            result["OTHER"] += 1
    return result


def _read_db(path: Path, queries: Mapping[str, str]) -> dict[str, Any] | None:
    """Run fixed aggregate queries against an existing regular SQLite file."""
    try:
        if path.is_symlink() or not path.is_file():
            return None
        uri = path.absolute().as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1.0) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            result: dict[str, Any] = {}
            for key, query in queries.items():
                result[key] = db.execute(query).fetchall()
            return result
    except (OSError, sqlite3.Error, ValueError, TypeError):
        return None


def _aggregate_rows(rows: list[tuple[Any, Any]] | None,
                    states: tuple[str, ...]) -> dict[str, Any]:
    if rows is None:
        return {"state": "unknown", "total": None, "by_state": None}
    counts = _counts(rows, states)
    return {"state": "available", "total": sum(counts.values()), "by_state": counts}


def _aggregate(path: Path, *, table: str, column: str,
               states: tuple[str, ...]) -> dict[str, Any]:
    result = _read_db(path, {
        "states": f"SELECT {column}, COUNT(*) FROM {table} GROUP BY {column}"
    })
    return _aggregate_rows(None if result is None else result["states"], states)


def _style_job_aggregate(rows: list[tuple[Any, ...]] | None) -> dict[str, Any]:
    if rows is None:
        return {"state": "unknown", "total": None, "by_style": None,
                "other_style_jobs": None,
                "scope": "all retained jobs across dates"}
    by_style = {style: {state: 0 for state in (*_JOB_STATES, "OTHER")}
                for style in _STYLE_IDS}
    total = 0
    other_style_jobs = 0
    for style, state, count in rows:
        count = count if isinstance(count, int) and count >= 0 else 0
        total += count
        if style not in by_style:
            other_style_jobs += count
            continue
        state_key = state if isinstance(state, str) and state in _JOB_STATES else "OTHER"
        by_style[style][state_key] += count
    return {"state": "available", "total": total, "by_style": by_style,
            "other_style_jobs": other_style_jobs,
            "scope": "all retained jobs across dates"}


def _latest_successful_render(rows: list[tuple[Any, ...]] | None) -> str | None:
    if not rows:
        return None
    value = rows[0][0]
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _positive_limit(environ: Mapping[str, str], key: str) -> bool:
    try:
        return int(environ.get(key, "0")) > 0
    except (TypeError, ValueError):
        return False


def _render_prerequisites(runner: Any) -> str:
    if runner is None:
        return "unconfigured"
    try:
        state_path = Path(runner.state_path)
        asset_root = Path(runner.asset_root)
        output_root = Path(runner.output_root)
        state_ready = (not state_path.is_symlink() and state_path.is_file()
                       and os.access(state_path, os.R_OK | os.W_OK)
                       and os.access(state_path.parent, os.W_OK))
        roots_ready = (not asset_root.is_symlink() and asset_root.is_dir()
                       and os.access(asset_root, os.R_OK | os.W_OK)
                       and not output_root.is_symlink() and output_root.is_dir()
                       and os.access(output_root, os.R_OK | os.W_OK))
        tools_ready = bool(shutil.which(str(runner.ffmpeg_bin))
                           and shutil.which(str(runner.ffprobe_bin)))
    except (AttributeError, OSError, TypeError, ValueError):
        return "unknown"
    return "available" if state_ready and roots_ready and tools_ready else "unknown"


def build_dashboard_summary(runner: Any | None, *,
                            environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Return only service capability labels and aggregate durable state."""
    env = os.environ if environ is None else environ
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    if runner is None:
        jobs = {"state": "unconfigured", "total": None, "by_state": None}
        stages = {"state": "unconfigured", "total": None, "by_state": None}
        batches = {"state": "unconfigured", "total": None, "by_state": None}
        jobs_by_style = _style_job_aggregate(None)
        final_render_outputs = {"state": "unconfigured", "count": None}
        latest_render = None
        latest_render_state = "unconfigured"
        batch_capability = "unconfigured"
        render_capability = "unconfigured"
        render_prerequisites = "unconfigured"
        asset_capability = "disabled"
    else:
        try:
            state_path = Path(runner.state_path)
            batch_path = state_path.with_name("batches.sqlite3")
        except (AttributeError, OSError, TypeError, ValueError):
            state_path = None
            batch_path = None
        if state_path is None:
            jobs = {"state": "unknown", "total": None, "by_state": None}
            stages = {"state": "unknown", "total": None, "by_state": None}
            jobs_by_style = _style_job_aggregate(None)
            final_render_outputs = {"state": "unknown", "count": None}
            latest_render = None
            latest_render_state = "unknown"
        else:
            state_rows = _read_db(state_path, {
                "jobs": "SELECT state, COUNT(*) FROM jobs GROUP BY state",
                "styles": "SELECT style_id, state, COUNT(*) FROM jobs GROUP BY style_id, state",
                "stages": "SELECT status, COUNT(*) FROM stages GROUP BY status",
                "latest": "SELECT MAX(finished_at) FROM stages "
                          "WHERE stage_name='render_05' AND status='SUCCEEDED'",
                "final_render_outputs": "SELECT COUNT(*) FROM stages "
                                        "WHERE stage_name='render_05' AND status='SUCCEEDED'",
            })
            if state_rows is None:
                jobs = {"state": "unknown", "total": None, "by_state": None}
                stages = {"state": "unknown", "total": None, "by_state": None}
                jobs_by_style = _style_job_aggregate(None)
                latest_rows = None
                final_render_outputs = {"state": "unknown", "count": None}
                latest_render_state = "unknown"
            else:
                jobs = _aggregate_rows(state_rows["jobs"], _JOB_STATES)
                stages = _aggregate_rows(state_rows["stages"], _STAGE_STATES)
                jobs_by_style = _style_job_aggregate(state_rows["styles"])
                latest_rows = state_rows["latest"]
                final_rows = state_rows["final_render_outputs"]
                final_count = (final_rows[0][0] if final_rows and isinstance(final_rows[0][0], int)
                               else None)
                final_render_outputs = {
                    "state": "available" if final_count is not None else "unknown",
                    "count": final_count,
                    "basis": "successful render_05 stage receipts",
                }
            latest_render = _latest_successful_render(latest_rows)
            if state_rows is not None and final_count == 0:
                latest_render_state = "none_recorded"
            elif latest_render is not None:
                latest_render_state = "available"
            else:
                latest_render_state = "unknown"
        batches = ({"state": "unknown", "total": None, "by_state": None}
                   if batch_path is None else _aggregate(
                       batch_path, table="batches", column="status", states=_BATCH_STATES))
        try:
            batch_capability = ("configured" if state_path is not None
                                and not state_path.is_symlink() and state_path.is_file()
                                and os.access(state_path, os.R_OK | os.W_OK)
                                and state_path.parent.is_dir()
                                and os.access(state_path.parent, os.W_OK) else "unknown")
        except OSError:
            batch_capability = "unknown"
        render_prerequisites = _render_prerequisites(runner)
        render_capability = ("configured" if render_prerequisites == "available"
                             and jobs["state"] == "available"
                             and stages["state"] == "available" else "unknown")
        if not (_positive_limit(env, "EDIT_ROOM_MAX_UPLOAD_BYTES")
                and _positive_limit(env, "EDIT_ROOM_MAX_ASSET_STORE_BYTES")):
            asset_capability = "disabled"
        else:
            try:
                asset_root = Path(runner.asset_root)
                asset_capability = ("configured" if not asset_root.is_symlink()
                                    and asset_root.is_dir()
                                    and os.access(asset_root, os.R_OK | os.W_OK) else "unknown")
            except (AttributeError, OSError, TypeError, ValueError):
                asset_capability = "unknown"

    integrations = {
        "drive_upload": {"state": "disabled", "verification": "unverified"},
        "posting_registry_write": {"state": "disabled", "verification": "unverified"},
        "production_scheduler": {"state": "disabled", "verification": "unverified"},
    }
    if jobs["state"] == "available" and batches["state"] == "available":
        failed_or_held_state = "available"
    elif jobs["state"] == "available" or batches["state"] == "available":
        failed_or_held_state = "partial"
    elif jobs["state"] == "unconfigured" and batches["state"] == "unconfigured":
        failed_or_held_state = "unconfigured"
    else:
        failed_or_held_state = "unknown"
    return {
        "service": "a3-cce-edit-room",
        "observed_at_utc": now,
        "worker": "serving",
        "capabilities": {
            "manifest_validation": "available",
            "batch_admission": batch_capability,
            "render_execution": render_capability,
            "render_prerequisites": render_prerequisites,
            "asset_ingestion": asset_capability,
        },
        "aggregates": {"batches": batches, "jobs": jobs, "stages": stages},
        "jobs_by_style": jobs_by_style,
        "completed_video_outputs": final_render_outputs,
        "latest_successful_render_at_utc": latest_render,
        "latest_successful_render_state": latest_render_state,
        "integrations": integrations,
        "v14_categories": {
            "service_health": {"state": "serving"},
            "worker_availability": {"state": render_capability,
                                     "render_prerequisites": render_prerequisites},
            "current_render_state": {"state": jobs["state"],
                                      "jobs_by_state": jobs["by_state"],
                                      "stages_by_state": stages["by_state"]},
            "accepted_input_batches": {
                "state": batches["state"],
                "count": None if batches["by_state"] is None
                else batches["by_state"]["READY"],
                "basis": "durable batches marked READY",
            },
            "rendering_progress": {"state": jobs["state"], "jobs": jobs,
                                   "stages": stages},
            "completed_video_outputs": final_render_outputs,
            "failed_or_held_jobs": {
                "state": failed_or_held_state,
                "failed_jobs": None if jobs["by_state"] is None
                else jobs["by_state"]["FAILED"],
                "uncertain_jobs": None if jobs["by_state"] is None
                else jobs["by_state"]["UNCERTAIN"],
                "partial_batches": None if batches["by_state"] is None
                else batches["by_state"]["PARTIAL"],
            },
            "last_successful_execution": {
                "state": latest_render_state,
                "at_utc": latest_render,
            },
            "upcoming_scheduled_execution": {
                "state": "disabled", "verification": "unverified", "next_run_at_utc": None,
            },
            "audio_processing_status": {
                "state": "unverified", "tracking": "not tracked by worker",
            },
            "caption_generation_status": {
                "state": "unverified", "tracking": "not tracked by worker",
            },
            "four_style_editing_progress": jobs_by_style,
            "drive_delivery_status": integrations["drive_upload"],
            "posting_registry_delivery_status": integrations["posting_registry_write"],
            "operational_readiness": {
                "state": "unverified",
                "basis": "worker-local checks do not qualify target VPS or production integrations",
            },
            "client_demonstration": {
                "state": "not_configured", "verification": "unverified",
            },
            "owner_access": {"state": "authenticated"},
        },
    }


def render_dashboard_html(summary: Mapping[str, Any]) -> bytes:
    """Render a self-contained, server-side HTML view with no external assets."""
    esc = lambda value: html.escape(str(value), quote=True)
    capability_rows = "".join(
        f"<tr><th>{esc(name.replace('_', ' '))}</th><td>{esc(value)}</td></tr>"
        for name, value in summary["capabilities"].items()
    )
    aggregate_rows = []
    for name, data in summary["aggregates"].items():
        if data["by_state"] is None:
            details = "state unavailable"
            total = "unknown" if data["total"] is None else data["total"]
        else:
            details = ", ".join(f"{esc(key)} {esc(count)}" for key, count in data["by_state"].items())
            total = data["total"]
        aggregate_rows.append(
            f"<tr><th>{esc(name)}</th><td>{esc(data['state'])}</td>"
            f"<td>{esc(total)}</td><td>{details}</td></tr>"
        )
    integration_rows = "".join(
        f"<tr><th>{esc(name.replace('_', ' '))}</th>"
        f"<td>{esc(data['state'])}</td><td>{esc(data['verification'])}</td></tr>"
        for name, data in summary["integrations"].items()
    )
    category_rows = []
    for name, data in summary["v14_categories"].items():
        detail = {key: value for key, value in data.items() if key != "state"}
        category_rows.append(
            f"<tr><th>{esc(name.replace('_', ' '))}</th><td>{esc(data['state'])}</td>"
            f"<td><code>{esc(json.dumps(detail, ensure_ascii=False, separators=(',', ':')))}</code></td></tr>"
        )
    style_progress = summary["jobs_by_style"]["by_style"]
    if style_progress is None:
        style_rows = "".join(
            f"<tr><th>{style}</th><td>unknown</td><td>unknown</td></tr>"
            for style in _STYLE_IDS
        )
    else:
        style_rows = "".join(
            f"<tr><th>{style}</th><td>{sum(counts.values())}</td>"
            f"<td>{esc(json.dumps(counts, separators=(',', ':')))}</td></tr>"
            for style, counts in style_progress.items()
        )
    latest_status = summary["v14_categories"]["last_successful_execution"]
    latest = (latest_status["at_utc"] if latest_status["at_utc"] is not None
              else latest_status["state"].replace("_", " "))
    document = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A3 CCE Edit Room Dashboard</title>
<style>
body{{font:16px system-ui,sans-serif;line-height:1.45;max-width:960px;margin:2rem auto;padding:0 1rem;color:#17202a;background:#f7f9fb}}
h1,h2{{line-height:1.2}} table{{width:100%;border-collapse:collapse;background:white;margin:1rem 0 2rem}}
th,td{{padding:.65rem;text-align:left;border-bottom:1px solid #dce3e8}} th{{text-transform:capitalize}}
.notice{{padding:.8rem 1rem;background:#fff8df;border-left:4px solid #d99b00}}
a{{color:#075a9c}}
</style></head><body>
<h1>A3 CCE Edit Room</h1>
<p>Worker API: <strong>{esc(summary['worker'])}</strong>. Snapshot: {esc(summary['observed_at_utc'])}</p>
<p class="notice">Drive upload, Posting Registry writes, and production scheduling are disabled or unverified here. No schedule is activated or displayed.</p>
<h2>Capabilities</h2><table><tbody>{capability_rows}</tbody></table>
<h2>Recorded work</h2><table><thead><tr><th>Area</th><th>Data state</th><th>Total</th><th>By state</th></tr></thead><tbody>{''.join(aggregate_rows)}</tbody></table>
<h2>V1.4 operational categories</h2><table><thead><tr><th>Category</th><th>State</th><th>Verified detail</th></tr></thead><tbody>{''.join(category_rows)}</tbody></table>
<h2>Four-style render progress</h2><p>Counts cover all retained jobs across dates.</p><table><thead><tr><th>Style</th><th>Jobs</th><th>By state</th></tr></thead><tbody>{style_rows}</tbody></table>
<p>Last successful execution: <strong>{esc(latest)}</strong></p>
<h2>External integrations</h2><table><thead><tr><th>Integration</th><th>State</th><th>Verification</th></tr></thead><tbody>{integration_rows}</tbody></table>
<p><a href="/dashboard">Refresh dashboard</a> · <a href="/v1/dashboard-summary">View JSON summary</a></p>
</body></html>"""
    return document.encode("utf-8")
