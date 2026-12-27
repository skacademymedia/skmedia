# A3 CCE Edit Room (local qualification scaffold)

This repository contains the local A3 CCE Edit Room implementation: deterministic
calendar and four-style batch validation, conservative audio preparation,
approved-text subtitle alignment from supplied word timestamps, an FFmpeg render
compiler with source and final-media probing, durable render and batch receipts,
Google workspace read adapters,
resumable Drive delivery, staged Posting Registry writes, a controller pipeline,
an authenticated worker API and HTTPS client, a read-only Owner dashboard, and
the reusable skill. External
providers and release verification are interfaces; the system is **not** a
qualified VPS deployment or production controller. Read `MISSION_CHECKPOINT.md`
and `A3_CCE_EDIT_ROOM_VPS_DEPLOYMENT_AND_DEPENDENCY_RESOLUTION_REPORT_V1.4.md`
before using it for live work.

## Installed A3 skill workflow

This repository also installs the three approved A3 skills under
`.agents/skills/`: **Editorial Intelligence** validates and explains an
editorial decision; **FFmpeg Execution** prepares the edit and, only when
separately authorized, submits it to the remote worker and verifies the
artifact; **Content Registry Delivery** validates delivery inputs and plans or
delivers the four-style batch. Skill 03 delivery is gated separately from
rendering and planning.

For Cloud setup, environment bindings, pinned dependencies, recovery notes,
and read-only qualification commands, follow
[`docs/A3_SKILLS_CLOUD_SETUP.md`](docs/A3_SKILLS_CLOUD_SETUP.md). The runtime
requires Python 3.12+, FFmpeg and FFprobe. Install the pinned skill dependencies
with:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -r requirements-a3-skills.lock
```

Cloud worker URL is ordinary configuration. The worker token and Google
authorized-user JSON are protected runtime bindings; do not store them in the
repository, logs, command history, or temporary files. The read-only check is
`.venv/bin/python scripts/a3_cloud_readiness.py`.

The explicit Skill 02-to-Skill 03 adapter is
`scripts/a3_build_delivery_input.py`. It requires authoritative identity
references and per-style completion timestamps/evidence, then verifies the
execution receipt, technical checks, MP4 digest and size. It does not invent
missing identifiers or completion times. `scripts/a3_delivery_cli.py` forwards
the packaged Skill 03 CLI arguments while loading the protected Sheets and
Drive bindings in memory. Linked Docs are read through Drive export using the
already granted Drive read scope. The synthetic no-write contract test is
`python3 -m unittest tests.test_three_skill_synthetic -v`; credential and Drive
Doc export checks are covered by `python3 -m unittest
tests.test_a3_google_auth_adapter -v`. See the setup document for handoff JSON
requirements and recovery procedure.

Do not run a render, Drive upload, registry write, publication, or schedule
activation as part of setup or qualification. Those operations need separate
authorization. Publish repository changes through the approved GitHub branch
and PR process; Cloud drafts require owner review and publication before a new
task can verify the saved configuration.

## Local checks

```sh
python3 -m unittest discover -s tests -p 'test_*.py' -v
docker build -t a3-cce-edit-room:local-qualification .
```

Audio preparation runs a pinned Silero ONNX VAD to protect likely speech spans
before it trims long low-volume gaps. VAD is not transcription or forced
alignment; approved text still requires exact externally supplied word timings.
The prepared PCM WAV also has a configurable file-size cap (default 512 MiB);
reaching it removes the partial output and fails closed. Its schema 1.2 sidecar
records the measured output size and configured cap. The ASR provider remains
unqualified. Each manifest binds the six occupied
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
positive `EDIT_ROOM_MAX_UPLOAD_BYTES` and
`EDIT_ROOM_MAX_ASSET_STORE_BYTES` limits. Each FFmpeg stage also has a configurable
timeout (local default 900 seconds; deployment Compose requires a benchmarked
value) and a per-file output cap (local default 512 MiB; Compose requires a
benchmarked value). It also requires a total logical output-store cap and a
total HTTP request deadline in deployment. The runner serializes stages within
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
eight and applies a 60-second socket idle timeout.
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
mechanism, not a Google Drive downloader.

## Skill

The reusable skill is `.agents/skills/a3-cce-edit-room/SKILL.md`. Its support
by a dedicated hosted Codex origin, recurring scheduler and deployed worker
remain unqualified. See the V1.4 report and checkpoint before live use.

## Three-skill qualification

The separately packaged editorial intelligence, FFmpeg execution and content
registry delivery skills are installed under `.agents/skills/`. Their setup,
synthetic test commands, credential boundaries and qualification status are
documented in [A3 skills Cloud setup](docs/A3_SKILLS_CLOUD_SETUP.md) and the
[Combined Phase 01 report](docs/COMBINED_PHASE_01_REPORT.md). Do not use their
render or delivery operations without separate explicit authorization.
