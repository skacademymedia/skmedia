# V4.1 verification evidence

Evidence date: 2026-12-08 (Asia/Kolkata)

## Selected Cloud runtime

- `environment_status` reported connected/running, observations current, source config version equal to latest published version, spec revision 6, and restricted egress state `enforced`.
- The custom egress list contained the worker host and OAuth/Sheets/Drive API hosts recorded in `A3_CCE_EDIT_ROOM_V4.1_STATUS_REPORT.md`.
- `EDIT_ROOM_WORKER_URL` and `EDIT_ROOM_WORKER_TOKEN` were present. The URL matched the expected HTTPS origin; token values were never printed. The worker secret binding target was limited to `ffmpeg.skartsacademy.com`.
- Public `GET /health`: HTTP 200 with TLS verification enabled; safe JSON indicated `ok`, `a3-cce-edit-room`, and `worker`.
- Anonymous `GET /v1/status`: HTTP 401 `unauthorized`.
- Bound-token `GET /v1/status`: HTTP 401 `unauthorized`.
- The actual `HttpWorkerAPIClient.get_status()` call in the reconnected execution returned `WorkerClientError: HTTP 401`, confirming the client sends a request but the deployed worker does not accept the bound bearer credential.
- No upload, batch admission, render, Google API call, or production effect was made.

## OAuth preparation

- Both existing A3 News Engine variables were inspected by presence and JSON shape only. Each had Web client configuration and client ID/secret fields but no refresh token or redirect URI list, so neither is usable by the prepared helper unchanged. Values were not printed or copied.
- Added `EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON` and `EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON` as pending direct runtime-variable requirements in the Cloud draft. Draft revision 2 is based on published revision 6; it is not published or applied.
- The CCE-only authorized-user provider rejects web-client JSON, missing or insufficient scopes, and unconfigured credentials; synthetic tests confirm refresh behavior and fail-closed handling of token rotation.
- The consent helper validates the exact loopback callback, requests state + PKCE + offline consent, validates returned scopes, and writes a new authorized-user file with mode 0600 outside the repository. Tests use synthetic client/token strings only.

## Test and static validation

Commands run from `/workspace/skmedia`:

- `.venv/bin/python -m unittest tests.worker_client.test_worker_client tests.google_workspace.test_authorized_user_auth tests.google_workspace.test_oauth_authorization_helper -v` — **20/20 passed**.
- `.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v` — **142/142 passed** in the reconnected execution.
- `.venv/bin/python -m py_compile src/a3_cce_edit_room/google_workspace.py src/a3_cce_edit_room/worker_client.py scripts/google_oauth_authorize.py` — passed.
- `git diff --check` — passed.

All repository tests are synthetic/local. They do not establish Google OAuth completion or authenticated public-worker compatibility.
