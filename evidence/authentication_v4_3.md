# V4.3 Authentication Verification

Evidence date: 2026-12-08 (Asia/Kolkata). Credential values and token strings
were never printed or written to repository files.

## Cloud and worker

- Cloud status reports published revision 13, current observations, connected
  runtime, restricted/enforced egress and the exact custom hosts listed in the
  V4.3 acceptance report.
- Secret binding `EDIT_ROOM_WORKER_TOKEN` is ready and destination-scoped to
  `ffmpeg.skartsacademy.com`. Runtime shape check: present, raw, 69 characters,
  no whitespace and no `Bearer ` prefix.
- Runtime variable `EDIT_ROOM_WORKER_URL` is present but is not a usable URL:
  390 characters, JSON-like, no HTTPS scheme/hostname. Its contents are
  intentionally not recorded.
- Read-only requests to `https://ffmpeg.skartsacademy.com`: `/health` HTTP 200;
  unauthenticated `/v1/status` HTTP 401; authenticated
  `HttpWorkerAPIClient.get_status()` HTTP 401.
- The client pins the HTTPS hostname and fixed `/v1/` routes, constructs one
  `Authorization: Bearer <raw token>` header, rejects caller Authorization
  overrides and rejects token values with Bearer prefix or whitespace. Local
  tests cover this header contract. The live API compatibility check cannot
  pass while status returns 401.

## Google

- Expected bindings `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` and
  `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` are absent in the current execution.
- Legacy-name CCE binding `EDIT_ROOM_GOOGLE_SHEETS_OAUTH_CLIENT_JSON` has the
  authorized-user shape (`type`, `client_id`, `client_secret`, `refresh_token`,
  `token_uri`) but no required scopes array and is not a Web client JSON.
- Legacy-name CCE binding `EDIT_ROOM_GOOGLE_DRIVE_AUTHORIZED_USER_JSON` has a
  token-response shape (`access_token`, `expires_in`, `refresh_token`, `scope`,
  `token_type`), not `type: authorized_user`.
- A raw refresh exchange of the first CCE object returned HTTP 200 and no
  rotated refresh token. Google tokeninfo returned HTTP 200 and confirmed the
  token audience matched that object’s client. **Actual scopes:**
  `https://www.googleapis.com/auth/spreadsheets`,
  `https://www.googleapis.com/auth/script.deployments`, and
  `https://www.googleapis.com/auth/script.projects`. The two Apps Script scopes
  are unapproved; Docs and Drive scopes are missing. The auth provider correctly
  fails closed on the active bindings/grants.
- The second legacy CCE object’s access token failed tokeninfo with HTTP 400;
  attempting its refresh token with the first object’s client returned HTTP
  401. The objects are not a qualified matching pair.
- With a freshly refreshed Sheets token, read-only Sheets API metadata and
  values requests returned HTTP 200 for the CCE Media Registry and Posting
  Engine Content Registry. No Docs or Drive API request was made; the observed
  actual grant does not include those scopes.
- The News Engine `A3_NE_CODEX_*_OAUTH_JSON` bindings were not read by the CCE
  auth provider, used for API requests, or modified.
- Persistence of a correctly bound credential across separate Cloud executions
  and automatic renewal through the production CCE provider remain unverified;
  this execution’s canonical bindings are absent and the active provider fails
  closed before use.
