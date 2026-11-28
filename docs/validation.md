# Validation record — 2026-11-27

These results come from actual execution on this Linux host, with disposable credentials/data separate from the empty main workspace. No external accounts, DNS, public hosting, physical devices, or schedulers were changed.

## Passed

- Production Docker builds for the planning app/static React frontend and fully locked Radicale image; pinned Vikunja/Caddy pulled by digest.
- TypeScript type checking and Vite production build; npm dependency audit: zero reported vulnerabilities at validation.
- **8 pytest tests:** browser/machine authentication and CSRF Origin enforcement; recurrence/DST/all-day/transparent/cancelled parsing; all-day availability and missing-calendar failure; date bounds; schedule retry reconciliation after an injected metadata commit failure following a successful remote write; recurring/invitation edit rejection; cleartext remote MCP token rejection (including misleading URL userinfo); dense recurrence expansion refusal.
- Fresh real-service bootstrap with public registration disabled, supported Vikunja account CLI, limited API token, Inbox, Personal and Work Sessions calendars. Rerun bootstrap preserved existing resources. The final bootstrap also exercised private PTY password input without a password in process arguments. Native Vikunja healthcheck executed successfully.
- Real task create/edit/complete through the planning API, independently read from Vikunja. Deadlines preserved by scheduling and completion.
- Real scheduling into Radicale verified by a separate `caldav` library client. Multiple sessions per task; identical operation retry produced one event.
- External calendar edit reflected on fresh agenda read; stale ETag rejected with 409; moving preserved an unknown native-client property. Task completion retained its sessions. Conditional session deletion and externally deleted session retry returned the expected result without recreation.
- Real CalDAV recurring events expanded across US fall DST with correct -04/-05 offsets. All-day busy event blocked working hours and conflicting scheduling. Transparent/cancelled semantics also covered by independent unit fixtures.
- Real MCP SDK client handshake, listing all eleven tools and annotations, agenda read, authorized disposable task creation, and server-side rejection of a write attempted with a read-only token. A logged expected 403 tool failure is part of that test.
- Container recreation preserved Vikunja task completion, Radicale recurring events, planning note, and credentials.
- Writers-stopped backup completed with private permissions. Archive restored to a separate destination, project/network, and ports; real restored services returned the pre-backup task/calendar/note data and accepted restored credentials. Restore refuses an existing destination and rejects unsafe archive entries.
- Headless Chromium browser against a disposable restored stack: HTTP Basic login, quick capture, focus, session form preview/save, refreshed agenda, note save, desktop and 390px mobile layouts, no horizontal overflow and no runtime JavaScript errors. Screenshots were inspected locally; no real personal data was used.
- Desktop Caddy configuration validated; Compose desktop and VPS override syntax validated. The final user-only local deployment is reachable on loopback and contains no fictional tasks/events.

## Repeat the checks

```bash
.venv/bin/pytest -q
npm --prefix frontend ci
npm --prefix frontend run build
docker compose config --quiet
docker compose -f compose.yaml -f compose.vps.yaml config --quiet
docker compose build
.venv/bin/python -u scripts/validate-live.py
```

The live runner creates new credentials in `/tmp/mp-validate-*`, picks unused loopback ports, bootstraps real upstreams, executes `tests/integration_live.py`, recreates containers, backs up, restores to another new directory, and runs `tests/check_persistence.py`. It shuts its own containers down afterward. Add `--build` to build from that disposable copy rather than reuse built image tags. It leaves private temporary files/backups for inspection; delete those intentionally after you no longer need them. The harness clears calendars **only in its explicitly disposable stack**, never in your main runtime. Docker daemon/network access is required. In this environment, in-process HTTP test clients hung under the command sandbox; the same tests passed outside it.

Optional browser check, after installing Playwright in a separate test-tool directory and its Chromium browser, against an independently bootstrapped `/tmp/mp-*` stack you do not mind editing:

```bash
MP_TEST_ROOT=/tmp/mp-your-browser-stack \
MP_BROWSER_URL=http://localhost:YOUR_PORT \
MP_PLAYWRIGHT_MODULE=/path/to/test-tools/node_modules/playwright \
node tests/browser.cjs
```

`MP_BROWSER_EXECUTABLE` can point at an existing Chromium executable. The executed browser harness used Playwright 1.56.1 / Chromium 141.0.7390.37, installed only as temporary test tools, not deployed in the application. The browser harness writes screenshots inside the disposable test root. No production credentials/screenshots are tracked.

## Memory actually measured

Host: Arch Linux, kernel `7.3.6-arch1-1`, x86_64, 8 logical CPUs, 15.34 GiB RAM, Docker Engine 29.10.1, Compose 5.8.1. One Uvicorn worker. Values are `docker stats --no-stream` container memory, not host-wide memory or strict peak measurements.

| Service | Fresh idle | After light API/CalDAV/MCP workload |
|---|---:|---:|
| Vikunja | 46.43 MiB | 51.95 MiB |
| Radicale | 26.48 MiB | 29.38 MiB |
| Planner | 47.23 MiB | 65.20 MiB |
| Caddy | 15.72 MiB | 18.46 MiB |
| **Sum** | **135.86 MiB** | **164.99 MiB** |

Light workload was the disposable integration sequence: a handful of tasks/sessions, CalDAV external edits, a three-occurrence recurring series, all-day event, and MCP calls. Measurements exclude Docker/host overhead, frontend image-build memory, browser test processes, other test stacks, and unrelated desktop processes. This is evidence of small runtime memory on this host, **not a measurement on a 1-vCPU/1-GB VPS**, a load test, or a guarantee with large calendars/attachments. See operations.md before selecting a VPS size.

## Specific unverified paths and remaining limits

- Physical iPhone/Android/Linux GUI-client syncing and notifications remain user device checks in devices.md. The CalDAV library round trip is verified; specific device behavior is not.
- Public domain TLS and private Tailscale Serve require user-supplied domains/network configuration. No public ingress or external authentication path was exercised.
- Hosted ChatGPT integration and remote Streamable HTTP/OAuth are **not implemented or tested**. Local MCP is complete and exercised through the real SDK harness; actual Codex/Claude Code UI registration remains a user setup step.
- Native Vikunja MCP and optional CalDAV VTODO/Reminders compatibility were researched, not exercised. Do not enable overlapping native/combined tools by default.
- Recurring/invitation edits, drag-and-drop, offline editing, automatic scheduling, multiuser auth, external calendar feeds, and calendar-selection UI are deliberate future enhancements.
- No atomic reservation across external calendar clients; task API has no conditional update. Bounded reads can report incomplete dense calendars. The dashboard shows bounded first pages and links to Vikunja for complex management.
- Backup restore includes attachments/configuration/secrets, but no large attachment corpus, disk-failure recovery, long retention cycle, or off-host copy was tested. You must supply the off-host destination.
