---
name: a3-cce-edit-room
description: Safely prepare and render approved CCE short-form videos through the dedicated remote worker.
---

# A3 CCE Edit Room

Use this skill only with the approved source registries, a qualified hosted
controller identity, and the dedicated Edit Room worker. The current checkout
contains no registry bindings or credentials; refuse live production work until
those are supplied and verified.

## Contract

- One eligible source CONTENT_ID per eligible original run date.
- Four approved style records STYLE_01 through STYLE_04.
- Each style has eight physical positions and exactly six intended occupied
  slots. The approved slot map is an input; never infer blanks from missing URLs.
- One approved shared narration, matching approved Script, Audio Doc and SEO.
- Render four distinct vertical MP4s, not sixteen copies.
- Target date is original Asia/Kolkata run date plus ten calendar days.
  Sunday target: no new allocation. Do not shift a skipped target.
- Each eligible target date receives exactly one row for each account
  CC_ACC_01..04 and each time 09:00, 12:00, 18:00 and 21:00 IST, with styles
  assigned in time order STYLE_01..04.
- Only the Posting Engine publishes. Never publish directly. `REEL` is a
  reserved live activation value and must never be used in tests.

## Safe procedure

1. Read `MISSION_CHECKPOINT.md` and the implementation/acceptance report.
2. Reconcile all prior job receipts and uncertain upload, registry or render
   effects before retrying anything. Preserve the original admitted run date.
3. Verify the exact source registry headers, content/style identities, all 24
   approved clips, six occupied positions per style, narration, Script, Audio
   Doc, SEO and approved caption. Hold if a mapping or field is missing.
4. Prepare one shared narration/caption timeline. Preserve exact approved words;
   do not invent captions, claims, timestamps or music policy.
5. Inspect authorized visual evidence, build four digest-bound manifests, and
   submit them only through the authenticated, allowlisted worker API. Never
   use shell, arbitrary URLs, local paths or Docker access from the controller.
6. Render serially; verify all outputs and independently review all four styles.
7. Delivery and registry append/release are separately gated effects. Upload
   each accepted MP4 once, verify downstream download, then prepare exactly 16
   rows. Do not write `REEL` absent recorded release authority and proven safe
   consumer staging/activation. Never modify source registries.
8. Save evidence and a durable checkpoint. Stop safely on any missing authority,
   missing business metadata, uncertain side effect, or failed acceptance.

## Worker API

The current local implementation is a qualification scaffold. The VPS URL,
TLS identity, authentication binding and hosted controller are not yet
qualified. Do not treat a local endpoint as the VPS. After qualification, use
only documented health, job status, manifest validation and render operations;
the service must not expose arbitrary command execution or open URL fetching.

## Reproducibility

Run the project validation commands from the checkout root. Do not create a
Git worktree. Keep secrets outside the repository and record only secret
binding names, never values.
