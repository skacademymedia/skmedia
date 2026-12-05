# A3 CCE Edit Room — Google Authentication Owner Setup Guide V1.0

**Status:** configuration guide prepared; no Google credential was created, read from disk, granted access, or used during this mission. The live Google identity and resource permissions remain unverified.

## 1. Proposed architecture and current implementation

The preferred design is to keep Google credentials on the VPS side. The hosted Codex controller should receive only the scoped HTTPS worker token, never a Google refresh token or service-account private key.

This is a **proposed architecture, not an implemented integration**. The current `EditRoomController` receives Google Drive and Posting Registry adapters directly; the worker API has no Google-operation routes and does not consume Google credentials. To keep credentials on the VPS, engineering must either add narrowly scoped VPS API operations or run a constrained Google integration process on the VPS. Neither composition is currently deployed or verified. If the hosted controller continues to instantiate Google adapters itself, that process would need Google credentials; the worker token alone cannot authenticate to Google.

For the simplest proposed route, create a dedicated Google service account in an Owner-controlled A3 Google Cloud project and store its JSON key as a root-controlled VPS secret. Use a Workspace Shared Drive for Edit Room outputs. Prefer folder-scoped permission where Google Drive supports it. If the Shared Drive requires adding the account as a drive member, the Owner must approve that broader membership and verify the account's effective permissions. The service account cannot own files in the Owner's personal My Drive, so do not use it for a personal-My-Drive output folder unless the Owner first verifies a supported ownership and quota arrangement.

If the Owner does not have a Workspace Shared Drive, stop before creating a service-account key for uploads. Use a dedicated Workspace automation user with user OAuth instead; that path needs a separate reviewed bootstrap and must not reuse a personal user's long-lived refresh token. No OAuth bootstrap or keyless VPS workload identity is implemented or verified in this repository yet.

The project ID, Workspace ownership model, destination Shared Drive, and service-account policy are not present in the supplied evidence. Select the existing Owner-controlled A3 project; do not guess a project or create a new organization resource without the Owner's choice.

## 2. Console steps and permissions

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

## 3. Credential and runtime names

### VPS-side Google identity

- Credential file name: `a3-cce-edit-room-google-credentials.json`.
- Google authentication variable: `GOOGLE_APPLICATION_CREDENTIALS=/run/secrets/a3_cce_edit_room_google_credentials.json`.
- Store the file outside Git and outside the Docker build context. Keep its parent directory root-only and the file readable only by the dedicated integration process. Verify the actual UID/GID and file permissions from inside the deployed container; Compose bind mounts and rootless UID mappings can change the effective permissions.
- The current worker `compose.yaml` does **not** mount this file and the worker API does not consume Google credentials. Do not add it to the renderer container until a reviewed Google operation is actually wired there. The existing `GoogleApplicationDefaultAuth` helper resolves Application Default Credentials for callers that explicitly inject it.

### Cloud-to-worker identity

- Proposed/pending Cloud runtime variable: `EDIT_ROOM_WORKER_URL=https://ffmpeg.skartsacademy.com`.
- Cloud secret requirement: `EDIT_ROOM_WORKER_TOKEN`, destination hostname `ffmpeg.skartsacademy.com`; no saved secret binding exists.
- VPS API variable: `EDIT_ROOM_API_TOKEN`.
- Set one randomly generated value of at least 32 characters in both secure locations. The values must match. Never place either value in `.env.example`, Git, a report, or chat. The current Cloud draft is saved but unpublished; the running environment has not received this variable or binding.

### Owner dashboard identity

- VPS variables: `EDIT_ROOM_DASHBOARD_USER` and `EDIT_ROOM_DASHBOARD_PASSWORD`.
- Use a separate unique password, different from `EDIT_ROOM_API_TOKEN`. Configure Basic authentication only behind the verified HTTPS reverse proxy.

## 4. OAuth scopes used by the current adapters

The code requests these scopes per operation:

| Operation | Scope | Current code status |
|---|---|---|
| Read source spreadsheet metadata and ranges | `https://www.googleapis.com/auth/spreadsheets.readonly` | Read-only adapter implemented with fixture tests; live headers not verified. |
| Read Drive file metadata | `https://www.googleapis.com/auth/drive.metadata.readonly` | Metadata only; source media download is not implemented. |
| Upload an accepted output file | `https://www.googleapis.com/auth/drive.file` | Resumable upload adapter reads back and verifies uploaded bytes; live destination and separate consumer-facing link resolver are unverified. |
| Stage Posting Engine rows | `https://www.googleapis.com/auth/spreadsheets` | Writer adapter is implemented; staging requires the exact live schema, non-triggering status and a caller-injected shared batch-lock adapter. The V1.2 plan intends the existing Redis/HTTPS Broker ownership contract; no lock adapter is configured here. The separate `release_batch` operation also requires the batch-bound Owner release verifier. |

Google API scopes authorize classes of API calls; Drive/Sheets file sharing still has to restrict the service account to the exact spreadsheets and folders above. Do not grant broad `drive` access for source-media download: no source downloader is currently present. Add a narrower, reviewed implementation before granting any additional scope.

## 5. Safe authentication check after Owner setup

First verify the key is readable only by the intended VPS process and that `GOOGLE_APPLICATION_CREDENTIALS` points to that file. Do not print the file, token, email claims, or environment values. Then run a **read-only** check from the dedicated VPS integration process using the existing `GoogleApplicationDefaultAuth` and `ReadOnlyGoogleWorkspace` adapter:

1. Request metadata for the three named spreadsheets and verify returned spreadsheet IDs and tab titles.
2. Read only the header row from the Owner-confirmed tab/range for each source registry and Posting Engine sheet. Save the exact headers as restricted evidence; do not infer or modify the schema.
3. Read metadata for one Owner-approved source file and confirm `capabilities.canDownload` only when the Owner authorizes that read.
4. Do not upload a file or append Posting Engine rows as part of credential verification. Any isolated upload needs an Owner-selected test folder and explicit upload test authorization. Live registry writes, `REEL`, and scheduler activation remain separately gated.

The service-account file itself is a long-lived private key. It does not need a manual refresh. To rotate it, create a replacement key, install and verify the replacement in the VPS secret path, restart only the dedicated integration process, then disable and delete the old key in **IAM & Admin → Service Accounts → [service account] → Keys**. If compromise is suspected, revoke the old key first and stop Google operations until the replacement has been tested. Remove the service-account grants from Drive when the integration is retired.

## 6. Configuration and verification boundaries

- Do not send any key, token, OAuth code, refresh token, password, or private key through chat.
- Do not store Google credentials in this repository, `.env.example`, Cloud draft values, Docker image layers, or worker reports.
- No connected Google connector or live Console session was available here. The task process had a `GOOGLE_APPLICATION_CREDENTIALS` variable and readable file, but Cloud status reports no declared Google binding and the file's identity/provenance was not verified. It was not opened or used.
- The current Cloud draft contains the Google API/model/worker egress hosts, pending `EDIT_ROOM_WORKER_URL`, and an `EDIT_ROOM_WORKER_TOKEN` secret requirement without a saved binding. The active `source_config_version_id` matches the draft's `base_version_id`; current status is restricted, with no custom Google/model/worker hosts, runtime variables, secrets, or outbound identities. These are metadata observations, not live Console UI observations. Review and publish the current draft in the Cloud environment settings before expecting worker calls; the exact settings-page navigation is not UI-verified here. Publishing egress does not create Google credentials or prove access.
- The adapter/controller composition, VPS-side Google operation boundary, Shared Drive ownership/access and separate consumer-facing media-link resolver are not deployed or verified. Complete these before production use.
- The exact current Google Console navigation and Cloud environment settings navigation could not be observed in this task. The Owner must verify the listed UI labels in those current interfaces before creating a credential, granting access, or publishing the draft.
