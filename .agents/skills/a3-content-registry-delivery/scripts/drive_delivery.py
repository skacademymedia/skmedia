"""Identify, verify and reconcile one Drive file per style."""
import hashlib
import re
from pathlib import Path
from input_identity import sha256_file


def logical_key(identity, style):
    value = "\0".join((identity["content_id"], identity["offer_id"], style))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def filename(identity, style, sha):
    safe = lambda s: re.sub(r"[^A-Za-z0-9_-]", "_", s)[:80]
    return f'{safe(identity["content_id"])}_{style}_{sha[:12]}.mp4'


def verify_file(api, metadata, folder, key, style):
    if (not metadata or metadata.get("trashed") or metadata.get("mimeType") != "video/mp4"
            or folder not in metadata.get("parents", [])
            or metadata.get("appProperties", {}).get("a3_key") != key
            or metadata.get("appProperties", {}).get("a3_sha256") != style["sha256"]
            or str(metadata.get("size")) != str(style["size"])):
        raise ValueError("Drive file identity, parent, type or size conflicts")
    server_hash = metadata.get("sha256Checksum")
    if server_hash:
        if server_hash.lower() != style["sha256"]:
            raise ValueError("Drive SHA-256 does not match the final video")
        method = "drive_sha256"
    else:
        actual = api.file_hash(metadata["id"])
        if actual["sha256"] != style["sha256"] or actual["size"] != style["size"]:
            raise ValueError("Downloaded Drive bytes do not match the final video")
        method = "download_sha256"
    fid = metadata["id"]
    return {"file_id": fid, "link": f"https://drive.google.com/file/d/{fid}/view",
            "sha256": style["sha256"], "size": style["size"], "verification_method": method}


def inspect(api, folder, identity, style, saved=None):
    key = logical_key(identity, style["style_id"])
    matches = api.find_files(folder, key)
    if len(matches) > 1:
        raise ValueError("Multiple Drive files claim this logical style identity")
    saved_id = (saved or {}).get("file_id")
    if matches and saved_id and matches[0]["id"] != saved_id:
        raise ValueError("Drive search conflicts with the saved upload identity")
    fid = matches[0]["id"] if matches else saved_id
    if not fid:
        return None
    metadata = api.file(fid)
    if not metadata:
        if matches or (saved or {}).get("verified"):
            raise ValueError("Previously verified Drive file is inaccessible")
        return None
    return verify_file(api, metadata, folder, key, style)


def ensure_upload(api, folder, identity, style, journal):
    sid = style["style_id"]
    saved = journal.data["uploads"].get(sid, {})
    found = inspect(api, folder, identity, style, saved)
    if found:
        journal.data["uploads"][sid] = dict(found, verified=True)
        journal.save("upload_reused_" + sid)
        return found
    path = Path(style["video"])
    if sha256_file(path) != style["sha256"] or path.stat().st_size != style["size"]:
        raise ValueError("Local video changed before upload")
    # Persist a preallocated Drive ID before creating the file. A lost response
    # can then be reconciled using that same ID.
    fid = saved.get("file_id") or api.allocate_file_id()
    journal.data["uploads"][sid] = {"file_id": fid, "sha256": style["sha256"], "verified": False}
    journal.save("upload_intent_" + sid)
    api.upload(path, fid, folder, logical_key(identity, sid), style["sha256"],
               filename(identity, sid, style["sha256"]))
    found = inspect(api, folder, identity, style, journal.data["uploads"][sid])
    if not found:
        raise ValueError("Upload outcome is uncertain; reconcile the saved Drive ID")
    journal.data["uploads"][sid] = dict(found, verified=True)
    journal.save("upload_verified_" + sid)
    return found
