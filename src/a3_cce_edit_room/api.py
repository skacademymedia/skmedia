"""Narrow worker API scaffold; deliberately excludes live external effects.

The API is plain HTTP inside the container and must sit behind a TLS-terminating
authorized proxy in a real deployment. It exposes health and deterministic
manifest validation only until registry, identity, and deployment contracts
are verified. It does not execute shell commands or fetch URLs.
"""

from __future__ import annotations

import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


MAX_BODY = 1_048_576


class Handler(BaseHTTPRequestHandler):
    server_version = "A3EditRoom/0.1"
    sys_version = ""

    def log_message(self, fmt: str, *args: Any) -> None:
        # Do not log auth headers, request bodies, URLs, or user-supplied data.
        print(f"{self.log_date_time_string()} {self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}")

    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        expected = os.environ.get("EDIT_ROOM_API_TOKEN", "")
        supplied = self.headers.get("Authorization", "")
        return bool(expected) and hmac.compare_digest(supplied, f"Bearer {expected}")

    def do_GET(self) -> None:
        if self.path == "/health":
            self._json(200, {"ok": True, "service": "a3-cce-edit-room", "mode": "qualification-scaffold"})
            return
        if self.path == "/v1/status":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {
                "service": "a3-cce-edit-room",
                "capabilities": ["health", "manifest_validation"],
                "disabled_until_qualified": ["registry_read", "media_download", "render_submission", "drive_upload", "posting_registry_write", "production_schedule"],
            })
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if self.path != "/v1/manifests/validate":
            self._json(404, {"error": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._json(413, {"error": "invalid_body_size"})
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            self._json(400, {"error": "invalid_json", "detail": str(exc)[:200]})
            return
        from .render import ManifestError, validate_manifest
        try:
            normalized = validate_manifest(payload)
        except ManifestError as exc:
            self._json(422, {"valid": False, "error": str(exc)[:300]})
            return
        self._json(200, {
            "valid": True,
            "content_id": normalized["content_id"],
            "style_id": normalized["style_id"],
            "duration_s": normalized["duration_s"],
        })


def main() -> None:
    if len(os.environ.get("EDIT_ROOM_API_TOKEN", "")) < 32:
        raise SystemExit("EDIT_ROOM_API_TOKEN must be configured with at least 32 characters")
    os.makedirs(os.environ.get("XDG_CACHE_HOME", "/tmp/.cache"), exist_ok=True)
    bind = os.environ.get("EDIT_ROOM_BIND", "0.0.0.0")
    port = int(os.environ.get("EDIT_ROOM_PORT", "8780"))
    server = ThreadingHTTPServer((bind, port), Handler)
    print(f"A3 CCE Edit Room scaffold listening on {bind}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
