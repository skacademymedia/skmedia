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

It requires the approved worker origin and checks public health, anonymous and authenticated status, service identity and required capabilities. It refreshes the existing Google authorized-user bindings in memory, reads metadata for CCE, CSE, Content Registry and Account Registry, and reads the approved Drive folder's `canAddChildren` capability. It prints requested and granted scope metadata separately. It performs no render, upload, sheet write or scheduling action; it exits nonzero on a failed prerequisite. It never prints credentials or authorization headers.

The Cloud runtime bindings are `EDIT_ROOM_WORKER_URL`, `EDIT_ROOM_WORKER_TOKEN`, `GOOGLE_SHEETS_OAUTH` and `GOOGLE_DRIVE_OAUTH`. Worker URL is ordinary configuration; tokens and OAuth JSON are protected runtime values. Do not echo them, save them to files, or include them in logs. Skill 03 uses Google authorized-user credentials through the supported `google-auth` library. Requested and granted scopes are distinct; read planning only needs the approved read scopes. Do not probe write access by making a write.

## Check commands

```sh
python3 .agents/skills/a3-editorial-intelligence/scripts/validate_decision.py .agents/skills/a3-editorial-intelligence/evaluation/v5.3-reference-decision.json
python3 -m unittest discover -s .agents/skills/a3-content-registry-delivery/tests -p 'test_*.py' -v
python3 .agents/skills/a3-content-registry-delivery/tests/validate_schema.py
python3 .agents/skills/a3-content-registry-delivery/tests/qualify_synthetic.py
python3 -m unittest tests.test_three_skill_synthetic -v
python3 scripts/a3_cloud_readiness.py
python3 -m compileall -q .agents/skills/a3-editorial-intelligence/scripts .agents/skills/a3-ffmpeg-execution/scripts .agents/skills/a3-content-registry-delivery/scripts
```

Run only synthetic tests during setup. `deliver` can create Drive files and registry rows; rendering sends production work to the worker. Those commands require separate explicit authorization. Read-only worker status and Google metadata checks are allowed for qualification. Delivery recovery uses the same authorization, inputs and persistent state; stop for conflicts or uncertain writes. See each skill's recovery reference before resuming.

No service is started during environment setup. The remote worker remains the only rendering service; do not install local service infrastructure. Future pilot steps require the missing handoff evidence, verified account IDs and registry mappings, approved inputs, and a separate authorization. Cloud publication and fresh-task verification are owner actions after reviewing the environment draft.
