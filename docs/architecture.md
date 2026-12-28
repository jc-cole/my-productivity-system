# Architecture and decisions

```mermaid
flowchart LR
 Browser -->|Tailscale Serve or loopback| Planner[FastAPI + static React]
 Browser -->|Tailscale Serve or loopback| Vikunja
 Devices[Native CalDAV clients] -->|Tailscale Serve or loopback| Radicale
 MCP[Local MCP stdio adapter] -->|authenticated HTTP| Planner
 ChatGPT -->|OpenAI Secure MCP Tunnel| Tunnel[VM tunnel client]
 Tunnel -->|stdio| ReadMCP[Scoped MCP adapter]
 ReadMCP -->|separate read and optional scoped write tokens on loopback| Planner
 Planner -->|REST API v1| Vikunja
 Planner -->|CalDAV| Radicale
 Planner --> Metadata[Small SQLite metadata DB]
```

Vikunja owns tasks/projects/attachments/deadlines. Its selected stable release supports SQLite and bundles its web UI. Radicale owns VEVENT calendars. Personal and Work Sessions calendars are created through CalDAV. The planning backend never opens their databases. SQLite metadata contains only a note, per-task focus date/estimate, and operation records. Work-session links also live in the VEVENT’s UID, URL, `X-MAKING-PROGRESS`, and `X-VIKUNJA-TASK-ID`, so external calendar changes remain authoritative.

The single-user HTTP Basic browser login uses a bcrypt password hash. Browser credentials stay in browser HTTP authentication state; clear that state by closing the browser profile. There is no application logout/session UI. Use a dedicated browser profile on shared machines. Browser writes require an exact configured Origin; no cross-origin CORS permissions are enabled. Machine API tokens are separate 320-bit random read/write secrets. An optional third credential permits only the explicitly listed ChatGPT routes; removing its protected runtime file revokes it. The API checks roles on every call. The MCP adapter holds planner credentials only; it does not read upstream credentials or databases. Never expose HTTP beyond loopback; remote access requires TLS. `/healthz` discloses only process liveness. Upstream outages appear in agenda/dashboard results; liveness is not an upstream readiness guarantee.

All selected calendars participate in availability. Availability uses daily working hours (including weekends), configurable buffers, timezone-aware date boundaries, all-day event spans, transparent/cancelled exclusions, and bounded recurrence expansion. It does not interpret VTODOs as calendar events. Floating events use the configured timezone. Nonexistent or ambiguous local session input is rejected by the frontend; API timestamps must have explicit offsets. Duration means elapsed minutes. The backend uses UTC arithmetic for sessions. Working-hour boundaries should be outside ambiguous DST hours (default 09–17).

An operation key reserves a payload in SQLite **before** a calendar write. Its hash is the UID and filename, and creation uses `If-None-Match: *`. Retrying the same payload reads that deterministic URL and commits/reconciles metadata. Reusing a key with a different payload fails. A deleted committed event returns 410 rather than recreating itself. The operation record is deliberately not a canonical event copy. After a partial metadata failure, retry with the exact same operation key; the error includes the UID. Do not delete pending operation records to “fix” a retry.

An in-process lock serializes scheduling writes from this backend; MCP also uses that process through HTTP. External clients can still race after the last conflict read: CalDAV has no atomic cross-calendar reservation. ETags prevent lost event edits, but cannot atomically reserve free time across clients. Refresh after writes and inspect conflicts if another client was editing simultaneously. Task field updates merge a fresh upstream representation because Vikunja POST replaces fields; its API does not supply conditional task updates, so concurrent task edits have an unavoidable short race. No atomic transaction is claimed across systems.

Ordinary session edits reload the full iCalendar object, preserve unknown properties, reject recurrence/invitation objects, and use `If-Match` on PUT/DELETE. Deleting or moving an event from a phone is reflected at its canonical URL on refresh; a removed linked event is absent, and retrying its creation reports removal. The scoped assistant API can create personal events and edit those it created using the same conditional-update and conflict safeguards. Other personal events remain native-client managed.

## Configuration

`.env.example` lists every deployment variable. Bootstrap writes ignored `.env` with single-quoted values so Compose preserves bcrypt dollar signs. Never use `source .env` as a general script interface; Python reads it through python-dotenv. Restart/recreate planner after changing configuration.

| Variable | Purpose |
|---|---|
| `TIMEZONE` | IANA timezone, default America/New_York |
| `PUBLIC_ORIGIN` | Exact dashboard origin, no trailing slash; required for browser writes |
| `VIKUNJA_PUBLIC_URL` | Full public task UI origin and generated task links |
| `VIKUNJA_URL`, `RADICALE_URL` | Internal supported-interface service URLs |
| `VIKUNJA_TOKEN` | Limited upstream task read/create/update + project read API token; expires after one year |
| `VIKUNJA_JWT_SECRET` | Generated upstream master secret, mapped to current `VIKUNJA_SERVICE_SECRET`; keep stable |
| `CALENDAR_USER`, `CALENDAR_PASSWORD` | Native-client-compatible Radicale Basic authentication |
| `CALENDAR_PATHS` | Comma-separated absolute collection paths; **every** intended busy calendar must be selected |
| `WORK_CALENDAR_PATH` | Dedicated write target; must also be selected |
| `INBOX_PROJECT` | Supported API-created Inbox project ID |
| `WORK_START`, `WORK_END` | Integer daily local hours, default 9/17 |
| `BUFFER_MINUTES` | Busy-event buffer on both sides, 0–120 |
| `DASHBOARD_USER`, `DASHBOARD_PASSWORD_HASH` | Browser login and bcrypt hash |
| `API_READ_TOKEN`, `API_WRITE_TOKEN` | Distinct long random machine credentials |
| `METADATA_PATH` | Container-local SQLite path, default `/data/metadata.sqlite` |
| `LOCAL_UID`, `LOCAL_GID` | Bootstrap user’s ownership for the three application containers |
| `*_PORT` | Desktop loopback ports, default 8080/8081/8082 |

Adding calendars in a phone does not automatically select them for conflict checks. Discover available collections using `GET /api/calendars`, then add their owner paths to `CALENDAR_PATHS`. Nonexistent selected collections generate a partial-data warning. This MVP supports one Radicale account, no shared external calendars, no calendar-selection settings UI.

## API contract

FastAPI `/openapi.json` is the authoritative typed request schema. All write bodies reject unknown fields. Credentials are `Authorization: Bearer …` for machines, or HTTP Basic for browsers with Origin on writes. Use HTTPS remotely. Errors use an HTTP status and `detail` (string or structured conflict/partial-failure data). 401 means missing/invalid credentials, 403 read-only/origin denial, 409 conflicts/stale ETag/operation reuse, 410 removed session, 422 invalid/unsupported input, 502/503 upstream/partial failure.

| Route | Use |
|---|---|
| `GET /api/config`, `/api/calendars`, `/api/note` | Safe settings, selected calendars, and planning note |
| `GET /api/tasks/{id}` | One task by identifier |
| `GET /api/agenda?start=&end=` | Bounded events, source UID/instance/URL/ETag/timestamps, completeness/errors |
| `GET /api/dashboard?start=&end=` | Combined partial-data dashboard |
| `GET /api/projects?cursor=1` | Up to 100 projects and next cursor |
| `GET /api/tasks?project=&due_before=&completed=false&cursor=1` | Up to 100 tasks and next cursor; explicit due filter excludes undated tasks |
| `POST /api/tasks`, `PATCH /api/tasks/{id}`, `POST /api/tasks/{id}/complete` | Supported task writes |
| `PATCH /api/tasks/{id}/local`, `PUT /api/note` | Focus/estimate and note metadata |
| `GET /api/free-time?start=&end=&duration_minutes=30` | Working-hour windows, refuses partial calendars |
| `GET /api/activity` | Bounded recent assistant actions and minimal before/after values |
| `POST /api/ai/tasks`, `/api/ai/events`, `/api/ai/note` | Scoped assistant creation or note update, with operation IDs for creation |
| `PATCH /api/ai/events/{id}` | Conditional edit of a personal event created by this integration |
| `POST /api/ai/sessions`, `PATCH /api/ai/sessions/{uid}` | Scoped session writes with an explicit outside-hours flag |
| `POST /api/sessions/preview`, `POST /api/sessions` | SessionCreate body; preview then idempotent create with fresh conflict check |
| `PATCH /api/sessions/{uid}` | Start, duration, latest etag |
| `DELETE /api/sessions/{uid}?etag=` | Conditional ordinary session deletion |

Ranges must be positive and ≤31 days; use timezone-aware ISO timestamps. Tasks/projects paginate at 100; calendar reads cap source resources at 1000 per collection and expanded events at 2000. SECONDLY/MINUTELY recurrence is explicitly unsupported to prevent excessive expansion on the small host. Dense/invalid calendars become incomplete, never “free.” Dashboard first pages are bounded; complex project management and very large task lists remain in Vikunja. Upstream URLs in source metadata are internal identifiers, not necessarily reachable from a device. Public task links use `VIKUNJA_PUBLIC_URL`.
