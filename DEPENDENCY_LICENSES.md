# Local worker dependency license notes

Evidence inspected in the locally built Debian Bookworm image on 2026-12-05.
This is a focused inventory of direct runtime dependencies, not a complete
license scan of every transitive Debian package.

| Dependency | Version | Observed license evidence | Use/distribution note |
|---|---|---|---|
| FFmpeg | 7:5.1.9-0+deb12u1 | `/usr/share/doc/ffmpeg/copyright` says the default Debian binary includes GPL-licensed files and is GPL v2+. `ffmpeg -buildconf` confirms `--enable-gpl` and `--enable-libx264`. | GPL permits commercial use subject to its terms. Review source/providing-corresponding-source obligations before distributing this container/image outside the VPS operator's organization. Rendered video files are not the FFmpeg binary. |
| libass | 1:0.17.1-1+deb12u1 | `/usr/share/doc/libass9/copyright`: ISC for upstream libass; packaging and a bundled helper carry separate GPL/other notices. | Preserve applicable notices; complete image-level notice handling before redistribution. |
| Noto Core fonts | 20201225-1 | `/usr/share/doc/fonts-noto-core/copyright`: SIL Open Font License 1.1. | Font embedding/redistribution follows OFL terms; retain license/notice if redistributed. |
| Python | 3.12.14 base | Base image includes Python license text; Python Software Foundation license family. | The image's full Debian transitive package notice inventory still needs generation before external image redistribution. |
| google-auth | 2.63.3 | Installed package metadata classifies it under Apache Software License. | Used for ADC-based Google Workspace reads when an identity and permitted egress are configured. No credentials are bundled. |
| NumPy | 2.2.6 | Installed package metadata identifies BSD-3-Clause for the main project; bundled components have separate notices in upstream metadata. | Used to frame streaming 16 kHz PCM for VAD inference. |
| ONNX Runtime | 1.22.1 | Upstream package metadata and repository license identify MIT. | CPU-only inference runtime for the pinned VAD model. |
| Silero VAD ONNX weights | Repository commit `446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4`; model SHA-256 `f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31`. | Included repository MIT license is `src/a3_cce_edit_room/models/LICENSE.silero`. | Detects likely speech intervals to protect from amplitude-based silence trimming. It is not ASR, word recognition, or speech-completeness proof. |
| requests | 2.34.2 | Installed package metadata identifies Apache-2.0. | Installed through the `google-auth[requests]` extra; transitive Python notices still require a complete SBOM/license scan before external image redistribution. |
| certifi | 2026.11.20 | Installed package metadata identifies MPL-2.0. | Provides the Python CA bundle for HTTPS clients. |

No Kinocut, Kajisho5 FFmpeg Skill, Whisper/Tamil transcription model, or forced
aligner was installed. Those candidates remain unqualified because the
referenced research document was not supplied and no approved speech fixture is
available. The local worker uses Debian FFmpeg directly and includes the pinned
Silero VAD ONNX weight only.

The direct and transitive Python package versions and hashes and the base image
digest are pinned in `requirements.lock` and `Dockerfile`.
The complete transitive apt closure is not snapshot-pinned and no
machine-generated SPDX/SBOM or complete notices bundle exists yet. This file
records observed evidence, not legal approval for external image distribution.
