# A3 CCE Edit Room (local qualification scaffold)

This repository contains the V1.2 contract validators, deterministic FFmpeg
compiler, reusable skill, and a restricted worker API scaffold. It is **not** a
qualified VPS deployment or production controller. Registry reads/writes,
Drive delivery, remote job execution, and the recurring production schedule are
disabled pending the evidence and authorization listed in `MISSION_CHECKPOINT.md`.

## Local checks

```sh
python3 -m unittest discover -s tests -p 'test_*.py' -v
docker build -t a3-cce-edit-room:local-qualification .
```

The tests use synthetic media only. The render plan runs serially and refuses
overwrites; its five output stages require unique, reconciled job paths. Before
rendering, bind input paths with `bind_and_verify_assets()` so media stays under
the designated asset root and bytes match their declared SHA-256. No network
fetching or shell command execution is implemented.

## Worker API

The only implemented API operations are `GET /health`, authenticated
`GET /v1/status`, and authenticated `POST /v1/manifests/validate`. The service
requires an `EDIT_ROOM_API_TOKEN` of at least 32 characters at startup. Do not
put that value in the repository. Local launch example:

```sh
EDIT_ROOM_API_TOKEN='<securely supplied value>' python3 -m a3_cce_edit_room.api
```

The API is plain HTTP and must remain behind an authorized TLS proxy in any
future deployment. `compose.yaml` binds only to host loopback, uses an internal
bridge network with no container egress, drops Linux capabilities, runs as UID
10001, uses a read-only root filesystem, and sets a 4 GB / 2 CPU cap. It
requires a repository and manifest digest for the published worker image; the
local image has not been published. The scratch volume has no enforced 20 GB
disk quota yet; do not deploy it as a production worker until quota enforcement
and host headroom are verified.

## Skill

The reusable skill is `.agents/skills/a3-cce-edit-room/SKILL.md`. Its supported
installation and invocation from the dedicated hosted Codex origin remain
unqualified. See the report and checkpoint before using it for live work.
