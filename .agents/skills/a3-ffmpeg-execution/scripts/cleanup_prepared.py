#!/usr/bin/env python3
"""Remove only verified disposable prepared clips, retaining all final evidence."""
import argparse
import json
from pathlib import Path

from media_preparation import file_sha256


def cleanup(work, *, confirm=False):
    root = Path(work).resolve(strict=True)
    if not confirm:
        raise ValueError("Explicit cleanup confirmation is required")
    receipt = json.loads((root / "execution-receipt.json").read_text(encoding="utf-8"))
    verification = json.loads((root / "technical-verification.json").read_text(encoding="utf-8"))
    plan = json.loads((root / "prepared-plan.json").read_text(encoding="utf-8"))
    final = root / "final.mp4"
    if (receipt.get("technical_verification") != "PASS" or verification.get("status") != "PASS"
        or final.is_symlink() or not final.is_file()
        or file_sha256(final) != receipt.get("artifact_sha256")
        or verification.get("sha256") != receipt.get("artifact_sha256")):
        raise ValueError("Verified final artifact is required")
    folder = root / "prepared"
    if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent != root:
        raise ValueError("Invalid prepared directory")
    entries = plan.get("prepared", [])
    if len(entries) != 6:
        raise ValueError("Expected exactly six prepared clips")
    targets = []
    for i, entry in enumerate(entries, 1):
        relative = f"prepared/clip{i:02d}.mp4"
        path = root / relative
        if (entry.get("file") != relative or path.is_symlink() or not path.is_file()
            or path.resolve().parent != folder.resolve()
            or file_sha256(path) != entry.get("sha256")):
            raise ValueError("Prepared clip failed identity verification")
        targets.append(path)
    for path in targets:
        path.unlink()
    return len(targets)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--work", required=True)
    parser.add_argument("--confirm-remove-prepared", action="store_true", required=True)
    args = parser.parse_args()
    print(json.dumps({"removed_prepared_clips": cleanup(args.work, confirm=args.confirm_remove_prepared)}))
