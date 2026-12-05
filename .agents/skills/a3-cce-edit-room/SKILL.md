---
name: a3-cce-edit-room
description: Safely prepare and render approved CCE short-form videos through the dedicated remote worker.
---

# A3 CCE Edit Room

This skill was updated for mission V1.4 on 2026-12-06 Asia/Kolkata. Read the
V1.4 deployment and dependency-resolution report and current checkpoint before
any continued work.

Use this skill only with the approved source registries, a qualified hosted
controller identity, and the dedicated Edit Room worker. The checkout contains
local adapters but no qualified live registry schema, Drive identity, worker
endpoint, or production release binding. Stop before live external effects until
those current contracts and access paths are verified.

## Contract

- One eligible source CONTENT_ID per eligible original run date.
- Four approved style records STYLE_01 through STYLE_04.
- Each style has eight physical positions and exactly six intended occupied
  slots. The approved slot map is an input; never infer blanks from missing URLs.
- One approved shared narration, matching approved Script, Audio Doc and SEO.
- Render four distinct vertical MP4s, not sixteen copies.
- Target date is original Asia/Kolkata run date plus ten calendar days.
  Sunday target: no new allocation. Do not shift a skipped target.
- Each eligible target date receives exactly one row for each account
  CC_ACC_01..04 and each time 09:00, 12:00, 18:00 and 21:00 IST, with styles
  assigned in time order STYLE_01..04.
- Only the Posting Engine publishes. Never publish directly. `REEL` is a
  reserved live activation value and must never be used in tests.

## Safe procedure

1. Read `MISSION_CHECKPOINT.md`,
   `A3_CCE_EDIT_ROOM_VPS_DEPLOYMENT_AND_DEPENDENCY_RESOLUTION_REPORT_V1.4.md`,
   and `evidence/blockers.md`.
2. Reconcile all prior job receipts and uncertain upload, registry or render
   effects before retrying anything. Preserve the original admitted run date.
3. Verify the exact source registry headers, content/style identities, all 24
   approved clips, six occupied positions per style, narration, Script, Audio
   Doc, SEO and approved caption. Hold if a mapping or field is missing.
4. Prepare one shared narration with the pinned Silero VAD path. It protects
   model-detected speech intervals while FFmpeg trims low-volume gaps. VAD does
   not establish spoken-word completeness. Align recognized word times against the
   exact approved Audio Doc. Preserve its spelling and punctuation; fail closed
   on transcription mismatch, timing overlap, missing words or unclear speech.
   Keep the prepared PCM output below its configured file cap; a cap hit removes
   the partial temporary WAV and stops the run. The schema 1.2 sidecar records
   the output size and cap. The local validator consumes per-word timestamps from
   a separately qualified ASR/aligner; the current candidate does not include
   Tamil-capable ASR or forced alignment. Do not substitute guessed timestamps.
5. Prepare the shared audio without changing the source, and build four
   digest-bound manifests. Worker admission probes each source video and the
   shared narration with bounded `ffprobe`, checks declared trim/duration values
   against measured streams, and records those measurements in the durable
   preflight receipt. Confirm exact STYLE_01 through STYLE_04 identity, unique
   output names, 24 distinct source paths/digests, and common narration and
   subtitle bytes. Submit batch/job requests only through the authenticated
   worker API. Transfer approved assets only to the fixed content folder with
   their SHA-256 header. Never use shell, arbitrary URLs, local paths or Docker
   access from the controller.
6. Render the four jobs serially; verify output digests, duration, dimensions,
   encoding, captions, visual continuity and all four styles independently.
7. Delivery and registry append/release are separately gated effects. Upload
   each accepted MP4 once, verify downstream download, then prepare exactly 16
   rows. Do not write `REEL` absent recorded release authority and proven safe
   consumer staging/activation. Never modify source registries.
8. Save evidence and a durable checkpoint. Stop safely on any missing authority,
   missing business metadata, uncertain side effect, or failed acceptance.

## Worker API

The intended dedicated service URL is `https://ffmpeg.skartsacademy.com`.
Visiting the service root `/` opens the authenticated Owner dashboard. The
`/dashboard` page and `/v1/dashboard-summary` JSON endpoint use separate HTTP
Basic credentials configured by `EDIT_ROOM_DASHBOARD_USER` and
`EDIT_ROOM_DASHBOARD_PASSWORD`; they must not match the worker Bearer token.
Basic auth is acceptable only through the verified HTTPS reverse proxy. The
worker API itself remains plain HTTP on the loopback side of that proxy.

The dashboard is read-only. It reports aggregate persisted batch/job/stage
states, style-only job progress and successful final-render receipts. Audio and
caption stages are not separately tracked by the worker; they must display as
unverified. The hosted scheduler, Drive delivery, and Posting Engine writes are
disabled/unverified until their real integration is qualified. Do not present a
synthetic fixture or local receipt as production success.

The Cloud worker client uses `EDIT_ROOM_WORKER_URL` and the secret
`EDIT_ROOM_WORKER_TOKEN`; the VPS worker expects the matching value as
`EDIT_ROOM_API_TOKEN`. Cloud draft revision 9 is saved but unpublished. Until
the Owner publishes it and supplies the secure token binding, do not claim Cloud
to VPS reachability. The original Windows SSH key must not be copied into the
Cloud environment.

The current local implementation is not a qualified VPS. The VPS URL, TLS
identity, authentication binding and hosted controller are not qualified. Do
not treat a local endpoint as the VPS. After qualification, use only
`POST /v1/assets/{CONTENT_ID}/{filename}` with an approved file and matching
SHA-256, `POST /v1/batches`, `GET /v1/batches/{batch_id}`, `POST
/v1/batches/{batch_id}/resume`, authenticated child job status/run and safe
retry, and manifest validation. Child jobs can run only after their parent
batch is fully admitted. The batch endpoint derives
its admission time from the worker's clock; call it from the qualified daily
10:00 IST controller invocation. Its admission check accepts timestamps during
the 10:00 minute and rejects other minutes. The service must not expose
arbitrary command execution or open URL fetching. Before VPS use, point Compose
at pre-created, quota-controlled state, asset and output host paths; Compose
mounts alone do not enforce disk quotas.

The worker serializes render stages in its single process and enforces a
configured logical output-store cap, reducing each stage's `-fs` limit to the
remaining capacity. FFmpeg can overshoot that limit by its final write chunk;
the host filesystem quota remains the hard boundary and must include persisted
intermediate files. Configure and benchmark `EDIT_ROOM_MAX_OUTPUT_BYTES`,
`EDIT_ROOM_MAX_OUTPUT_STORE_BYTES`, `EDIT_ROOM_STAGE_TIMEOUT_SECONDS`, and
`EDIT_ROOM_MAX_REQUEST_SECONDS` before target use. The API checks its request
deadline on reads, before dispatch and before responses, in addition to its
idle socket timeout. An in-flight synchronous bounded probe/database operation
is not forcibly preempted. Compose requires these values, but cannot select
safe production limits without the approved workload and host capacity
measurements.

Batch admission freezes the worker-observed Asia/Kolkata date and D+10 target.
A skipped Sunday target creates no jobs. Persist the returned batch ID. Use
the batch status and resume routes after interruption; they retain the original
date and do not shift the target. Run four style jobs one at a time and preserve
their receipts through interruptions.
Google API adapters require current OAuth and schema configuration; source
registry writes are prohibited, and Posting Engine write/activation is never
implicit.

## Reproducibility

Run the project validation commands from the checkout root. Do not create a
Git worktree. Keep secrets outside the repository and record only secret
binding names, never values.
