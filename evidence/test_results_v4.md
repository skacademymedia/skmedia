# A3 CCE Edit Room — V4 Restoration Regression Evidence

**Run date:** 2026-12-08 UTC
**Scope:** isolated synthetic tests and local Docker checks only

## Test results

| Target | Result |
|---|---|
| Extracted V1.4 migration project | 123/123 passed |
| Connected V1.4 checkout before local safeguards | 123/123 passed |
| Focused API suite after safeguards | 20/20 passed |
| Focused job-runner suite after private-root enforcement | 20/20 passed |
| Connected checkout after V4 safeguards | 126/126 passed in 16.739 seconds |
| Compose placeholder configuration | Passed with `.env.example`; no Compose service started |
| `git diff --check` | Passed |

Full-suite command:

```sh
TMPDIR=/dev/shm PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -q
```

All project fixtures are synthetic. The API additions verify log redaction for identifiers, filenames, query values and unknown routes; shared status/upload rejection when configured above the 128 MiB absolute file cap; and no asset write on invalid configuration. Job-runner tests verify rejection of a permissive asset-root mode and symlink root.

## Local image checks

- Image tag: `a3-cce-edit-room:local-qualification-v4`
- Local image ID: `sha256:eb4e9953e400f30301d82c0554dec6b9c0df498f4587379fdd935a08724b8a3c`
- Build used the repository's BuildKit CA secret and hash-locked Python dependencies; TLS verification remained enabled.
- Isolated container `/health` response: HTTP 200.
- Container asset root: UID 10001, mode `0700`.
- Smoke container was stopped after the check. Its test token was randomly generated in memory and not saved or displayed.

## Independent review and limits

An independent read-only code review found no material defect in the V4 safeguards. A separate evidence review found the V4 restoration report and manifest consistent with the recorded source, archive, test, and runtime facts.

These results do not establish V3 source equivalence, public VPS behavior, authenticated Cloud-to-worker access, Google OAuth, production media quality, Drive delivery, registry writes, recurring execution, or release acceptance. The public worker health attempt in this environment was denied by active egress policy with CONNECT 403; no authenticated or production action was attempted.
