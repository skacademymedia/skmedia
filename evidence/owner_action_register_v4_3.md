# V4.3 Owner Action Register

## 1. Correct the active worker URL and retry CCE authentication

1. In Cloud secure environment settings, set `EDIT_ROOM_WORKER_URL` to the
   plain non-secret URL `https://ffmpeg.skartsacademy.com`.
2. Keep the existing `EDIT_ROOM_WORKER_TOKEN` destination-scoped to
   `ffmpeg.skartsacademy.com`. Securely compare it with the already verified
   VPS `EDIT_ROOM_API_TOKEN` and correct the Cloud binding only if they differ.
   Do not send either value in chat. No VPS/Caddy work is requested.
3. Publish the corrected settings and start a fresh execution if the runtime
   does not inherit the new published revision. Recheck `/health`, anonymous
   `/v1/status`, authenticated status, API capabilities, remote synthetic
   rendering and digest-verified download.

## 2. Correct CCE-only Google OAuth using the existing client

Reuse the existing CCE Web OAuth client if its `client_id` matches the
refreshable authorized-user object's `client_id`. Tokeninfo confirmed only that
the refreshed token matches the authorized-user object's client; the active
runtime does not contain the intended Web client JSON, so compare the IDs
securely before consent. Do not create another client unless the Owner cannot
retrieve the existing matching CCE client. Do not use or change either News
Engine variable.

1. In the owning Google Cloud project, ensure **Google Sheets API**, **Google
   Drive API**, and **Google Docs API** are enabled.
2. Retrieve the existing CCE **Web application** OAuth client JSON and register
   this exact Authorized redirect URI if not already present:
   `http://localhost:8765/oauth2/callback`.
   In the same project's OAuth consent screen, set the app name and required
   support/developer contact details. Use **Internal** only when the Owner's
   account belongs to that Workspace; otherwise use **External** and add the
   Owner's Google account as a test user for qualification. Add required
   homepage/privacy-policy details and verified domains requested by Console.
3. In the same app, complete consent for exactly these scopes:
   - `https://www.googleapis.com/auth/spreadsheets`
   - `https://www.googleapis.com/auth/documents.readonly`
   - `https://www.googleapis.com/auth/drive.readonly`
   - `https://www.googleapis.com/auth/drive.file`
4. Use `scripts/google_oauth_authorize.py` for CCE consent, or OAuth Playground
   only if it is configured to use that same CCE client and the actual returned
   grant is verified. Request offline access and consent to all four scopes;
   do not include Apps Script scopes. The helper uses state + PKCE, disables
   incremental scope union, verifies tokeninfo audience and actual scopes, and
   never prints the authorization code or token. If Google still reports the
   two old Apps Script scopes, remove this CCE app's existing account consent
   in Google's third-party connections, then run the same CCE consent again.
   From `/workspace/skmedia`, create a private output directory and run:

   ```sh
   install -d -m 700 ~/.config/a3-cce
   .venv/bin/python scripts/google_oauth_authorize.py \
     --output ~/.config/a3-cce/authorized-user.json \
     --confirm-redirect-registered
   ```

   Complete sign-in as the Google account that owns the approved registries and
   source media. If the helper opens no browser, open its printed authorization
   link in the Cloud computer's browser so the loopback callback reaches this
   helper. Review and consent to all four scopes.
5. Keep the Web client JSON in secure runtime variable
   `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON`. Put the matching helper-generated
   authorized-user JSON in secure runtime variable
   `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`. Expected structure:

   ```json
   {
     "type": "authorized_user",
     "client_id": "matching Web client ID",
     "client_secret": "matching Web client secret",
     "refresh_token": "issued by Google",
     "token_uri": "https://oauth2.googleapis.com/token",
     "scopes": ["the four exact scopes above"]
   }
   ```

   This example is a format only. Enter both values through secure settings;
   never send a JSON document, client secret, access token or refresh token in
   chat or commit it. Google returns a short-lived access token and refresh
   token; the helper validates the actual access-token audience/scopes, writes
   only the refresh-capable authorized-user JSON with mode 0600, and discards
   the short-lived token.
6. Publish and start a fresh Cloud execution. Confirm `GoogleAuthorizedUserAuth`
   refresh, tokeninfo audience, exact actual granted scopes, and read-only API
   access. The app renews access tokens automatically from the persistent
   refresh token; no daily callback listener is required.
   The existing delivery adapter uses a destination folder ID; `drive.file`
   may not cover an old folder unless the CCE app created or explicitly opened
   it. Qualify the exact folder and use an Owner-approved Picker flow or a
   CCE-owned folder if required. Do not silently broaden the Drive scope.
7. For unattended operation, an External app must be published In production
   and complete Google's verification for sensitive/restricted scopes. In
   External Testing, non-basic-scope refresh tokens expire after seven days.
   Google's restricted `drive.readonly` scope may require a security
   assessment. An Internal app is suitable only inside its owning Workspace.

## 3. Supply the unavailable source/API artifacts

- Deployed VPS source/test bundle: exact filename unknown; expected SHA-256
  `0ce33e6ae69c74de252d64bb0bbffc7c35281c5e13dfc4bc7781a7ef39d45716`.
- Separate V3.1 working-copy archive and report: exact filenames and hashes are
  unknown; the supplied recovery handoff says they were not found.
- Updated Codex API Access Guide: not mounted in this execution, despite the
  V4.3 directive saying it is available.

The V3.0 working-copy ZIP and V3 recovery ZIP are present and verified; do not
send those again.

## 4. Enable safe production-input and integration qualification

- Populate the CCE Media Registry through its approved upstream process with
  an eligible content ID and approved four-style/32-position map, including 24
  source video links, one shared narration, Audio Doc, script and SEO metadata.
- Provide the exact Posting Registry mapping for style, account, date/time and
  status semantics; the live 14-column schema has no `STYLE_ID` and no rows.
- Provide the current approved Redis/HTTPS Broker contract and authorized
  endpoint for single-owner acquisition/release and interrupted-run recovery.
- Provide the missing ASR research/model identity and license, approved Tamil
  and Tamil-English narration fixture, and any pinned model artifacts. No Tamil
  ASR model or approved narration fixture is present locally.
- Identify an authorized hosted daily scheduler/skill-registration mechanism.
  No scheduling tool is exposed in this execution.

No live registry mutation, upload, release activation, schedule activation, or
social publication is authorized by the absence of these prerequisites.
