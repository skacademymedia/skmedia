# Skill 01 to Skill 02 integration

The input is the exact a3-editorial-decision/v1 schema from Skill 01 V1.0. The packaged schema and validator are unchanged copies. A valid package must have review.status READY. Resolve source references using an explicit shot-ID-to-local-path map. Source and narration SHA-256 values must match the decision. Supply the original narration separately.

## Inputs

- decision is a READY Skill 01 JSON with identity, narration, shots, camera, typography and review.
- sources is a JSON object mapping every shot_id to an object with path and trim_in_frame. Trim offsets use 30 FPS prepared frames.
- narration is the original audio master matching the decision.
- work is a dedicated writable directory. A nonempty directory without a matching receipt is rejected.
- config optionally supplies zoom_factor and motion_scales_by_id. Reference overrides are part of the execution identity.
- caption-options optionally supplies contrast_by_cue, anchors_by_cue and word_timing_by_cue. Anchors use primary_y, secondary_y and split_after. Word entries use word and positive duration_cs, in exact cue order. Supply only approved options.

## Results

Preparation writes prepared-plan.json, captions.ass, narration, verified prepared clips and execution-receipt.json. Rendering adds final.mp4 and the worker job ID. Verification adds technical-verification.json. Stable identity includes the full decision, technical configuration, caption options, trim map, font manifest hash and skill version.

Reject source, timing, motion, caption or identity conflicts and return them to Skill 01. Do not silently change editorial choices. Reference examples contain historical decisions and do not constitute a new editorial analysis.
## Bright-source caption contrast

The optional caption-options field `contrast_darkening` selects a black
feathered underlay for cues listed in `contrast_by_cue`. Use a value from
0 to 0.60 and review actual rendered glyph contrast. The V5.3 reference
darkening value is 0.19. Omit the field
to reproduce the previously locked ASS output. The options hash is bound
into the execution identity.
