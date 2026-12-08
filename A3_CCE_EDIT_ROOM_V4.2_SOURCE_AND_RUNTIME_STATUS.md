# A3 CCE Edit Room — V4.2 Source and Runtime Status

**Evidence date:** 2026-12-08 (Asia/Kolkata)
**Disposition:** Local V3.0/V4 source reconciliation and OAuth preparation complete. **Production acceptance remains incomplete.**

## A. Verified configuration and worker checks

- The active Cloud execution is connected and running from **published revision 6**. The current source version equals the latest published version; network egress is restricted and enforced.
- `EDIT_ROOM_WORKER_URL` and the secure `EDIT_ROOM_WORKER_TOKEN` binding are ready. The token binding is limited to `ffmpeg.skartsacademy.com`. The runtime is already using these published settings; they do not need to be requested again.
- TLS-verified `https://ffmpeg.skartsacademy.com/health` returned HTTP 200 with safe fields `ok=true`, service `a3-cce-edit-room`, mode `worker`.
- The integrated `HttpWorkerAPIClient.get_status()` sent the bound Bearer token to `/v1/status` and got HTTP 401. The service is reachable, but it does not accept the current authenticated request. This can be a CCE/VPS token mismatch or Authorization forwarding issue; the result does not establish which one.
- No FFmpeg/VPS infrastructure was reinstalled, rotated, or modified.

**Owner action for worker auth:** securely confirm that the CCE binding `EDIT_ROOM_WORKER_TOKEN` contains the same value the VPS worker reads as `EDIT_ROOM_API_TOKEN`. If they match, check that the HTTPS gateway forwards `Authorization: Bearer …` unchanged to the worker. Do not send either value in chat. Re-run `HttpWorkerAPIClient.get_status()` after the secure correction.

## B. Google authentication actions

The runtime variables are correctly distinguished by name:

- `A3_NE_CODEX_DRIVE_OAUTH_JSON`
- `A3_NE_CODEX_SHEETS_OAUTH_JSON`

A safe shape check found each contains a Web client configuration with client ID/secret fields; the two client IDs are distinct. Neither has a registered redirect URI list nor a refresh token. They cannot supply a refresh-capable CCE authorized-user credential unchanged. Their values remain untouched.

The prepared CCE helper needs **one OAuth Web application client** for all CCE Google APIs. Reuse a CCE-only Web client if it already has the exact callback; otherwise create one CCE-only client. Do not create separate Sheets and Drive clients or modify the News Engine clients.

Use the Google Cloud project associated with that CCE client and enable **Google Sheets API**, **Google Drive API**, and **Google Docs API**. Register this exact Authorized redirect URI:

`http://localhost:8765/oauth2/callback`

The single consent requests these scopes:

- `https://www.googleapis.com/auth/spreadsheets`
- `https://www.googleapis.com/auth/documents.readonly`
- `https://www.googleapis.com/auth/drive.readonly`
- `https://www.googleapis.com/auth/drive.file`

`drive.readonly` is required to download existing approved media by file ID; `drive.file` covers output files created by this app. `spreadsheets` covers source reads and the guarded Posting Registry adapter. Docs reads use `documents.readonly`.

The current Drive delivery adapter accepts an existing folder ID and has no
Picker flow. `drive.file` access to the existing `VIDEOS FOR SK` folder is not
yet established; qualify that folder or add an Owner-approved Picker path
before a live upload. Do not consent to broader `drive` access without that
specific need and scope review.

The secure helper at `scripts/google_oauth_authorize.py` uses state, PKCE, offline consent, a loopback callback, TLS token exchange and mode-0600 output. It validates and discards the short-lived access token, then writes authorized-user JSON with `type`, `client_id`, `client_secret`, `refresh_token`, Google token URI and the granted scope list. At runtime, `google-auth` refreshes access tokens automatically and keeps them in memory. Never send the refresh token or JSON through chat.

The current saved Cloud draft is **revision 3**, based on published revision 6. It adds `docs.googleapis.com` and preserves pending direct runtime variables:

- `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON`
- `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`

The draft requires publication. After the Owner enters the CCE client JSON in the secure environment settings and publishes, start a fresh execution to inherit the client binding, then run the helper and complete Google sign-in/consent in the Cloud computer's browser. Store the helper output directly in the secure setting for `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`, publish again, and start another fresh execution. The current execution does not inherit unpublished draft changes.

For an External OAuth app in Testing, non-basic-scope refresh tokens expire after seven days. Durable automation needs production publishing and Google's required verification for sensitive/restricted scopes; Google may require a security assessment because this consent includes `drive.readonly`. An Internal app is limited to its owning Workspace organization. The complete step list is in [the V4.2 Google OAuth Owner checklist](A3_CCE_EDIT_ROOM_GOOGLE_OAUTH_OWNER_CHECKLIST_V4.2.md).

## C. Missing source artifacts

**Now supplied and verified:**

- `A3_CCE_EDIT_ROOM_FINAL_INTELLIGENCE_AND_AUTOMATION_WORKING_COPY_V3.0.zip` — SHA-256 `d6ac144af01ee34380e77ff385fa005876afe7182bc2a0195c10e021c4d53e40`; ZIP CRC passed and its internal 107-file manifest verified.
- `A3_CCE_EDIT_ROOM_V3_COMPLETE_RECOVERY.zip` — SHA-256 `55c8c90f6fc53f7786499ef26793306cb8e628002e543026c8077e35925033ff`; CRC and sidecar passed. This archive records that the deployment and V3.1 artifacts are unavailable; it does not contain the deployed source bundle.

**Still unavailable:**

- The VPS deployed source/test bundle. Its exact filename was not recorded. Expected SHA-256: `0ce33e6ae69c74de252d64bb0bbffc7c35281c5e13dfc4bc7781a7ef39d45716`.
- A separate V3.1 working-copy archive and implementation report. Their exact filenames and expected hashes were not recorded in the supplied recovery manifest.

The V3.0 code is reconciled locally, but without the VPS bundle we cannot verify source-level equivalence to the deployed worker or recover the deployed build's exact tests. Without the V3.1 archive/report, later V3.1-only changes cannot be identified or reproduced. The Owner-reported image tag `a3-cce-edit-room:candidate-media-envelope-20261208-4b53bcfd`, image digest `sha256:0fbb959f6b3627740dd1f37e8c82f099165f16ac8b24a4776c10a496e3592e00`, and 161/161 test claim remain reported, not independently inspected.

## D. Engineering completed and continuing independently

- Reconciled the V3.0 modules for exact caller-mapped CCE media schema validation, bounded Drive intake, approved-input composition, pre-admission, candidate media limits and generic CTC alignment.
- Merged V3 API/batch/controller/job/render/worker-client changes with V4 OAuth and status safeguards. Preserved V4-only access-log/upload-boundary/private-root regressions. Fixed a race in concurrent approved-input runs so a second call waits for the complete subtitle file before verifying it.
- Expanded the CCE OAuth helper/auth provider scope union for Sheets, Docs, Drive source reads and Drive delivery. Saved the docs API egress addition in Cloud draft revision 3.
- The suite was rerun on the resumed Cloud execution: **228/228 passing in 23.382 seconds**. Compileall and `git diff --check` pass. See [V4.2 test evidence](evidence/test_results_v4_2.md). These are local synthetic tests only.
- Production input, Drive delivery and Posting Registry adapters are prepared behind injected schemas/credentials. `SharedBatchLock` is only a protocol; no Redis/HTTPS Broker owner implementation or live lock contract is available.
- `CceApprovedInputProvider` composes a caller-supplied typed semantic record, verified media-map/ingest adapters, Docs and timings. It does not discover eligible live content, prove approval evidence, or supply Owner-confirmed field mappings by itself.
- Tamil ASR is not implemented. `ctc_alignment.py` aligns caller-supplied CTC probabilities to already approved words; it does not transcribe audio, load weights or qualify Tamil/Tanglish. Editorial decisions still come from explicit recipes; no shot/motion/narrative intelligence or rendered visual acceptance is qualified.
- The skill file is present at `.agents/skills/a3-cce-edit-room/SKILL.md`, but executor skill discovery returned no registered skills. The available tool inventory exposes no Google Drive/Sheets connector or hosted recurring-scheduler service.

## E. External limitations

1. Worker protected API returns 401 until the CCE/VPS token or gateway-forwarding issue is corrected.
2. Google OAuth consent, refresh-token storage, API calls, and production publishing are pending Owner actions above.
3. Deployed bundle and V3.1 artifacts are missing; the local checkout cannot be claimed as deployed-source equivalent.
4. No approved production media, live semantic registry mapping/approval contract, verified existing Drive folder access, measured host capacity, concrete Broker ownership contract, qualified Tamil ASR/forced alignment, executor skill registration, or hosted recurring scheduler is available here.
5. No uploads, Posting Registry writes, scheduling, publication or VPS changes were performed.
