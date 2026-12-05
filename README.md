# A3 CCE Edit Room (local qualification scaffold)

This repository contains the local A3 CCE Edit Room implementation: deterministic
calendar and four-style batch validation, conservative audio preparation,
approved-text subtitle alignment from supplied word timestamps, an FFmpeg render
compiler with source and final-media probing, durable render and batch receipts,
Google workspace read adapters,
resumable Drive delivery, staged Posting Registry writes, a controller pipeline,
an authenticated worker API and HTTPS client, and the reusable skill. External
providers and release verification are interfaces; the system is **not** a
qualified VPS deployment or production controller. Read `MISSION_CHECKPOINT.md`
and `A3_CCE_EDIT_ROOM_CONTINUATION_AND_ACCEPTANCE_REPORT_V1.3.md` before using it
for live work.

## Local checks

```sh
python3 -m unittest discover -s tests -p 'test_*.py' -v
docker build -t a3-cce-edit-room:local-qualification .
```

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
value); timeout leaves a durable `UNCERTAIN` stage for reconciliation. Do not put
tokens in the repository. The worker HTTP server caps concurrent handlers at
eight and applies a 60-second socket idle timeout; the total request can still
last longer while a client continues streaming data.
Local launch example:

```sh
EDIT_ROOM_API_TOKEN='<securely supplied value>' python3 -m a3_cce_edit_room.api
```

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

The reusable skill is `.agents/skills/a3-cce-edit-room/SKILL.md`. Its supported
installation and invocation from the dedicated hosted Codex origin remain
unqualified. See the report and checkpoint before using it for live work.
