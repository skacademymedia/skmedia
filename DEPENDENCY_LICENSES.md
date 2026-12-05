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

No Kinocut, Kajisho5 FFmpeg Skill, transcription model, or model weights were
installed. Those candidates remain unaudited because the referenced research
document was not supplied. The local worker uses Debian FFmpeg directly.

The direct package versions and base image digest are pinned in `Dockerfile`.
The complete transitive apt closure is not snapshot-pinned and no
machine-generated SPDX/SBOM or complete notices bundle exists yet. This file
records observed evidence, not legal approval for external image distribution.
