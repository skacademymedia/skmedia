# ER01 Source and Authority Manifest — V1.3 Continuation

Mission: `A3-CCE-ER-V1.3`
Scope: mounted attachments, `/workspace` checkout, cloud environment status and draft metadata. No Google sheet, Drive, VPS or other external production service was read or changed.

## Available controlling user documents

| Document | Current file evidence | Application |
|---|---|---|
| A3 CCE Edit Room Single-Take Bees Execution Prompt V1.2 | Present twice under `/workspace/attachments`; 232 lines; SHA-256 `d7dff9d008426f4b5348533a2f0c4079870db4af7f0ea8df3bf70a0b21a0361e`. | Supplies the V1.2 business, deployment-boundary and task contract. It includes historical VPS IP/hostname/SSH alias and fingerprints, and explicitly says they are not current access proof. |
| A3 CCE Edit Room Single-Take Continuation and Blocker Resolution Prompt V1.3 | Present twice as `Pasted text.txt`; 939 lines; SHA-256 `a441f3c214ed64c15d8dd7c5f6c89524f06280af066a762e3a9191dd0175a54d`. | Supersedes earlier assumptions: repository persistence is Owner-reported complete; VPS information is said to be in a separate TXT; the CCE Master Context Handoff is explicitly excluded from prerequisites; ER01–ER10 continuation and evidence requirements apply. |

The duplicate attachments have identical bytes. The V1.2 attachment was re-hashed and read, and the V1.3 attachment was read in full. No pasted document instruction was treated as an independent external fact.

## Required sources not mounted

The `/workspace/attachments` inventory contains only the two duplicated prompt documents above. It does not contain:

- Approved Cloud VPS Deployment Plan V1.2.
- A3 Harness Engineering Standard V1.2 or A3 Bees Orchestration Standard V1.2.
- The named technical research/audit or historical plans.
- The separate VPS infrastructure TXT handoff.
- Current registry headers, account mappings, Posting Engine consumer/lock contract, Drive destination details, or approved production assets.

The V1.3 prompt excludes the CCE Master Context Handoff from mandatory prerequisites. Its absence is not a blocker and it is not requested here.

## Repository readback

- Checkout: `/workspace/skmedia`; branch `work`; origin fetch/push URL configured as `https://github.com/skacademymedia/skmedia.git`.
- Local history is present. At the initial V1.3 continuation readback, `HEAD` was `d84a2c78143071ddc4e93c9bbe38267b99439834`. The first implementation commit `a068b983cdf463c48fa1ff84842a9a0a0818cc81` was continued with code commit `bb996f70c42e1e2be173cf1b7b4808cde9992218` (VAD, slot maps, source envelope and output caps) and `0f9c867bdb4e08d35f5fd465577c80299dd232f1` (audio audit sidecar schema v1.1).
- Normal non-force pushes advanced `main` from a068b98 to bb996f7 and then to `0f9c867bdb4e08d35f5fd465577c80299dd232f1`; final `git ls-remote` read back `0f9c867bdb4e08d35f5fd465577c80299dd232f1`. No reset, force push or history rewrite was performed.

## Target and cloud evidence

V1.2 contains historical target details (`169.58.170.24`, `n8n.skartsacademy.com`, alias/user and pinned fingerprints), but identifies the private key as belonging to the original Windows profile and forbids transferring it. No current SSH credential or authenticated target origin is available in this cloud task. Cloud status shows only an SSH portal on port 22 without a destination binding, no outbound identities and no secret/runtime-variable bindings. No SSH attempt was made against a historical address.

The current cloud environment is connected/running with restricted egress. Its published version does not include the Google hosts or `openaipublic.azureedge.net`. Draft revision 6 lists the six Google hosts (`docs.google.com`, `drive.google.com`, `oauth2.googleapis.com`, `sheets.googleapis.com`, `upload.googleapis.com`, `www.googleapis.com`) plus `openaipublic.azureedge.net` for a possible pinned Whisper model artifact; it is not applied and requires owner review/publish. No Google credentials or outbound identities exist. A direct attempt to access the Whisper model host failed at the network proxy with HTTP 403 before revision 5. The new draft has not been applied or retested. Saving the draft did not qualify model access, Google access or a production schedule. The install script was also updated to copy read-only tests into a world-readable temporary directory before non-root Docker qualification.

The local VAD model artifact was fetched from the Silero VAD repository at commit `446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4`. File `src/a3_cce_edit_room/models/silero_vad.onnx` has SHA-256 `f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31` and 2,204,103 bytes. Its MIT license is included as `src/a3_cce_edit_room/models/LICENSE.silero`. It is a VAD model only; no transcription/alignment model was installed.

## Evidence labels

- **Observed:** mounted file hashes and lengths; local Git metadata; environment status/draft metadata; local Docker build/tests.
- **Owner-reported / prompt-stated:** plan approval, repository persistence completion, separate VPS TXT handoff, historical SSH identity and prior login.
- **Not independently verified:** approved plan/HES/BOS contents, remote repository refs, current SSH access/host key, VPS resources/services, Google identity, live schemas/consumer, real media, hosted Codex schedule, release grant and production effects.

## V1.3 final qualification delta

- Code commit `73debe84b240fd2cf55d94b5e1de7b6a53867410` adds the source `pix_fmt` probe correction, fail-closed output-store accounting, logical total output-store cap, serialized render admission, and request read/dispatch/response deadline checks. It was pushed by normal fast-forward; `git ls-remote origin refs/heads/main` read back the same SHA. The earlier code commits `bb996f70c42e1e2be173cf1b7b4808cde9992218` and `0f9c867bdb4e08d35f5fd465577c80299dd232f1` remain in history.
- Final code source hashes: `api.py` `2fb5ec4426664b5ce1ccb300f05bc71b28cf366c1361fdeec2ab154407c601eb`; `jobs.py` `82499b1b10b62487bdfcbb28ce72309e1a932e0d5ca195c6f093be1b43424f1d`; `tests/api/test_api.py` `9758ddc00d93dcadab9c3cb063c323d6132181cfffa5e24802e258765f3fa3ac`; `tests/jobs/test_jobs.py` `00860b530f00bf42ae10a30cd391fba8e2365b88c8d7381b01fb5c97f27ce0f1`; `compose.yaml` `316c84791ccfa3ac66982522cc412570e8a64fea6fae267ce5dfe7e5d692c6fb`.
- Final root venv discovery passed **117/117 in 23.938 seconds**. Current Docker image ID is `sha256:0a64bbb074eceb774818722f925afa60c7821dcc3635b783a6cf9f2819f2974a`, size 852,322,539 bytes, user `10001:10001`; local hardened discovery passed **117/117 in 24.470 seconds** and independent hardened discovery passed **117/117 in 24.002 seconds**. Compose parsing, compileall and diff-check passed. API smoke returned health 200, anonymous status 401 and authenticated status 200; the smoke container was stopped.
- Independent reviewer tested the unreadable-tree failure path and late-handler deadline path against the final image. The current deadline checks socket reads, dispatch and response boundaries, but does not preempt a synchronous probe/database/filesystem operation in progress; a local durable admission may finish before the 408 and must be reconciled. The output-store cap is process-local, `-fs` can overshoot by the final write chunk, and host quotas are still required.
- The environment onboarding draft is revision 6 and remains unpublished/unapplied. No VPS, Google, Posting Registry, approved production media, hosted schedule, live mutation or production release was performed.
