# A3 skills Cloud setup

## Runtime

- Python 3.12 or newer
- FFmpeg and FFprobe on `PATH`
- The pinned Python packages in [`../requirements-a3-skills.lock`](../requirements-a3-skills.lock)
- Skill files under `.agents/skills/`

From the repository root, install with:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --disable-pip-version-check -r requirements-a3-skills.lock
```

Check discovery and toolchain without contacting external services:

```sh
test -f .agents/skills/a3-editorial-intelligence/SKILL.md
test -f .agents/skills/a3-ffmpeg-execution/SKILL.md
test -f .agents/skills/a3-content-registry-delivery/SKILL.md
python3 --version
ffmpeg -version
ffprobe -version
```

After the runtime bindings are available, run the read-only Cloud readiness check:

```sh
.venv/bin/python scripts/a3_cloud_readiness.py
```

It requires the approved worker origin and checks public health, anonymous and authenticated status, service identity and required capabilities. It refreshes the existing Google authorized-user bindings in memory, reads metadata for CCE, CSE, Content Registry and Account Registry, and reads the approved Drive folder's `canAddChildren` capability. It checks one linked content script, narration Doc, SEO Doc and source audio metadata through Drive. It then checks all CCE/CSE content joins and read metadata for every populated CCE source-video link. It prints counts and requested/granted scope metadata separately. It performs no render, upload, sheet write or scheduling action; it exits nonzero on a failed prerequisite. It never prints credentials, document contents, resource identifiers or authorization headers.

The Cloud runtime bindings are `EDIT_ROOM_WORKER_URL`, `EDIT_ROOM_WORKER_TOKEN`, `GOOGLE_SHEETS_OAUTH` and `GOOGLE_DRIVE_OAUTH`. Worker URL is ordinary configuration; tokens and OAuth JSON are protected runtime values. Do not echo them, save them to files, or include them in logs. Use `scripts/a3_delivery_cli.py` to invoke the packaged Skill 03 CLI with these environment bindings; it preserves all package CLI arguments and loads the Sheets and Drive authorized-user bindings separately in memory through `google-auth`. Linked Docs use Drive `files.export` as `text/plain`, which works with the currently granted `drive.readonly` scope; no new `documents.readonly` grant is required. The original package CLI retains its ADC path for use outside this managed runtime. Requested and granted scopes are distinct. Do not probe write access by making a write.

## Skill 02 to Skill 03 handoff

After a real Skill 02 output has reached `SUCCEEDED` and `TECHNICALLY_VERIFIED`, create an `a3-skill02-delivery-handoff/v1` JSON file with `identity` (`content_id`, `offer_id`, `content_type`, and an `evidence` reference for each identity field) and exactly one entry per style. Each style entry points to the final MP4, Skill 02 execution receipt and technical verification JSON, and includes `completion.verified_at` plus a completion evidence reference from an authoritative source. The adapter does not generate receipts or infer timestamps.

Build the validated Skill 03 input with:

```sh
.venv/bin/python scripts/a3_build_delivery_input.py --handoff /secure/work/handoff.json --output /secure/work/delivery-input.json
```

The command validates receipt state, technical checks, artifact hashes and sizes, content/style identity, explicit identity evidence, and completion evidence before writing the input. It performs no render, upload, registry write or scheduling action. Preserve the input and source evidence with the execution receipt for recovery. The synthetic integration test uses fake success receipts and fake registry APIs only.

## Check commands

```sh
python3 .agents/skills/a3-editorial-intelligence/scripts/validate_decision.py .agents/skills/a3-editorial-intelligence/evaluation/v5.3-reference-decision.json
python3 -m unittest discover -s .agents/skills/a3-content-registry-delivery/tests -p 'test_*.py' -v
python3 .agents/skills/a3-content-registry-delivery/tests/validate_schema.py
python3 .agents/skills/a3-content-registry-delivery/tests/qualify_synthetic.py
python3 -m unittest tests.test_a3_google_auth_adapter -v
python3 -m unittest tests.test_three_skill_synthetic -v
python3 scripts/a3_cloud_readiness.py
python3 -m compileall -q .agents/skills/a3-editorial-intelligence/scripts .agents/skills/a3-ffmpeg-execution/scripts .agents/skills/a3-content-registry-delivery/scripts scripts/a3_build_delivery_input.py
```

The existing application's broader `tests/` suite is separate from these skill
checks and imports NumPy and ONNX Runtime for its audio/controller tests. Those
packages are pinned in the repository's application requirements, but are not
installed for this lightweight skill workflow. In the Cloud skill environment
the broad suite's discovery run will report import errors for those modules.

Run only synthetic tests during setup. `deliver` can create Drive files and registry rows; rendering sends production work to the worker. Those commands require separate explicit authorization. Read-only worker status and Google metadata checks are allowed for qualification. Delivery recovery uses the same authorization, inputs and persistent state; stop for conflicts or uncertain writes. See each skill's recovery reference before resuming.

No service is started during environment setup. The remote worker remains the only rendering service; do not install local service infrastructure. Future pilot steps require the missing handoff evidence, verified account IDs and registry mappings, approved inputs, and a separate authorization. Cloud publication and fresh-task verification are owner actions after reviewing the environment draft.
