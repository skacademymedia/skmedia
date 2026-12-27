---
name: a3-editorial-intelligence
description: Plan audio-first A3 CCE Edit Room edits from approved narration and source shots, including semantic cuts, purposeful camera motion, V5.3 typography and structured editorial decisions. Use for editorial planning and review, not rendering or production deployment.
---

# A3 Editorial Intelligence

Skill V1.0 implements the owner-locked editorial standard V5.3. Decide what, when and why to edit. Leave pixel processing, worker calls and delivery to separately authorized execution.

## Inputs

Obtain the approved dialogue/Audio Doc, original narration and timing evidence, ordered source shots and Director descriptions. Identify content and style, source identities, durations, frame rate and any accepted caption cues. Inspect actual visual composition and available speech or assembly timing evidence. If evidence is missing, label uncertainty and hold decisions that cannot be made safely.

## Procedure

1. Understand the full narration and map its meaningful ideas, pauses and evidence. Silence alone does not establish a sentence boundary.
2. Map each approved source shot to its spoken idea. Preserve the current six-shot order and choose feasible durations from semantic boundaries. Prefer a purposeful hard cut.
3. Choose HOLD, ZOOM_IN, ZOOM_OUT or a justified REFRAME for each relevant moment. Use a stable focal subject and continuous camera state. The 1.5–2 s pacing preference never creates a timer-driven effect.
4. Compose readable, compact V5.3 captions from the exact dialogue. Select meaningful Poppins Bold keywords and selective Dancing Script SemiBold phrases. Preserve cue evidence and approved animation intent.
5. Write an internal `a3-editorial-decision/v1` package using [the schema](assets/editorial-decision.schema.json) and [template](assets/editorial-decision-template.json). Record evidence, windows, confidence, rationale and unresolved limitations. Validate before handoff.
6. Perform one [editorial review](references/editorial-review.md), correct defects and mark READY only when required evidence and feasibility are established. Otherwise retain DRAFT or BLOCKED with reasons. Hand off the package for separate technical validation.

## Decision hierarchy

Meaning and sentence completion lead, followed by verified semantically appropriate joins, natural pauses, meaningful clause boundaries and emphasis. Attention intervals are a flexible preference. A caption change is not automatically a cut. Use HOLD when source motion and captions already carry attention. Never force a fixed effect count.

## Reference routing

Read [the history and reconciliation](references/editorial-history-and-reconciliation.md) or [source register](references/source-evidence-manifest.json) when provenance matters. Read [the locked standard](references/editorial-standard-v5.3.md) for the baseline and superseded rules. Load only the relevant domain when deciding or reviewing

- [E01 Narration](references/narration-intelligence.md)
- [E02 Semantic visuals](references/semantic-visual-mapping.md)
- [E03 Cutting](references/audio-synchronized-cutting.md)
- [E04 Camera](references/camera-motion-intelligence.md)
- [E05 Typography](references/typography-intelligence.md)
- [E06 Language](references/caption-language-and-punctuation.md)
- [E07 Hook and CTA](references/hook-and-cta-intelligence.md)
- [E08 Review](references/editorial-review.md)

Use [accepted examples](examples/positive-editorial-decisions.md) and [rejected examples](examples/rejected-editorial-decisions.md) when a decision needs calibration. Read the [contract guide](references/editorial-decision-contract.md) when assembling output. The V5.3 reference is evidence, not a universal timing template.

## Boundaries and reuse

Reuse shared narration decisions across styles only when approved input identities match. Reassess framing, available duration, focal subjects and contrast for each style. Do not submit this package to the worker API, manage credentials, upload media, mutate registries or start production. Keep content-specific timings and words out of reusable rules. Preserve original words and narration speed. Never add displayed semicolons.
