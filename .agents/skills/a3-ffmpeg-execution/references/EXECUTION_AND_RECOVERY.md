# Execution and recovery

Install the Python requirements in a virtual environment and ensure FFmpeg and FFprobe are available. From the skill directory

~~~text
python scripts/execute_render.py prepare --decision decision.json --sources sources.json --narration narration.mp3 --work work
python scripts/execute_render.py render --work work --authorize-worker --worker-font-attestation font-attestation.json --confirmed-worker-image sha256:<confirmed-image-id>
python scripts/execute_render.py verify --work work
~~~

Rendering requires explicit authorization. Configure the worker variables through the host's secret manager. Do not paste tokens into commands or reports.

The generic API does not expose font selection or image identity. Before rendering, use authorized read-only deployment inspection to confirm the current image and run a bounded libass font-selection diagnostic against the generated ASS. Record the selected font hashes in the attestation described in the worker contract. Supply the freshly confirmed image ID separately. The caller must confirm the live image because the API cannot establish it.

## Recovery

Reuse the same work directory and identity. Before submission the client looks up the deterministic job ID. A pending job may be started, a running job is polled and a successful artifact is reused. If submission or start is uncertain, retain the receipt and reconcile the job. Do not change the idempotency key to bypass an uncertain or failed state. Investigate a failed job before a separately authorized retry.

Preparation checkpoints are verified by hash. A leftover partial file is deliberately not overwritten. Inspect it and remove only the confirmed disposable partial file before resuming. Retain source files and successful artifacts.

Technical verification does not establish editorial quality. Inspect semantic cuts, timing, motion, typography, safe margins and complete speech. Keep review outputs outside publishing queues.

## Storage

A work directory contains up to six bounded prepared videos, a narration copy, captions, one final output and small receipts. Local processing may use one partial file per shot. Retain sources, final outputs, receipts and review evidence. The cleanup command removes only hash-verified prepared clips after a technical PASS, with explicit confirmation. The worker has no cleanup operation in this client.
