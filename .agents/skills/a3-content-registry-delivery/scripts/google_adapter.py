"""Google API adapter. ADC supplies credentials outside the skill package."""
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

SHEETS_READ = "https://www.googleapis.com/auth/spreadsheets.readonly"
SHEETS_WRITE = "https://www.googleapis.com/auth/spreadsheets"
DOCS_READ = "https://www.googleapis.com/auth/documents.readonly"
DRIVE_READ = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"
HOSTS = {"sheets.googleapis.com", "docs.googleapis.com", "www.googleapis.com", "upload.googleapis.com"}
FILE_FIELDS = "id,name,mimeType,size,parents,trashed,sha256Checksum,md5Checksum,webViewLink,appProperties,capabilities(canAddChildren,canDownload)"
FOLDER_MIME = "application/vnd.google-apps.folder"


class GoogleError(RuntimeError):
    """Contains only the operation category and HTTP status."""
    def __init__(self, operation, status=None):
        self.operation, self.status = operation, status
        super().__init__(f"{operation}: " + (f"HTTP {status}" if status else "transport or authentication failed"))


def resource_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{10,200}", value):
        raise ValueError("Invalid Google resource ID")
    return value


def query(params):
    return "?" + urllib.parse.urlencode(params)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GoogleAPI:
    def __init__(self, writable=False):
        self.writable = writable
        self.credentials = None
        self.environment_credentials = {}
        self.opener = urllib.request.build_opener(NoRedirect())

    def _credential_for_host(self, host):
        binding = {
            "sheets.googleapis.com": "GOOGLE_SHEETS_OAUTH",
            "www.googleapis.com": "GOOGLE_DRIVE_OAUTH",
            "upload.googleapis.com": "GOOGLE_DRIVE_OAUTH",
        }.get(host)
        if binding and binding in os.environ:
            if binding not in self.environment_credentials:
                try:
                    info = json.loads(os.environ[binding])
                    if info.get("type") != "authorized_user":
                        raise ValueError("unsupported credential type")
                    from google.oauth2.credentials import Credentials
                    scopes = info.get("scopes") or None
                    self.environment_credentials[binding] = Credentials.from_authorized_user_info(
                        info, scopes=scopes)
                except Exception:
                    raise GoogleError("Google credential binding") from None
            return self.environment_credentials[binding]
        try:
            if self.credentials is None:
                import google.auth
                scopes = [SHEETS_WRITE if self.writable else SHEETS_READ, DOCS_READ, DRIVE_READ]
                if self.writable:
                    scopes.append(DRIVE_FILE)
                self.credentials, _ = google.auth.default(scopes=scopes)
        except Exception:
            raise GoogleError("Google authentication") from None
        return self.credentials

    def _token(self, host):
        try:
            credentials = self._credential_for_host(host)
            if not credentials.valid:
                from google.auth.transport.requests import Request
                credentials.refresh(Request())
            if not credentials.token:
                raise ValueError()
            return credentials.token
        except GoogleError:
            raise
        except Exception:
            raise GoogleError("Google authentication") from None

    def request(self, method, url, body=None, headers=None, operation="Google request",
                stream_hash=False, raw_response=False):
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in HOSTS or parsed.port not in (None, 443)
                or parsed.username or parsed.password or parsed.fragment):
            raise ValueError("URL outside the Google API allowlist")
        if method != "GET" and not self.writable:
            raise ValueError("Read-only Google adapter cannot write")
        base = {"Authorization": "Bearer " + self._token(parsed.hostname)}
        if headers:
            base.update(headers)
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            base["Content-Type"] = "application/json; charset=utf-8"
        request = urllib.request.Request(url, data=body, headers=base, method=method)
        for attempt in range(4 if method == "GET" else 1):
            try:
                with self.opener.open(request, timeout=120) as response:
                    if stream_hash:
                        digest = hashlib.sha256()
                        size = 0
                        for block in iter(lambda: response.read(1024 * 1024), b""):
                            digest.update(block)
                            size += len(block)
                        return {"sha256": digest.hexdigest(), "size": size}
                    raw = response.read(32 * 1024 * 1024 + 1)
                    if len(raw) > 32 * 1024 * 1024:
                        raise GoogleError(operation)
                    value = raw if raw_response else (json.loads(raw) if raw else {})
                    return value, dict(response.headers.items(), __http_status__=response.status)
            except urllib.error.HTTPError as exc:
                if method == "PUT" and exc.code == 308:
                    return {}, dict(exc.headers.items(), __http_status__=308)
                if method == "GET" and exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                    try:
                        delay = min(30, max(1, int(exc.headers.get("Retry-After", 2 ** attempt))))
                    except (TypeError, ValueError):
                        delay = 2 ** attempt
                    time.sleep(delay)
                    continue
                raise GoogleError(operation, exc.code) from None
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                if method == "GET" and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise GoogleError(operation) from None

    def spreadsheet(self, sid, tab):
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{resource_id(sid)}"
        data, _ = self.request("GET", url + query({"fields": "spreadsheetId,properties(title,locale,timeZone),sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)))"}), operation="sheet metadata")
        matches = [s["properties"] for s in data.get("sheets", []) if s["properties"]["title"] == tab]
        if len(matches) != 1:
            raise ValueError("Expected sheet tab is missing or ambiguous")
        return data["properties"], matches[0]

    def table(self, sid, tab):
        props, sheet = self.spreadsheet(sid, tab)
        grid = sheet["gridProperties"]
        row_count, col_count = grid["rowCount"], grid["columnCount"]
        if row_count * col_count > 250000 or col_count > 100:
            raise ValueError("Sheet exceeds the bounded read limit")
        rows = []
        quoted = "'" + tab.replace("'", "''") + "'"
        last = column_name(col_count)
        for start in range(1, row_count + 1, 300):
            end = min(start + 299, row_count)
            a1 = urllib.parse.quote(f"{quoted}!A{start}:{last}{end}", safe="")
            url = f"https://sheets.googleapis.com/v4/spreadsheets/{resource_id(sid)}/values/{a1}"
            data, _ = self.request("GET", url + query({"valueRenderOption": "UNFORMATTED_VALUE", "dateTimeRenderOption": "SERIAL_NUMBER"}), operation="sheet values")
            values = data.get("values", [])
            rows.extend(values)
            if end < row_count:
                rows.extend([[] for _ in range(end - start + 1 - len(values))])
        return props, sheet, rows

    def select_table(self, sid, tab, fields):
        """Read only the required source columns after verifying the header."""
        props, sheet = self.spreadsheet(sid, tab)
        grid = sheet["gridProperties"]
        row_count, col_count = grid["rowCount"], grid["columnCount"]
        if row_count * len(fields) > 250000 or col_count > 100:
            raise ValueError("Source sheet exceeds the bounded read limit")
        escaped = "'" + tab.replace("'", "''") + "'!"
        base = f"https://sheets.googleapis.com/v4/spreadsheets/{resource_id(sid)}"
        header_range = urllib.parse.quote(escaped + f"A1:{column_name(col_count)}1", safe="")
        data, _ = self.request("GET", base + "/values/" + header_range, operation="source headers")
        headers = (data.get("values") or [[]])[0]
        if any(headers.count(field) != 1 for field in fields):
            raise ValueError("Source sheet has missing or duplicate required headers")
        columns = [column_name(headers.index(field) + 1) for field in fields]
        ranges = [escaped + f"{col}2:{col}{row_count}" for col in columns]
        params = urllib.parse.urlencode({"ranges": ranges, "valueRenderOption": "UNFORMATTED_VALUE",
                                          "dateTimeRenderOption": "SERIAL_NUMBER"}, doseq=True)
        data, _ = self.request("GET", base + "/values:batchGet?" + params, operation="source columns")
        values = data.get("valueRanges", [])
        if len(values) != len(fields):
            raise ValueError("Source column read is incomplete")
        column_values = [v.get("values", []) for v in values]
        rows = [list(fields)]
        for index in range(row_count - 1):
            rows.append([col[index][0] if index < len(col) and col[index] else "" for col in column_values])
        return props, sheet, rows

    def document(self, doc_id):
        doc_id = resource_id(doc_id)
        metadata, _ = self.request(
            "GET", f"https://www.googleapis.com/drive/v3/files/{doc_id}"
            + query({"fields": "id,mimeType,version,trashed"}),
            operation="SEO document metadata read")
        if (metadata.get("id") != doc_id or metadata.get("mimeType") != "application/vnd.google-apps.document"
                or metadata.get("trashed") is True):
            raise ValueError("Linked source is not an available Google document")
        body, _ = self.request(
            "GET", f"https://www.googleapis.com/drive/v3/files/{doc_id}/export"
            + query({"mimeType": "text/plain"}),
            operation="SEO document content read", raw_response=True)
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise GoogleError("SEO document content read") from None
        revision = metadata.get("version")
        if revision is None:
            raise ValueError("Linked Google document has no version metadata")
        return text, str(revision)

    def file(self, fid):
        url = f"https://www.googleapis.com/drive/v3/files/{resource_id(fid)}"
        try:
            data, _ = self.request("GET", url + query({"fields": FILE_FIELDS, "supportsAllDrives": "true"}), operation="Drive metadata")
            return data
        except GoogleError as exc:
            if exc.status == 404:
                return None
            raise

    def find_files(self, folder, key):
        q = f"'{resource_id(folder)}' in parents and trashed = false and appProperties has {{ key='a3_key' and value='{key}' }}"
        found, token = [], None
        for _ in range(100):
            params = {"q": q, "fields": f"nextPageToken,files({FILE_FIELDS})", "pageSize": 100,
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
            if token:
                params["pageToken"] = token
            data, _ = self.request("GET", "https://www.googleapis.com/drive/v3/files" + query(params), operation="Drive identity search")
            found.extend(data.get("files", []))
            token = data.get("nextPageToken")
            if not token:
                return found
        raise ValueError("Drive identity search exceeded the page limit")

    def allocate_file_id(self):
        data, _ = self.request("GET", "https://www.googleapis.com/drive/v3/files/generateIds" + query({"count": 1, "space": "drive"}), operation="Drive ID allocation")
        return resource_id(data["ids"][0])

    def upload(self, path, fid, folder, key, sha, name):
        metadata = {"id": resource_id(fid), "name": name, "mimeType": "video/mp4",
                    "parents": [resource_id(folder)], "appProperties": {"a3_key": key, "a3_sha256": sha}}
        url = "https://www.googleapis.com/upload/drive/v3/files" + query({"uploadType": "resumable", "fields": FILE_FIELDS, "supportsAllDrives": "true"})
        size = path.stat().st_size
        _, headers = self.request("POST", url, metadata,
                                  {"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(size)},
                                  operation="Drive upload initialization")
        location = next((v for k, v in headers.items() if k.lower() == "location"), None)
        if not location:
            raise GoogleError("Drive upload session")
        session = urllib.parse.urlsplit(location)
        if (session.scheme != "https" or session.hostname not in {"www.googleapis.com", "upload.googleapis.com"}
                or not session.path.startswith("/upload/drive/v3/") or session.username or session.password):
            raise ValueError("Drive returned an unexpected upload session location")
        # Session URLs are capabilities. Keep them in memory and never log them.
        offset, chunk_size = 0, 8 * 1024 * 1024
        with path.open("rb") as stream:
            while offset < size:
                stream.seek(offset)
                chunk = stream.read(min(chunk_size, size - offset))
                end = offset + len(chunk) - 1
                try:
                    _, response_headers = self.request("PUT", location, chunk,
                        {"Content-Type": "video/mp4", "Content-Range": f"bytes {offset}-{end}/{size}"},
                        operation="Drive upload chunk")
                except GoogleError as exc:
                    if exc.status not in (None, 429, 500, 502, 503, 504):
                        raise
                    # A lost response may still have committed bytes. Query the
                    # same session before sending any more data.
                    _, response_headers = self.request("PUT", location, b"",
                        {"Content-Range": f"bytes */{size}"}, operation="Drive upload status")
                status = response_headers.get("__http_status__")
                if status in (200, 201):
                    return
                if status != 308:
                    raise GoogleError("Drive upload acknowledgement")
                acknowledged = next((v for k, v in response_headers.items() if k.lower() == "range"), None)
                match = re.fullmatch(r"bytes=0-(\d+)", acknowledged or "")
                new_offset = int(match.group(1)) + 1 if match else 0
                if (acknowledged and not match) or not offset < new_offset <= size:
                    raise GoogleError("Drive upload made no confirmed progress")
                offset = new_offset
        raise GoogleError("Drive upload completion")

    def file_hash(self, fid):
        url = f"https://www.googleapis.com/drive/v3/files/{resource_id(fid)}" + query({"alt": "media", "supportsAllDrives": "true"})
        return self.request("GET", url, operation="Drive byte verification", stream_hash=True)

    def validate_status_rule(self, sid, tab, headers):
        _, sheet = self.spreadsheet(sid, tab)
        column = column_name(headers.index("STATUS") + 1)
        a1 = f"'{tab.replace(chr(39), chr(39)*2)}'!{column}2:{column}{sheet['gridProperties']['rowCount']}"
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{resource_id(sid)}"
        data, _ = self.request("GET", url + query({"ranges": a1, "includeGridData": "true",
            "fields": "sheets(data(startColumn,rowData(values(userEnteredValue,dataValidation))))"}), operation="status validation read")
        blocks = [b for s in data.get("sheets", []) for b in s.get("data", [])]
        for block in blocks:
            for row in block.get("rowData", []):
                for cell in row.get("values", []):
                    rule = cell.get("dataValidation")
                    if rule:
                        condition = rule.get("condition", {})
                        values = [v.get("userEnteredValue") for v in condition.get("values", [])]
                        if condition.get("type") != "ONE_OF_LIST" or "REEL" not in values:
                            raise ValueError("Existing status validation does not explicitly permit REEL")
        return True

    def append_records(self, sid, sheet_id, headers, records):
        from scheduling import EPOCH
        from datetime import date
        def cell(key, value):
            if key == "CONTENT_DATE":
                value = (date.fromisoformat(value) - EPOCH).days
            elif key == "POSTING_TIME":
                h, m = map(int, value.split(":"))
                value = (h * 60 + m) / 1440
            result = {"userEnteredValue": {"numberValue": value} if isinstance(value, (int, float))
                      else {"stringValue": str(value)}}
            if key in ("CONTENT_DATE", "POSTING_TIME"):
                fmt = {"type": "DATE", "pattern": "yyyy-mm-dd"} if key == "CONTENT_DATE" else {
                    "type": "TIME", "pattern": "hh:mm"}
                result["userEnteredFormat"] = {"numberFormat": fmt}
            return result
        rows = [{"values": [cell(h, r[h]) if h in r else {} for h in headers]} for r in records]
        body = {"requests": [{"appendCells": {"sheetId": sheet_id, "rows": rows,
                                              "fields": "userEnteredValue,userEnteredFormat.numberFormat"}}]}
        self.request("POST", f"https://sheets.googleapis.com/v4/spreadsheets/{resource_id(sid)}:batchUpdate", body,
                     operation="Content Registry append")

    def verify_display(self, sid, tab, headers, observed, expected):
        from registry_records import record_key
        from scheduling import decode_date, decode_time
        by_key = {record_key(r): r for r in expected}
        escaped = "'" + tab.replace("'", "''") + "'!"
        ranges = []
        for record in observed:
            row = record["row"]
            for field in ("CONTENT_DATE", "POSTING_TIME"):
                ranges.append(f"{escaped}{column_name(headers.index(field) + 1)}{row}")
        params = urllib.parse.urlencode({"ranges": ranges, "valueRenderOption": "FORMATTED_VALUE"}, doseq=True)
        data, _ = self.request("GET", f"https://sheets.googleapis.com/v4/spreadsheets/{resource_id(sid)}/values:batchGet?{params}",
                               operation="Registry display readback")
        values = data.get("valueRanges", [])
        if len(values) != len(ranges):
            raise ValueError("Registry display readback is incomplete")
        for index, record in enumerate(observed):
            wanted = by_key[tuple(record["key"])]
            try:
                day = values[2 * index]["values"][0][0]
                clock = values[2 * index + 1]["values"][0][0]
                if (decode_date(day).isoformat(), decode_time(clock)) != (wanted["CONTENT_DATE"], wanted["POSTING_TIME"]):
                    raise ValueError("Registry date or time display differs from the planned value")
            except (KeyError, IndexError):
                raise ValueError("Registry date or time display is missing") from None


def column_name(number):
    result = ""
    while number:
        number, digit = divmod(number - 1, 26)
        result = chr(65 + digit) + result
    return result
