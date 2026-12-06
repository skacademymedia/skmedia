# A3 CCE Edit Room — Consolidated Deployment, Review, Blockers and Operations Pack V1.4

**Prepared:** 2026-12-06 Asia/Calcutta
**Queen verdict:** **INCOMPLETE — NOT ACCEPTED** for VPS deployment and production acceptance.

This file combines the complete contents of the five listed V1.4 reports/guides into one document. The source files remain unchanged. Heading levels are nested under each part for navigation; document text and evidence are preserved. Relative links inside source text continue to point to their original repository paths.

## Contents

- [Part 1 — Deployment and Dependency Resolution Report](#deployment-report) — `A3_CCE_EDIT_ROOM_VPS_DEPLOYMENT_AND_DEPENDENCY_RESOLUTION_REPORT_V1.4.md`
- [Part 2 — Independent Review](#independent-review) — `evidence/independent_review_v1.4.md`
- [Part 3 — Three-Level Blocker Validation Log](#blocker-log) — `evidence/blockers.md`
- [Part 4 — VPS Deployment and Rollback Runbook](#vps-runbook) — `docs/vps-deployment-and-rollback-runbook-v1.4.md`
- [Part 5 — Google Authentication Owner Setup Guide](#google-auth-guide) — `A3_CCE_EDIT_ROOM_GOOGLE_AUTHENTICATION_OWNER_SETUP_GUIDE_V1.0.md`

<a id="deployment-report"></a>

## Part 1 — Deployment and Dependency Resolution Report

### A3 CCE Edit Room — VPS Deployment and Dependency Resolution Report V1.4

**Mission:** `A3-CCE-ER-V1.4`
**Prepared:** 2026-12-06 Asia/Kolkata
**Queen verdict:** **INCOMPLETE — NOT ACCEPTED**

The local Edit Room implementation, authenticated Owner dashboard, Cloud onboarding draft, credential setup guide, VPS runbook, and isolated qualification are prepared. The integrated objective is not accepted: no authorized VPS session or deployment, DNS/TLS route, live Cloud-to-worker connection, qualified Tamil ASR/alignment, approved production media, hosted recurring schedule, four production videos, or sixteen live Posting Engine records were available or verified. V1.4 authority permits the dedicated deployment only after identity, safety, capacity, and service-preservation gates; it does not authorize bypassing those gates or creating production effects without their separate release conditions.

#### Mission contract and result

The required production outcome is one eligible batch producing four distinct approved edited videos and exactly sixteen Posting Engine records (four accounts by four time slots). The calendar remains the original IST admission date + ten calendar days; a Sunday target is skipped without shifting. The four style/time assignments remain STYLE_01 at 09:00, STYLE_02 at 12:00, STYLE_03 at 18:00, STYLE_04 at 21:00 IST across CC_ACC_01..04. `REEL` is not used in tests. The Posting Engine, rather than this worker, is the publisher.

Local code now includes a read-only Owner dashboard at `/` and `/dashboard`, plus `/v1/dashboard-summary`. Dashboard Basic credentials are separate from the worker API Bearer token and fail closed when missing or equal. The summary reports persisted aggregate batch/job/stage states, job counts by style, and successful final-render receipts. Audio/caption tracking is not present in the worker and remains unverified; scheduling, delivery, registry readiness, and operational readiness are explicitly disabled or unverified. Unknown labels are mapped to `OTHER`, and an unknown database is not reported as an empty work history.

#### Work completed

- Added the authenticated, read-only dashboard and API summary, independent of the worker Bearer credential.
- Hardened Compose to require separate dashboard credentials. Added a secret-free `.env.example`; its `example.invalid` registry and `REPLACE...` resource limits are placeholders and cannot be deployed as-is.
- Updated the reusable skill and project guidance with the V1.4 operation boundaries.
- Added the VPS/domain/rollback runbook and Google authentication owner setup guide. The guide marks console paths as not live-verified, does not use the ambient task-process credential file, and distinguishes a proposed VPS-side integration from the current controller design.
- Saved Cloud onboarding draft revision 9 with the proposed restricted endpoints, worker URL, and a worker-token secret requirement. It is **unpublished**; no secret binding was saved. The active `source_config_version_id` is opaque and matches the draft's `base_version_id`; current enforcement still has no custom hosts, runtime variables, secret bindings, or outbound identities.
- Recorded source provenance, current blockers, actual Bee assignments, and independent review evidence.

#### Local qualification evidence

- Built local image `a3-cce-edit-room:local-qualification-v1.4`, image ID `sha256:cbf25f06bc7dca1587409bc02b29951012c30b6456484adc87f5858364bf0516`, size 852,369,481 bytes, configured runtime user `10001:10001`. This is a local Docker image ID, not a published OCI manifest digest.
- Hardened Docker test run: **123 tests passed in 24.473 seconds**. The test container used no network, read-only root, non-root UID 10001, dropped capabilities, `no-new-privileges`, a 4 GiB memory cap, a 2 CPU cap, and temporary read-only test input. Test data was synthetic.
- Isolated API/dashboard startup smoke passed with no network, no published port, read-only root, dropped capabilities and synthetic credentials: `/health` 200; worker `/v1/status` anonymous 401/authenticated 200; dashboard root anonymous 401/Bearer-only 401/Basic 200; `/dashboard` and `/v1/dashboard-summary` Basic 200. The response reported `operational_readiness=unverified`. The smoke container was removed; no worker is left running.
- `docker compose --env-file .env.example -f compose.yaml config --quiet`, `python3 -m compileall -q src tests`, and `git diff --check` passed.

These results qualify local source, image, fixtures, and credential separation only. Synthetic fixtures are not production videos and do not demonstrate real speech completeness, Tamil caption timing, downstream delivery, live registry acceptance, or VPS performance.

#### External deployment and production state

- **VPS:** No current SSH identity is available in this task. The historical Windows SSH key was not copied. No target connection or VPS command was attempted; Docker state, host capacity, quota enforcement, existing-service health, and rollback are unknown.
- **DNS/domain:** `getent ahosts ffmpeg.skartsacademy.com` returned no address from this task runtime. This observation does not establish authoritative DNS state. No record, proxy route, certificate, or HTTPS worker endpoint was changed or verified.
- **Cloud worker integration:** Draft revision 9 is pending review/publication; `EDIT_ROOM_WORKER_TOKEN` has no saved secret binding. No Cloud-to-worker request was made.
- **Google:** No Google API request, registry read, Drive upload, or Posting Engine write occurred. The task process exposed a nonempty `GOOGLE_APPLICATION_CREDENTIALS` path to a readable file, but it was not opened, parsed, or used; identity and provenance remain unknown. Cloud has no corresponding secret binding. The current controller consumes injected Google adapters; the worker API exposes no Google routes and does not consume Google credentials.
- **Speech:** Silero VAD is installed and locally tested but does not transcribe or align Tamil. No qualified Tamil-capable ASR or forced aligner/model artifact, approved speech fixture, or approved research audit is present. The V1.4 named Edit Room Skills Research and Technical Audit was not supplied.
- **Production package/effects:** No approved CONTENT_ID package, four STYLE_ID records, 24 mapped source clips, narration, Audio Doc, SEO/caption policy, or content-specific slot maps were available. No four production videos, sixteen live Posting Engine records, `REEL`, recurring schedule, or social publication resulted.
- **Scheduler:** The enabled tools do not provide the required supported hosted recurring controller schedule. No laptop or VPS cron was created as a substitute.

#### Blocker disposition

Three-level validation is recorded in [`evidence/blockers.md`](evidence/blockers.md). The remaining blockers are bounded: current authorized VPS access/host identity; DNS/proxy/TLS verification; the missing research audit and a licensed, benchmarked Tamil ASR/alignment path; Owner-identified Google project, approved identity, current schemas, Shared Drive/ownership and lock/consumer contract; publication and secret binding for Cloud draft revision 9; hosted recurring scheduler; approved production media and separately gated release effects; and measured host quotas/workload limits. They block live deployment and production acceptance, not the completed local implementation.

#### Required continuation

1. Publish/review Cloud draft revision 9 and create the worker-token binding through the Cloud environment's secured settings; confirm active runtime values afterward.
2. Provide an Owner-authorized VPS operator path with current host identity/fingerprint. Follow the read-only inventory in [`docs/vps-deployment-and-rollback-runbook-v1.4.md`](docs/vps-deployment-and-rollback-runbook-v1.4.md) before writing. Establish measured capacity, protected paths, hard host quotas, immutable OCI publication, service-preservation evidence, and rollback identity.
3. Verify authoritative DNS ownership, current destination, reverse proxy, and TLS on the qualified host. Only then bind the worker URL and verify HTTPS/authentication.
4. Follow [`A3_CCE_EDIT_ROOM_GOOGLE_AUTHENTICATION_OWNER_SETUP_GUIDE_V1.0.md`](A3_CCE_EDIT_ROOM_GOOGLE_AUTHENTICATION_OWNER_SETUP_GUIDE_V1.0.md) to select an existing A3 project and approved Shared Drive or dedicated OAuth-user design. Identify credentials in a secure channel; do not paste secrets into chat. Verify current registry headers, consumer behavior, and shared lock before effect testing.
5. Supply the missing research audit if it remains controlling, or qualify an approved Tamil ASR/alignment candidate and fixture under the actual resource limits. Separately provide the approved real-media package and release authority.
6. Enable a supported hosted recurring controller feature before claiming automatic daily operation. Keep production/release activation disabled until independent acceptance covers the VPS, HTTPS, real media, delivery and exact 16-row staging contract.

#### Evidence index

- Source and authority provenance: [`evidence/source_manifest.md`](evidence/source_manifest.md)
- Three-level blockers: [`evidence/blockers.md`](evidence/blockers.md)
- Bee assignment ledger: [`evidence/worker_ledger.md`](evidence/worker_ledger.md)
- Independent adverse review: [`evidence/independent_review_v1.4.md`](evidence/independent_review_v1.4.md)
- Current resume checkpoint: [`MISSION_CHECKPOINT.md`](MISSION_CHECKPOINT.md)
- Reusable skill: [`.agents/skills/a3-cce-edit-room/SKILL.md`](.agents/skills/a3-cce-edit-room/SKILL.md)

#### Repository persistence

The implementation/deployment-preparation commit `aa05ec516467bc9a4deb693e65833bb42bb71d4a` was pushed normally from branch `work` to `origin/main`; the immediate remote readback matched. Report/checkpoint/independent-review evidence commit `cd80a89fbc3e65bd616a808104f60e5051c8f327` was then pushed normally and also matched the immediate remote readback. The follow-on source-manifest/checkpoint synchronization and final remote readback are recorded in the user handoff. A commit does not change the incomplete operational verdict above.

---

<a id="independent-review"></a>

## Part 2 — Independent Review

### Independent Review — A3 CCE Edit Room V1.4

**Mission:** `A3-CCE-ER-V1.4`
**Reviewer:** `/root/independent_review` (actual collaboration worker)
**Queen verdict:** **INCOMPLETE — NOT ACCEPTED** for integrated deployment and production acceptance.

#### Review scope

The reviewer read the Harness Engineering Standard V1.2 and independently inspected the local dashboard/API behavior, Compose credential boundary, summary-state semantics, and test changes. It reran the focused dashboard/API suite with:

```text
python -m unittest discover -s tests/api -p 'test_api.py'
18 tests passed
```

This was local source and synthetic-test review only. The reviewer did not access a VPS, DNS provider, Google project, production registries, approved media, or a hosted scheduler.

#### Adverse findings and correction history

1. The first review found dashboard summary gaps: absent audio/caption/style/completed/readiness categories, unclear handling of unknown database state, possible confusion between missing and empty ledgers, and raw unknown labels. The dashboard was revised to expose the defined categories, retain unverified/disabled states, distinguish unknown database from no recorded work, report partial state if only the jobs ledger exists, and map raw unknown labels to `OTHER`.
2. The next review found a misleading “none recorded” result for an unknown database, missing partial-ledger availability behavior, and a missing successful-output-count assertion. These were corrected.
3. The reviewer then noted that sensitive unknown batch/stage labels needed direct redaction assertions. Queen added those regression assertions. The reviewer inspected that test delta, confirmed both rows increment `OTHER` and raw labels are absent, and found no defect in the delta. It noted unknown job-state redaction was not yet asserted; Queen added a corresponding sensitive unknown job-state case and asserted `OTHER` mapping and suppression in the full regression suite.

The final full hardened image suite, run after the additional regression, passed **123/123 in 24.473 seconds**. The final test-only addition was not separately rerun by the independent reviewer; the reviewer had directly inspected its earlier batch/stage regression and the full suite was rerun by Queen after all changes.

#### Review conclusion and limits

No blocking defect was reported in the reviewed local dashboard/API delta after the listed corrections. The dashboard is read-only and requires separate HTTP Basic credentials; local smoke confirmed anonymous and Bearer-only access is rejected. However, the dashboard is not exposed through a verified HTTPS proxy here. Local code/image tests do not qualify current VPS identity, target resource limits or quotas, DNS/TLS, live Cloud secrets, Google auth, Tamil speech recognition/alignment, real-media output, registry writes, automatic scheduling, or release. The integrated mission therefore remains **INCOMPLETE — NOT ACCEPTED**.

---

<a id="blocker-log"></a>

## Part 3 — Three-Level Blocker Validation Log

### ER01 Blocker Validation Log

Mission: `A3-CCE-ER-V1.2`
Attempt: `ER01-source-audit-20261205-01`
Scope: workspace source/access inventory only; this log does not claim an external access test.

#### Candidate blockers and three-level validation

##### B-ER01-01 — Controlling source set unavailable

- **Level 1 — Worker evidence:** The only non-Git file found under `/workspace` is the 232-line user attachment `A3_CCE_EDIT_ROOM_SINGLE_TAKE_BEES_EXECUTION_PROMPT_V1.2.md` (SHA-256 `d7dff9d008426f4b5348533a2f0c4079870db4af7f0ea8df3bf70a0b21a0361e`). The deployment plan, HES, BOS, research audit, context handoff, historical plans, and applicable environment contract named by that prompt were not present in the inspected workspace. No attempt was made to retrieve them externally.
- **Level 2 — Necessity/challenge:** The master prompt explicitly makes the deployment plan controlling and HES/BOS normative, and requires exact source manifest/reconciliation. The single prompt supplies a business contract and references section names, but not the missing sources' content or revisions. It does explicitly include the style/time table: STYLE_01 at 09:00, STYLE_02 at 12:00, STYLE_03 at 18:00, STYLE_04 at 21:00 IST for each account. Local validators may implement those stated values; the missing deployment plan/standards still block source-compliance claims. Caption policy, source-specific occupied-slot maps, and actual registry/consumer schemas remain unverified.
- **Level 3 — Queen disposition:** This is a blocker to authoritative source acceptance and any dependent live production/deployment decision, not to isolated implementation based on the prompt's explicit contract. Continue unaffected local implementation and testing; request/provide exact missing source files through an authorized channel before asserting full source compliance or resolving conflicting policy.

##### B-ER01-02 — VPS access and resource state not established

- **Level 1 — Worker evidence:** The prompt itself calls the SSH information historical and says the original private key is in the original Windows user profile, not cloud Codex. This audit did not inspect that original environment, attempt a login, or run target Docker/resource commands. Thus no current authenticated origin, pinned host-key observation, Docker state, capacity, co-resident health, or rollback evidence exists in this audit.
- **Level 2 — Necessity/challenge:** Actual VPS installation is expressly conditional on effective access, scope, resource safety, and authorization. Historical fingerprints and a prior login claim cannot satisfy a current connection/preflight. The prompt prohibits transferring the private key, password fallback, disabling strict host checking, and unapproved key grants. No safe route was evidenced within this task's file-only scope.
- **Level 3 — Queen disposition:** Block only actual target preflight/deployment and host qualification. Continue local worker/image/contract development; do not touch the target until authorized-origin access and target state can be verified. The needed next evidence is an authorized, strict-host-verified session from the original environment (or owner-mediated equivalent) plus the specified read-only preflight.

##### B-ER01-03 — Registry and consumer contracts not available

- **Level 1 — Worker evidence:** No current registry header/schema export, account registry, Posting Engine workflow/consumer contract, or registry readback exists in the inspected workspace. The master prompt embeds historical observations and target URLs but says to re-read live headers and consumer behavior. No external Google access was exercised in this audit.
- **Level 2 — Necessity/challenge:** The prompt forbids guessing schema mappings and live writes; it conditions writer qualification on exact current headers, supported time type, ID mapping, deduplication, status gating, and verified account/media identity. Historical sample headers do not establish current acceptance. A local isolated 16-row fixture can test arithmetic, but cannot prove live consumer compatibility or authorize a write.
- **Level 3 — Queen disposition:** Block only registry adapter finalization against actual production schema, live readback/writes, `REEL` release, and production qualification. Continue schema-neutral validators and isolated fixtures. Next evidence: authorized read-only current schemas and consumer contract; any live mutation still requires the precise reserved authorization named by the prompt.

#### Unaffected work ready to continue

- Implement/test deterministic D+10, IST, Sunday skip, four-account × four-time row arithmetic from the explicit prompt contract.
- Implement local manifest structure, shot-slot occupancy, duration math, and FFmpeg argument generation without executing against real approved media.
- Prepare an inactive, isolated Docker worker definition and narrow interface skeleton, clearly marked unqualified for the VPS and without credentials.
- Preserve source provenance/checkpoints and identify required acceptance evidence.

#### Escalation boundary

No new credential grant, external registry mutation, VPS resource deletion, shared-service change, Drive-sharing expansion, production upload, recurring schedule activation, or social publication was authorized or performed by this audit. The prompt's plan-approval statement does not override its own reserved-action gates.

### V1.3 continuation — current three-level blocker validation

This addendum supersedes any earlier statement about the CCE Master Context Handoff. V1.3 explicitly excludes it; its absence is **not** a blocker. Earlier ER01 entries above describe the historical V1.2 checkout and remain as provenance, not current state.

#### B13-01 — Governing deployment and orchestration source files

1. **Worker evidence:** Full mounted-file inventory has two distinct user documents: V1.2 prompt (SHA-256 `d7dff9d008426f4b5348533a2f0c4079870db4af7f0ea8df3bf70a0b21a0361e`) and V1.3 continuation text (SHA-256 `a441f3c214ed64c15d8dd7c5f6c89524f06280af066a762e3a9191dd0175a54d`). The approved plan, HES, BOS, research audit, and separate VPS TXT are absent. V1.3 excludes the CCE Master Context Handoff.
2. **Coordinator challenge:** The prompts provide business rules and side-effect gates, but they do not contain the approved deployment plan's complete host/capacity/release clauses or HES/BOS requirements. Historical SSH details embedded in V1.2 are explicitly not current access proof. Exact sources are needed to verify conformance and choose safe target actions.
3. **Queen disposition:** Blocks authoritative standards conformance and target-dependent deployment/release decisions only. Preserve local work and do not request the excluded CCE handoff. The other listed controlling documents and handoff must become available through an authorized source before their dependent claims can be accepted.

#### B13-02 — Authorized current VPS access and resource preflight

1. **Worker evidence:** V1.2 names historical `169.58.170.24` / `n8n.skartsacademy.com`, alias/user and host fingerprint, but says the private key is in the original Windows profile and prohibits copying it. Cloud environment status has one SSH portal on port 22 without an origin/target binding, no outbound identity, and no secret bindings. The separate TXT handoff is not in the attachment inventory. No target login or resource command was attempted.
2. **Coordinator challenge:** Deployment requires current authenticated origin, strict host-identity verification, and non-destructive Docker/service/CPU/RAM/storage inspection before installing the worker. A historical IP, fingerprint or prior login claim is insufficient and there is no safe credential path in this task.
3. **Queen disposition:** Blocks VPS installation, target identity/resource acceptance, target service-health verification and rollback qualification. Continue local engineering. The required dependency is a usable authorized execution path to the intended host with current host identity; do not probe an unknown target or transfer the historical private key.

#### B13-03 — Live source/destination schemas, Google identity and service access

1. **Worker evidence:** No Google Sheets/Drive connector is available. Cloud status reports restricted network policy, no Google credentials/outbound identity, and no applied Google egress. Saved draft revision 6 contains six Google hosts plus `openaipublic.azureedge.net`, but remains unpublished/unapplied. No live headers, account registry, consumer behavior, Drive folder, shared Redis/HTTPS Broker lock or readback were observed.
2. **Coordinator challenge:** Source registries are read-only; the destination writer must match actual schema, media link semantics, account mapping, lock ownership, dedupe rules, and Posting Engine activation behavior. Network allowlisting alone does not authenticate a user or prove downstream download behavior.
3. **Queen disposition:** Blocks source admission, real Drive delivery/link verification, registry integration acceptance and any live write. The local adapters/controller can be reviewed independently. A user must publish the saved environment policy and provide a supported authorized Google identity, while the actual registry/consumer/lock contracts must be read from their authorized sources.

#### B13-04 — Approved media, speech alignment and editorial acceptance

1. **Worker evidence:** No approved 24-clip CONTENT_ID, approved narration, Audio Doc, SEO/caption policy, approved visual reference or real speech sample is mounted. The local worker now runs pinned Silero VAD ONNX and protects padded likely-speech spans from amplitude-based silence cuts. Synthetic formant-like fixtures exercise the VAD path; they do not qualify Tamil speech recognition or real media. Subtitle word times still come from an external provider.
2. **Coordinator challenge:** Synthetic fixtures cannot establish spoken-word preservation, Tamil/Tanglish alignment, approved occupied slots, semantic order, professional visual quality or a real four-style pilot. Correct timestamps and approved wording must be grounded in actual narration and Audio Doc.
3. **Queen disposition:** Blocks approved-media editing acceptance and the production four-video/four-upload/sixteen-row outcome. The worker-side source probe and local deterministic modules can proceed. A representative approved media package and separately qualified ASR/alignment source are required for the real pilot; no wording, video or narration is generated in their place.

#### B13-05 — Speech-aware narration and caption alignment capability

1. **Worker evidence:** The audio processor runs pinned Silero VAD ONNX on bounded streamed 16 kHz PCM and subtracts padded likely-speech spans from FFmpeg silence candidates. Prepared PCM is capped at a configured byte maximum (512 MiB by default); schema 1.2 records measured output bytes and cap, and the controller rejects invalid size/cap attestations before rendering. The report still states `VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED`. `subtitles.py` validates exact approved text against supplied word times and bounds them to measured prepared narration. It does not generate transcript or word alignment. No Tamil-capable ASR/forced-aligner is installed. Current environment egress to `openaipublic.azureedge.net` failed with proxy 403; cloud draft revision 6 allows that host but is unpublished and not applied. No approved narration is mounted.
2. **Coordinator challenge:** VAD protects likely speech but cannot prove every spoken word is retained. The exact approved Audio Doc still must be recognized/aligned against the prepared audio; guessed or mismatching text is not acceptable. A model must be licensed, pinned, fit the approved runtime envelope, and be benchmarked with Tamil/mixed-language approved speech. The model-weights host is unavailable until the environment draft is published or an authorized model artifact is supplied.
3. **Queen disposition:** Continue local ASR/alignment implementation and fixture qualification when a model artifact is accessible; this is still an engineering gap, not an owner-only decision. ER04 remains partial until a suitable inference path and approved speech evidence pass. The saved restricted egress draft requires owner review/publish; alternatively an authorized model artifact may be supplied. No broad egress was enabled.

#### B13-06 — Storage, runtime and request resource ceilings

1. **Worker evidence:** Compose sets 2 CPU / 4 GB and a 64 MiB `/tmp`; assets have per-file and logical-store caps. FFmpeg stages are serialized within one worker process, receive a persisted `-fs` cap reduced to remaining logical output-store capacity, and leave an `UNCERTAIN` receipt when a cap is reached. The runner rejects non-regular files and traversal errors in its output tree and stops admission when its logical store cap is exhausted. FFmpeg may overshoot `-fs` by its final write chunk; the guard is process-local and is not an enforced filesystem quota. The API checks its request deadline (default local 900 seconds; Compose requires an explicitly benchmarked value) while reading requests, before dispatch, and before writing responses/artifact chunks, in addition to the 60-second socket idle timeout. An in-flight synchronous bounded probe/database call is not forcibly preempted. State/assets/outputs require pre-created host bind paths. Compose requires `EDIT_ROOM_STAGE_TIMEOUT_SECONDS`, `EDIT_ROOM_MAX_OUTPUT_BYTES`, `EDIT_ROOM_MAX_OUTPUT_STORE_BYTES`, `EDIT_ROOM_MAX_REQUEST_SECONDS` and upload caps. No VPS capacity/quota measurement exists.
2. **Coordinator challenge:** These application guards improve admission but cannot replace host-enforced filesystem quotas for output/intermediate/state exhaustion. The single-process output-tree scan does not coordinate other processes or replicas. Capacity and proxy request limits must be measured against existing A3 services and the intended 24-clip workload.
3. **Queen disposition:** Blocks VPS capacity acceptance and deployment as a safe production worker. Local code/image qualification may continue. Pre-create/quota bind paths, benchmark all configured limits, and qualify the complete request-size/time policy at the authorized proxy after target design and headroom are available; do not label Compose settings or `-fs` as a host quota.

#### B13-09 — Source approval authenticity and editorial profile

1. **Worker evidence:** Manifest v2 includes provider approval reference, revision, source-record hash, occupied slots and a selection digest. The digest is unkeyed and calculated from the same caller-controlled fields. The source probe now requests and records `pix_fmt` when reported; its generic envelope checks a nonempty codec name, dimensions and frame rate but applies no codec/pixel-format allowlist.
2. **Coordinator challenge:** Neither a self-consistent digest nor a measured media profile authenticates the upstream approval or establishes that the chosen codec/format is editorially acceptable. No authoritative provider signature/schema validator or approved per-content source profile is available.
3. **Queen disposition:** Blocks authenticity and approved source-profile acceptance. Keep provider authenticity an external qualified gate; implement a trusted adapter only when its authoritative schema/signature and profile rules are available. The local manifest/probe checks remain defense-in-depth only.

#### B13-07 — Hosted daily controller and natural schedule execution

1. **Worker evidence:** The local skill, controller and HTTPS worker client exist. The managed environment exposes no schedule capability, Google outbound identity, deployed worker endpoint or hosted controller qualification evidence. No local/VPS cron was created.
2. **Coordinator challenge:** V1.2 requires actual cloud-hosted Codex automation at 10:00 Asia/Kolkata and specifically disallows substituting a local task, reminder, or VPS scheduler. A manual call cannot prove a natural daily trigger or recovery after a turn ends.
3. **Queen disposition:** Blocks the permanent cloud-operated daily workflow and scheduled execution acceptance. Continue local controller/client tests. The current product/account must expose a supported hosted recurring agent task, repository/skill access, secure credential binding and tested continuation before activation.

#### B13-08 — Live release authority

1. **Worker evidence:** Code now requires an injected verifier for `REEL` activation; no batch-bound owner grant or production-release evidence was supplied or exercised. No Drive uploads, Posting Registry writes, activation, VPS effects or social publication occurred.
2. **Coordinator challenge:** V1.2 explicitly reserves live uploads, registry mutation, `REEL` activation and recurring production schedule activation. Approval of the overall deployment plan does not itself establish the specific effect grant.
3. **Queen disposition:** Blocks those protected external effects and final production acceptance. Keep staged/local candidates inactive. Only the responsible Owner may supply the exact release authority under the approved plan after all prerequisite acceptance gates pass.

#### V1.3 independent work completed despite these blockers

- Local deterministic calendar, manifest, source/final probe, renderer, durable job/batch, API/client and controller modules were implemented and qualified with isolated fixtures.
- Earlier ER08 reviews found and helped correct local issues. The latest independent delta review passed **119/119 tests** on image `sha256:18a5440542c18fe53202a91e509a076b3c8d8ff1c946738c46a34424f2a3a036`, found an injected prepared-audio cap-attestation gap, and verified the strict controller validation and regression. Its verdict remains `INCOMPLETE — NOT ACCEPTED`; see `independent_review_v1.3.md`.
- Docker Compose is local-parse qualified; the non-root image was built and smoke-tested locally. No target VPS or production outcome is claimed.
- The cloud egress draft was preserved; it has not been published or credentialed.

#### V1.4 continuation — current three-level validation (2026-12-06 Asia/Kolkata)

The latest user prompt authorizes a dedicated VPS deployment and binding the
supplied subdomain, conditional on verified current access, host identity,
capacity, preservation of existing services, and security. It does not remove
production-effect gates. The V1.2 Deployment Plan, Harness/Bees V1.2 standards,
Butterfly V1.0, ButterBee V1.0, and the separate handoff are now present and
read. The specific Edit Room Skills Research and Technical Audit is still
unavailable. The CCE Master Context Handoff remains excluded.

##### B14-01 — Current authorized VPS access and host preflight

1. **Worker evidence:** The handoff was read. It reports historical SSH alias
   `a3-vps-a3bot1`, prior login and host fingerprint, with the private key kept
   on the original Windows user profile. The current task process has no SSH
   agent identity, no files in `/home/agent/.ssh`, no target binding in Cloud
   status, and only the Cloud machine's inbound SSH portal 22. The Windows key
   was not copied. No VPS SSH connection or command was attempted.
2. **Coordinator challenge:** Current identity and strict host-key validation
   are required before inspecting Docker, existing A3 services, resources,
   quotas, reverse proxy, certificates, or changing the host. A historical
   fingerprint/prior-login claim cannot establish today's endpoint or current
   authorization. No keyless route or owner-approved new deployment identity
   is available in this task.
3. **Queen disposition:** Blocks target preflight, Docker deployment, quota
   enforcement, rollback qualification, VPS-side credential setup, and
   target-service acceptance only. Continue repository/dashboard/guide work.
   Remaining external prerequisite: an Owner-authorized executor with the
   current intended host identity and least-privilege access, or an
   Owner-mediated deployment session. Do not transfer the Windows private key.

##### B14-02 — DNS, reverse proxy and HTTPS for the supplied domain

1. **Worker evidence:** `getent ahosts ffmpeg.skartsacademy.com` returned no
   address from this Cloud runtime. No authoritative DNS service is connected;
   the current record/provider/destination, VPS proxy, certificate manager and
   TLS certificate are unknown.
2. **Coordinator challenge:** A DNS answer from another resolver would still
   need to be bound to the verified VPS or approved proxy. The address and
   certificate cannot be invented or written without target verification.
3. **Queen disposition:** Blocks DNS changes, HTTPS route/certificate
   qualification, cloud-to-worker health checks and a live domain acceptance
   claim only. The requested hostname and local authenticated dashboard/API
   are prepared. Once VPS access is verified, inspect authoritative DNS and
   existing ingress first; only then provide any precise Owner DNS action.

##### B14-03 — Missing Edit Room technical research audit

1. **Worker evidence:** The V1.4 attachment inventory contains the approved
   deployment plan, Harness/Bees standards, two integration/information
   standards, V1.2/V1.3 prompts, V1.4 request, and Global VPS Handoff. No file
   named or describing the requested **Edit Room Skills Research and
   Technical Audit** exists in the uploaded attachments or repository.
2. **Coordinator challenge:** The plan references earlier model/tool research.
   Without the audit, the previous candidate-selection rationale, versions,
   benchmark and license evidence cannot be independently relied on.
3. **Queen disposition:** Blocks claims of inheriting a verified ASR/alignment
   candidate and narrows model-selection evidence; it does not block the
   dashboard, Docker template, Cloud draft, credential guide or deterministic
   fixture work. Do not repeatedly request files already supplied. The
   remaining action is to provide that exact audit if it still governs model
   selection, or allow a fresh scoped candidate review after authorized model
   artifact access is available.

##### B14-04 — Tamil-capable speech recognition and word alignment

1. **Worker evidence:** The current code has Silero VAD, exact approved-text
   validation, SRT/ASS rendering, and a controller input for word timings; it
   does not run ASR or forced alignment. No licensed Tamil/multilingual model
   artifact or approved speech fixture is present. `openaipublic.azureedge.net`
   exists only in the unpublished restricted Cloud draft; current Cloud status
   reports no custom model hosts in the enforced policy.
2. **Coordinator challenge:** VAD does not recognize words or prove speech
   completeness. Guessed timestamps are forbidden. Model choice must be
   licensed, pinned, and benchmarked against Tamil/mixed speech under the real
   CPU/RAM envelope. The model cannot be downloaded from the active policy;
   bypassing the proxy is prohibited.
3. **Queen disposition:** Blocks completion/qualification of the ASR and
   forced-alignment path and real narration/caption acceptance only. Preserve
   the existing VAD and exact-text safeguards. The Cloud policy must first be
   reviewed/published or the Owner must supply an approved model artifact; the
   approved narration and Audio Doc are separately needed for production
   acceptance.

##### B14-05 — Google credential provenance, live registries and Drive ownership

1. **Worker evidence:** Cloud status has no Google secret binding or outbound
   identity and there is no Google connector. The current controller receives
   Google adapters directly; the worker API has no Google-operation routes.
   The process contains a
   nonempty `GOOGLE_APPLICATION_CREDENTIALS` variable pointing at a readable
   file with mode `0444`, owner UID `65534`; the file was not opened or used,
   and its principal, purpose and provenance are unknown. The current Cloud
   process does not establish a VPS credential. No Google API request or live
   registry read occurred. No current headers, output Shared Drive, My Drive
   owner, lock/consumer contract, or approved source-download path is known.
2. **Coordinator challenge:** User identities and resource-level access must
   be verified against the named Sheets/Drive resources. A present variable or
   readable file is not an authorized credential. A service account cannot
   own files in personal My Drive; Drive upload behavior needs an approved
   Shared Drive or an Owner-selected OAuth user design. Live Posting Engine
   writes require the exact current schema, non-triggering staging state and
   shared ownership/lock contract.
3. **Queen disposition:** The VPS-side authentication guide and secret-free
   template are complete; current live Google operations remain blocked. Do
   not use the ambient file. The Owner must select an existing A3 Google Cloud
   project, identify Shared Drive vs personal My Drive, provision the approved
   service identity, and grant only the guide's resource-level access. After
   confirmation, resume read-only header/metadata verification first. Any
   synthetic/live upload or Posting Registry write requires separate explicit
   effect authority.

##### B14-06 — Cloud draft publication and worker token

1. **Worker evidence:** Onboarding draft revision 9 is saved with restricted
   Google/model/worker hosts, `EDIT_ROOM_WORKER_URL`, and a secret requirement
   for `EDIT_ROOM_WORKER_TOKEN` scoped to `ffmpeg.skartsacademy.com`. Cloud
   active `source_config_version_id` equals the draft's `base_version_id`.
   Current status has no custom hosts, runtime variable or secret binding.
   No Cloud-to-worker DNS or HTTPS result exists.
2. **Coordinator challenge:** A saved draft does not update the current
   runtime, create a token, or prove that the hostname resolves to the intended
   VPS. A token only becomes useful after TLS and worker authentication are
   qualified.
3. **Queen disposition:** Blocks actual Cloud-to-VPS calls only. The exact
   draft content is prepared. Owner action: review, save and publish revision
   9 in environment settings, then securely bind the worker token (matching
   VPS `EDIT_ROOM_API_TOKEN`). Recheck current status and DNS/HTTPS after
   publication and host deployment.

##### B14-07 — Hosted recurring controller capability

1. **Worker evidence:** The available tool inventory has no recurring hosted
   Codex scheduler/agent execution tool. No connected Google/Posting Engine
   plugin provides an alternate authorized scheduler. No schedule was
   created; no laptop or VPS cron was introduced.
2. **Coordinator challenge:** The required 10:00 Asia/Kolkata trigger must run
   in the hosted AI/controller environment, support secure runtime identity,
   persistent skill/repository access, recurrence and interruption recovery.
   Manual calls, reminders, and local/server cron do not satisfy that
   requirement.
3. **Queen disposition:** Blocks actual daily schedule preparation in the
   platform and natural scheduled-run acceptance only. The reusable skill,
   business schedule contract and inactive procedure are prepared. Owner must
   enable a supported hosted recurring agent feature or provide an authorized
   platform capability with the required properties; keep all production
   schedules inactive until release gates pass.

##### B14-08 — Approved production media and release effects

1. **Worker evidence:** No approved CONTENT_ID package, four style records,
   24 mapped clips, narration, Audio Doc, SEO/caption source or exact
   content-specific maps are present. No production upload, Posting Registry
   mutation, `REEL`, scheduled execution or social publication occurred.
2. **Coordinator challenge:** Synthetic tests cannot prove semantic editing,
   speech preservation, Tamil caption timing, four professional output
   videos, downstream media links, or 16 live records. The plan keeps
   publication with the Posting Engine and reserves separate effect gates.
3. **Queen disposition:** Blocks the real-media pilot and four-video/
   sixteen-row production outcome only. Preserve the inactive pilot procedure
   and continue deterministic tests. The Owner/editor must provide the package
   described in V1.4 §15 and separate release authority before any live
   external write.

##### B14-09 — VPS quota and workload benchmark

1. **Worker evidence:** Local Compose sets 2 CPU / 4 GiB, serial rendering,
   loopback-only port 8780 and an internal network; the placeholder
   environment has no measured cap values. No host filesystem quota, resource
   headroom or render benchmark can be observed without a verified VPS session
   and approved workload.
2. **Coordinator challenge:** Application byte guards and FFmpeg `-fs` are
   not hard host quotas and can overshoot a final chunk. Safe resource limits
   depend on existing services and the actual media workload.
3. **Queen disposition:** Blocks safe target deployment and resource
   acceptance only. Do not invent paths or quota values. The V1.4 runbook and
   `.env.example` require preflight measurements, host-enforced quotas and
   benchmarked caps before launch.

##### B14-10 — Live Console navigation verification

1. **Worker evidence:** No Google Console connector or verified current page
   state was available. The Owner guide lists standard Console navigation
   but labels it unobserved; no sign-in, credential creation, or permission
   change occurred.
2. **Coordinator challenge:** V1.4 requires current UI paths before credential
   creation. Familiar menu labels are not equivalent to observed current UI.
3. **Queen disposition:** Blocks a claim that Console navigation was live
   verified and any credential creation by this task. The Owner guide remains
   a checklist with its UI labels marked for confirmation at execution time.

---

<a id="vps-runbook"></a>

## Part 4 — VPS Deployment and Rollback Runbook

### A3 CCE Edit Room — VPS, Domain and Rollback Runbook V1.4

**Status:** inactive deployment candidate. The System Owner has authorized a dedicated Edit Room project and domain binding subject to a verified target, host access, capacity, service preservation and security preflight. No VPS command or deployment occurred during this task.

#### Current target facts

- Requested domain: `ffmpeg.skartsacademy.com`; intended URL: `https://ffmpeg.skartsacademy.com`.
- The task runtime returned no DNS answer for the subdomain. Authoritative DNS provider, current record, verified destination, reverse proxy and TLS manager are unknown. Do not create or overwrite DNS records until the intended VPS/proxy target is verified.
- The supplied handoff reports a historical Windows SSH alias and key path. That key was not copied; the task has no current target credential. Do not use a historical address/fingerprint as current access proof.
- Local `compose.yaml` defines project `a3-cce-edit-room`, a non-root UID 10001 worker, loopback-only host port 8780, internal Docker network, read-only root filesystem, dropped capabilities, no-new-privileges, 2 CPU and 4 GiB memory. These are candidate settings, not VPS observations.
- Host filesystem quotas, target headroom, existing service health, published immutable image digest and benchmarked workload caps are not established. `.env.example` is a placeholder template, not deployable configuration.

#### Entry checks

Use only an Owner-authorized infrastructure executor. Before any write:

1. Verify the intended host identity against a current independently supplied SSH fingerprint or approved private-network identity. Confirm the logged-in user and permitted project path.
2. Run read-only inventory for Docker/Compose, containers, images, networks, volumes, bind mounts, resource consumption, CPU, memory, disk, reverse proxy, certificates, and existing A3 services.
3. Record each existing service as KEEP / BACKUP / REMOVAL_CANDIDATE / UNKNOWN, with its dependency and health evidence. Preserve Ollama, News Engine, CCE Image, shared Redis/Broker, n8n, databases, proxy/certificates, and all unrelated domains.
4. Verify CPU/RAM headroom and select a single-render starting limit from actual measurements. Determine supported host quota enforcement and bind state/assets/outputs to quota-controlled paths before startup. Compose caps and FFmpeg `-fs` do not provide a hard filesystem quota.
5. Build and publish the reviewed source as an immutable OCI manifest digest. Record the exact digest, source commit, dependency/license notices, and rollback identity. A local Docker image ID is not a deployable registry digest.
6. Replace every `.env.example` placeholder in an operator-only secret/config store. Set a unique worker API token and separate dashboard credentials. Never capture secret values in command output or evidence.

#### Dedicated worker deployment

1. Confirm no existing Compose project named `a3-cce-edit-room` conflicts.
2. Pre-create and verify owner/group/mode for the state, assets, and outputs directories on the quota-controlled filesystem. Keep existing data untouched.
3. Render the Compose configuration into a protected local view; verify immutable digest, 2 CPU / 4 GiB or approved measured limits, UID 10001, read-only root, dropped capabilities, `no-new-privileges`, internal network, loopback-only port, healthcheck, and required measured caps. Do not print tokens.
4. Start only the dedicated project. Verify the actual running image digest, UID, memory/CPU limits, paths/quotas, FFmpeg, FFprobe, libass, Tamil font match, health endpoint, restart recovery, and pre-existing service health before and after startup.
5. Keep the worker's container network internal. The current worker API does not fetch Google files or call the registries. Do not mount Google private keys into the renderer container. Any future integration service needs a separate reviewed, constrained network/secret boundary.

#### Domain, reverse proxy and Owner dashboard

1. Inspect current DNS at the authoritative provider and verify the intended VPS/proxy address before any change. If an Owner action is required, provide the exact record type, record name, and destination only after these are verified.
2. Inspect the existing reverse proxy and TLS renewal configuration. Add only the exact host `ffmpeg.skartsacademy.com`, route it to loopback `127.0.0.1:8780`, preserve every existing virtual host, and use the current certificate-management mechanism.
3. Verify the full certificate chain, hostname, validity, renewal behavior, and HTTP-to-HTTPS policy. Do not expose port 8780 publicly or bypass browser certificate warnings.
4. The authenticated dashboard is served at `/` and `/dashboard`; `/v1/dashboard-summary` is its JSON view. All require Basic credentials configured by `EDIT_ROOM_DASHBOARD_USER` and `EDIT_ROOM_DASHBOARD_PASSWORD`, separate from `EDIT_ROOM_API_TOKEN`. Anonymous dashboard access and Bearer-only access must fail. Confirm these routes traverse HTTPS before entering credentials.
5. Exercise only read-only dashboard health and aggregate views. Unknown/untracked audio or caption state, schedule state, Google integrations, and operational readiness must remain visibly unverified or disabled. Do not create a client-demo route with real client data.

#### Cloud controller and schedule

- Cloud draft revision 9 contains the pending `EDIT_ROOM_WORKER_URL=https://ffmpeg.skartsacademy.com`, the `EDIT_ROOM_WORKER_TOKEN` requirement (no binding saved), and restricted Google/model/worker egress hosts. It is saved but unpublished; the active `source_config_version_id` matches its `base_version_id` and remains restricted without custom hosts or secrets. The user must review, save, and publish the draft in environment settings. Recheck actual runtime configuration after publication.
- Set the Cloud worker token securely; make it match the VPS `EDIT_ROOM_API_TOKEN`. Do not give the controller SSH, root, Docker socket, or arbitrary shell access.
- This task has no supported recurring hosted Codex scheduler capability. Keep the reusable skill and daily 10:00 Asia/Kolkata invocation procedure prepared but inactive. Do not substitute VPS or laptop cron.
- The worker enforces the business schedule only on a future eligible invocation: target date is the immutable original IST admission date + 10 calendar days; skip Sunday without shifting; STYLE_01/02/03/04 use 09:00/12:00/18:00/21:00 IST across CC_ACC_01–04. `REEL` remains disabled for tests and unapproved runs.

#### Required post-deployment acceptance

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

#### Rollback

If the Edit Room project harms existing service health or fails its own gates, stop only the verified Edit Room Compose project and retain all receipts/data. Restore the recorded previous Edit Room image digest and Compose configuration, then verify the same existing service set and Edit Room health. Do not prune, remove volumes, delete other projects, or change unrelated proxy routes/certificates. If the pre-change state cannot be restored, stop and use the VPS owner's incident process.

---

<a id="google-auth-guide"></a>

## Part 5 — Google Authentication Owner Setup Guide

### A3 CCE Edit Room — Google Authentication Owner Setup Guide V1.0

**Status:** configuration guide prepared; no Google credential was created, read from disk, granted access, or used during this mission. The live Google identity and resource permissions remain unverified.

#### 1. Proposed architecture and current implementation

The preferred design is to keep Google credentials on the VPS side. The hosted Codex controller should receive only the scoped HTTPS worker token, never a Google refresh token or service-account private key.

This is a **proposed architecture, not an implemented integration**. The current `EditRoomController` receives Google Drive and Posting Registry adapters directly; the worker API has no Google-operation routes and does not consume Google credentials. To keep credentials on the VPS, engineering must either add narrowly scoped VPS API operations or run a constrained Google integration process on the VPS. Neither composition is currently deployed or verified. If the hosted controller continues to instantiate Google adapters itself, that process would need Google credentials; the worker token alone cannot authenticate to Google.

For the simplest proposed route, create a dedicated Google service account in an Owner-controlled A3 Google Cloud project and store its JSON key as a root-controlled VPS secret. Use a Workspace Shared Drive for Edit Room outputs. Prefer folder-scoped permission where Google Drive supports it. If the Shared Drive requires adding the account as a drive member, the Owner must approve that broader membership and verify the account's effective permissions. The service account cannot own files in the Owner's personal My Drive, so do not use it for a personal-My-Drive output folder unless the Owner first verifies a supported ownership and quota arrangement.

If the Owner does not have a Workspace Shared Drive, stop before creating a service-account key for uploads. Use a dedicated Workspace automation user with user OAuth instead; that path needs a separate reviewed bootstrap and must not reuse a personal user's long-lived refresh token. No OAuth bootstrap or keyless VPS workload identity is implemented or verified in this repository yet.

The project ID, Workspace ownership model, destination Shared Drive, and service-account policy are not present in the supplied evidence. Select the existing Owner-controlled A3 project; do not guess a project or create a new organization resource without the Owner's choice.

#### 2. Console steps and permissions

The Google Cloud Console was not connected or observed in this execution, so the UI labels below are navigation guidance, not a claim of live UI verification. Confirm the labels against the current Owner account before creating resources.

1. Open Google Cloud Console and select the Owner-controlled A3 project.
2. Go to **APIs & Services → Library**. Enable **Google Sheets API** and **Google Drive API** in that project.
3. Go to **IAM & Admin → Service Accounts → Create service account**. Name it `a3-cce-edit-room`; do not grant project-wide Owner, Editor, or domain-wide delegation.
4. Record the service-account email. In Google Drive, grant that principal only:
   - Viewer access to the CCE Media Registry spreadsheet.
   - Viewer access to the CSE Script Registry spreadsheet.
   - Viewer access to approved source folders/files that the completed source downloader is authorized to read.
   - Editor access to the Posting Engine Content Registry spreadsheet, only when the Owner authorizes the writer integration.
   - Contributor access to the approved output folder in the Workspace Shared Drive, scoped to that folder where supported. A Shared Drive administrator may need to add the principal as a member; if that grants drive-wide access, get Owner approval and verify the effective access before using it.
5. Verify the destination folder is inside that Shared Drive and that a service-account upload is owned by the Shared Drive. Do not use an Owner's personal My Drive as the destination for a service-account upload.
6. Only after the Owner approves the key-based route, use **IAM & Admin → Service Accounts → [service account] → Keys → Add key → Create new key → JSON**. Download it once and move it over a verified secure administrative channel directly to the VPS secret directory. Do not attach or paste it into chat, this repository, a Cloud environment variable, a ticket, or a log.

Resource URLs currently named by the mission:

- CCE Media Registry: `https://docs.google.com/spreadsheets/d/122Iasn_klk_qn5M3QIzJY1-7imhZN2Pf0V87KYt_UqU/edit?gid=1130017639`
- CSE Script Registry: `https://docs.google.com/spreadsheets/d/1jyuijvzCjzseY_mlReAPTyJ0oWWCAZYQzq1LBezyeE4/edit?gid=0`
- Posting Engine Content Registry: `https://docs.google.com/spreadsheets/d/1f4YIMHnlboUDEr35NrwHAE8J8gElnQhHwjq7LZ3tS4k/edit?gid=0`

These links are user-supplied targets. Their current headers, access permissions, downstream consumer and lock contract have not been read in this mission.

#### 3. Credential and runtime names

##### VPS-side Google identity

- Credential file name: `a3-cce-edit-room-google-credentials.json`.
- Google authentication variable: `GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/a3_cce_edit_room_google_credentials.json`.
- Store the file outside Git and outside the Docker build context. Keep its parent directory root-only and the file readable only by the dedicated integration process. Verify the actual UID/GID and file permissions from inside the deployed container; Compose bind mounts and rootless UID mappings can change the effective permissions.
- The current worker `compose.yaml` does **not** mount this file and the worker API does not consume Google credentials. Do not add it to the renderer container until a reviewed Google operation is actually wired there. The existing `GoogleApplicationDefaultAuth` helper resolves Application Default Credentials for callers that explicitly inject it.

##### Cloud-to-worker identity

- Proposed/pending Cloud runtime variable: `EDIT_ROOM_WORKER_URL=https://ffmpeg.skartsacademy.com`.
- Cloud secret requirement: `EDIT_ROOM_WORKER_TOKEN`, destination hostname `ffmpeg.skartsacademy.com`; no saved secret binding exists.
- VPS API variable: `EDIT_ROOM_API_TOKEN`.
- Set one randomly generated value of at least 32 characters in both secure locations. The values must match. Never place either value in `.env.example`, Git, a report, or chat. The current Cloud draft is saved but unpublished; the running environment has not received this variable or binding.

##### Owner dashboard identity

- VPS variables: `EDIT_ROOM_DASHBOARD_USER` and `EDIT_ROOM_DASHBOARD_PASSWORD`.
- Use a separate unique password, different from `EDIT_ROOM_API_TOKEN`. Configure Basic authentication only behind the verified HTTPS reverse proxy.

#### 4. OAuth scopes used by the current adapters

The code requests these scopes per operation:

| Operation | Scope | Current code status |
|---|---|---|
| Read source spreadsheet metadata and ranges | `https://www.googleapis.com/auth/spreadsheets.readonly` | Read-only adapter implemented with fixture tests; live headers not verified. |
| Read Drive file metadata | `https://www.googleapis.com/auth/drive.metadata.readonly` | Metadata only; source media download is not implemented. |
| Upload an accepted output file | `https://www.googleapis.com/auth/drive.file` | Resumable upload adapter reads back and verifies uploaded bytes; live destination and separate consumer-facing link resolver are unverified. |
| Stage Posting Engine rows | `https://www.googleapis.com/auth/spreadsheets` | Writer adapter is implemented; staging requires the exact live schema, non-triggering status and a caller-injected shared batch-lock adapter. The V1.2 plan intends the existing Redis/HTTPS Broker ownership contract; no lock adapter is configured here. The separate `release_batch` operation also requires the batch-bound Owner release verifier. |

Google API scopes authorize classes of API calls; Drive/Sheets file sharing still has to restrict the service account to the exact spreadsheets and folders above. Do not grant broad `drive` access for source-media download: no source downloader is currently present. Add a narrower, reviewed implementation before granting any additional scope.

#### 5. Safe authentication check after Owner setup

First verify the key is readable only by the intended VPS process and that `GOOGLE_APPLICATION_CREDENTIALS` points to that file. Do not print the file, token, email claims, or environment values. Then run a **read-only** check from the dedicated VPS integration process using the existing `GoogleApplicationDefaultAuth` and `ReadOnlyGoogleWorkspace` adapter:

1. Request metadata for the three named spreadsheets and verify returned spreadsheet IDs and tab titles.
2. Read only the header row from the Owner-confirmed tab/range for each source registry and Posting Engine sheet. Save the exact headers as restricted evidence; do not infer or modify the schema.
3. Read metadata for one Owner-approved source file and confirm `capabilities.canDownload` only when the Owner authorizes that read.
4. Do not upload a file or append Posting Engine rows as part of credential verification. Any isolated upload needs an Owner-selected test folder and explicit upload test authorization. Live registry writes, `REEL`, and scheduler activation remain separately gated.

The service-account file itself is a long-lived private key. It does not need a manual refresh. To rotate it, create a replacement key, install and verify the replacement in the VPS secret path, restart only the dedicated integration process, then disable and delete the old key in **IAM & Admin → Service Accounts → [service account] → Keys**. If compromise is suspected, revoke the old key first and stop Google operations until the replacement has been tested. Remove the service-account grants from Drive when the integration is retired.

#### 6. Configuration and verification boundaries

- Do not send any key, token, OAuth code, refresh token, password, or private key through chat.
- Do not store Google credentials in this repository, `.env.example`, Cloud draft values, Docker image layers, or worker reports.
- No connected Google connector or live Console session was available here. The task process had a `GOOGLE_APPLICATION_CREDENTIALS` variable and readable file, but Cloud status reports no declared Google binding and the file's identity/provenance was not verified. It was not opened or used.
- The current Cloud draft contains the Google API/model/worker egress hosts, pending `EDIT_ROOM_WORKER_URL`, and an `EDIT_ROOM_WORKER_TOKEN` secret requirement without a saved binding. The active `source_config_version_id` matches the draft's `base_version_id`; current status is restricted, with no custom Google/model/worker hosts, runtime variables, secrets, or outbound identities. These are metadata observations, not live Console UI observations. Review and publish the current draft in the Cloud environment settings before expecting worker calls; the exact settings-page navigation is not UI-verified here. Publishing egress does not create Google credentials or prove access.
- The adapter/controller composition, VPS-side Google operation boundary, Shared Drive ownership/access and separate consumer-facing media-link resolver are not deployed or verified. Complete these before production use.
- The exact current Google Console navigation and Cloud environment settings navigation could not be observed in this task. The Owner must verify the listed UI labels in those current interfaces before creating a credential, granting access, or publishing the draft.

---
