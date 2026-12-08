# V4.3 Independent Review

An independent read-only review checked the current auth and worker-client
changes against the active Cloud evidence. No credentials were printed, used
or edited by the reviewer.

- **Code verdict:** no blocking source-code defect found. Canonical CCE OAuth
  names take precedence; client JSON, authorized-user JSON, matching identity,
  refresh-token presence and actual scope checks fail closed. The worker client
  pins the HTTPS origin, rejects Bearer-prefixed/whitespace tokens and
  Authorization overrides, and sends one Bearer header.
- **Runtime verdict:** production acceptance remains blocked. The active URL is
  not a valid HTTPS origin, authenticated worker status is HTTP 401, the actual
  OAuth grant includes unapproved Apps Script scopes and lacks Drive/Docs, and
  live registry reads found no data rows.
- **Additional finding fixed:** the one-time consent helper previously asked
  Google to include previously granted scopes. It now sets
  `include_granted_scopes=false`, checks the actual token audience and scope
  set through tokeninfo before writing credentials, and has regression tests.
- **Documentation findings fixed:** the Owner register now requires a secure
  comparison between the intended CCE Web client ID and the authorized-user
  object, and the hosted automation evidence records the current 241-test count.
- **Limits:** registry HTTP 200s establish read access and schema only. They do
  not establish approved content, Drive write access, worker compatibility,
  production media quality or external-effect safety.
