# A3 CCE Edit Room VPS and Cloud Controller Runbook V1.3

**Status:** Inactive deployment candidate. This runbook describes the required qualified procedure; it is not evidence of VPS installation, hosted schedule creation, or production release. No command below has been run on the target host.

## Entry gates

Do not start target changes until the operator has:

1. Reconciled the actual approved deployment plan and applicable HES/BOS revisions with the V1.2/V1.3 user prompts. The CCE Master Context Handoff is excluded by V1.3.
2. Obtained the separate VPS TXT handoff through the authorized source and verified the intended SSH origin, current host identity and permitted account without copying the original Windows private key.
3. Completed the non-destructive host inventory and verified Docker project collision, CPU/RAM headroom, existing A3 service health, output/state/asset filesystem quota, backup/recovery and rollback.
4. Published approved container image by immutable OCI digest and reviewed third-party license/notice obligations. The present local image ID is not an OCI manifest digest.
5. Selected `EDIT_ROOM_STAGE_TIMEOUT_SECONDS`, `EDIT_ROOM_MAX_OUTPUT_BYTES`, `EDIT_ROOM_MAX_OUTPUT_STORE_BYTES`, `EDIT_ROOM_MAX_REQUEST_SECONDS`, upload caps and host quotas from a representative approved workload benchmark. Compose currently fails closed when those values are not set. Compose does not enforce host filesystem quotas.
6. Verified the exact source and Posting Engine schema/consumer/lock contract, approved Drive destination, authenticated Google identity and downstream media-link download behavior before enabling those paths.
7. Recorded the distinct authorization for any live Drive upload, Posting Registry write, `REEL` activation, or recurring production schedule. Plan approval alone is not that effect grant.

## Host preflight

From the verified authorized session, collect the read-only inventory required by the approved plan, including:

```text
docker ps -a
docker images
docker volume ls
docker network ls
docker system df -v
docker stats --no-stream
df -h
free -h
nproc
```

Inspect only the A3 services, project files, mounts, dependencies and health needed to establish coexistence. Record KEEP / BACKUP / REMOVAL_CANDIDATE / UNKNOWN with dependencies and recovery evidence. Do not prune images, networks or volumes; do not alter/restart existing Ollama, News Engine, CCE Image, Broker/Redis, n8n, databases, proxy, certificates or other shared service without exact authority.

## Installation sequence

1. Stage the reviewed Compose file and secret references in an authorized operator-only directory. Keep `.env`, API token, TLS material, and Google credentials outside Git and output evidence. Do not give root SSH or Docker socket access to the recurring controller.
2. Set the approved OCI repository and immutable manifest digest plus measured asset/output-store caps, request deadline, upload limits and benchmarked stage timeout. Apply host-enforced quotas for state, assets and outputs before launch; a Compose bind mount alone is not a quota.
3. Render and inspect the resolved Compose configuration. Confirm non-root UID 10001, 2 CPU / 4 GB caps (or plan-approved measured values), read-only root, dropped capabilities, no-new-privileges, internal/no-egress worker network and loopback-only port 8780. Verify no token or secret appears in captured output.
4. Start only the dedicated `a3-cce-edit-room` Compose project after confirming no project-name collision and approved deployment authority. Do not run `docker system prune` or touch unrelated services.
5. Verify the container's actual image digest, user, resource limits, mount quotas, FFmpeg/ffprobe/fonts, health endpoint and restart behavior. Put the API behind the approved TLS proxy with hostname verification and strict authentication; never expose the worker's plain HTTP port publicly.
6. Confirm host service health before and after startup. Record the same service set, image identities and health observations, plus any resource changes.
7. Run a non-production approved-media pilot through the authenticated HTTPS client. Verify real source probes, four serial outputs, output hashes and ffprobe properties. Use an isolated Drive/registry destination until live effects have separate authority.

## Daily hosted controller specification (inactive)

- Skill: `$a3-cce-edit-room` from the qualified hosted Codex origin.
- Trigger: one daily hosted agent execution at 10:00, `Asia/Kolkata`.
- Input: one eligible CONTENT_ID, four exact STYLE_01–04 manifests, 24 approved source clips, one approved narration and Audio Doc, SEO/caption source, and frozen content-specific six-slot maps.
- Run: reconcile existing durable batches first; admit once from the worker clock; preserve original run date; skip the batch when D+10 is Sunday; render serially; verify four artifacts; then use the approved Drive and registry providers. Never create a competing local/VPS cron.
- Schedule: ten calendar days from the original admitted IST date; each account CC_ACC_01–04 receives STYLE_01/02/03/04 at 09:00/12:00/18:00/21:00 IST, exactly 16 rows for a valid production batch.
- Recovery: persist the batch ID; resume only from the worker's durable GET/resume routes; reconcile uncertain render/upload/registry effects before retrying. Keep REEL and schedule activation disabled until the specific release gate passes.

The current cloud environment has no schedule capability evidence, no active Google egress/credentials and no verified worker endpoint. Do not translate this specification into a reminder, laptop task or VPS cron.

## Rollback

1. If a new worker deployment harms an existing service or fails health checks, stop only the verified Edit Room Compose project. Do not remove its volumes.
2. Restore the previously recorded Edit Room Compose file and immutable image digest, then start only that project.
3. Verify Edit Room health plus the preflight A3 service set, resource use and dependency health. Preserve logs and stage receipts for diagnosis; do not delete outputs/state to make a retry pass.
4. If rollback cannot restore the observed state, stop target changes and use the approved VPS incident process. Never roll back by pruning shared Docker resources or changing other services.

## Current qualification boundary

The local Docker image and synthetic test suite are qualified only in the cloud workspace. Target identity, VPS capacity/quota, hosted controller, real media, Google/registry behavior, release readiness, and natural scheduled execution remain unverified. Record those as separate acceptance levels.
