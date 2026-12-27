# Generic FFmpeg worker contract

The approved origin is https://ffmpeg.skartsacademy.com. Set EDIT_ROOM_WORKER_URL to that exact HTTPS origin and EDIT_ROOM_WORKER_TOKEN to the raw bearer token through secure environment injection. The client adds the Bearer prefix. It verifies TLS, refuses redirects and rejects other origins. Never put tokens in arguments, JSON, receipts or logs.

## Supported calls

- GET /health — service health
- GET /v1/status — authenticated capabilities and status
- POST /v1/assets/{request_id}/{filename} — binary body, application/octet-stream and X-Content-SHA256
- POST /v1/manifests/validate — JSON a3-media-render/v1 manifest
- POST /v1/jobs — same manifest with Idempotency-Key
- POST /v1/jobs/{job_id}/run — start a pending job
- GET /v1/jobs/{job_id} — reconcile and poll state
- GET /v1/jobs/{job_id}/artifact — accepted MP4 with SHA-256 and length headers

The manifest contains schema_version, request_id, six clips with path, sha256, trim_in_s and trim_out_s, five cut transitions, narration and subtitles references with hashes, and output path, width, height and fps. Encoding is controlled by the worker. Arbitrary FFmpeg filters are unsupported. The client does not issue remote deletion requests.

Job identity is derived from the canonical request ID and idempotency key. Reconcile an interrupted submission before repeating it. Polling failures retain the job ID. Verify the artifact against the worker stage receipt, response headers, byte count and locally calculated digest.

## Font selection evidence

Supply a JSON attestation with origin, method set to LIBASS_FONTSELECT, worker_image_id in sha256 form, and font_sha256 mapping each exact font name in the bundled font manifest to the SHA-256 of the file actually selected by libass. Verify the current image through authorized read-only inspection and pass it with --confirmed-worker-image. An image mismatch or different font digest blocks rendering. The API does not independently attest the deployed image, so the caller must confirm it before use. Never include credentials in this file.
