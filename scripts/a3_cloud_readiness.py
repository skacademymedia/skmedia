#!/usr/bin/env python3
"""Read-only Cloud readiness checks for the A3 skills environment."""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / ".agents/skills/a3-content-registry-delivery/assets/delivery-config.example.json"
WORKER_ORIGIN = "https://ffmpeg.skartsacademy.com"
REQUIRED_CAPABILITIES = {
    "idempotent_job_submission", "job_status", "verified_artifact_download",
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get(url: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=12) as response:
            body = response.read(512 * 1024)
            return response.status, body
    except urllib.error.HTTPError as response:
        return response.code, response.read(512 * 1024)


def google_credentials(name: str):
    raw = os.environ.get(name)
    if not raw:
        raise ValueError("binding_missing")
    info = json.loads(raw)
    if info.get("type") != "authorized_user":
        raise ValueError("credential_type_unsupported")
    requested = info.get("scopes", [])
    creds = Credentials.from_authorized_user_info(info, scopes=requested or None)
    creds.refresh(Request())
    tokeninfo = ("https://oauth2.googleapis.com/tokeninfo?" +
                 urllib.parse.urlencode({"access_token": creds.token}))
    status, body = get(tokeninfo)
    if status != 200:
        raise ValueError("tokeninfo_unavailable")
    granted = json.loads(body).get("scope", "").split()
    return creds, requested, granted


def main():
    results = {}
    errors = []
    worker_url = os.environ.get("EDIT_ROOM_WORKER_URL", "")
    worker_token = os.environ.get("EDIT_ROOM_WORKER_TOKEN", "")
    if worker_url != WORKER_ORIGIN or not worker_token:
        results["worker"] = "FAIL"
        errors.append("worker_binding")
    else:
        try:
            health, _ = get(worker_url + "/health")
            anon, _ = get(worker_url + "/v1/status")
            auth, body = get(worker_url + "/v1/status", worker_token)
            status = json.loads(body) if auth == 200 else {}
            caps = set(status.get("capabilities", []))
            ok = (health == 200 and anon == 401 and auth == 200
                  and status.get("service") == "a3-cce-edit-room"
                  and REQUIRED_CAPABILITIES <= caps)
            results["worker"] = "PASS" if ok else "FAIL"
            if not ok:
                errors.append("worker_readiness")
        except Exception as exc:
            results["worker"] = "FAIL"
            errors.append("worker_" + type(exc).__name__)

    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    try:
        sheets, requested_sheets, granted_sheets = google_credentials("GOOGLE_SHEETS_OAUTH")
        drive, requested_drive, granted_drive = google_credentials("GOOGLE_DRIVE_OAUTH")
        sheet_ok = True
        for key in ("cce_id", "cse_id", "destination_id", "account_registry_id"):
            sid = urllib.parse.quote(config[key], safe="")
            url = (f"https://sheets.googleapis.com/v4/spreadsheets/{sid}"
                   "?fields=spreadsheetId,properties.title,sheets.properties(sheetId,title)")
            code, body = get(url, sheets.token)
            if code != 200 or json.loads(body).get("spreadsheetId") != config[key]:
                sheet_ok = False
        drive_id = urllib.parse.quote(config["folder_id"], safe="")
        code, body = get(
            f"https://www.googleapis.com/drive/v3/files/{drive_id}"
            "?fields=id,mimeType,capabilities(canAddChildren)", drive.token)
        folder = json.loads(body) if code == 200 else {}
        drive_ok = (code == 200 and folder.get("id") == config["folder_id"]
                    and folder.get("mimeType") == "application/vnd.google-apps.folder")
        can_add = bool(folder.get("capabilities", {}).get("canAddChildren"))
        results["google_sheets_read"] = "PASS" if sheet_ok else "FAIL"
        results["google_drive_folder_read"] = "PASS" if drive_ok else "FAIL"
        results["google_drive_folder_can_add_children"] = "PASS" if can_add else "FAIL"

        cse_id = urllib.parse.quote(config["cse_id"], safe="")
        cse_range = urllib.parse.quote("'" + config["cse_tab"].replace("'", "''") + "'", safe="")
        code, body = get(f"https://sheets.googleapis.com/v4/spreadsheets/{cse_id}/values/{cse_range}",
                         sheets.token)
        source_results = {}
        if code == 200:
            rows = json.loads(body).get("values", [])
            headers = [str(value).strip().upper() for value in rows[0]] if rows else []
            for column in ("CONTENT_SCRIPT", "AUDIO_DOC", "SEO_DOC"):
                try:
                    index = headers.index(column)
                    link = next(row[index] for row in rows[1:] if index < len(row) and
                                isinstance(row[index], str) and row[index].strip())
                    match = re.search(r"docs\.google\.com/document/d/([A-Za-z0-9_-]+)", link)
                    if not match:
                        raise ValueError("link_format")
                    doc_id = urllib.parse.quote(match.group(1), safe="")
                    export = "https://www.googleapis.com/drive/v3/files/" + doc_id + "/export?mimeType=text%2Fplain"
                    doc_status, doc_body = get(export, drive.token)
                    source_results[column] = ("PASS" if doc_status == 200 and bool(doc_body)
                                              else "FAIL")
                except (ValueError, StopIteration, IndexError):
                    source_results[column] = "FAIL"
            try:
                index = headers.index("AUDIO_LINK")
                link = next(row[index] for row in rows[1:] if index < len(row) and
                            isinstance(row[index], str) and row[index].strip())
                match = re.search(r"/file/d/([A-Za-z0-9_-]+)", link)
                if not match:
                    query_id = urllib.parse.parse_qs(urllib.parse.urlsplit(link).query).get("id", [])
                    file_id = query_id[0] if query_id else ""
                else:
                    file_id = match.group(1)
                if not file_id:
                    raise ValueError("link_format")
                url = ("https://www.googleapis.com/drive/v3/files/" +
                       urllib.parse.quote(file_id, safe="") +
                       "?fields=id,mimeType,capabilities(canDownload),trashed")
                media_status, media_body = get(url, drive.token)
                media = json.loads(media_body) if media_status == 200 else {}
                source_results["AUDIO_LINK"] = (
                    "PASS" if media.get("mimeType") and not media.get("trashed") and
                    media.get("capabilities", {}).get("canDownload") else "FAIL")
            except (ValueError, StopIteration, IndexError):
                source_results["AUDIO_LINK"] = "FAIL"
        else:
            source_results = {key: "FAIL" for key in
                              ("CONTENT_SCRIPT", "AUDIO_DOC", "SEO_DOC", "AUDIO_LINK")}
        results["google_linked_source_reads"] = source_results
        if set(source_results.values()) != {"PASS"}:
            errors.append("linked_source_reads")
        results["google_requested_scope_counts"] = {
            "sheets": len(requested_sheets), "drive": len(requested_drive),
        }
        results["google_granted_scopes"] = {
            "sheets": sorted(granted_sheets), "drive": sorted(granted_drive),
        }
        if not sheet_ok:
            errors.append("sheets_metadata")
        if not drive_ok:
            errors.append("drive_folder_metadata")
        if not can_add:
            errors.append("drive_folder_write_capability")
    except Exception as exc:
        results["google_sheets_read"] = "FAIL"
        results["google_drive_folder_read"] = "FAIL"
        errors.append("google_" + type(exc).__name__)

    results["scope"] = "read_only"
    results["production_operations"] = 0
    results["errors"] = errors
    print(json.dumps(results, sort_keys=True))
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
