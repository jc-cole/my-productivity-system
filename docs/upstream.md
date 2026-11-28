# Upstream verification — 2026-11-27

Stable release metadata was fetched from the official GitHub release APIs, not search snippets. Actual image pulls, production builds, CLI/API/CalDAV operations, and a real MCP SDK stdio harness were used; see validation.md for results. Versions below are deliberate pins, not floating tags.

| Component | Selected stable version / provenance |
|---|---|
| Vikunja | **2.8.0**, upstream `vikunja/vikunja:2.8.0`, manifest digest `sha256:35d937baf3b5d5803bed6b9e11d007448b7b536df9e4346dc35551e1072636c3` |
| Radicale | **3.9.2**, built from the PyPI `radicale[bcrypt]` package on Docker Official Python, no third-party Radicale image |
| Caddy | **2.11.9-alpine**, Docker Official image, digest `sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0` |
| Python base | Docker Official **3.13.11-slim**, digest pinned in both Dockerfiles |
| Node build stage | Docker Official **24.11.1-alpine**, digest pinned in Dockerfile; no Node process in production |
| Backend | Fully pinned requirements.lock, including FastAPI 0.165.0, caldav 3.7.0, icalendar 7.3.2, recurring-ical-events 3.8.2, MCP SDK 2.3.0 |
| Frontend | React 19.2.0, TypeScript 5.9.3, Vite 7.3.8, Temporal polyfill 0.5.1; exact npm lock; npm audit clean at validation |

Release sources: [Vikunja v2.8.0](https://github.com/go-vikunja/vikunja/releases/tag/v2.8.0), [Radicale v3.9.2](https://github.com/Kozea/Radicale/releases/tag/v3.9.2), [Caddy releases](https://github.com/caddyserver/caddy/releases), [Vikunja version policy](https://vikunja.io/docs/versions/). The Radicale dependency tree is separately locked in requirements-radicale.lock. Base versions are known stable build pins, not a claim that they are the newest Python/Node patch releases.

## Verified interface choices

- [Vikunja full Docker example](https://vikunja.io/docs/full-docker-example/) and [configuration](https://vikunja.io/docs/config-options/) document the bundled app and SQLite configuration. We use `VIKUNJA_DATABASE_TYPE=sqlite`, path `/db/vikunja.sqlite`, persistent attachments at `/app/vikunja/files`, `SERVICE_PUBLICURL`, `SERVICE_SECRET`, timezone, and `SERVICE_ENABLEREGISTRATION=false`. The native `vikunja healthcheck` command was executed successfully and is used by Compose. `SERVICE_JWTSECRET` is deprecated in 2.8.0; its stable replacement `SERVICE_SECRET` receives the same generated secret. The pulled image runs as UID 1000 by default; Compose uses bootstrap’s local UID/GID for bind mounts. Account creation uses the supported `vikunja user create` CLI, including while public registration is disabled.
- The **pinned release’s** [Swagger schema](https://raw.githubusercontent.com/go-vikunja/vikunja/v2.8.0/pkg/swagger/swagger.json) established API v1 routes: POST `/login`, GET/PUT `/projects`, PUT `/projects/{id}/tasks`, GET `/tasks`, GET/POST `/tasks/{id}`, PUT `/tokens`. Token permissions use tasks `read_all/read_one/create/update` and projects `read_all/read_one`. Token creation requires an explicit expiry in the actual API; bootstrap sets one year. Task POST merges a fresh source representation to retain supported metadata. Time representations may be normalized to the server timezone, so tests compare instants.
- [Radicale v3 docs](https://radicale.org/v3.html) establish htpasswd bcrypt authentication, owner-only collection rights, filesystem storage, and native CalDAV discovery. We create VEVENT-only collections through `principal.make_calendar`, read bounded CalDAV calendar-query REPORT results, expand locally with maintained iCalendar/timezone libraries, and write ordinary events with conditional HTTP requests. `caldav` 3.7.0 ETags use `get_property(dav.GetEtag(), use_cached=True)`, verified against the actual SDK and server.
- [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) preserves native CalDAV methods and authentication. Desktop configuration disables automatic TLS only on loopback; VPS configuration uses domain TLS. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) can supply private HTTPS to loopback upstreams. Tailscale/device integration itself requires user testing.

## MCP and client limits

Current [Vikunja MCP docs](https://vikunja.io/help/mcp/) describe native Streamable HTTP at `/api/v2/mcp`, bearer tokens and permission presets, local Codex/Claude Code setup, and the direct ChatGPT bearer-auth mismatch. We do not depend on this endpoint: combined task/calendar tools use the supported API v1 and our own **local stdio MCP adapter**. Native Vikunja MCP is documented upstream, not exercised or enabled as an additional client integration here.

The [maintained Python MCP SDK](https://github.com/modelcontextprotocol/python-sdk) and [MCP server guide](https://modelcontextprotocol.io/docs/develop/build-server) informed the adapter. Selected MCP SDK 2.3.0 uses `MCPServer` (the older `FastMCP` name was removed). Both server and a real SDK client are exercised in the live test. We ship only local stdio; authenticated remote Streamable HTTP/OAuth is an explicit enhancement. [Official Codex configuration](https://developers.openai.com/codex/mcp/), [Claude Code](https://code.claude.com/docs/en/mcp), and current [OpenAI authentication](https://developers.openai.com/plugins/build/auth) / [connection](https://developers.openai.com/plugins/deploy/connect-chatgpt) pages were checked. Hosted ChatGPT is not declared integrated; see ai.md for capability/network/auth constraints and next steps.

[Vikunja CalDAV](https://vikunja.io/help/caldav/) still warns of early-alpha compatibility. Its VTODO task interface is separate from Radicale’s VEVENT calendars and does not supply this system’s agenda. iPhone Reminders support is optional and unverified on physical devices. Calendar-client reminders, push timing, and notifications were not measured.
