# A3 CCE Edit Room — Google OAuth Owner Checklist V4.2

This authorization is for **CCE Edit Room only**. Keep the existing
`A3_NE_CODEX_SHEETS_OAUTH_JSON` and `A3_NE_CODEX_DRIVE_OAUTH_JSON` variables
unchanged. Runtime inspection confirms those names distinguish different
Sheets and Drive Web client configurations; their client IDs differ. Neither
contains a refresh token or a registered redirect URI, so neither is an
authorized-user credential and neither can run the prepared callback helper
unchanged.

## Google Cloud setup

1. In the Google Cloud project that will own the CCE OAuth client, enable:
   - **Google Sheets API**
   - **Google Drive API**
   - **Google Docs API**
2. Use one OAuth **Web application** client for CCE. If a CCE-only Web client
   already has the exact callback below, reuse it. Otherwise create one CCE-only
   client. Do not create separate clients for Sheets and Drive, and do not
   change either News Engine client.
3. Register this exact Authorized redirect URI on that CCE client:

   `http://localhost:8765/oauth2/callback`

   Download its Web client JSON after saving the URI. The helper verifies both
   the Web client type and this exact URI.
4. Configure the OAuth consent screen for the same Cloud project:
   - Set the app name, user-support email, developer contact, homepage and
     privacy policy as required by the Console.
   - Select **Internal** only if the consenting account belongs to the same
     Google Workspace organization.
   - Otherwise select **External** and add the Owner's Google account as a test
     user for initial qualification.
   - Verify ownership of any authorized domain requested by Google's Console.

## Scopes requested for the recovered V3 code

The helper requests these four scopes in one consent:

- `https://www.googleapis.com/auth/spreadsheets` — reads source and registry
  Sheets and supports the guarded Posting Registry adapter.
- `https://www.googleapis.com/auth/documents.readonly` — reads approved Script
  and Audio Google Docs.
- `https://www.googleapis.com/auth/drive.readonly` — reads metadata and
  downloads existing approved source media by Drive file ID.
- `https://www.googleapis.com/auth/drive.file` — creates files through the
  Drive delivery adapter and covers files explicitly opened/selected by this
  app.

The broad Drive read scope is needed because the source intake reads existing
approved file IDs that were not necessarily created or opened by this app. It
is a restricted Google scope. The code does not request Gmail, Calendar,
profile, or social-posting permissions.

The current delivery adapter accepts an existing folder ID and does not include
a Google Picker flow. `drive.file` covers files created by or explicitly
opened/selected for this app, so access to the existing `VIDEOS FOR SK`
destination still needs qualification. Do not add the broader `drive` scope
unless Google denies the approved folder operation and the Owner accepts that
extra restricted-scope access after review. A Picker flow or a CCE-owned output
folder may preserve the narrower scope.

## CCE variables and where to save them

Use the CCE cloud environment's secure, Personal Vault-backed direct runtime
variable settings. The active draft already contains both pending requirements;
values are not active until the Owner saves and publishes the draft.

| Variable | Store |
|---|---|
| `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` | The single CCE Web client JSON with `web.client_id`, `web.client_secret`, Google token URI, and `web.redirect_uris` containing the exact loopback callback. |
| `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` | The helper-generated authorized-user JSON, including the client ID/secret, refresh token, token URI and full granted-scope list. |

Do not put either JSON, the client secret, authorization code, access token or
refresh token in chat, source control, reports, screenshots or an ordinary
project `.env` file. The CCE auth provider reads only
`EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON`; it does not read or update either
`A3_NE_*` binding.

## One-time consent and secure credential creation

1. Save the CCE Web client JSON in `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` through
   the secure environment settings, then save and publish the Cloud draft.
   Start a **fresh execution after publication**; the current execution has
   published revision 6 and does not contain this pending CCE client binding.
2. From `/workspace/skmedia`, make a private output directory and run:

   ```sh
   install -d -m 700 ~/.config/a3-cce
   .venv/bin/python scripts/google_oauth_authorize.py \
     --output ~/.config/a3-cce/authorized-user.json \
     --confirm-redirect-registered
   ```

   The helper listens on the same machine's loopback callback, creates a
   state- and PKCE-protected authorization request, asks for offline consent,
   and exchanges the returned code. Complete Google sign-in in the Cloud
   computer's browser so the callback reaches this helper. If the helper prints
   an authorization link, open it in that same Cloud computer, not a separate
   local browser. Approve the four scopes listed above.
3. Google returns a short-lived access token and a refresh token to the helper.
   The helper validates both but writes only the refresh-capable credential
   JSON; it never prints the code or token values. The resulting JSON shape is:

   ```json
   {
     "type": "authorized_user",
     "client_id": "...",
     "client_secret": "...",
     "refresh_token": "...",
     "token_uri": "https://oauth2.googleapis.com/token",
     "scopes": ["...four granted scopes..."]
   }
   ```

   The output file is created with mode `0600` outside the repository. Enter its
   complete contents into `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` through the
   secure environment settings. Never send it through chat. Remove the local
   file after the secure binding is saved.
4. Save and publish the configuration containing both CCE variables, then start
   another **fresh execution** to receive the authorized-user binding. Run a
   read-only Sheets, Docs and Drive qualification before enabling guarded writes
   or production effects.

## Persistence, automatic renewal and publishing

- The secure CCE binding persistently holds the refresh-capable authorized-user
  JSON. `google-auth` obtains access tokens on demand, refreshes expired tokens
  automatically, and keeps short-lived access tokens only in process memory.
- If consent is revoked or Google revokes the refresh token, consent must be
  repeated. If Google rotates the refresh token, the provider fails closed;
  replace the authorized-user JSON through the secure CCE setting.
- For an External app in **Testing**, only test users can consent, and refresh
  tokens for non-basic scopes expire after seven days. Testing is suitable for a
  short qualification run, not unattended automation.
- For durable unattended use, move the app to **In production** and complete
  Google's verification for its sensitive/restricted scopes. Because
  `drive.readonly` is restricted, Google may require a security assessment for
  the server-side data use. Meet any Console requirements for verified domains,
  homepage, privacy policy and reviewer demonstration. An Internal app may
  avoid external-user publishing requirements only within its owning Workspace
  organization.
