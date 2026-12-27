# Skill 02 integration

The input is an `a3-content-delivery-input/v1` object with content_id, offer_id, content_type and four styles. Each style carries style_id, video, execution_receipt, technical_verification, offer_id, content_type, verified_at and completion_evidence. Paths are relative to the input file.

Skill 02 emits `a3-execution-receipt/v1` with content_id, style_id, state, technical_verification, artifact_sha256 and artifact_size_bytes. Its technical verification JSON carries status, sha256, size_bytes and named checks. Both must pass and match the actual MP4 bytes. The adapter verifies the required technical checks.

The v1 execution receipt does not itself carry offer_id, content_type or a verification timestamp. Supply these from the upstream verified handoff and record its evidence reference in completion_evidence. Do not infer a completion time from the file modification date. The matching live source records are checked independently.

Use a persistent input and receipt location. The input example describes the shape only. Synthetic fixture media is not a real rendered MP4.
