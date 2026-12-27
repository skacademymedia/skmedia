# V5.3 technical standard

Skill 01 supplies semantic decisions. Skill 02 executes six ordered shots without inserting periodic zooms or reassigning words.

## Processing boundary

Local preparation verifies source identity, converts non-30 FPS footage with motion-compensated minterpolate, trims to frame bounds, removes source audio and applies the supplied camera path. Moving shots use a 2880 × 5120 4:4:4 intermediate, fixed normalized anchors, quintic smootherstep and 720 × 1280 H.264 preparation at CRF 18, fast preset. Stable holds omit the zoom filter. Explicit reframing requires an enlarged view and a supplied focal point. Conflicts fail closed.

The generic worker scales and assembles prepared clips, burns ASS subtitles and merges the original narration. Its output profile is 1080 × 1920, 30 FPS, H.264 CRF 18 medium, yuv420p, AAC 192k and MP4 faststart. The worker enforces its limits. The optional local compiler is for diagnostics.

## Timing and captions

Narration duration is authoritative. Absolute frame boundaries avoid accumulated rounding drift. The last boundary rounds up to preserve speech. Current execution supports hard cuts. Overlap accounting is available for evaluation, but the execution path rejects nonzero overlaps until a reviewed decision contract supports them. No clip looping or silent retiming is introduced.

ASS uses Poppins SemiBold 150, Poppins Bold 150 and Dancing Script SemiBold 128. It uses pure white, no text outline or shadow, a compact two-line layout around Y=1229, timed karaoke highlights, restrained fades and scale animation. Contrast underlay is included only when explicitly supplied as approved. Bundled fonts are verified by digest and internal face name locally. The worker must have the same faces installed. Inspect rendered typography during review.

Supplied word timing and line anchors may be passed as technical options. Without them, timing and layout are estimated and need review. Never represent estimated word timing as forced alignment. Displayed semicolons are rejected. Preserve original Roman-letter Tanglish words.

## Limits

The worker accepts six prepared videos, each up to 25 MiB, 6 seconds and 30 FPS within the 1280 × 1280 envelope. Narration is at most 30 seconds and 20 MiB. Output is at most 100 MiB. One render may run at a time. The worker render deadline is 900 seconds. Local high-resolution preprocessing needs substantial CPU and memory.

Reference timing and zoom overrides are examples, never universal defaults.
