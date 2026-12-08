# A3 CCE Edit Room (local qualification scaffold)

This repository contains the local A3 CCE Edit Room implementation: deterministic
calendar and four-style batch validation, conservative audio preparation,
approved-text subtitle alignment from supplied word timestamps, an FFmpeg render
compiler with source and final-media probing, durable render and batch receipts,
Google Sheets/Docs read adapters, an exact caller-verified CCE media schema and
bounded approval-bound Drive source-media ingestion,
resumable Drive delivery, staged Posting Registry writes, a controller pipeline,
an injected synthetic `ApprovedInputProvider` composition, generic CTC forced-
alignment over caller-supplied logits, checks for the Owner-approved CCE media
profile, an authenticated worker API and HTTPS client, a read-only Owner
dashboard, a CCE-only authorized-user OAuth provider, and the reusable skill.
The V3.0 source archive is reconciled into this checkout, but the separately
reported VPS source bundle and V3.1 package remain unavailable; this checkout
is not claimed to match the deployed worker. External providers and release
verification remain interfaces. Read `MISSION_CHECKPOINT.md` and
`A3_CCE_EDIT_ROOM_FINAL_OPERATIONAL_ACCEPTANCE_REPORT_V4.3.md` before live work.

## Local checks

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements.lock
python -m unittest discover -s tests -p 'test_*.py' -v
```

Audio preparation runs a pinned Silero ONNX VAD to protect likely speech spans
before it trims long low-volume gaps. VAD is not transcription or forced
alignment; approved text still requires exact externally supplied word timings.
The prepared PCM WAV also has a configurable file-size cap (default 512 MiB);
reaching it removes the partial output and fails closed. Its schema 1.2 sidecar
records the measured output size and configured cap. The ASR provider remains
unqualified. The generic CTC Viterbi primitive aligns supplied normalized frame
log probabilities; it performs no speech recognition and has synthetic-logit
tests only. Each manifest binds the six occupied
slots to a content-specific approval reference, source-record digest and map
selection digest; the upstream provider must establish that reference's origin.

The tests use synthetic media only. The render plan runs serially and refuses
overwrites; its five output stages require unique, reconciled job paths. Before
rendering, bind input paths with `bind_and_verify_assets()` so media stays under
the designated asset root and bytes match their declared SHA-256. Worker API
requests do not fetch arbitrary URLs or execute shell commands. The worker client
uses fixed HTTPS API routes and validates downloaded artifact size and digest.

## Worker API

The API exposes `GET /health`, authenticated status and manifest validation,
bounded content-addressed asset ingestion, four-style batch admission, and
status/run/retry routes for child jobs bound to a complete admitted batch. It requires an
`EDIT_ROOM_API_TOKEN` of at least 32 characters. Job routes are enabled only
when `EDIT_ROOM_STATE_PATH`, `EDIT_ROOM_ASSET_ROOT`, and
`EDIT_ROOM_OUTPUT_ROOT` are configured. Asset ingestion additionally requires
positive `EDIT_ROOM_MAX_UPLOAD_BYTES` (hard-capped at 128 MiB) and
`EDIT_ROOM_MAX_ASSET_STORE_BYTES` limits. The Owner-approved profile limits each
clip to 25 MiB and each shared narration to 20 MiB; the prepared batch allows
24 clips and 600 MiB aggregate video. The worker enforces measured source
resolution (up to 1280x1280), 30 FPS, six-second clips, 30-second narration,
and matching output media profile before rendering. A reel is capped at
1080x1920/30 FPS and 100 MiB. FFmpeg stages are capped at 300 seconds, and the
entire reel has one durable 900-second budget across retries. The API request
wall deadline is hard-capped at 120 seconds. The runner serializes stages within
its single worker process, reduces each stage's file cap to remaining output
store capacity, and persists the effective cap in the stage receipt. FFmpeg may
overshoot `-fs` by its final write chunk; an output at or above its file/store
cap stays `UNCERTAIN` for reconciliation. Host filesystem quotas remain the
hard boundary for output, intermediate files and state. The API checks its
request deadline while receiving request lines, headers and bodies, before
dispatch and before sending responses or artifact chunks. A synchronous local
probe or database call already in progress cannot be preempted; its operation
timeout still applies, and a late response is rejected. Do not put
tokens in the repository. The worker HTTP server caps concurrent handlers at
eight and applies a 60-second socket idle timeout. Only one FFmpeg render is
active at a time.

Batch admission persists and returns its durable ID before asynchronous child
preflight. One distinct admission runs per worker; other batch IDs stay pending.
The controller retries resume for the same ID while status is `PENDING`, stops
on `PARTIAL`, and polls at most 200 times by default at five-second intervals
(about 1,000 seconds). A slow valid package can outlast one controller call;
retry with the same ID. If the initial POST response is lost, the caller may not
have the durable ID and must reconcile the unknown submission outcome.

Local launch example:

```sh
EDIT_ROOM_API_TOKEN='<securely supplied value>' python3 -m a3_cce_edit_room.api
```

The root path `/` and `/dashboard` serve the authenticated read-only dashboard;
`/v1/dashboard-summary` serves its aggregate JSON. These routes require separate
`EDIT_ROOM_DASHBOARD_USER` and `EDIT_ROOM_DASHBOARD_PASSWORD` values rather than
the worker Bearer token. Configure them only in a secure runtime store and serve
the dashboard through the verified HTTPS proxy. The view omits content IDs,
paths, private registry rows and credentials. Audio/caption tracking, scheduling
and integrations remain explicitly unverified or disabled until supported by
real telemetry.

`.env.example` contains placeholders for the inactive VPS Compose candidate. It
is not deployable until every placeholder is replaced following the target
preflight, host-quota, image-digest and benchmark requirements. Google
credentials are not mounted into the current worker Compose service.

The API is plain HTTP and must remain behind an authorized TLS proxy in any
deployment. `compose.yaml` binds only to host loopback, uses an internal bridge
network with no container egress, drops Linux capabilities, runs as UID 10001,
uses a read-only root filesystem, and sets a 4 GB / 2 CPU cap. Persistent state,
asset and output paths are required as pre-created bind mounts on the approved
quota-controlled host filesystem. Compose refuses to create missing
paths but does not configure the host filesystem quota. The deployment reference
requires an immutable image digest; the local image has not been published. Do
not deploy until target storage quotas, mount ownership, host headroom, authorized
TLS ingress and rollback are verified.

The batch API uses the worker clock, freezes the observed IST date and refuses
Sunday targets. It creates four idempotent style jobs from exactly 24 distinct
source paths and one shared narration/subtitle pair. The returned batch ID
supports durable status and resume routes; retries keep the original D+10 date.
The controller orchestrates those jobs serially, verifies downloaded artifacts,
records Drive uploads and stages 16 registry rows through injected providers.
Release activation requires an independently supplied verifier and is never
performed by ordinary batch execution. The API does not install or schedule a
cloud controller. API asset ingestion is a controller-to-worker transfer
mechanism, not a replacement for Google Drive source retrieval.

`approved_inputs.py` composes typed approved-content values with the existing
media schema reader/ingestor, explicit clip recipes, narration preparation,
Script and Audio Docs, timings and subtitle output. Its integration tests use
synthetic records only; they do not authenticate Owner approval or validate any
current live registry contract. The production provider requires an
Owner-confirmed `CONTENT_TYPE` binding and a live adapter before use.

`pre_admission.py` accepts an already verified prepared candidate. It checks
the 24 clip files and shared audio/subtitle paths and hashes under a private
asset root, rewrites nested local paths to safe flat worker filenames, uploads
all 26 unique assets sequentially and submits the manifests only after every
receipt matches. It does not discover eligible CCE content, retrieve Google
resources, authenticate approval, or persist/reconcile a batch POST after a
lost network response.

`media_envelope.py` encodes the Owner-approved CCE profile: expected 720x1280,
maximum 1280x1280 and 30 FPS, expected five-second clips with a six-second
maximum, 25 MiB per source clip, 600 MiB for 24 source videos, 30 seconds and
20 MiB for narration, 1080x1920 at 30 FPS for output, 100 MiB per output,
128 MiB per HTTP request, a 120-second request deadline, 300-second FFmpeg
stage deadline, 900 seconds per reel and one concurrent render. These are
approved limits. Do not treat nominal source resolution or duration as a hard
minimum. Local pre-admission and worker enforcement are qualified only to the
extent recorded in the V3 report; target VPS and public proxy qualification
remain separate.

`cce_media_schema.py` requires a caller-supplied exact live header mapping and
current read-only sheet values. It validates the four-style, eight-position
slot map, including six explicit occupied positions and two explicit blanks
per style. `ingest.py` accepts only sealed records produced by that live schema
reader; it requires a separately selected approved Drive media scope, verifies
Drive download capability, limits file/store bytes, checks checksums and writes
a source receipt. `CceContentMediaIngestor` composes the verified 32-position
map with these downloads, skips only explicit blanks, and returns ordered
receipts for the 24 occupied clips. On retry it revalidates completed slots
against the current registry row, Drive metadata, receipt and local bytes;
conflicts fail closed. A partial failure leaves per-file receipts so the same
operation can safely reconcile and continue. Per-slot OS locks serialize intake;
retries remove only known partial staging entries left by a hard interruption
while holding the lock. Its asset root and existing content/style/slot
directories must be owned by the runtime UID with mode `0700`; reused files and
lock files must remain private to that UID. `google_workspace.py` can retrieve
Google Docs text with the read-only documents scope. These adapters have
synthetic fixture tests. A read-only connector has now verified live header rows and minimized registry
field counts; it did not verify the Owner-designated OAuth clients, approval
semantics, source permissions or destination write access. No production media
was downloaded and no registry or Drive mutation occurred.

## Skill

The reusable skill is `.agents/skills/a3-cce-edit-room/SKILL.md`. It remains a
local package; executor discovery returns no registered skill. V4.3 runtime
checks found public worker health HTTP 200, anonymous protected status HTTP
401, and authenticated protected status HTTP 401. The published
`EDIT_ROOM_WORKER_URL` value is not a usable HTTPS origin. Google Sheets reads
work with a refreshed token, but its actual grant includes two unapproved Apps
Script scopes and omits Drive and Docs. See the V4.3 acceptance report and
checkpoint.

## Google authentication

Use one CCE-only OAuth Web client in
`EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` and its matching authorized-user JSON in
`EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`. The one-time authorization and
Playground import helpers write mode-0600 files outside the repository and
never print tokens. Keep the existing `A3_NE_CODEX_*_OAUTH_JSON` News Engine
variables unchanged. The current execution lacks these canonical CCE
bindings; see `A3_CCE_EDIT_ROOM_FINAL_OPERATIONAL_ACCEPTANCE_REPORT_V4.3.md`
for the verified grants and exact Owner corrections.
