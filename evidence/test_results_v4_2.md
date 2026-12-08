# V4.2 source reconciliation test evidence

Evidence date: 2026-12-08 (Asia/Kolkata)

## Artifact provenance

- `A3_CCE_EDIT_ROOM_FINAL_INTELLIGENCE_AND_AUTOMATION_WORKING_COPY_V3.0.zip`
  SHA-256: `d6ac144af01ee34380e77ff385fa005876afe7182bc2a0195c10e021c4d53e40`
  (2,358,240 bytes). The ZIP CRC passed; all 108 members were enumerated; all
  107 entries in its internal V3 working-copy manifest matched their hashes.
- `A3_CCE_EDIT_ROOM_V3_COMPLETE_RECOVERY.zip` SHA-256:
  `55c8c90f6fc53f7786499ef26793306cb8e628002e543026c8077e35925033ff`
  (12,403,817 bytes). Its ZIP CRC and supplied SHA-256 sidecar matched.
- Recovery records declare the deployed source/test bundle unavailable with
  expected SHA-256
  `0ce33e6ae69c74de252d64bb0bbffc7c35281c5e13dfc4bc7781a7ef39d45716`.
  The separate V3.1 archive and report are also absent; their exact filenames
  and hashes were not recorded.

## Integrated local validation

Commands run from `/workspace/skmedia`:

- `.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v` —
  **228/228 passed** in 23.382 seconds on the resumed Cloud execution. This
  combines the V3.0 tests, preserved V4 OAuth/worker tests and V4-only API/job
  security regressions.
- `.venv/bin/python -m compileall -q src tests scripts` — passed.
- `git diff --check` — passed.
- Focused concurrent approved-input provider regression — passed after fixing a
  race where two callers could inspect a partially written subtitle file.

The suite uses synthetic fixtures. It does not authenticate against Google,
perform a Drive upload, write a Posting Registry row, render production media,
qualify Tamil ASR, or verify the deployed VPS source.

## Runtime observations

- Current Cloud execution: connected/running; observations current; published
  source revision 6; restricted egress is enforced. Worker URL variable and
  secure worker-token binding are ready. The token binding destination is
  limited to `ffmpeg.skartsacademy.com`.
- TLS-verified `GET /health`: HTTP 200; safe response fields were `ok=true`,
  service `a3-cce-edit-room`, mode `worker`.
- The integrated `HttpWorkerAPIClient.get_status()` sent the configured Bearer
  token to `/v1/status` and received HTTP 401. Authenticated worker compatibility
  is therefore not established.
- Active custom egress rules do not yet include `docs.googleapis.com`. Cloud
  draft revision 3, based on published revision 6, adds that host and preserves
  the two pending CCE OAuth direct-runtime-variable requirements. The draft is
  saved, not published.
- `A3_NE_CODEX_DRIVE_OAUTH_JSON` and
  `A3_NE_CODEX_SHEETS_OAUTH_JSON` were checked by names and JSON shape only.
  Each is a Web OAuth client config with client ID/secret fields and a distinct
  client ID, no redirect URI list and no refresh token. No value was printed or
  copied.

## Reconciled source inventory

The V3.0 source additions and V4-only OAuth/status safeguards are present in the
local checkout. A canonical JSON map of the current 62 Python files under
`src/`, `tests/`, and `scripts/` produced SHA-256
`1600ff179f2af58dae058aee6c6b6a558672fef3a4b06fa75afb51da07d3894f`.
The inventory contains 24 Python source modules, 39 Python test modules and the
OAuth helper.

This is local reconciliation to the supplied V3.0 working copy and V4 changes;
it is not an assertion of equivalence with the unavailable VPS bundle.
