# Build my self-hosted Making Progress system

You are working in a new repository. Implement a usable, deployable personal productivity system built around **Vikunja + Radicale**, with a custom dashboard and access from multiple AI tools. This is an implementation request: create the files, run the available checks, fix failures, and leave a repository I can deploy. Do not stop after proposing an architecture.

## My goals and constraints

- I want to own the central storage for my tasks and calendars and use it from multiple devices and clients.
- My main computer runs Linux; I also use an iPhone and may move to Android. Avoid dependence on Apple or Google accounts, proprietary cloud databases, or a particular AI provider.
- The system belongs to my **Making Progress** project: helping future me remember intentions, build habits, and make progress on school, personal projects, and life administration.
- I prefer a dashboard combining my schedule and tasks, easy to keep visible on my laptop. I want to discuss planning with an AI that can retrieve my actual schedule and tasks and, when requested, update them.
- Host everything on my desktop initially or a small Linux VPS with approximately **1 vCPU, 1 GB RAM, and 25 GB disk**. Treat this as a resource target to measure, not a guarantee. The stack should be portable between hosts.
- Keep this achievable as a focused weekend project. Favor a small, complete implementation with explicit limits over a sprawling platform.
- Default timezone: **America/New_York**, configurable using an IANA timezone name. Do not invent my classes, appointments, deadlines, or personal data.

Read any repository instructions first. Briefly explain your implementation plan, then proceed. Make reasonable decisions within this scope and document them. Use placeholders for domains and deployment destinations rather than blocking work on those questions. Ask only when something genuinely prevents progress.

## Verify upstream details first

Check current official documentation and the actual stable versions you will deploy. Verify image provenance, configuration variables, API routes, authentication, SQLite support, CalDAV behavior, and MCP availability. Pin tested versions; do not deploy floating `latest` tags or choose unstable builds just to obtain a feature.

Do not assume Vikunja's MCP works directly with every client, or that its CalDAV tasks behave like calendar events. Prior planning identified authentication limitations with direct ChatGPT connections and experimental aspects of Vikunja task CalDAV; recheck rather than treating either as permanently true or already fixed. Record relevant versions, documentation links, and compatibility findings in the repo.

Starting references:

- https://vikunja.io/docs/
- https://vikunja.io/docs/full-docker-example/
- https://vikunja.io/help/caldav/
- https://vikunja.io/help/mcp/
- https://radicale.org/v3.html
- https://modelcontextprotocol.io/docs/
- https://caddyserver.com/docs/
- https://tailscale.com/docs/features/tailscale-serve

For Codex and ChatGPT connection instructions, use current official OpenAI documentation. Distinguish Codex running locally from ChatGPT's hosted web/mobile clients.

## Architecture

Use Docker Compose. My preferred custom stack is **Python/FastAPI + React/TypeScript/Vite**. Build the frontend to static files for production; do not run a Vite development server in production. Keep the number of processes low and avoid multiple backend workers on the small VPS unless measurements justify them.

Use these boundaries:

1. **Vikunja owns tasks and projects**, including their supported task metadata. Use its API for the dashboard and AI integration. Prefer SQLite for this single-user deployment if supported by the selected release.
2. **Radicale owns calendar events**, accessed using CalDAV. It is a calendar server; device calendar clients and our dashboard provide the interface.
3. A **small planning backend** accesses both systems through their supported interfaces and serves the dashboard and AI tools.
4. **Caddy** handles HTTP routing and production TLS.

Do not modify Vikunja or Radicale upstream code, write directly into their data stores, or build a general-purpose bidirectional synchronization engine between them. They hold different kinds of information. The custom backend may have a small SQLite database for dashboard preferences, focus selections, project notes, task/event links, and idempotency records. It must not become a second canonical task/calendar database.

Do not add Redis, a message broker, a separate database server, Kubernetes, an identity platform, a vector database, a local LLM, or a mandatory paid API. AI inference happens in whichever external client I choose. Normal dashboard features must work without an LLM.

## Core dashboard

Build a clean, restrained, responsive interface called **Making Progress**. Prioritize useful information, readable typography, keyboard access, and quick capture. Avoid a generic admin template, elaborate animations, fake statistics, or gamification.

Include:

- **Today:** calendar events and scheduled work sessions in a chronological agenda, with their actual times and open gaps. Include a lightweight seven-day view or date navigation for planning ahead.
- **Focus:** a small manually selected set of tasks for today. Selecting a task for focus must not silently change its deadline.
- **Upcoming:** overdue tasks and deadlines over the next seven days, with project context and links to the full Vikunja task.
- **Quick capture:** create a task with a title, optional project, and optional explicit due date. Default to an Inbox project. A date picker is sufficient; no LLM or custom natural-language date parser is required.
- **Task actions:** mark complete, edit basic supported fields, select for focus, and schedule a work session. Leave complex project management to Vikunja and provide links to it.
- **Making Progress note:** a persistent, editable note about my current personal experiment or intention for future me. Keep it simple; it is not a new notes application.
- Clear loading, empty, error, and partial-data states. Show when data was last refreshed. A calendar outage must not be presented as an empty, conflict-free schedule.

Use modest polling while the page is visible and refresh after writes. A WebSocket or webhook infrastructure is unnecessary for v1. Display upstream edits after refresh. Avoid making requests for every historical event or task.

Allow optional task-duration estimates for planning, stored only in supported upstream fields or minimal local metadata. If an estimate or deadline is missing, say so instead of making one up.

An installable dashboard/PWA is optional. Do not cache private API responses or promise offline editing as a shortcut to adding PWA support.

## Scheduling and calendar correctness

A task and a work session are different objects. A task can have zero, one, or several work sessions. A session's time must not overwrite the task deadline. Completing a task must not silently delete its sessions.

Implement the following core flow:

1. Read tasks and events in a bounded date range.
2. Find available windows inside configurable working hours, with an optional buffer around busy events.
3. Let the user choose a task, date, start time, and duration through a simple form.
4. Preview the proposed session and any conflicts.
5. Create the session in a dedicated **Work Sessions** calendar in Radicale and link it to the Vikunja task.
6. Allow moving or deleting a linked, ordinary work session, with a clear result and updated agenda.

Drag-and-drop is a later enhancement, not a prerequisite. Start with forms that work well on both desktop and phone.

Use maintained CalDAV, iCalendar, and timezone libraries. Handle timezones, DST, all-day events, cancelled/transparent events, and recurrence during agenda reads and availability calculations. Use event UIDs and instance identifiers where appropriate; preserve properties you do not own. Use ETags/conditional writes to avoid silently overwriting edits made in another client. For MVP, recurring series/occurrence edits and attendee invitations can be explicitly unsupported. Reject unsupported edits clearly rather than flattening a series or sending invitations unexpectedly.

Check conflicts again before saving. Handle retries without duplicate work sessions using an operation/idempotency key. If an external write succeeds but saving local metadata fails, report/reconcile that partial result rather than blindly creating another event. Do not claim an atomic transaction across Vikunja, Radicale, and local metadata.

Keep native-client data intact. If a linked event is changed or removed from a phone, the dashboard must reflect that and handle stale links gracefully.

## API and AI access

Expose a documented, typed planning API and an MCP adapter using a maintained MCP SDK. Both must reuse the same service code and validation as the dashboard.

Implement a compact tool surface, with names along these lines:

- `get_agenda(start, end)`
- `list_tasks(project, due_before, completed, cursor)`
- `create_task(title, project, due_date, ...)`
- `update_task(task_id, ...)`
- `complete_task(task_id)`
- `find_free_time(start, end, duration_minutes, ...)`
- `schedule_task(task_id, start, duration_minutes, operation_id)`
- `move_work_session(session_id, start, duration_minutes)`
- `delete_work_session(session_id)`

Bound date ranges and result sizes, paginate, and return useful source identifiers, timestamps, and links. Explain partial failures and missing calendars. Include calendar listing/selection through the API or configuration so availability checks use the intended calendars.

Support a **local stdio MCP entry point** for clients such as Codex CLI and Claude Code. If practical, provide authenticated Streamable HTTP using the same adapter for compatible remote clients. Do not build two independent implementations of the tools. Avoid exposing overlapping native Vikunja tools and our combined tools to a client by default.

Support read-only access independently of write access and enforce it server-side. Label read, write, and destructive tools correctly. Include example client guidance to retrieve fresh information before planning, present proposed schedule changes, and apply them only when asked. Client instructions/tool annotations are not a substitute for authorization checks.

Include sample prompts such as:

- "Read my next seven days and help me choose three priorities."
- "Find two 90-minute sessions for this task before its deadline. Show me the options first."
- "I have 40 minutes before my next appointment. Which tasks could fit?"
- "Move this work session to tomorrow without overlapping my commitments."

Provide actual setup instructions for local Codex and Claude Code. Investigate direct ChatGPT integration against current documentation and clearly state any account, authentication, network, or transport limitations. Hosted ChatGPT cannot automatically reach localhost or a private Tailscale address. Do not remove authentication to make a demo work. If an OAuth-compatible gateway or account capability is required, document the smallest viable next step; a full custom OAuth implementation is outside this weekend build. Do not call ChatGPT integration complete without exercising that path.

Self-hosting the source data does not keep retrieved information local when I choose a cloud model. Explain that briefly in the AI setup documentation so I can choose what to expose.

## Device syncing

Provide concise instructions and test procedures for:

- Adding Radicale calendars to iPhone through a custom CalDAV account.
- Using Radicale from GNOME Calendar, Evolution, or Thunderbird on Linux.
- Using Vikunja's web app/PWA on laptop and phone.
- Optional Vikunja task sync to iPhone Reminders, only to the extent supported by the pinned release. Document limitations and do not make the core system depend on it.
- A short Android path using a compatible CalDAV client, so switching phones does not require changing the server design.

Differentiate calendar events from CalDAV VTODO tasks and distinguish supported/tested behavior from instructions that require testing on my physical devices. Explain which client supplies reminders and avoid promising instantaneous push delivery or reliable notifications without verifying them.

## Deployment, authentication, and resource use

Provide a clear local configuration and deployment overrides/templates for:

1. **Desktop/private use:** bind exposed ports to loopback by default, with documented Tailscale access and HTTPS configuration for my other devices. Explain that the host must remain awake for syncing.
2. **VPS use:** domains/subdomains through Caddy, TLS, persistent storage, restart policies, and only intended ingress ports exposed. Use configurable domains; do not require me to have one during implementation.

Create a guided, repeatable bootstrap that generates credentials into ignored local files, initializes required directories with correct ownership, creates the initial accounts/calendars/projects through supported mechanisms, and avoids duplicate data on reruns. If an upstream token must be created manually, provide a short exact step and resume from there. Keep live data and secrets outside tracked source. Disable public registration after bootstrap.

Protect the dashboard and API with a simple, established single-user authentication approach. Include appropriate CSRF/origin protections for browser writes. CalDAV endpoints must retain authentication compatible with native clients; do not put a browser-login redirect in front of them. MCP needs its own supported authentication. Keep service credentials and long-lived machine tokens out of browser bundles, URLs, logs, screenshots, and source control. Use separate/read-only credentials where supported.

Provide `.env.example`, startup validation, health checks, sensible request timeouts, bounded log retention, and a `.gitignore` covering credentials, runtime databases, attachments, and backups. No privileged containers or mounted Docker socket for application services.

Use production builds and pinned dependencies. Document how to build images on a stronger machine and load/pull them on the VPS so frontend builds do not have to fit in 1 GB RAM. Measure idle and light-use memory if possible; report exactly what was measured and on which host. Suggest swap only as a buffer, and state when a RAM upgrade would be appropriate.

Keep room for a **static personal website** served by the same Caddy instance. Provide a disabled optional configuration/example for it, without inventing my portfolio content or deploying a site. FreshRSS, ntfy, Forgejo, and other experiments are future extensions only; do not install them in the core stack. Proton Mail migration and password management are separate projects.

## Backups and portability

Implement scripts to back up and restore all irreplaceable data: Vikunja's database and attachments, Radicale's collections, our metadata, and required configuration/secrets. Use a consistent database backup method or briefly stop writers; do not copy an actively changing SQLite database blindly. Protect backup files because they contain private data and potentially credentials.

Include timestamped backups, bounded retention, and instructions for an off-host copy. Never make the only backup live on the same disk as the data. Do not provision a paid storage account. Document moving the complete stack from desktop to VPS, updates with pre-update backups, and rollback limitations when migrations change database schemas.

Test a restore into an isolated instance if the environment supports it. Restore scripts must not overwrite live data silently. Provide an example schedule for backups without modifying my host's scheduler unless I explicitly request that deployment step.

## Deliverables and verification

Leave a maintainable repository containing the application, deployment configuration, bootstrap/backup/restore scripts, relevant tests, and documentation. Organize it sensibly rather than following an elaborate predetermined folder structure.

Include:

- A README with exact commands from fresh clone to running system, plus first-login instructions.
- An architecture/data-ownership explanation and configuration reference.
- Deployment, device-sync, AI-integration, backup/restore, and resource-measurement instructions.
- A short `AGENTS.md` recording the architecture, development commands, and invariants for future agents, while preserving any existing instructions.
- An optional explicitly invoked demo-data command using fictional data. Do not populate production calendars automatically.
- A concise list of remaining enhancements and verified integration limits.

Run meaningful checks, not just linting. Use disposable accounts and data for integration tests. Where the runtime permits, demonstrate:

1. A fresh stack boots and its real upstream services are reachable.
2. Creating and completing a dashboard task changes Vikunja.
3. Scheduling a task creates a linked event in Radicale, visible through a separate CalDAV client/library request.
4. An external calendar edit appears after dashboard refresh.
5. One task can have multiple sessions without changing its deadline.
6. Retrying a scheduling request does not create duplicate events.
7. Availability respects timezone/DST, all-day busy events, and recurring events in a bounded window.
8. Unauthenticated requests and read-only credentials cannot perform writes.
9. A stale event write is handled without silently overwriting another client's changes.
10. A real MCP client/harness can list tools, retrieve an agenda, and perform an authorized disposable write.
11. Data survives container recreation and a backup can be restored into an isolated destination.

If Docker, network access, a physical device, or an external client is unavailable, do the independent work, explain the exact verification gap, and provide the command/check I should run. Mock-only tests do not prove the deployed stack works. Do not label features tested merely because their configuration was generated.

Work autonomously through implementation and available validation. The core deliverable is the working local stack, basic dashboard, scheduling flow, shared API, local MCP integration, and deployable operational setup. Direct ChatGPT hosting/authentication, drag-and-drop, offline editing, auto-scheduling, and extra services must not prevent completing that core.

Do not purchase infrastructure, change DNS, publish publicly, send messages, or access my existing accounts as part of this build. Finish with what works, what was verified, the exact startup/deployment commands, and any specific actions or credentials I still need to supply. Keep the explanation practical: I want to understand and maintain what you built.
