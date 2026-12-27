"""Durable nonsecret local journal. Use a private persistent directory."""
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


@contextmanager
def local_writer_lock(path):
    """Local exclusion only. The owner must also ensure one writer across hosts."""
    lock = Path(str(path) + ".lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise ValueError("Local delivery lock exists; verify the previous writer has stopped before removing it") from None
    os.close(fd)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


class Journal:
    def __init__(self, path, binding):
        self.path = Path(path)
        if self.path.exists():
            self.data = json.loads(self.path.read_text(encoding="utf-8"))
            if self.data.get("schema_version") != "a3-content-delivery-receipt/v1" or self.data.get("binding") != binding:
                raise ValueError("Saved delivery receipt belongs to different inputs or configuration")
        else:
            self.data = {"schema_version": "a3-content-delivery-receipt/v1", "binding": binding,
                         "created_at": now(), "uploads": {}, "events": []}

    def save(self, event=None):
        self.data["updated_at"] = now()
        if event:
            self.data["events"].append({"at": now(), "event": event})
        atomic_json(self.path, self.data)
