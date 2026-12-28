# Making Progress

A small self-hosted planning workspace: Vikunja owns tasks, Radicale owns calendar events, and a FastAPI/React dashboard brings them together. Local MCP clients use the same authenticated planning API. No LLM is needed for the dashboard.

## Development and deployment workflow

Run `make dev` to initialize an isolated Compose project and open http://localhost:5173. Vite proxies `/api` to an auto-reloading backend. Development credentials and data are generated under `.dev/`; they are independent of production. `make dev-down` stops the stack without deleting its data. Source edits are mounted into the running containers; dependency and Dockerfile changes require a restart or rebuild.

`make test` runs backend tests, a frontend build in a temporary directory, and Compose validation. `make test-full` runs the separate disposable live integration harness. `make build` builds production images locally after checking the VM CPU architecture. `make status` reports VM containers and resources; `make logs SERVICE=planner` follows logs. `make backup` stops production writers briefly, transfers a private backup to `backups/`, and verifies its checksum. Archives contain credentials: protect them and copy them off the source disk. Restore only into a new isolated directory as described in [operations](docs/operations.md#restore-and-portability).

Copy `.deploy.json.example` to ignored `.deploy.json` to override the SSH destination, remote directory or local backup location. Run `make deploy` to test, build locally, and deploy; `make rollback` restores the previous compatible release. See the [workflow guide](docs/deployment-workflow.md) for the command table, migration precautions, release tracking and recovery.

## Start on a Linux desktop

Requirements: Docker Engine, Docker Compose, Python 3.13+, and an ordinary user allowed to run Docker. Bootstrap creates new local credentials and empty calendars; it does not connect to existing accounts or create fictional appointments.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/python scripts/bootstrap.py
```

Open **http://localhost:8080**. The browser asks for HTTP Basic credentials. Read the generated dashboard username/password in `runtime/secrets/first-login.json` locally. The same file contains the separate Vikunja password. Open **http://localhost:8081** and log into Vikunja as `progress`. Calendar credentials are `CALENDAR_USER` and `CALENDAR_PASSWORD` in the ignored `.env`; the CalDAV server is **http://localhost:8082**. Do not share these files or paste their contents into AI conversations.

All three application ports bind to loopback. HTTPS is required for remote use; follow [deployment instructions](docs/operations.md). The desktop must remain awake for syncing. Bootstrap is repeatable: existing accounts, Inbox, calendars, and token are reused. Public Vikunja registration is disabled throughout.

To configure before starting:

```bash
.venv/bin/python scripts/bootstrap.py --configure-only
# Edit .env: timezone, ports, public URLs, working hours; keep generated secrets.
.venv/bin/python scripts/bootstrap.py
```

Bootstrap may take several minutes for production image builds. On a 1 GB VPS, [build on a stronger host first](docs/operations.md#build-away-from-the-vps). Once bootstrapped, use `docker compose up -d` / `docker compose stop`. No host scheduler, Tailscale configuration, DNS, or public deployment is changed by these scripts.

## Use

Capture a task into Inbox or another Vikunja project. Optional date-only deadlines become 23:59 in the configured timezone. Select a few tasks for today’s Focus; focus expires on the next local date and never changes deadlines. Review the day or choose one of the next seven dates. Show open gaps inside your working hours. Schedule a task with the date/time/duration form, preview conflicts, and save. A task can have several sessions; completion retains them. Move/delete an ordinary linked session from the agenda. Recurring event edits and invitations belong in a native calendar client.

Save a short Making Progress note for future you. Task estimates are optional local planning metadata. Missing dates/estimates stay visibly missing. External task/calendar changes appear on refresh and every 60 seconds while visible. Calendar failures are explicit and prevent availability calculations and scheduling.

## Documentation

- [Architecture, decisions, API, configuration](docs/architecture.md)
- [Development and automated deployment workflow](docs/deployment-workflow.md)
- [Deployment, backups, restore, migration, resources](docs/operations.md)
- [Local Codex / Claude Code and ChatGPT integration](docs/ai.md)
- [Private ChatGPT MCP tunnel and scoped writes](docs/private-mcp.md)
- [Device sync and physical-device checks](docs/devices.md)
- [Pinned upstream research and compatibility](docs/upstream.md)
- [Validation results and remaining limits](docs/validation.md)

## Development and checks

```bash
.venv/bin/pytest -q
cd frontend
npm ci
npm run build
cd ..
docker compose config --quiet
docker compose build
```

Production serves Vite’s static output through one Uvicorn worker. For frontend development use `npm run dev`; for end-to-end checks rebuild the container. Typed API schema: `/openapi.json`; endpoint/authentication reference: `docs/architecture.md`. No private API responses are cached.

Run `.venv/bin/python scripts/validate-live.py` after building images to create a fresh disposable stack, run the live integration/MCP checks, recreate containers, and test an isolated backup restore. Add `--build` to build there too. It stops its disposable containers afterward and leaves private artifacts under `/tmp/mp-validate-*`. It never uses main-stack credentials/data. See [validation](docs/validation.md).
