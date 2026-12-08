# A3 CCE Edit Room — Google OAuth Owner Checklist V4.1

This setup is for **CCE only**. Keep `A3_NE_CODEX_SHEETS_OAUTH_JSON` and
`A3_NE_CODEX_DRIVE_OAUTH_JSON` unchanged. Runtime inspection found both are
OAuth web-client configuration, not refresh-capable authorized-user credentials.

## Google Cloud configuration

1. In the Google Cloud project that owns the approved CCE OAuth application,
   enable **Google Sheets API** and **Google Drive API**. The current CCE source
   does not call the Google Docs API, so it does not need to be enabled for this
   credential.
2. Use an OAuth **Web application** client. Reuse an existing CCE-approved web
   client if it already has the callback below. If the only clients are News
   Engine clients, leave them alone and create one CCE-only client; two new
   clients are not needed.
3. Add this exact **Authorized redirect URI** to that CCE client:

   `http://localhost:8765/oauth2/callback`

   The helper checks the URI in the downloaded client JSON and also requires
   `--confirm-redirect-registered`. Run it on the same machine whose browser
   will complete consent, because the callback listens on that machine's
   loopback interface.
4. Configure the OAuth consent screen. Use **Internal** only when the owner
   signs in with an account in the same Google Workspace organization. For a
   personal Google account, use **External** and add that account as a test user
   while the app is in Testing.

## Scopes requested by the helper

The one authorized-user credential requests this exact set:

- `https://www.googleapis.com/auth/spreadsheets` — current Posting Registry
  adapter reads and writes Sheets; the wider Sheets scope also covers the
  source reads performed by the current adapter.
- `https://www.googleapis.com/auth/drive.metadata.readonly` — inspect metadata
  for known Drive file IDs.
- `https://www.googleapis.com/auth/drive.file` — create/manage files created
  or explicitly opened with the app for output delivery.

The helper requests no Gmail, Calendar, Docs, user-profile, or social-posting
scope. A future Docs-body reader, arbitrary Drive downloader, or live posting
adapter may need a separately reviewed scope change; do not add those scopes to
this consent now.

## Secure CCE bindings

Use separate CCE variables in the Cloud environment's secure variable/Vault
settings:

| Variable | Value to store |
|---|---|
| `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` | The CCE Web application client JSON (`web` object with `client_id`, `client_secret`, `token_uri`, and the exact `redirect_uris` entry). This is client configuration only; it has no user refresh token. |
| `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` | The helper output JSON containing `type: authorized_user`, the same client ID and secret, the Google refresh token, `token_uri`, and the granted `scopes` list. |

Do not place either value in chat, source control, reports, screenshots, or a
plain-text project `.env` file. The CCE auth provider reads only
`EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`; it does not read or overwrite either
News Engine variable.

## One-time consent procedure

1. Put the CCE client JSON into `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` in the
   secure environment settings. Save and publish that additional configuration.
   The currently running revision 6 already has the worker settings; it does
   not have this new CCE OAuth client binding. Start a **fresh execution after
   publication** before running the helper so it receives the new value.
2. In the repository checkout, prepare a private output directory and run:

   ```sh
   mkdir -p -m 700 ~/.config/a3-cce
   chmod 700 ~/.config/a3-cce
   .venv/bin/python scripts/google_oauth_authorize.py \
     --output ~/.config/a3-cce/authorized-user.json \
     --confirm-redirect-registered
   ```

   The helper starts a loopback callback, creates a state- and PKCE-protected
   authorization URL, requests offline consent, and performs the code exchange.
   It opens a browser on that machine when possible. If it prints a URL, open it
   in a browser on the same machine as the helper. Sign in as the intended
   account and approve the three listed scopes. The helper never prints the
   authorization code, access token, refresh token, or client secret. Google's
   code exchange returns a short-lived access token and a refresh token; the
   helper discards the access token after validating the response and writes
   only the refresh-capable authorized-user credential file.
3. The helper writes standard authorized-user JSON to the new output file with
   file mode `0600`. Put the complete file contents into
   `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` through secure environment/Vault
   settings. Do not send the JSON or refresh token through chat. Remove the
   temporary local file after the secure binding is saved.
4. Publish the configuration containing both CCE variables and start another
   fresh execution. This is the execution that will receive the authorized-user
   credential. Run an authenticated Sheets/Drive read check before enabling any
   write or production effect.

## Persistence, renewal, and app publishing

- The refresh token is persistently stored in the secure CCE binding. The
  `google-auth` credential refreshes expired access tokens automatically and
  keeps access tokens in process memory; access tokens are not written to disk.
- If Google revokes the refresh token or the OAuth consent is withdrawn, the
  API call will fail and the owner must complete consent again. If Google
  returns a rotated refresh token, the CCE auth provider fails closed and the
  owner must update the secure authorized-user JSON binding.
- For an External app in **Testing**, only listed test users can consent and
  refresh tokens for non-basic scopes expire after seven days. That is suitable
  for a short qualification run, not unattended long-term automation.
- For durable unattended use, set the OAuth app to **In production** and
  complete Google's verification for the requested sensitive/restricted scopes
  and any applicable restricted-scope security assessment. If the owner is in
  the same Workspace organization, an Internal app may avoid external-user
  publishing requirements. A consent warning or verification gate must be
  resolved in Google Cloud Console; do not bypass it.
