# A3 CCE Edit Room — VPS, Domain and Rollback Runbook V1.4

**Status:** inactive deployment candidate. The System Owner has authorized a dedicated Edit Room project and domain binding subject to a verified target, host access, capacity, service preservation and security preflight. No VPS command or deployment occurred during this task.

## Current target facts

- Requested domain: `ffmpeg.skartsacademy.com`; intended URL: `https://ffmpeg.skartsacademy.com`.
- The task runtime returned no DNS answer for the subdomain. Authoritative DNS provider, current record, verified destination, reverse proxy and TLS manager are unknown. Do not create or overwrite DNS records until the intended VPS/proxy target is verified.
- The supplied handoff reports a historical Windows SSH alias and key path. That key was not copied; the task has no current target credential. Do not use a historical address/fingerprint as current access proof.
- Local `compose.yaml` defines project `a3-cce-edit-room`, a non-root UID 10001 worker, loopback-only host port 8780, internal Docker network, read-only root filesystem, dropped capabilities, no-new-privileges, 2 CPU and 4 GiB memory. These are candidate settings, not VPS observations.
- Host filesystem quotas, target headroom, existing service health, published immutable image digest and benchmarked workload caps are not established. `.env.example` is a placeholder template, not deployable configuration.

## Entry checks

Use only an Owner-authorized infrastructure executor. Before any write:

1. Verify the intended host identity against a current independently supplied SSH fingerprint or approved private-network identity. Confirm the logged-in user and permitted project path.
2. Run read-only inventory for Docker/Compose, containers, images, networks, volumes, bind mounts, resource consumption, CPU, memory, disk, reverse proxy, certificates, and existing A3 services.
3. Record each existing service as KEEP / BACKUP / REMOVAL_CANDIDATE / UNKNOWN, with its dependency and health evidence. Preserve Ollama, News Engine, CCE Image, shared Redis/Broker, n8n, databases, proxy/certificates, and all unrelated domains.
4. Verify CPU/RAM headroom and select a single-render starting limit from actual measurements. Determine supported host quota enforcement and bind state/assets/outputs to quota-controlled paths before startup. Compose caps and FFmpeg `-fs` do not provide a hard filesystem quota.
5. Build and publish the reviewed source as an immutable OCI manifest digest. Record the exact digest, source commit, dependency/license notices, and rollback identity. A local Docker image ID is not a deployable registry digest.
6. Replace every `.env.example` placeholder in an operator-only secret/config store. Set a unique worker API token and separate dashboard credentials. Never capture secret values in command output or evidence.

## Dedicated worker deployment

1. Confirm no existing Compose project named `a3-cce-edit-room` conflicts.
2. Pre-create and verify owner/group/mode for the state, assets, and outputs directories on the quota-controlled filesystem. The asset root must be canonical, owned by UID 10001 inside the worker, and mode `0700`; symlink path components are rejected. Keep existing data untouched.
3. Render the Compose configuration into a protected local view; verify immutable digest, 2 CPU / 4 GiB or approved measured limits, UID 10001, read-only root, dropped capabilities, `no-new-privileges`, internal network, loopback-only port, healthcheck, and required measured caps. Do not print tokens.
4. Start only the dedicated project. Verify the actual running image digest, UID, memory/CPU limits, paths/quotas, FFmpeg, FFprobe, libass, Tamil font match, health endpoint, restart recovery, and pre-existing service health before and after startup.
5. Keep the worker's container network internal. The current worker API does not fetch Google files or call the registries. Do not mount Google private keys into the renderer container. Any future integration service needs a separate reviewed, constrained network/secret boundary.

## Domain, reverse proxy and Owner dashboard

1. Inspect current DNS at the authoritative provider and verify the intended VPS/proxy address before any change. If an Owner action is required, provide the exact record type, record name, and destination only after these are verified.
2. Inspect the existing reverse proxy and TLS renewal configuration. Add only the exact host `ffmpeg.skartsacademy.com`, route it to loopback `127.0.0.1:8780`, preserve every existing virtual host, and use the current certificate-management mechanism.
3. Verify the full certificate chain, hostname, validity, renewal behavior, and HTTP-to-HTTPS policy. Do not expose port 8780 publicly or bypass browser certificate warnings.
4. The authenticated dashboard is served at `/` and `/dashboard`; `/v1/dashboard-summary` is its JSON view. All require Basic credentials configured by `EDIT_ROOM_DASHBOARD_USER` and `EDIT_ROOM_DASHBOARD_PASSWORD`, separate from `EDIT_ROOM_API_TOKEN`. Anonymous dashboard access and Bearer-only access must fail. Confirm these routes traverse HTTPS before entering credentials.
5. Exercise only read-only dashboard health and aggregate views. Unknown/untracked audio or caption state, schedule state, Google integrations, and operational readiness must remain visibly unverified or disabled. Do not create a client-demo route with real client data.

## Cloud controller and schedule

- Cloud draft revision 9 contains the pending `EDIT_ROOM_WORKER_URL=https://ffmpeg.skartsacademy.com`, the `EDIT_ROOM_WORKER_TOKEN` requirement (no binding saved), and restricted Google/model/worker egress hosts. It is saved but unpublished; the active `source_config_version_id` matches its `base_version_id` and remains restricted without custom hosts or secrets. The user must review, save, and publish the draft in environment settings. Recheck actual runtime configuration after publication.
- Set the Cloud worker token securely; make it match the VPS `EDIT_ROOM_API_TOKEN`. Do not give the controller SSH, root, Docker socket, or arbitrary shell access.
- This task has no supported recurring hosted Codex scheduler capability. Keep the reusable skill and daily 10:00 Asia/Kolkata invocation procedure prepared but inactive. Do not substitute VPS or laptop cron.
- The worker enforces the business schedule only on a future eligible invocation: target date is the immutable original IST admission date + 10 calendar days; skip Sunday without shifting; STYLE_01/02/03/04 use 09:00/12:00/18:00/21:00 IST across CC_ACC_01–04. `REEL` remains disabled for tests and unapproved runs.

## Required post-deployment acceptance

Only after the entry checks and target launch, record separate evidence for:

- health response, authentication (anonymous 401 and authenticated success), root/dashboard authentication, and Basic/Bearer credential separation;
- actual container/image identity, UID, CPU/RAM limits, host filesystem quota enforcement under an authorized isolated test, internal network, and state/assets/output permissions;
- before/after health for the existing service set;
- DNS record and resolver answers, HTTPS certificate chain/hostname/renewal, reverse-proxy route, and public API restrictions;
- worker restart and durable job recovery, then a synthetic non-production remote render with output hash/ffprobe validation;
- Cloud-to-worker HTTPS communication after revision 9 is published;
- separate later qualification of current Google schemas, approved Drive destination, Posting Engine consumer/lock, duplicate prevention, and safe isolated effects;
- separate real-media acceptance after the Owner supplies one approved CONTENT_ID, four STYLE_ID records, 24 mapped clips, narration, Audio Doc, SEO/caption, and exact slot maps.

No synthetic test qualifies a production upload, live Posting Registry append, `REEL`, recurring schedule, natural daily trigger, or social publication.

## Rollback

If the Edit Room project harms existing service health or fails its own gates, stop only the verified Edit Room Compose project and retain all receipts/data. Restore the recorded previous Edit Room image digest and Compose configuration, then verify the same existing service set and Edit Room health. Do not prune, remove volumes, delete other projects, or change unrelated proxy routes/certificates. If the pre-change state cannot be restored, stop and use the VPS owner's incident process.
