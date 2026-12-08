---
name: a3-cce-edit-room
description: Safely prepare and render approved CCE short-form videos through the dedicated remote worker.
---

# A3 CCE Edit Room

This local skill package was recovered from V3.0 and reconciled through the
V4.3 continuation on 2026-12-08 Asia/Kolkata. Read the current operational
acceptance report, mission checkpoint and test evidence before live work.
Executor skill discovery is not registered; do not claim this local file is
permanently installed.

Use this skill only with approved source registries, a qualified hosted controller
identity, and the dedicated Edit Room worker. The active published Cloud
revision is 13; the token binding is present, but the injected worker URL is not
a valid HTTPS origin and protected status returns 401. Canonical CCE OAuth
bindings are absent and the currently granted token scopes do not qualify for
CCE. Stop before live external
effects until worker authentication, OAuth, approval mappings and release
contracts are verified.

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
   `A3_CCE_EDIT_ROOM_FINAL_OPERATIONAL_ACCEPTANCE_REPORT_V4.3.md`, and
   `evidence/test_results_v4_3.md`. Treat V3 recovery artifacts as inputs, not
   current runtime evidence.
2. Reconcile all prior job receipts and uncertain upload, registry or render
   effects before retrying anything. Preserve the original admitted run date.
3. Read the exact CCE header row and content-specific 32-position range through
   `ReadOnlyGoogleWorkspace`. Build `CceMediaSchema` from the live headers and
   the Owner-verified semantic mapping. `CceMediaRegistryReader` must re-read
   the spreadsheet identity, tab and exact header row before it returns a sealed
   slot map. Require four styles, eight physical positions per style, six
   explicit occupied positions, two explicit blanks, and 24 unique source file
   IDs. Read Script, Audio Doc, SEO and caption sources through approved,
   read-only mappings. `CceApprovedInputProvider` composes the injected semantic
   source, verified media reader/ingestor, explicit edit recipes, narration,
   Script Doc, Audio Doc, timings and caption inputs into the existing controller
   handoff. Its current qualification is synthetic only: live schemas,
   permissions, approval evidence, source mappings and destination contracts
   still require Owner confirmation. Hold if a mapping, approval reference or
   field is missing.
   `DriveSourceIngestor` accepts only records produced by the verified slot map.
   Select an Owner-approved Drive media scope explicitly. It checks current
   download permission and source identity, enforces file/store caps, verifies
   hashes, and writes a content-bound receipt. Do not infer approval from a
   spreadsheet URL or filename.
4. Prepare one shared narration with the pinned Silero VAD path. It protects
   model-detected speech intervals while FFmpeg trims low-volume gaps. VAD does
   not establish spoken-word completeness. Align recognized word times against the
   exact approved Audio Doc. Preserve its spelling and punctuation; fail closed
   on transcription mismatch, timing overlap, missing words or unclear speech.
   Keep the prepared PCM output below its configured file cap; a cap hit removes
   the partial temporary WAV and stops the run. The schema 1.2 sidecar records
   the output size and cap. The local validator consumes per-word timestamps from
   a separately qualified ASR/aligner. `ctc_alignment.align_ctc_words` is a
   generic Viterbi primitive over supplied normalized frame log probabilities;
   it does not load weights or perform transcription. It has synthetic-logit
   tests only. No Tamil/Tanglish model inference, spoken-word completeness or
   word-time quality is qualified. Do not substitute guessed timestamps.
5. Enforce the Owner-approved media profile: nominal source 720x1280, maximum
   source dimensions 1280x1280 and 30 FPS, expected five-second clips with six-second maximum,
   25 MiB per clip, 24 clips and 600 MiB aggregate source video, narration at
   most 30 seconds and 20 MiB, final 1080x1920/30 FPS and 100 MiB per reel,
   one 128 MiB HTTP request, 120-second request deadline, 300-second stage
   deadline, 900 seconds per reel and one concurrent render. Nominal resolution
   and expected duration are not hard minimums. Follow the V4.3 acceptance report for any
   enforcement gap or qualification boundary; do not loosen the approved caps.
6. Prepare the shared audio without changing the source, and build four
   digest-bound manifests. Worker admission probes each source video and the
   shared narration with bounded `ffprobe`, checks declared trim/duration values
   against measured streams, and records those measurements in the durable
   preflight receipt. Confirm exact STYLE_01 through STYLE_04 identity, unique
   output names, 24 distinct source paths/digests, and common narration and
   subtitle bytes. Submit batch/job requests only through the authenticated
   worker API. Transfer approved assets only to the fixed content folder with
   their SHA-256 header. Never use shell, arbitrary URLs, local paths or Docker
   access from the controller.
7. Render the four jobs serially; verify output digests, duration, dimensions,
   encoding, captions, visual continuity and all four styles independently.
8. Delivery and registry append/release are separately gated effects. Upload
   each accepted MP4 once, verify downstream download, then prepare exactly 16
   rows. Do not write `REEL` absent recorded release authority and proven safe
   consumer staging/activation. Never modify source registries.
9. Save evidence and a durable checkpoint. Stop safely on any missing authority,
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

The Cloud worker client uses `EDIT_ROOM_WORKER_URL` and the secure
`EDIT_ROOM_WORKER_TOKEN` binding; the VPS worker expects the matching value as
`EDIT_ROOM_API_TOKEN`. The active binding is ready, but protected status
currently returns 401. The Owner must securely verify the CCE and VPS values
match; if they do, inspect gateway Authorization forwarding. Do not request the
token in chat. The original Windows SSH key must not be copied into the Cloud
environment.

The V3.0 working copy is reconciled into this checkout, but the deployed VPS
source bundle and V3.1 archive remain unavailable. The public URL and TLS
endpoint are reachable, while authenticated compatibility and hosted controller
execution remain unqualified. Do not treat health as proof of worker API access.
After qualification, use only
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

The worker serializes render stages in its single process and enforces the
approved one-render concurrency and output-store bounds. FFmpeg can overshoot a
logical `-fs` limit by its final write chunk; the host filesystem quota remains
the hard boundary and must include persisted intermediate files. The approved
request deadline is 120 seconds, each FFmpeg stage is limited to 300 seconds,
and a complete reel is limited to 900 seconds. See the V4.3 acceptance report for local code
coverage and target qualification status. An in-flight synchronous probe or
database call may not be forcibly preempted.

Batch admission freezes the worker-observed Asia/Kolkata date and D+10 target.
A skipped Sunday target creates no jobs. Persist the returned batch ID. Use
the batch status and resume routes after interruption; they retain the original
date and do not shift the target. Run four style jobs one at a time and preserve
their receipts through interruptions.
Google API adapters read the CCE-only `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` and
`EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` bindings. The authorized-user JSON
must match the Web client and carry exactly the four approved CCE scopes.
Keep the existing `A3_NE_CODEX_*_OAUTH_JSON` bindings unchanged. Current V4.3
runtime checks found a refreshed Sheets grant with extra Apps Script scopes
and no Drive/Docs scopes; use the acceptance report before any live work.
Source registry writes are prohibited, and Posting Engine write/activation is
never implicit.

For source-media intake, use `CceContentMediaIngestor` only after the Owner has
confirmed the exact live `CceMediaSchema`, source range, identity and Drive
read scope. It downloads the 24 occupied slots from the verified 32-position
map and skips only explicitly blank slots. After interruption, rerun the same
content intake: completed slots are reused only after matching the current
row-bound receipt, Drive metadata and local file hashes, plus either a current
Drive MD5 or an approved SHA-256. Per-slot OS locks serialize intake; a retry
cleans only recognized flat partial-download staging entries while holding the
lock. The asset root and existing content/style/slot directories must be owned
by the runtime UID with mode `0700`; reused files and lock files must be private
to that UID. If any receipt, file, schema revision or checksum conflicts, stop
for reconciliation; do not delete or overwrite committed data. A successful
source intake is not an `ApprovedInputProvider` or production acceptance by
itself.

## Reproducibility

Run the project validation commands from the checkout root. Do not create a
Git worktree. Keep secrets outside the repository and record only secret
binding names, never values.
