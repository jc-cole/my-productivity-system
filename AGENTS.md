# Making Progress

Read README.md and docs/architecture.md before changing behavior. Specification: MAKING_PROGRESS_CODEX_PROMPT.md.

- Vikunja exclusively owns canonical tasks/projects/attachments. Radicale owns canonical VEVENT calendars. Never read/write their stores from the application.
- One FastAPI process serves static React and all shared planning services. Local MCP is a stdio HTTP adapter, using the same API authorization. Keep one backend worker because its write lock is process-local.
- Metadata SQLite is only notes, focus/estimates, operation records. Do not turn it into a second task/calendar store.
- Session timing never changes task deadlines. Completion never deletes sessions. Incomplete calendars never establish free time.
- Keep bounded reads, recurrence/DST/all-day/transparent/cancelled handling, ETags, preserved unknown properties, and deterministic idempotent creation. Explicitly reject recurring/invitation edits.
- Authenticate browser/API/MCP access; enforce read-only roles and browser Origin on writes. No secrets in bundles, tracked source, args/logs, or URLs. Keep generated `.env`, runtime and backups ignored.
- Dev: `python3 -m venv .venv`; `.venv/bin/pip install -r requirements.lock`; `.venv/bin/pytest -q`; `cd frontend && npm ci && npm run build`.
- Deploy: `.venv/bin/python scripts/bootstrap.py`; `docker compose up -d`; VPS adds `-f compose.yaml -f compose.vps.yaml`. Rebuild static frontend for production; no dev server.
- Live validation: `MP_TEST_ROOT=/tmp/mp-validation .venv/bin/python -u tests/integration_live.py` only on a disposable isolated stack; it clears that stack’s test calendar events. See docs/validation.md.
- Backups stop writers. Restore requires a new destination. Never run restore tests over live data. Do not deploy publicly, change DNS, scheduler, or connect external accounts without explicit user scope.
