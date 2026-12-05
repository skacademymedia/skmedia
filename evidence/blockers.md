# ER01 Blocker Validation Log

Mission: `A3-CCE-ER-V1.2`
Attempt: `ER01-source-audit-20261205-01`
Scope: workspace source/access inventory only; this log does not claim an external access test.

## Candidate blockers and three-level validation

### B-ER01-01 — Controlling source set unavailable

- **Level 1 — Worker evidence:** The only non-Git file found under `/workspace` is the 232-line user attachment `A3_CCE_EDIT_ROOM_SINGLE_TAKE_BEES_EXECUTION_PROMPT_V1.2.md` (SHA-256 `d7dff9d008426f4b5348533a2f0c4079870db4af7f0ea8df3bf70a0b21a0361e`). The deployment plan, HES, BOS, research audit, context handoff, historical plans, and applicable environment contract named by that prompt were not present in the inspected workspace. No attempt was made to retrieve them externally.
- **Level 2 — Necessity/challenge:** The master prompt explicitly makes the deployment plan controlling and HES/BOS normative, and requires exact source manifest/reconciliation. The single prompt supplies a business contract and references section names, but not the missing sources' content or revisions. It does explicitly include the style/time table: STYLE_01 at 09:00, STYLE_02 at 12:00, STYLE_03 at 18:00, STYLE_04 at 21:00 IST for each account. Local validators may implement those stated values; the missing deployment plan/standards still block source-compliance claims. Caption policy, source-specific occupied-slot maps, and actual registry/consumer schemas remain unverified.
- **Level 3 — Queen disposition:** This is a blocker to authoritative source acceptance and any dependent live production/deployment decision, not to isolated implementation based on the prompt's explicit contract. Continue unaffected local implementation and testing; request/provide exact missing source files through an authorized channel before asserting full source compliance or resolving conflicting policy.

### B-ER01-02 — VPS access and resource state not established

- **Level 1 — Worker evidence:** The prompt itself calls the SSH information historical and says the original private key is in the original Windows user profile, not cloud Codex. This audit did not inspect that original environment, attempt a login, or run target Docker/resource commands. Thus no current authenticated origin, pinned host-key observation, Docker state, capacity, co-resident health, or rollback evidence exists in this audit.
- **Level 2 — Necessity/challenge:** Actual VPS installation is expressly conditional on effective access, scope, resource safety, and authorization. Historical fingerprints and a prior login claim cannot satisfy a current connection/preflight. The prompt prohibits transferring the private key, password fallback, disabling strict host checking, and unapproved key grants. No safe route was evidenced within this task's file-only scope.
- **Level 3 — Queen disposition:** Block only actual target preflight/deployment and host qualification. Continue local worker/image/contract development; do not touch the target until authorized-origin access and target state can be verified. The needed next evidence is an authorized, strict-host-verified session from the original environment (or owner-mediated equivalent) plus the specified read-only preflight.

### B-ER01-03 — Registry and consumer contracts not available

- **Level 1 — Worker evidence:** No current registry header/schema export, account registry, Posting Engine workflow/consumer contract, or registry readback exists in the inspected workspace. The master prompt embeds historical observations and target URLs but says to re-read live headers and consumer behavior. No external Google access was exercised in this audit.
- **Level 2 — Necessity/challenge:** The prompt forbids guessing schema mappings and live writes; it conditions writer qualification on exact current headers, supported time type, ID mapping, deduplication, status gating, and verified account/media identity. Historical sample headers do not establish current acceptance. A local isolated 16-row fixture can test arithmetic, but cannot prove live consumer compatibility or authorize a write.
- **Level 3 — Queen disposition:** Block only registry adapter finalization against actual production schema, live readback/writes, `REEL` release, and production qualification. Continue schema-neutral validators and isolated fixtures. Next evidence: authorized read-only current schemas and consumer contract; any live mutation still requires the precise reserved authorization named by the prompt.

## Unaffected work ready to continue

- Implement/test deterministic D+10, IST, Sunday skip, four-account × four-time row arithmetic from the explicit prompt contract.
- Implement local manifest structure, shot-slot occupancy, duration math, and FFmpeg argument generation without executing against real approved media.
- Prepare an inactive, isolated Docker worker definition and narrow interface skeleton, clearly marked unqualified for the VPS and without credentials.
- Preserve source provenance/checkpoints and identify required acceptance evidence.

## Escalation boundary

No new credential grant, external registry mutation, VPS resource deletion, shared-service change, Drive-sharing expansion, production upload, recurring schedule activation, or social publication was authorized or performed by this audit. The prompt's plan-approval statement does not override its own reserved-action gates.

# V1.3 continuation — current three-level blocker validation

This addendum supersedes any earlier statement about the CCE Master Context Handoff. V1.3 explicitly excludes it; its absence is **not** a blocker. Earlier ER01 entries above describe the historical V1.2 checkout and remain as provenance, not current state.

## B13-01 — Governing deployment and orchestration source files

1. **Worker evidence:** Full mounted-file inventory has two distinct user documents: V1.2 prompt (SHA-256 `d7dff9d008426f4b5348533a2f0c4079870db4af7f0ea8df3bf70a0b21a0361e`) and V1.3 continuation text (SHA-256 `a441f3c214ed64c15d8dd7c5f6c89524f06280af066a762e3a9191dd0175a54d`). The approved plan, HES, BOS, research audit, and separate VPS TXT are absent. V1.3 excludes the CCE Master Context Handoff.
2. **Coordinator challenge:** The prompts provide business rules and side-effect gates, but they do not contain the approved deployment plan's complete host/capacity/release clauses or HES/BOS requirements. Historical SSH details embedded in V1.2 are explicitly not current access proof. Exact sources are needed to verify conformance and choose safe target actions.
3. **Queen disposition:** Blocks authoritative standards conformance and target-dependent deployment/release decisions only. Preserve local work and do not request the excluded CCE handoff. The other listed controlling documents and handoff must become available through an authorized source before their dependent claims can be accepted.

## B13-02 — Authorized current VPS access and resource preflight

1. **Worker evidence:** V1.2 names historical `169.58.170.24` / `n8n.skartsacademy.com`, alias/user and host fingerprint, but says the private key is in the original Windows profile and prohibits copying it. Cloud environment status has one SSH portal on port 22 without an origin/target binding, no outbound identity, and no secret bindings. The separate TXT handoff is not in the attachment inventory. No target login or resource command was attempted.
2. **Coordinator challenge:** Deployment requires current authenticated origin, strict host-identity verification, and non-destructive Docker/service/CPU/RAM/storage inspection before installing the worker. A historical IP, fingerprint or prior login claim is insufficient and there is no safe credential path in this task.
3. **Queen disposition:** Blocks VPS installation, target identity/resource acceptance, target service-health verification and rollback qualification. Continue local engineering. The required dependency is a usable authorized execution path to the intended host with current host identity; do not probe an unknown target or transfer the historical private key.

## B13-03 — Live source/destination schemas, Google identity and service access

1. **Worker evidence:** No Google Sheets/Drive connector is available. Cloud status reports restricted network policy, no Google credentials/outbound identity, and no applied Google egress. Saved draft revision 6 contains six Google hosts plus `openaipublic.azureedge.net`, but remains unpublished/unapplied. No live headers, account registry, consumer behavior, Drive folder, shared Redis/HTTPS Broker lock or readback were observed.
2. **Coordinator challenge:** Source registries are read-only; the destination writer must match actual schema, media link semantics, account mapping, lock ownership, dedupe rules, and Posting Engine activation behavior. Network allowlisting alone does not authenticate a user or prove downstream download behavior.
3. **Queen disposition:** Blocks source admission, real Drive delivery/link verification, registry integration acceptance and any live write. The local adapters/controller can be reviewed independently. A user must publish the saved environment policy and provide a supported authorized Google identity, while the actual registry/consumer/lock contracts must be read from their authorized sources.

## B13-04 — Approved media, speech alignment and editorial acceptance

1. **Worker evidence:** No approved 24-clip CONTENT_ID, approved narration, Audio Doc, SEO/caption policy, approved visual reference or real speech sample is mounted. The local worker now runs pinned Silero VAD ONNX and protects padded likely-speech spans from amplitude-based silence cuts. Synthetic formant-like fixtures exercise the VAD path; they do not qualify Tamil speech recognition or real media. Subtitle word times still come from an external provider.
2. **Coordinator challenge:** Synthetic fixtures cannot establish spoken-word preservation, Tamil/Tanglish alignment, approved occupied slots, semantic order, professional visual quality or a real four-style pilot. Correct timestamps and approved wording must be grounded in actual narration and Audio Doc.
3. **Queen disposition:** Blocks approved-media editing acceptance and the production four-video/four-upload/sixteen-row outcome. The worker-side source probe and local deterministic modules can proceed. A representative approved media package and separately qualified ASR/alignment source are required for the real pilot; no wording, video or narration is generated in their place.

## B13-05 — Speech-aware narration and caption alignment capability

1. **Worker evidence:** The audio processor runs pinned Silero VAD ONNX on bounded streamed 16 kHz PCM and subtracts padded likely-speech spans from FFmpeg silence candidates. Prepared PCM is capped at a configured byte maximum (512 MiB by default); schema 1.2 records measured output bytes and cap, and the controller rejects invalid size/cap attestations before rendering. The report still states `VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED`. `subtitles.py` validates exact approved text against supplied word times and bounds them to measured prepared narration. It does not generate transcript or word alignment. No Tamil-capable ASR/forced-aligner is installed. Current environment egress to `openaipublic.azureedge.net` failed with proxy 403; cloud draft revision 6 allows that host but is unpublished and not applied. No approved narration is mounted.
2. **Coordinator challenge:** VAD protects likely speech but cannot prove every spoken word is retained. The exact approved Audio Doc still must be recognized/aligned against the prepared audio; guessed or mismatching text is not acceptable. A model must be licensed, pinned, fit the approved runtime envelope, and be benchmarked with Tamil/mixed-language approved speech. The model-weights host is unavailable until the environment draft is published or an authorized model artifact is supplied.
3. **Queen disposition:** Continue local ASR/alignment implementation and fixture qualification when a model artifact is accessible; this is still an engineering gap, not an owner-only decision. ER04 remains partial until a suitable inference path and approved speech evidence pass. The saved restricted egress draft requires owner review/publish; alternatively an authorized model artifact may be supplied. No broad egress was enabled.

## B13-06 — Storage, runtime and request resource ceilings

1. **Worker evidence:** Compose sets 2 CPU / 4 GB and a 64 MiB `/tmp`; assets have per-file and logical-store caps. FFmpeg stages are serialized within one worker process, receive a persisted `-fs` cap reduced to remaining logical output-store capacity, and leave an `UNCERTAIN` receipt when a cap is reached. The runner rejects non-regular files and traversal errors in its output tree and stops admission when its logical store cap is exhausted. FFmpeg may overshoot `-fs` by its final write chunk; the guard is process-local and is not an enforced filesystem quota. The API checks its request deadline (default local 900 seconds; Compose requires an explicitly benchmarked value) while reading requests, before dispatch, and before writing responses/artifact chunks, in addition to the 60-second socket idle timeout. An in-flight synchronous bounded probe/database call is not forcibly preempted. State/assets/outputs require pre-created host bind paths. Compose requires `EDIT_ROOM_STAGE_TIMEOUT_SECONDS`, `EDIT_ROOM_MAX_OUTPUT_BYTES`, `EDIT_ROOM_MAX_OUTPUT_STORE_BYTES`, `EDIT_ROOM_MAX_REQUEST_SECONDS` and upload caps. No VPS capacity/quota measurement exists.
2. **Coordinator challenge:** These application guards improve admission but cannot replace host-enforced filesystem quotas for output/intermediate/state exhaustion. The single-process output-tree scan does not coordinate other processes or replicas. Capacity and proxy request limits must be measured against existing A3 services and the intended 24-clip workload.
3. **Queen disposition:** Blocks VPS capacity acceptance and deployment as a safe production worker. Local code/image qualification may continue. Pre-create/quota bind paths, benchmark all configured limits, and qualify the complete request-size/time policy at the authorized proxy after target design and headroom are available; do not label Compose settings or `-fs` as a host quota.

## B13-09 — Source approval authenticity and editorial profile

1. **Worker evidence:** Manifest v2 includes provider approval reference, revision, source-record hash, occupied slots and a selection digest. The digest is unkeyed and calculated from the same caller-controlled fields. The source probe now requests and records `pix_fmt` when reported; its generic envelope checks a nonempty codec name, dimensions and frame rate but applies no codec/pixel-format allowlist.
2. **Coordinator challenge:** Neither a self-consistent digest nor a measured media profile authenticates the upstream approval or establishes that the chosen codec/format is editorially acceptable. No authoritative provider signature/schema validator or approved per-content source profile is available.
3. **Queen disposition:** Blocks authenticity and approved source-profile acceptance. Keep provider authenticity an external qualified gate; implement a trusted adapter only when its authoritative schema/signature and profile rules are available. The local manifest/probe checks remain defense-in-depth only.

## B13-07 — Hosted daily controller and natural schedule execution

1. **Worker evidence:** The local skill, controller and HTTPS worker client exist. The managed environment exposes no schedule capability, Google outbound identity, deployed worker endpoint or hosted controller qualification evidence. No local/VPS cron was created.
2. **Coordinator challenge:** V1.2 requires actual cloud-hosted Codex automation at 10:00 Asia/Kolkata and specifically disallows substituting a local task, reminder, or VPS scheduler. A manual call cannot prove a natural daily trigger or recovery after a turn ends.
3. **Queen disposition:** Blocks the permanent cloud-operated daily workflow and scheduled execution acceptance. Continue local controller/client tests. The current product/account must expose a supported hosted recurring agent task, repository/skill access, secure credential binding and tested continuation before activation.

## B13-08 — Live release authority

1. **Worker evidence:** Code now requires an injected verifier for `REEL` activation; no batch-bound owner grant or production-release evidence was supplied or exercised. No Drive uploads, Posting Registry writes, activation, VPS effects or social publication occurred.
2. **Coordinator challenge:** V1.2 explicitly reserves live uploads, registry mutation, `REEL` activation and recurring production schedule activation. Approval of the overall deployment plan does not itself establish the specific effect grant.
3. **Queen disposition:** Blocks those protected external effects and final production acceptance. Keep staged/local candidates inactive. Only the responsible Owner may supply the exact release authority under the approved plan after all prerequisite acceptance gates pass.

## V1.3 independent work completed despite these blockers

- Local deterministic calendar, manifest, source/final probe, renderer, durable job/batch, API/client and controller modules were implemented and qualified with isolated fixtures.
- Earlier ER08 reviews found and helped correct local issues. The latest independent delta review passed **119/119 tests** on image `sha256:18a5440542c18fe53202a91e509a076b3c8d8ff1c946738c46a34424f2a3a036`, found an injected prepared-audio cap-attestation gap, and verified the strict controller validation and regression. Its verdict remains `INCOMPLETE — NOT ACCEPTED`; see `independent_review_v1.3.md`.
- Docker Compose is local-parse qualified; the non-root image was built and smoke-tested locally. No target VPS or production outcome is claimed.
- The cloud egress draft was preserved; it has not been published or credentialed.

## V1.4 continuation — current three-level validation (2026-12-06 Asia/Kolkata)

The latest user prompt authorizes a dedicated VPS deployment and binding the
supplied subdomain, conditional on verified current access, host identity,
capacity, preservation of existing services, and security. It does not remove
production-effect gates. The V1.2 Deployment Plan, Harness/Bees V1.2 standards,
Butterfly V1.0, ButterBee V1.0, and the separate handoff are now present and
read. The specific Edit Room Skills Research and Technical Audit is still
unavailable. The CCE Master Context Handoff remains excluded.

### B14-01 — Current authorized VPS access and host preflight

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

### B14-02 — DNS, reverse proxy and HTTPS for the supplied domain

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

### B14-03 — Missing Edit Room technical research audit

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

### B14-04 — Tamil-capable speech recognition and word alignment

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

### B14-05 — Google credential provenance, live registries and Drive ownership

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

### B14-06 — Cloud draft publication and worker token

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

### B14-07 — Hosted recurring controller capability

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

### B14-08 — Approved production media and release effects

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

### B14-09 — VPS quota and workload benchmark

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

### B14-10 — Live Console navigation verification

1. **Worker evidence:** No Google Console connector or verified current page
   state was available. The Owner guide lists standard Console navigation
   but labels it unobserved; no sign-in, credential creation, or permission
   change occurred.
2. **Coordinator challenge:** V1.4 requires current UI paths before credential
   creation. Familiar menu labels are not equivalent to observed current UI.
3. **Queen disposition:** Blocks a claim that Console navigation was live
   verified and any credential creation by this task. The Owner guide remains
   a checklist with its UI labels marked for confirmation at execution time.
