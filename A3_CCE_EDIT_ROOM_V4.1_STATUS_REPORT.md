> Historical V4.1 snapshot. The V3.0 working copy has since been supplied and locally reconciled; current runtime, OAuth and missing-artifact status is in [V4.2 source/runtime status](A3_CCE_EDIT_ROOM_V4.2_SOURCE_AND_RUNTIME_STATUS.md).

# A3 CCE Edit Room — V4.1 Runtime, OAuth and Source Status

**Evidence date:** 2026-12-08 (Asia/Kolkata)  
**Disposition:** **INCOMPLETE — protected worker authentication, Google consent, and V3 source reconciliation remain open.**

## A. Published configuration and worker verification

- The selected Cloud execution is running and connected. Its source version matches the latest published version at spec revision 6. Restricted egress is **enforced**.
- The active custom egress hosts are `accounts.google.com`, `ffmpeg.skartsacademy.com`, `oauth2.googleapis.com`, `sheets.googleapis.com`, `upload.googleapis.com`, and `www.googleapis.com`.
- `EDIT_ROOM_WORKER_URL` is present and resolves to `https://ffmpeg.skartsacademy.com`. `EDIT_ROOM_WORKER_TOKEN` is present as a secure binding limited to `ffmpeg.skartsacademy.com`; the token value was not printed or recorded.
- A fresh TLS-verifying HTTPS `GET /health` returned **200** with safe response fields `ok=true`, `service=a3-cce-edit-room`, and `mode=worker`.
- Anonymous `GET /v1/status` returned **401 unauthorized** as expected. The same request with the bound bearer token also returned **401 unauthorized**. The runtime bindings exist, but the worker did not accept the presented token. This does not establish whether the token value differs from the worker's active `EDIT_ROOM_API_TOKEN` or whether the gateway is not forwarding the `Authorization: Bearer` header.
- The local client pins HTTPS to the expected host and sends bearer authentication. A fresh check through the actual `HttpWorkerAPIClient.get_status()` returned `WorkerClientError: HTTP 401`, matching the direct bound-token check. No authenticated status body or operation receipt was obtained; compatibility with the deployed API remains **unverified**. No FFmpeg infrastructure was changed.

**Precise owner check:** securely compare the CCE binding `EDIT_ROOM_WORKER_TOKEN` with the active VPS `EDIT_ROOM_API_TOKEN`. If they differ, update only the CCE secure binding to the currently authorized worker token. If they match, verify that the existing gateway forwards the `Authorization` header unchanged and that `/v1/status` accepts the worker's documented bearer contract. Do not reinstall or rotate the healthy worker merely to repeat the configuration.

## B. Google authentication and owner procedure

The current runtime reports both Owner-designated `A3_NE_CODEX_SHEETS_OAUTH_JSON` and `A3_NE_CODEX_DRIVE_OAUTH_JSON` bindings ready. Safe shape inspection found Web OAuth client configuration with client ID/secret fields, but no refresh token and no `redirect_uris` entry. Neither is a ready input to the prepared helper as-is. Those News Engine bindings were not changed and are not read by the CCE auth provider.

Prepared CCE-only code:

- `GoogleAuthorizedUserAuth` reads only `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`, checks granted scopes, refreshes expired access tokens in memory, and fails closed if the refresh token rotates.
- `scripts/google_oauth_authorize.py` performs a local Web OAuth authorization-code flow with state and PKCE, offline access, and a 10-minute callback. It writes standard authorized-user JSON to a new file outside the repository with mode `0600`; it never prints codes or tokens.
- The complete step-by-step procedure, scopes, client/callback requirements, publishing guidance, and secure variable handling are in [A3_CCE_EDIT_ROOM_GOOGLE_OAUTH_OWNER_CHECKLIST_V4.1.md](A3_CCE_EDIT_ROOM_GOOGLE_OAUTH_OWNER_CHECKLIST_V4.1.md).

The single Cloud draft is saved at revision 2, based on published revision 6. It adds direct runtime variable requirements for `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` and `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`, while preserving the worker URL, token binding, egress policy, repository and setup instructions. The draft is **not published**, so these two variables are not active in the current execution. After the Owner enters the client JSON, publishes, and starts a fresh execution, the helper can run. After consent, the Owner stores the helper's authorized-user JSON securely, publishes that value, and starts another fresh execution to load the resulting credential.

Requirements:

1. Use one CCE-approved **Web application** OAuth client. Reuse an existing CCE client if it already has the exact callback registered. If the only clients are News Engine clients, leave them unchanged and create one CCE-only client.
2. Enable **Google Sheets API** and **Google Drive API**.
3. Register exactly `http://localhost:8765/oauth2/callback` as an authorized redirect URI for the CCE client.
4. Configure the consent screen for the Owner's audience. Use Internal only if the Owner account belongs to that Workspace; otherwise use External and add the Owner as a test user during Testing.
5. Consent to exactly these scopes: `spreadsheets`, `drive.metadata.readonly`, and `drive.file` under `https://www.googleapis.com/auth/`. No Docs/Gmail/Calendar scopes are requested.
6. For long-term unattended use, move an External app to In production and complete applicable Google verification for sensitive/restricted scopes. External Testing refresh tokens expire after seven days for non-basic scopes.

## C. V3 source artifacts still unavailable

A workspace scan found neither requested source artifact.

1. **V3 working copy:** `A3_CCE_EDIT_ROOM_FINAL_INTELLIGENCE_AND_AUTOMATION_WORKING_COPY_V3.0.zip` — expected size **2,358,240 bytes**, **108 files**, **3,508,954 uncompressed bytes**, SHA-256 `d6ac144af01ee34380e77ff385fa005876afe7182bc2a0195c10e021c4d53e40`. The ZIP should contain `evidence/working_copy_manifest_v3.sha256`, which records the other 107 files.
2. **Deployed source/test bundle:** the V3 handoff does not record a filename. The exact file still needed is the source/test bundle whose SHA-256 is `0ce33e6ae69c74de252d64bb0bbffc7c35281c5e13dfc4bc7781a7ef39d45716`. The reported deployed image digest is `sha256:0fbb959f6b3627740dd1f37e8c82f099165f16ac8b24a4776c10a496e3592e00`; it is not a substitute for the source bundle.

Additional reported tree identities for verification after receipt: V3 build context (27 files) `5116e6f297ba542d8cc37ff7dc95b6d976611ef1eaae779c5cdd048c0fe500c2`; V3 source/test tree (61 files) `c452b13166194a091eaf7ba92050d8f0dc133a9f666820dccc216a17024182c7`.

The missing working copy is needed to reconcile the exact V3 versions of `pre_admission.py`, `ingest.py`, `cce_media_schema.py`, and `v3_media_limits.py`; its source provider, media limits and remapping, V3 tests and skill/checkpoint history; and durable asynchronous batch admission/recovery. The deployed source bundle is separately required to establish whether the running worker corresponds to that code. The V1.4 migration package and its documents are already present; they are not being requested again.

## D. Engineering continuing independently

- Implemented and tested source-independent worker client methods for bounded binary upload with SHA-256/idempotent-receipt validation, four-manifest submission, and durable batch-ID preservation after interrupted admission. These match the checked-in V1.4 worker API contract. They are not claimed as a merge of unavailable V3 source.
- Added CCE authorized-user OAuth refresh handling and a secure consent helper. The helper and auth code use synthetic credentials in tests only; no real Google consent, API read, upload, or write has occurred.
- The selected repository's existing VAD, deterministic editing, rendering, Drive delivery, and Posting Registry preparation remain preserved. VAD protects likely speech spans but does not recognize Tamil speech or generate forced word alignment. Existing registry ownership is an interface for a shared Redis/HTTPS Broker lease; no concrete live owner adapter is qualified.
- Drive delivery and Posting Registry code are prepared behind injected authorization, verified schemas, readback and shared-lock interfaces. No production provider, Drive upload, registry mutation or publication is enabled.
- The local skill file remains present, but executor skill discovery returned no registered skills. Available tool inventory exposes no project-bound recurring scheduler, so a permanent hosted daily run cannot be qualified here.
- The required Harness V1.2, Bees V1.2, Butterfly V1.0, and ButterBee V1.0 review work remains recorded in the repository source manifest, worker ledger, and review evidence. No accepted work was removed.

## E. External limitations and verification

- Owner action is required to resolve the protected worker 401 securely, complete Google OAuth client/consent setup, enter the two CCE-only variables, and publish fresh executions.
- The V3 working-copy ZIP and deployed source/test bundle remain absent, preventing exact source reconciliation and deployment equivalence.
- No approved CCE media package, authoritative source eligibility mapping, Tamil ASR/forced-aligner model and ground truth, editorial acceptance rubric, live Posting Registry schema/consumer contract, or concrete Redis/Broker lease endpoint is available here. Production media/registry outcomes therefore remain blocked.
- The local project suite passes **142/142** synthetic tests in the reconnected execution. `py_compile` and `git diff --check` pass. These checks do not substitute for public authenticated API, real Google consent, VPS, or production tests.

The current published worker configuration is already active in this execution. Only the **new OAuth variables** require additional review/publication and a fresh execution to inherit them.
