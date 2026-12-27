---
name: a3-ffmpeg-execution
description: Execute approved A3 CCE Edit Room editorial decisions with the V5.3 audio-first FFmpeg pipeline and existing authenticated media worker. Use for six-shot review rendering, technical validation and safe job recovery after a READY Skill 01 decision. Do not use for editorial decisions, publishing, infrastructure changes or business automation.
---

# A3 FFmpeg Execution

Execute the supplied editorial decision without changing its meaning. Skill 01 owns semantic cuts, camera choices and typography. Return a conflict when a decision cannot be executed faithfully.

## Workflow

1. Read the [decision integration contract](references/EDITORIAL_DECISION_INTEGRATION.md). Validate the READY decision, source hashes and actual narration duration.
2. Read the [V5.3 technical standard](references/V5_3_TECHNICAL_STANDARD.md) for processing boundaries. Supply the six ordered source paths and narration. Use the decision's own timings.
3. Prepare in a dedicated work directory with `scripts/execute_render.py prepare`. The script checkpoints each verified shot, compiles captions and writes a nonsecret receipt.
4. Read the [worker contract](references/FFMPEG_WORKER_API_CONTRACT.md). Only with authorization to render, bind the two environment variables securely, confirm the current worker image and libass font selections, and run `render --work <directory> --authorize-worker` with the required font evidence arguments.
5. Run `verify --work <directory>`. Inspect the audiovisual result against the decision before accepting it. Preserve the receipt and final file.
6. Follow [execution and recovery](references/EXECUTION_AND_RECOVERY.md) for interrupted jobs and cleanup.

## Boundaries

Use FFmpeg and FFprobe on PATH or pass explicit executable paths to prepare and verify. Install the lightweight dependencies in scripts/requirements.txt in a virtual environment. Never log credentials. The worker accepts only one render at a time. Do not publish, modify registries, create workflows, alter infrastructure or start bulk production without separate authorization.
